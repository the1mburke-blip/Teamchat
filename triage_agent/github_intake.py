"""Generic, idempotent Teamchat issue triage and agent handoff runner.

Open issues are listed, protected and already-handed-off work is skipped, and
each bounded batch of candidates is routed to CLAUDE or GROK. Gemini decides
through the existing Icarus runtime. A missing key, HTTP error, or invalid
JSON falls back to a deterministic chair and is recorded on the report.
Existing ``agent-any`` / ``[ANY AGENT]`` wrappers are re-addressed in place.
A wrapper of a wrapper is closed only when that relationship is certain.
"""
from __future__ import annotations

import base64
import hashlib
import json
import math
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable

from triage_agent import gemini_route

_GITHUB_REPOSITORY = os.environ.get("GITHUB_REPOSITORY", "")
OWNER, _, REPO = _GITHUB_REPOSITORY.partition("/")  # never raises; main() enforces owner/repo is set
SOURCE_MARKER = "<!-- triage-agent:v2 source={number} -->"
TASK_MARKER = "<!-- triage-agent-task:v2 source={number} -->"
ROUTE_MARKER = "<!-- triage-agent-route:v1 issue={number} to={chair} -->"
DUPLICATE_MARKER = "<!-- triage-agent-duplicate:v1 wrapper={wrapper} source={source} -->"
PROTECTED_ISSUES = {6, 99, 245}
PROTECTED_TERMS = ("athena", "dsh/cordis", "owner-only", "owner only",
                   "icarus runtime", "icarus harness", "icarus pulse", "icarus controller")
PREASSIGNED_LABELS = {"external-handoff"}
HANDOFF_LABELS = {"agent-any", "triage-agent-task"}
ROUTED_LABELS = {"agent-routed", "agent-claude", "agent-grok"}
ATTEMPT_MARKER = "<!-- triage-agent-attempt:v1 source={number} recipe={digest} -->"
FIX_PATH = re.compile(r"triage_agent/fixes/[A-Za-z0-9_]+\.py")
FIX_TIMEOUT = 300
# Precondition exit: the recipe changed nothing and is not applicable yet.
# The runner writes no attempt marker and no FAILED comment, so a later run retries.
# Any other non-zero exit is a recorded failure for that recipe version.
NOT_APPLICABLE_EXIT = 75
BOT_LOGIN = "github-actions[bot]"
ATTEMPTABLE_STATES = {"AWAITING_AGENT_CLAIM", "AGENT_REPORTED_BLOCKED"}
# Claimed or already reporting success: do not re-pick or auto-close.
LIVE_STATES = {"AGENT_CLAIMED", "AGENT_REPORTED_PASS_PENDING_VERIFICATION"}
DEFAULT_CANDIDATE_BATCH = 5
DEFAULT_BACKLOG_BATCH = 5
CLOSE_PAYLOADS = (
    {"state": "closed", "state_reason": "completed"},
    {"state": "closed", "state_reason": "not_planned"},
)
TITLE_SOURCE = re.compile(r"(?i)^\[ANY AGENT\].*?\bissue\s+#([1-9]\d*)\b")
MARKER_LINE = re.compile(r"<!-- triage-agent-task:v2 source=([1-9]\d*) -->")
LABEL_DESCRIPTIONS = (
    ("agent-claude", "Task addressed to Claude"),
    ("agent-grok", "Task addressed to Grok"),
    ("agent-routed", "Teamchat triage has addressed this wrapper to a chair"),
    ("triage-agent-task", "Created or managed by the Teamchat triage workflow"),
    ("task", "Task handoff"),
)


def dry_run() -> bool:
    flag = os.environ.get("TRIAGE_DRY_RUN", "").strip().lower()
    return flag in {"1", "true", "yes", "on"} or "--dry-run" in sys.argv


def positive_int_env(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    if not raw.isdigit() or int(raw) < 1:
        raise RuntimeError(f"{name} must be a positive integer")
    return int(raw)


def gh(method: str, endpoint: str, payload: dict[str, Any] | None = None):
    method = method.upper()
    if dry_run() and method != "GET":
        raise RuntimeError(f"dry-run forbids {method} {endpoint}")
    closing = (
        method == "PATCH"
        and re.fullmatch(rf"repos/{re.escape(OWNER)}/{re.escape(REPO)}/issues/\d+", endpoint)
        and payload in CLOSE_PAYLOADS
    )
    if method not in {"GET", "POST"} and not closing:
        raise RuntimeError("Only read, issue-create/comment/label and verified-close operations are allowed")
    allowed_post = (
        re.fullmatch(rf"repos/{re.escape(OWNER)}/{re.escape(REPO)}/issues", endpoint)
        or re.fullmatch(rf"repos/{re.escape(OWNER)}/{re.escape(REPO)}/issues/\d+/comments", endpoint)
        or re.fullmatch(rf"repos/{re.escape(OWNER)}/{re.escape(REPO)}/issues/\d+/labels", endpoint)
        or re.fullmatch(rf"repos/{re.escape(OWNER)}/{re.escape(REPO)}/labels", endpoint)
    )
    if method == "POST" and not allowed_post:
        raise RuntimeError(f"Write endpoint is outside triage scope: {endpoint}")
    cmd = ["gh", "api", "--method", method, endpoint]
    kwargs: dict[str, Any] = {"check": True, "capture_output": True, "text": True, "timeout": 60}
    if payload is not None:
        cmd += ["--input", "-"]
        kwargs["input"] = json.dumps(payload)
    output = subprocess.run(cmd, **kwargs).stdout
    return json.loads(output) if output.strip() else {}


def pages(endpoint: str) -> list[dict[str, Any]]:
    raw = subprocess.run(
        ["gh", "api", "--paginate", "--slurp", endpoint],
        check=True, capture_output=True, text=True, timeout=120,
    ).stdout
    data = json.loads(raw)
    if not isinstance(data, list):
        raise RuntimeError("Unexpected paginated GitHub API response")
    return [item for page in data for item in page] if data and isinstance(data[0], list) else data


def ensure_label(name: str, description: str) -> None:
    if dry_run():
        return
    labels = gh("GET", f"repos/{OWNER}/{REPO}/labels?per_page=100")
    if any(str(x.get("name", "")).casefold() == name.casefold() for x in labels):
        return
    gh("POST", f"repos/{OWNER}/{REPO}/labels", {
        "name": name, "color": "ededed", "description": description,
    })


def comments(issue_number: int) -> list[dict[str, Any]]:
    return pages(f"repos/{OWNER}/{REPO}/issues/{issue_number}/comments?per_page=100")


def label_set(issue: dict[str, Any]) -> set[str]:
    return {str(item.get("name", "")).casefold() for item in issue.get("labels") or []}


def issue_url(number: int) -> str:
    return f"https://github.com/{OWNER}/{REPO}/issues/{number}"


def confirm_twice(read: Callable[[], Any], predicate: Callable[[Any], bool], message: str) -> Any:
    """Two consecutive reads must both pass. A miss fails the handoff."""
    last = None
    for _ in (1, 2):
        last = read()
        if not predicate(last):
            raise RuntimeError(message)
    return last


def read_training_sources() -> dict[str, str]:
    """Read the canonical training matrix and learned memory for this run."""
    sources = {
        "TRAINING_MATRIX.md": f"repos/{OWNER}/{REPO}/contents/TRAINING_MATRIX.md",
        "icarus/memory/learned.md": f"repos/{OWNER}/{REPO}/contents/icarus/memory/learned.md",
    }
    loaded: dict[str, str] = {}
    for path, endpoint in sources.items():
        item = gh("GET", endpoint)
        if item.get("encoding") != "base64" or not item.get("content"):
            raise RuntimeError(f"Training source could not be decoded: {path}")
        loaded[path] = base64.b64decode(item["content"]).decode("utf-8")
    return loaded


def documented_recipe_for(issue: dict[str, Any], training: dict[str, str]) -> str | None:
    """Only explicit TRIAGE_RECIPE blocks are executable; prose is not a recipe.

    A recipe matches when at least half of its MATCH_TERMS (rounded up, minimum
    one) appear as casefolded substrings in the issue text. This match does
    not call a model. Chair selection is a separate step.
    """
    corpus = "\n".join(training.values()).replace("\r\n", "\n")
    blocks = re.findall(r"(?ms)^TRIAGE_RECIPE_BEGIN\s*\n(.*?)^TRIAGE_RECIPE_END\s*$", corpus)
    issue_text = (str(issue.get("title") or "") + "\n" + str(issue.get("body") or "")).casefold()
    for block in blocks:
        match = re.search(r"(?im)^MATCH_TERMS:\s*(.+)$", block)
        if not match:
            continue
        terms = [term.strip().casefold() for term in match.group(1).split(",") if term.strip()]
        if not terms:
            continue
        required = max(1, math.ceil(len(terms) / 2))
        if sum(1 for term in terms if term in issue_text) >= required:
            return block
    return None


def parse_recipe(block: str, root: Path = Path(".")) -> dict[str, str]:
    """Return a runnable recipe, or raise ValueError saying why it is not one."""
    fields: dict[str, str] = {}
    for key in ("ID", "MATCH_TERMS", "ACTION", "CHECK"):
        match = re.search(rf"(?m)^{key}:[ \t]*(\S.*?)[ \t]*$", block)
        if not match:
            raise ValueError(f"recipe is missing {key}")
        fields[key] = match.group(1)
    pre = re.search(r"(?m)^PRECONDITION:[ \t]*(\S.*?)[ \t]*$", block)
    if pre:
        fields["PRECONDITION"] = pre.group(1)
    digest = hashlib.sha256(block.strip().encode("utf-8"))
    fix_root = (root / "triage_agent" / "fixes").resolve()
    # Digest covers the block and every script's bytes, so editing a script
    # (including an optional precondition) is a new recipe version. An attempt
    # marker for an older digest does not block the new one.
    script_keys = ("PRECONDITION", "ACTION", "CHECK") if "PRECONDITION" in fields else ("ACTION", "CHECK")
    seen: set[str] = set()
    for key in script_keys:
        path = fields[key]
        if path in seen:
            raise ValueError(f"{key} must be a different file from the other recipe scripts")
        seen.add(path)
        if not FIX_PATH.fullmatch(path):
            raise ValueError(f"{key} must be a .py file directly inside triage_agent/fixes/")
        target = (root / path).resolve()
        if target.parent != fix_root or not target.is_file():
            raise ValueError(f"{key} file not found: {path}")
        digest.update(target.read_bytes())
    fields["digest"] = digest.hexdigest()[:16]
    return fields


def run_fix_script(path: str, number: int) -> tuple[int, str]:
    env = {key: os.environ[key] for key in ("PATH", "HOME", "LANG", "GH_TOKEN") if key in os.environ}
    env["GITHUB_REPOSITORY"] = f"{OWNER}/{REPO}"
    env["TRIAGE_ISSUE_NUMBER"] = str(number)
    try:
        done = subprocess.run(["python3", path], env=env, capture_output=True,
                              text=True, errors="replace", timeout=FIX_TIMEOUT)
    except subprocess.TimeoutExpired:
        return 124, f"timed out after {FIX_TIMEOUT}s"
    output = (done.stdout + done.stderr).strip()
    token = os.environ.get("GH_TOKEN")
    if token:
        output = output.replace(token, "[REDACTED]")
    return done.returncode, output[-1500:].replace("```", "'''")


def post_comment(number: int, body: str) -> None:
    gh("POST", f"repos/{OWNER}/{REPO}/issues/{number}/comments", {"body": body})
    if not any(str(x.get("body") or "") == body for x in comments(number)):
        raise RuntimeError(f"Issue #{number} comment readback failed")


def _post_fix_result(number: int, recipe: dict[str, str], headline: str, code: int, output: str) -> None:
    pre_line = ""
    if recipe.get("PRECONDITION"):
        pre_line = f"Precondition: `{recipe['PRECONDITION']}`.\n"
    post_comment(number, (
        f"**Recorded fix {recipe['ID']}: {headline}** (exit code {code}).\n"
        f"{pre_line}"
        f"Action: `{recipe['ACTION']}`. Check: `{recipe['CHECK']}`.\n"
        "Self-checked by the triage runner; not independently verified.\n"
        f"```\n{output or '(no output)'}\n```"
    ))


def attempt_fix(number: int, block: str) -> dict[str, Any]:
    """Run one recorded fix at most once per issue and recipe version.

    An optional PRECONDITION runs before the attempt marker. Exit
    ``NOT_APPLICABLE_EXIT`` means the recipe changed nothing and is not
    applicable yet: no marker and no FAILED comment are written, so a later
    run retries. Every other result is an attempt. The marker is written
    before ACTION so an interrupted mutation is not blindly repeated.
    """
    if dry_run():
        return {"outcome": "DRY_RUN", "reason": "dry-run; recorded fix was not executed"}
    try:
        recipe = parse_recipe(block)
    except ValueError as error:
        return {"outcome": "INVALID_RECIPE", "reason": str(error)}
    base = {"recipe_id": recipe["ID"], "recipe_digest": recipe["digest"]}
    marker = ATTEMPT_MARKER.format(number=number, digest=recipe["digest"])
    for comment in comments(number):
        if ((comment.get("user") or {}).get("login") == BOT_LOGIN
                and marker in str(comment.get("body") or "")):
            return {**base, "outcome": "ALREADY_ATTEMPTED",
                    "reason": "this recipe version was already tried on this issue; not retried"}
    if recipe.get("PRECONDITION"):
        code, output = run_fix_script(recipe["PRECONDITION"], number)
        if code == NOT_APPLICABLE_EXIT:
            detail = output.strip() or "precondition reported not applicable yet"
            return {**base, "outcome": "NOT_APPLICABLE",
                    "reason": f"not applicable yet; nothing recorded, will retry. {detail}"}
        if code != 0:
            post_comment(number, f"{marker}\n**Recorded fix {recipe['ID']}: attempt started.**")
            _post_fix_result(number, recipe, "FAILED at precondition", code, output)
            return {**base, "outcome": "FAILED", "reason": f"precondition exited {code}"}
    # Checkpoint before the mutating action, so an interrupted attempt is never blindly repeated.
    post_comment(number, f"{marker}\n**Recorded fix {recipe['ID']}: attempt started.**")
    code, output = run_fix_script(recipe["ACTION"], number)
    stage = "action"
    if code == 0:
        code, output = run_fix_script(recipe["CHECK"], number)
        stage = "success check"
    passed = code == 0 and stage == "success check"
    result = "success check passed" if passed else f"FAILED at {stage}"
    _post_fix_result(number, recipe, result, code, output)
    if not passed:
        return {**base, "outcome": "FAILED", "reason": f"{stage} exited {code}"}
    endpoint = f"repos/{OWNER}/{REPO}/issues/{number}"
    gh("PATCH", endpoint, {"state": "closed", "state_reason": "completed"})
    if gh("GET", endpoint).get("state") != "closed":
        raise RuntimeError(f"Issue #{number} close readback failed")
    return {**base, "outcome": "CLEARED", "reason": "recorded success check passed"}


def protection_reason(issue: dict[str, Any]) -> str | None:
    number = int(issue["number"])
    if number in PROTECTED_ISSUES:
        return "protected operational/governance issue"
    labels = label_set(issue)
    if labels & PREASSIGNED_LABELS:
        return "explicit external handoff already exists"
    text = (str(issue.get("title") or "") + "\n" + str(issue.get("body") or "")).casefold()
    if any(term in text for term in PROTECTED_TERMS):
        return "protected operational or owner-only scope"
    return None


def is_handoff_issue(issue: dict[str, Any]) -> bool:
    """True when this issue is already a handoff and must not be wrapped again."""
    title = str(issue.get("title") or "").lstrip()
    body = str(issue.get("body") or "")
    if title.upper().startswith("[ANY AGENT]"):
        return True
    if "<!-- triage-agent-task:v2 source=" in body:
        return True
    if label_set(issue) & HANDOFF_LABELS:
        return True
    return False


def is_any_wrapper(issue: dict[str, Any]) -> bool:
    """An unaddressed ANY wrapper, including hand-made ``[ANY AGENT]`` issues."""
    title = str(issue.get("title") or "").lstrip()
    if title.upper().startswith("[ANY AGENT]"):
        return True
    if "agent-any" in label_set(issue):
        return True
    preamble = str(issue.get("body") or "").split("\nSOURCE REQUEST:", 1)[0]
    if "[TO] [ANY AVAILABLE EXECUTOR]" in preamble or "[TO] [ANY]" in preamble:
        return True
    return False


def certain_duplicate_source(issue: dict[str, Any], by_number: dict[int, dict[str, Any]]) -> int | None:
    """Return the wrapped issue when this issue is certainly a wrapper of a wrapper.

    Required together: the first line is the v2 task marker, the title names
    that same issue, and that issue is itself an ANY wrapper. A handoff of an
    ordinary source issue is not a duplicate.
    """
    lines = str(issue.get("body") or "").splitlines()
    first = lines[0].strip() if lines else ""
    marker = MARKER_LINE.fullmatch(first)
    title = TITLE_SOURCE.search(str(issue.get("title") or "").lstrip())
    if not marker or not title or marker.group(1) != title.group(1):
        return None
    source_number = int(marker.group(1))
    if source_number == int(issue["number"]):
        return None
    source = by_number.get(source_number)
    if not source or not is_any_wrapper(source):
        return None
    return source_number


def claim_skip_reason(issue: dict[str, Any]) -> str | None:
    # Old agent-sol labels and bot ICARUS CLAIM/DISPATCH comments are not
    # proof of acceptance. Only a real agent claim with an active owner and
    # authenticated actor principal blocks a new handoff.
    claim_pattern = re.compile(r"(?im)^\[STATUS\]\s*CLAIMED\b")
    active_pattern = re.compile(r"(?im)^\[ACTIVE_OWNER\]\s*(?!NONE\b)([A-Z0-9_-]+)")
    principal_pattern = re.compile(r"(?im)^\[?ACTOR_PRINCIPAL\]?:?\s*\S+")
    for comment in comments(int(issue["number"])):
        body = str(comment.get("body") or "")
        actor = str((comment.get("user") or {}).get("login") or "")
        if (actor != "github-actions[bot]" and claim_pattern.search(body)
                and active_pattern.search(body) and principal_pattern.search(body)):
            return "explicit active agent claim already recorded"
    return None


def skip_reason(issue: dict[str, Any]) -> str | None:
    protected = protection_reason(issue)
    if protected:
        return protected
    if "<!-- triage-agent-task:v2 source=" in str(issue.get("body") or ""):
        return "already a handoff wrapper"
    if is_handoff_issue(issue):
        return "already a handoff wrapper"
    return claim_skip_reason(issue)


def task_index(repository_issues: list[dict[str, Any]]) -> dict[int, int]:
    found: dict[int, int] = {}
    for item in repository_issues:
        body = str(item.get("body") or "")
        match = re.search(r"<!-- triage-agent-task:v2 source=(\d+) -->", body)
        if match:
            found[int(match.group(1))] = int(item["number"])
    return found


def state_for_task(task: dict[str, Any]) -> tuple[str, str | None]:
    task_comments = comments(int(task["number"]))
    bodies = [str(x.get("body") or "") for x in task_comments]
    joined = "\n".join(bodies)
    if task.get("state") == "closed":
        if re.search(r"(?im)^\[STATUS\]\s*(?:PASS|COMPLETED|DONE)\b", joined):
            return "CLOSED_AGENT_REPORTED_PASS_PENDING_VERIFICATION", None
        return "CLOSED_WITHOUT_VERIFIED_PASS", None
    if re.search(r"(?im)^\[STATUS\]\s*(?:BLOCKED|HANDOFF_REQUIRED)\b", joined):
        return "AGENT_REPORTED_BLOCKED", None
    if re.search(r"(?im)^\[STATUS\]\s*(?:PASS|COMPLETED|DONE)\b", joined):
        return "AGENT_REPORTED_PASS_PENDING_VERIFICATION", None
    for comment in task_comments:
        body = str(comment.get("body") or "")
        actor = str((comment.get("user") or {}).get("login") or "")
        owner = re.search(r"(?im)^\[ACTIVE_OWNER\]\s*(?!NONE\b)([A-Z0-9_-]+)", body)
        principal = re.search(r"(?im)^\[?ACTOR_PRINCIPAL\]?:?\s*([^\s]+)", body)
        if (re.search(r"(?im)^\[STATUS\]\s*CLAIMED\b", body)
                and actor and actor != "github-actions[bot]"
                and owner and principal and principal.group(1).casefold() == actor.casefold()):
            return "AGENT_CLAIMED", actor
    return "AWAITING_AGENT_CLAIM", None


def route_fields(route: dict[str, Any]) -> dict[str, Any]:
    return {
        "to": route["to"],
        "priority": route["priority"],
        "scope": route["scope"],
        "reason": route["reason"],
        "model": route.get("model"),
    }


def attach_route(record: dict[str, Any], route: dict[str, Any] | None) -> dict[str, Any]:
    if not route:
        return record
    record["delegated_to"] = route.get("to")
    record["inference"] = route.get("inference")
    record["inference_error"] = route.get("inference_error")
    record["route"] = route_fields(route)
    if route.get("rebalanced_from"):
        record["rebalanced_from"] = route["rebalanced_from"]
    return record


def error_record(number: int, error: BaseException, route: dict[str, Any] | None = None) -> dict[str, Any]:
    record = {
        "source_issue": number,
        "status": "ERROR",
        "assigned_to": None,
        "blocker": f"{type(error).__name__}: {gemini_route.scrub(str(error), 300)}",
    }
    return attach_route(record, route)


def render_handoff(source: dict[str, Any], route: dict[str, Any],
                   recipe: str | None = None, attempt: dict[str, Any] | None = None) -> tuple[str, str]:
    number = int(source["number"])
    chair = route["to"]
    marker = TASK_MARKER.format(number=number)
    labels = ", ".join(sorted(label_set(source))) or "(none)"
    source_url = issue_url(number)
    repo_url = f"https://github.com/{OWNER}/{REPO}"
    excerpt = str(source.get("body") or "(no body supplied)")[:12000]
    error = route.get("inference_error")
    error_line = f"[INFERENCE_ERROR] {error}\n" if error else ""
    model = route.get("model") or "none"
    if recipe:
        recipe_context = (
            "\nMATCHING DOCUMENTED TRAINING RECIPE (context only; executor must follow its own preflight):\n"
            + recipe
        )
    else:
        recipe_context = (
            "\nTRAINING REVIEW: canonical training sources were read; no matching executable recipe was found.\n"
        )
    if attempt and attempt.get("outcome") == "NOT_APPLICABLE":
        recipe_context += (
            f"\nRECORDED FIX: not applicable yet - {attempt['reason']}. "
            "No attempt marker was written; a later triage run may retry it.\n"
        )
    elif attempt:
        recipe_context += (
            f"\nRECORDED FIX ATTEMPT: {attempt['outcome']} - {attempt['reason']}. "
            "See the source issue comments. Do not repeat it unchanged.\n"
        )
    title = f"[{chair}][REQUESTED] Resolve Teamchat issue #{number}: {source.get('title', '')}"
    body = (
        f"{marker}\n"
        f"[TASK_ID] TEAMCHAT-TRIAGE-{number}\n"
        "[FROM] [TEAMCHAT TRIAGE]\n"
        f"[TO] [{chair}]\n"
        "[STATUS] REQUESTED\n"
        "[ACTIVE_OWNER] NONE\n"
        f"[PRIORITY] {route['priority']}\n"
        f"[SCOPE] {route['scope']}\n"
        f"[REASON] {route['reason']}\n"
        f"[INFERENCE] {route.get('inference')}\n"
        f"{error_line}"
        "[COST] €0\n"
        "[PROPOSED_BY] Teamchat triage workflow\n"
        "[OBJECTIVE] Resolve the source issue below. Use available tools and repository context. "
        "If you cannot safely complete it, record BLOCKED with evidence and the next different approach.\n\n"
        f"SOURCE ISSUE: {source_url}\n"
        f"SOURCE TITLE: {source.get('title', '')}\n\n"
        "SCOPE:\n"
        f"{route['scope']}\n\n"
        "EVIDENCE:\n"
        f"- Open issue #{number} titled {source.get('title', '')!r}.\n"
        f"- Labels at intake: {labels}.\n"
        f"- Inference: {route.get('inference')} (model: {model}).\n"
        f"- Route reason: {route['reason']}\n\n"
        "LINKS:\n"
        f"- Source issue: {source_url}\n"
        f"- Repository: {repo_url}\n\n"
        "SOURCE REQUEST:\n"
        f"{excerpt}\n"
        f"{recipe_context}\n"
        "CLAIM CONTRACT:\n"
        f"- This task is addressed to [{chair}]. ANY is not a destination; it resolves to CLAUDE or GROK.\n"
        "- Claim by commenting [STATUS] CLAIMED, [ACTIVE_OWNER] with your actual agent identity, "
        "authenticated actor principal, UTC timestamp, baseline SHA, and preflight.\n"
        "- Do not claim another agent's identity or treat issue creation as acceptance.\n"
        "- Record each action, tool/endpoint, result, evidence, and current task state in comments.\n"
        "- Report [STATUS] PASS only with independently checkable evidence; otherwise BLOCKED/PARTIAL.\n"
        "- Do not close the source issue until the underlying request is resolved and verified.\n"
        "- No paid services or unrelated architecture/production changes.\n"
    )
    return title, body


def handoff_landed(snapshot: dict[str, Any], number: int, chair: str, marker: str) -> bool:
    labels = label_set(snapshot)
    body = str(snapshot.get("body") or "")
    return (
        snapshot.get("state") == "open"
        and marker in body
        and f"[TO] [{chair}]" in body
        and "[SCOPE]" in body
        and "\nEVIDENCE:\n" in body
        and "\nLINKS:\n" in body
        and issue_url(number) in body
        and {f"agent-{chair.lower()}", "triage-agent-task"} <= labels
    )


def create_handoff(source: dict[str, Any], route: dict[str, Any], recipe: str | None = None,
                   attempt: dict[str, Any] | None = None) -> dict[str, Any]:
    number = int(source["number"])
    chair = str(route["to"])
    marker = TASK_MARKER.format(number=number)
    title, body = render_handoff(source, route, recipe, attempt)
    record = {
        "source_issue": number,
        "status": "AWAITING_AGENT_CLAIM",
        "assigned_to": None,
        "resolution_claimed": False,
        "readbacks": 0,
        "readback_pass": False,
    }
    attach_route(record, route)
    if dry_run():
        record["status"] = "DRY_RUN_PLANNED"
        record["planned_title"] = title
        record["actions"] = ["dry-run: handoff not created"]
        return record
    task = gh("POST", f"repos/{OWNER}/{REPO}/issues", {"title": title, "body": body})
    task_number = int(task["number"])
    for label, description in LABEL_DESCRIPTIONS:
        if label in {f"agent-{chair.lower()}", "triage-agent-task", "task"}:
            ensure_label(label, description)
    gh("POST", f"repos/{OWNER}/{REPO}/issues/{task_number}/labels", {
        "labels": [f"agent-{chair.lower()}", "triage-agent-task", "task"],
    })
    endpoint = f"repos/{OWNER}/{REPO}/issues/{task_number}"

    def read_task() -> dict[str, Any]:
        return gh("GET", endpoint)

    confirm_twice(
        read_task,
        lambda snapshot: handoff_landed(snapshot, number, chair, marker),
        f"Task issue #{task_number} failed creation readback",
    )
    source_marker = SOURCE_MARKER.format(number=number)
    note = (
        f"{source_marker}\n"
        f"**Handoff created and read back:** #{task_number}\n"
        f"Route: **[{chair}]** (agent-{chair.lower()}).\n"
        f"Scope: {route['scope']}\n"
        f"Evidence: {issue_url(number)}\n"
        "State: **AWAITING_AGENT_CLAIM**. Issue creation is not agent acceptance or resolution.\n"
        "The source issue remains open pending verified completion."
    )
    gh("POST", f"repos/{OWNER}/{REPO}/issues/{number}/comments", {"body": note})

    def source_has_note() -> bool:
        return any(source_marker in str(item.get("body") or "") for item in comments(number))

    confirm_twice(source_has_note, lambda found: bool(found),
                  f"Source issue #{number} handoff comment readback failed")
    record["task_issue"] = task_number
    record["readbacks"] = 2
    record["readback_pass"] = True
    record["actions"] = [
        f"created [{chair}] task issue",
        "applied chair and triage-agent-task labels",
        "posted source issue handoff comment",
        "read the handoff back twice",
    ]
    return record


def route_comment(issue: dict[str, Any], route: dict[str, Any]) -> str:
    number = int(issue["number"])
    chair = route["to"]
    marker = ROUTE_MARKER.format(number=number, chair=chair)
    source = MARKER_LINE.search(str(issue.get("body") or "").split("\nSOURCE REQUEST:", 1)[0])
    source_line = ""
    if source:
        source_number = int(source.group(1))
        source_line = f"- Wrapped source: {issue_url(source_number)}\n"
    error = route.get("inference_error")
    error_line = f"[INFERENCE_ERROR] {error}\n" if error else ""
    return (
        f"{marker}\n"
        "[TRIAGE ROUTE]\n"
        f"[TO] [{chair}]\n"
        f"[PRIORITY] {route['priority']}\n"
        f"[SCOPE] {route['scope']}\n"
        f"[REASON] {route['reason']}\n"
        f"[INFERENCE] {route.get('inference')}\n"
        f"{error_line}"
        "[STATUS] REQUESTED\n"
        "[ACTIVE_OWNER] NONE\n"
        "Re-addressed on this existing wrapper. No new issue was opened.\n\n"
        "SCOPE:\n"
        f"{route['scope']}\n\n"
        "EVIDENCE:\n"
        f"- Wrapper #{number} titled {issue.get('title', '')!r} was awaiting a chair.\n"
        f"- Inference: {route.get('inference')}.\n"
        f"- Route reason: {route['reason']}\n"
        f"{source_line}\n"
        "LINKS:\n"
        f"- This wrapper: {issue_url(number)}\n"
        f"- Repository: https://github.com/{OWNER}/{REPO}\n"
    )


def has_route_label(issue: dict[str, Any]) -> bool:
    return bool(label_set(issue) & ROUTED_LABELS)


def comment_has_marker(thread: list[dict[str, Any]], marker_prefix: str) -> bool:
    return any(marker_prefix in str(item.get("body") or "") for item in thread)


def route_existing_wrapper(issue: dict[str, Any], route: dict[str, Any]) -> dict[str, Any]:
    number = int(issue["number"])
    chair = str(route["to"])
    marker = ROUTE_MARKER.format(number=number, chair=chair)
    record = {
        "source_issue": number,
        "task_issue": number,
        "status": "ROUTED",
        "assigned_to": None,
        "resolution_claimed": False,
        "readbacks": 0,
        "readback_pass": False,
        "actions": ["re-addressed existing wrapper"],
    }
    attach_route(record, route)
    if dry_run():
        record["status"] = "DRY_RUN_PLANNED"
        record["actions"] = ["dry-run: wrapper not re-addressed"]
        return record
    prefix = "<!-- triage-agent-route:v1 "
    thread = comments(number)
    if comment_has_marker(thread, prefix):
        existing = next(str(item.get("body") or "") for item in thread if prefix in str(item.get("body") or ""))
        match = re.search(r"<!-- triage-agent-route:v1 issue=\d+ to=([A-Z]+) -->", existing)
        chair = match.group(1) if match else chair
        record["delegated_to"] = chair
        record["status"] = "ALREADY_ROUTED"
    else:
        gh("POST", f"repos/{OWNER}/{REPO}/issues/{number}/comments",
           {"body": route_comment(issue, route)})
    for label, description in LABEL_DESCRIPTIONS:
        if label in {f"agent-{chair.lower()}", "agent-routed"}:
            ensure_label(label, description)
    gh("POST", f"repos/{OWNER}/{REPO}/issues/{number}/labels", {
        "labels": [f"agent-{chair.lower()}", "agent-routed"],
    })
    wanted = {f"agent-{chair.lower()}", "agent-routed"}

    def snapshot() -> tuple[dict[str, Any], list[dict[str, Any]]]:
        return gh("GET", f"repos/{OWNER}/{REPO}/issues/{number}"), comments(number)

    def landed(pair: tuple[dict[str, Any], list[dict[str, Any]]]) -> bool:
        current, thread_now = pair
        return wanted <= label_set(current) and comment_has_marker(thread_now, prefix)

    confirm_twice(snapshot, landed, f"Issue #{number} route readback failed")
    record["readbacks"] = 2
    record["readback_pass"] = True
    record["delegated_to"] = chair
    return record


def close_duplicate_wrapper(issue: dict[str, Any], source_number: int) -> dict[str, Any]:
    number = int(issue["number"])
    marker = DUPLICATE_MARKER.format(wrapper=number, source=source_number)
    record = {
        "source_issue": source_number,
        "task_issue": number,
        "status": "DUPLICATE_CLOSED",
        "assigned_to": None,
        "delegated_to": None,
        "resolution_claimed": False,
        "readbacks": 0,
        "readback_pass": False,
        "actions": ["closed certain wrapper-of-wrapper duplicate"],
    }
    if dry_run():
        record["status"] = "DRY_RUN_PLANNED"
        record["actions"] = ["dry-run: duplicate not closed"]
        return record
    note = (
        f"{marker}\n"
        f"**Duplicate wrapper closed.** #{number} wraps #{source_number}, and "
        f"#{source_number} is itself an `[ANY AGENT]` / `agent-any` handoff.\n"
        f"The title and the `triage-agent-task:v2` marker both name #{source_number}. "
        "That relationship is certain, so this outer wrapper is closed as not planned.\n\n"
        "LINKS:\n"
        f"- Outer wrapper: {issue_url(number)}\n"
        f"- Inner wrapper: {issue_url(source_number)}\n"
    )
    gh("POST", f"repos/{OWNER}/{REPO}/issues/{number}/comments", {"body": note})
    confirm_twice(
        lambda: comments(number),
        lambda thread: comment_has_marker(thread, marker),
        f"Issue #{number} duplicate note readback failed",
    )
    endpoint = f"repos/{OWNER}/{REPO}/issues/{number}"
    gh("PATCH", endpoint, {"state": "closed", "state_reason": "not_planned"})

    def closed(snapshot: dict[str, Any]) -> bool:
        if snapshot.get("state") != "closed":
            return False
        reason = snapshot.get("state_reason")
        return reason in (None, "", "not_planned")

    confirm_twice(lambda: gh("GET", endpoint), closed,
                  f"Issue #{number} duplicate close readback failed")
    record["readbacks"] = 2
    record["readback_pass"] = True
    return record


def main() -> None:
    if not OWNER or not REPO:
        raise RuntimeError("GITHUB_REPOSITORY must be owner/repository")
    agents = gemini_route.allowed_agents()
    candidate_batch = positive_int_env("TRIAGE_CANDIDATE_BATCH", DEFAULT_CANDIDATE_BATCH)
    backlog_batch = positive_int_env("TRIAGE_BACKLOG_BATCH", DEFAULT_BACKLOG_BATCH)
    if not dry_run():
        for name, description in LABEL_DESCRIPTIONS:
            ensure_label(name, description)
    training = read_training_sources()
    all_repository_issues = [item for item in pages(f"repos/{OWNER}/{REPO}/issues?state=all&per_page=100")
                             if "pull_request" not in item]
    by_number = {int(item["number"]): item for item in all_repository_issues}
    all_open = sorted(
        (item for item in all_repository_issues if item.get("state") == "open"),
        key=lambda item: int(item["number"]),
    )
    index = task_index(all_repository_issues)
    records: list[dict[str, Any]] = []
    duplicates: list[tuple[dict[str, Any], int]] = []
    backlog: list[dict[str, Any]] = []
    existing: list[dict[str, Any]] = []
    fresh: list[dict[str, Any]] = []

    for issue in all_open:
        number = int(issue["number"])
        try:
            protected = protection_reason(issue)
            if protected:
                records.append({"source_issue": number, "status": "SKIPPED",
                                "assigned_to": None, "blocker": protected})
                continue
            source_number = certain_duplicate_source(issue, by_number)
            if source_number is not None:
                duplicates.append((issue, source_number))
                continue
            if is_any_wrapper(issue):
                if has_route_label(issue):
                    records.append({"source_issue": number, "status": "ALREADY_ROUTED",
                                    "assigned_to": None, "task_issue": number,
                                    "actions": ["wrapper already has a chair label"]})
                else:
                    backlog.append(issue)
                continue
            reason = skip_reason(issue)
            if reason:
                records.append({"source_issue": number, "status": "SKIPPED",
                                "assigned_to": None, "blocker": reason})
                continue
            if number in index:
                existing.append(issue)
                continue
            fresh.append(issue)
        except Exception as error:
            records.append(error_record(number, error))

    created = 0
    routed = 0
    closed_duplicates = 0
    backlog_actions = 0

    for issue, source_number in duplicates:
        number = int(issue["number"])
        if backlog_actions >= backlog_batch:
            records.append({"source_issue": source_number, "task_issue": number,
                            "status": "DEFERRED", "assigned_to": None,
                            "blocker": "backlog batch full"})
            continue
        try:
            status, actor = state_for_task(issue)
            if status != "AWAITING_AGENT_CLAIM":
                records.append({"source_issue": source_number, "task_issue": number,
                                "status": status, "assigned_to": actor,
                                "actions": ["duplicate left open because it is not an unclaimed wrapper"]})
                continue
            backlog_actions += 1
            record = close_duplicate_wrapper(issue, source_number)
            records.append(record)
            if record["status"] == "DUPLICATE_CLOSED":
                closed_duplicates += 1
        except Exception as error:
            records.append(error_record(number, error))

    backlog_routes: list[tuple[dict[str, Any], dict[str, Any]]] = []
    for issue in backlog:
        number = int(issue["number"])
        if backlog_actions >= backlog_batch:
            records.append({"source_issue": number, "task_issue": number,
                            "status": "DEFERRED", "assigned_to": None,
                            "blocker": "backlog batch full"})
            continue
        try:
            status, actor = state_for_task(issue)
            if status in LIVE_STATES:
                records.append({"source_issue": number, "task_issue": number,
                                "status": status, "assigned_to": actor,
                                "actions": ["skipped re-pick of live delegation"]})
                continue
            backlog_actions += 1
            backlog_routes.append((issue, gemini_route.decide(issue, agents)))
        except Exception as error:
            records.append(error_record(number, error))

    # Backstop: a batch that Gemini sent 100% to one chair is re-split first.
    gemini_route.rebalance_batch(backlog_routes, agents)
    for issue, route in backlog_routes:
        number = int(issue["number"])
        try:
            record = route_existing_wrapper(issue, route)
            records.append(record)
            if record["status"] == "ROUTED":
                routed += 1
        except Exception as error:
            records.append(error_record(number, error, route))

    needs_handoff: list[tuple[dict[str, Any], str | None, dict[str, Any] | None]] = []
    for issue in fresh:
        number = int(issue["number"])
        try:
            recipe = documented_recipe_for(issue, training)
            attempt = attempt_fix(number, recipe) if recipe else None
            if attempt and attempt["outcome"] == "CLEARED":
                records.append({"source_issue": number, "status": "CLEARED_BY_RECORDED_FIX",
                                "assigned_to": None, "attempt": attempt})
                continue
            needs_handoff.append((issue, recipe, attempt))
        except Exception as error:
            records.append(error_record(number, error))

    created_attempts = 0
    handoff_routes: list[tuple[dict[str, Any], dict[str, Any], str | None, dict[str, Any] | None]] = []
    for issue, recipe, attempt in needs_handoff:
        number = int(issue["number"])
        if created_attempts >= candidate_batch:
            records.append({"source_issue": number, "status": "DEFERRED", "assigned_to": None,
                            "blocker": "candidate batch full"})
            continue
        try:
            created_attempts += 1
            handoff_routes.append((issue, gemini_route.decide(issue, agents), recipe, attempt))
        except Exception as error:
            records.append(error_record(number, error))

    # Backstop: a batch that Gemini sent 100% to one chair is re-split first.
    gemini_route.rebalance_batch([(issue, route) for issue, route, _r, _a in handoff_routes], agents)
    for issue, route, recipe, attempt in handoff_routes:
        number = int(issue["number"])
        try:
            task_record = create_handoff(issue, route, recipe, attempt)
            if attempt:
                task_record["attempt"] = attempt
            records.append(task_record)
            if task_record["status"] == "AWAITING_AGENT_CLAIM":
                created += 1
        except Exception as error:
            records.append(error_record(number, error, route))

    for issue in existing:
        number = int(issue["number"])
        try:
            task_number = index[number]
            task = gh("GET", f"repos/{OWNER}/{REPO}/issues/{task_number}")
            status, actor = state_for_task(task)
            record = {"source_issue": number, "task_issue": task_number,
                      "status": status, "assigned_to": actor,
                      "resolution_claimed": False,
                      "actions": ["read existing task issue", "skipped re-pick of live delegation"
                                  if task.get("state") == "open" else "existing delegation is closed"]}
            recipe = documented_recipe_for(issue, training)
            if recipe and status in ATTEMPTABLE_STATES and task.get("state") == "open":
                attempt = attempt_fix(number, recipe)
                record["attempt"] = attempt
                if attempt["outcome"] == "CLEARED":
                    record["status"] = "CLEARED_BY_RECORDED_FIX"
                if attempt["outcome"] in {"CLEARED", "FAILED"} and not dry_run():
                    post_comment(task_number, (
                        f"Recorded fix {attempt['recipe_id']} on source issue #{number}: "
                        f"**{attempt['outcome']}** - {attempt['reason']}."))
            records.append(record)
        except Exception as error:
            records.append(error_record(number, error))

    cleared = sum(record.get("status") == "CLEARED_BY_RECORDED_FIX" for record in records)
    inference_counts = {"gemini": 0, "skipped": 0, "failed": 0}
    for record in records:
        kind = record.get("inference")
        if kind in inference_counts:
            inference_counts[kind] += 1
    report = {
        "repository": f"{OWNER}/{REPO}",
        "dry_run": dry_run(),
        "open_issues_found": len(all_open),
        "eligible_issues_without_existing_handoff": len(needs_handoff),
        "new_handoffs_created": created,
        "backlog_routed": routed,
        "duplicates_closed": closed_duplicates,
        "deferred_to_next_run": sum(record.get("status") == "DEFERRED" for record in records),
        "per_run_handoff_cap": candidate_batch,
        "per_run_backlog_cap": backlog_batch,
        "allowed_agents": list(agents),
        "gemini_primary_model": gemini_route.primary_model(),
        "inference_gemini": inference_counts["gemini"],
        "inference_skipped": inference_counts["skipped"],
        "inference_failed": inference_counts["failed"],
        "routes_rebalanced": sum(bool(record.get("rebalanced_from")) for record in records),
        "resolution_claimed": cleared > 0,
        "source_issues_closed": cleared,
        "errors": sum(record.get("status") == "ERROR" for record in records),
        "recipe_failures": sum(
            (record.get("attempt") or {}).get("outcome") == "FAILED" for record in records
        ),
        "training_sources_read": list(training.keys()),
        "documented_recipe_blocks_found": sum(
            len(re.findall(r"(?m)^TRIAGE_RECIPE_BEGIN\s*$", value)) for value in training.values()
        ),
        "records": records,
    }
    rendered = json.dumps(report, indent=2, sort_keys=True)
    Path("triage-report.json").write_text(rendered + "\n", encoding="utf-8")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as out:
            out.write("# Teamchat issue triage\n\n")
            out.write(f"- Dry run: **{report['dry_run']}**\n")
            out.write(f"- Open issues inspected: **{len(all_open)}**\n")
            out.write(f"- New CLAUDE/GROK handoffs: **{created}**\n")
            out.write(f"- Existing wrappers re-addressed: **{routed}**\n")
            out.write(f"- Certain duplicate wrappers closed: **{closed_duplicates}**\n")
            out.write(f"- Deferred to the next run: **{report['deferred_to_next_run']}**\n")
            out.write(f"- Gemini routes: **{inference_counts['gemini']}** "
                      f"(skipped {inference_counts['skipped']}, failed {inference_counts['failed']})\n")
            out.write(f"- Routes re-split by the one-chair backstop: **{report['routes_rebalanced']}**\n")
            out.write(f"- Issues cleared by recorded fix (self-checked): **{cleared}**\n")
            out.write(f"- Recorded-fix failures: **{report['recipe_failures']}**\n")
            out.write(f"- Issues that errored: **{report['errors']}**\n\n")
            out.write("| Source | Task | State | Chair | Claimed by | Inference | Blocker |\n"
                      "|---:|---:|---|---|---|---|---|\n")
            for item in records:
                out.write(
                    f"| {item.get('source_issue')} | {item.get('task_issue', '—')} | "
                    f"{item.get('status')} | {item.get('delegated_to') or '—'} | "
                    f"{item.get('assigned_to') or '—'} | {item.get('inference') or '—'} | "
                    f"{item.get('blocker') or item.get('inference_error') or '—'} |\n"
                )
    print(rendered)


if __name__ == "__main__":
    main()
