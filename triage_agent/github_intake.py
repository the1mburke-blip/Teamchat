"""Generic, idempotent Teamchat issue triage and agent handoff runner.

This runner never impersonates an agent and never closes a source issue.
It creates a separate task issue addressed to ANY AVAILABLE EXECUTOR, then
tracks claims and reported outcomes through fresh GitHub readbacks.
"""
from __future__ import annotations

import base64
import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any

OWNER, REPO = os.environ.get("GITHUB_REPOSITORY", "").split("/", 1)
SOURCE_MARKER = "<!-- triage-agent:v2 source={number} -->"
TASK_MARKER = "<!-- triage-agent-task:v2 source={number} -->"
MAX_NEW_HANDOFFS = 10
PROTECTED_ISSUES = {6, 99, 245}
PROTECTED_TERMS = ("athena", "dsh/cordis", "owner-only", "owner only",
                   "icarus runtime", "icarus harness", "icarus pulse", "icarus controller")
PREASSIGNED_LABELS = {"external-handoff"}


def gh(method: str, endpoint: str, payload: dict[str, Any] | None = None):
    method = method.upper()
    if method not in {"GET", "POST"}:
        raise RuntimeError("Only read and issue-create/comment/label operations are allowed")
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
    labels = gh("GET", f"repos/{OWNER}/{REPO}/labels?per_page=100")
    if any(str(x.get("name", "")).casefold() == name.casefold() for x in labels):
        return
    gh("POST", f"repos/{OWNER}/{REPO}/labels", {
        "name": name, "color": "ededed", "description": description,
    })


def comments(issue_number: int) -> list[dict[str, Any]]:
    return pages(f"repos/{OWNER}/{REPO}/issues/{issue_number}/comments?per_page=100")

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
    """Only explicit TRIAGE_RECIPE blocks are executable; prose is not a recipe."""
    corpus = "\n".join(training.values())
    blocks = re.findall(r"(?ms)^TRIAGE_RECIPE_BEGIN\s*\n(.*?)^TRIAGE_RECIPE_END\s*$", corpus)
    issue_text = (str(issue.get("title") or "") + "\n" + str(issue.get("body") or "")).casefold()
    for block in blocks:
        match = re.search(r"(?im)^MATCH_TERMS:\s*(.+)$", block)
        if not match:
            continue
        terms = [term.strip().casefold() for term in match.group(1).split(",") if term.strip()]
        if terms and all(term in issue_text for term in terms):
            return block
    return None


def skip_reason(issue: dict[str, Any]) -> str | None:
    number = int(issue["number"])
    if "<!-- triage-agent-task:v2 source=" in str(issue.get("body") or ""):
        return "triage-generated task issue"
    if number in PROTECTED_ISSUES:
        return "protected operational/governance issue"
    labels = {str(x.get("name", "")).casefold() for x in issue.get("labels", [])}
    if labels & PREASSIGNED_LABELS:
        return "explicit external handoff already exists"
    text = (str(issue.get("title") or "") + "\n" + str(issue.get("body") or "")).casefold()
    if any(term in text for term in PROTECTED_TERMS):
        return "protected operational or owner-only scope"
    # Old agent-sol labels and bot ICARUS CLAIM/DISPATCH comments are not
    # proof of acceptance. Only a real agent claim with an active owner and
    # authenticated actor principal blocks a generic ANY AGENT handoff.
    claim_pattern = re.compile(r"(?im)^\[STATUS\]\s*CLAIMED\b")
    active_pattern = re.compile(r"(?im)^\[ACTIVE_OWNER\]\s*(?!NONE\b)([A-Z0-9_-]+)")
    principal_pattern = re.compile(r"(?im)^\[?ACTOR_PRINCIPAL\]?:?\s*\S+")
    for comment in comments(number):
        body = str(comment.get("body") or "")
        actor = str((comment.get("user") or {}).get("login") or "")
        if actor != "github-actions[bot]" and claim_pattern.search(body) and active_pattern.search(body) and principal_pattern.search(body):
            return "explicit active agent claim already recorded"
    return None

def task_index(open_issues: list[dict[str, Any]]) -> dict[int, int]:
    found: dict[int, int] = {}
    for item in open_issues:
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


def create_handoff(source: dict[str, Any], recipe: str | None = None) -> dict[str, Any]:
    number = int(source["number"])
    marker = TASK_MARKER.format(number=number)
    title = f"[ANY AGENT][REQUESTED] Resolve Teamchat issue #{number}: {source.get('title', '')}"
    recipe_context = (
        "\\nMATCHING DOCUMENTED TRAINING RECIPE (context only; executor must follow its own preflight):\\n"
        + recipe if recipe else
        "\\nTRAINING REVIEW: canonical training sources were read; no matching executable recipe was found.\\n"
    )
    body = (
        f"{marker}\n"
        f"[TASK_ID] TEAMCHAT-TRIAGE-{number}\n"
        "[FROM] [TEAMCHAT TRIAGE]\n"
        "[TO] [ANY AVAILABLE EXECUTOR]\n"
        "[STATUS] REQUESTED\n"
        "[ACTIVE_OWNER] NONE\n"
        "[PROPOSED_BY] Teamchat triage workflow\n"
        "[OBJECTIVE] Resolve the source issue below. Use available tools and repository context. "
        "If you cannot safely complete it, record BLOCKED with evidence and the next different approach.\n\n"
        f"SOURCE ISSUE: https://github.com/{OWNER}/{REPO}/issues/{number}\n"
        f"SOURCE TITLE: {source.get('title', '')}\n\n"
        "SOURCE REQUEST:\n"
        f"{str(source.get('body') or '(no body supplied)')[:12000]}\n"
        f"{recipe_context}\n"
        "CLAIM CONTRACT:\n"
        "- Any eligible agent may claim; this task is not assigned to Sol or another named agent.\n"
        "- Claim by commenting [STATUS] CLAIMED, [ACTIVE_OWNER] with your actual agent identity, "
        "authenticated actor principal, UTC timestamp, baseline SHA, and preflight.\n"
        "- Do not claim another agent's identity or treat issue creation as acceptance.\n"
        "- Record each action, tool/endpoint, result, evidence, and current task state in comments.\n"
        "- Report [STATUS] PASS only with independently checkable evidence; otherwise BLOCKED/PARTIAL.\n"
        "- Do not close the source issue until the underlying request is resolved and verified.\n"
        "- No paid services or unrelated architecture/production changes.\n"
    )
    task = gh("POST", f"repos/{OWNER}/{REPO}/issues", {"title": title, "body": body})
    task_number = int(task["number"])
    for label, description in (
        ("agent-any", "Open task available to any eligible agent"),
        ("triage-agent-task", "Created by the generic Teamchat triage workflow"),
        ("task", "Task handoff"),
    ):
        ensure_label(label, description)
    gh("POST", f"repos/{OWNER}/{REPO}/issues/{task_number}/labels",
       {"labels": ["agent-any", "triage-agent-task", "task"]})
    readback = gh("GET", f"repos/{OWNER}/{REPO}/issues/{task_number}")
    if readback.get("state") != "open" or marker not in str(readback.get("body") or ""):
        raise RuntimeError(f"Task issue #{task_number} failed creation readback")
    read_labels = {str(x.get("name", "")).casefold()
                   for x in readback.get("labels", [])}
    if not {"agent-any", "triage-agent-task"}.issubset(read_labels):
        raise RuntimeError(f"Task issue #{task_number} missing generic routing labels")
    source_marker = SOURCE_MARKER.format(number=number)
    note = (
        f"{source_marker}\n"
        f"**Handoff created and read back:** #{task_number}\n"
        "Route: **ANY AVAILABLE EXECUTOR** (agent-any).\n"
        "State: **AWAITING_AGENT_CLAIM**. Issue creation is not agent acceptance or resolution.\n"
        "The source issue remains open pending verified completion."
    )
    gh("POST", f"repos/{OWNER}/{REPO}/issues/{number}/comments", {"body": note})
    source_comments = comments(number)
    if not any(source_marker in str(x.get("body") or "") for x in source_comments):
        raise RuntimeError(f"Source issue #{number} handoff comment readback failed")
    return {
        "source_issue": number, "task_issue": task_number,
        "status": "AWAITING_AGENT_CLAIM", "assigned_to": None,
        "actions": ["created generic task issue", "applied agent-any/task labels",
                    "posted source issue handoff comment", "read back task and source"],
        "resolution_claimed": False,
    }


def main() -> None:
    if not OWNER or not REPO:
        raise RuntimeError("GITHUB_REPOSITORY must be owner/repository")
    ensure_label("agent-any", "Open task available to any eligible agent")
    ensure_label("triage-agent-task", "Created by the generic Teamchat triage workflow")
    training = read_training_sources()
    all_repository_issues = [x for x in pages(f"repos/{OWNER}/{REPO}/issues?state=all&per_page=100")
                             if "pull_request" not in x]
    all_open = [x for x in all_repository_issues if x.get("state") == "open"]
    index = task_index(all_repository_issues)
    records: list[dict[str, Any]] = []
    created = 0
    eligible = 0
    for issue in all_open:
        number = int(issue["number"])
        reason = skip_reason(issue)
        if reason:
            records.append({"source_issue": number, "status": "SKIPPED",
                            "assigned_to": None, "blocker": reason})
            continue
        if number in index:
            task = gh("GET", f"repos/{OWNER}/{REPO}/issues/{index[number]}")
            status, actor = state_for_task(task)
            records.append({"source_issue": number, "task_issue": int(task["number"]),
                            "status": status, "assigned_to": actor,
                            "resolution_claimed": False,
                            "actions": ["read existing task issue", "read claim/status comments"]})
            continue
        recipe = documented_recipe_for(issue, training)
        eligible += 1
        if created >= MAX_NEW_HANDOFFS:
            records.append({"source_issue": number, "status": "QUEUED_FOR_NEXT_RUN",
                            "assigned_to": None, "blocker": "per-run handoff cap reached"})
            continue
        task_record = create_handoff(issue, recipe)
        records.append(task_record)
        created += 1

    report = {
        "repository": f"{OWNER}/{REPO}",
        "open_issues_found": len(all_open),
        "eligible_issues_without_existing_handoff": eligible,
        "new_handoffs_created": created,
        "per_run_handoff_cap": MAX_NEW_HANDOFFS,
        "resolution_claimed": False,
        "training_sources_read": list(training.keys()),
        "documented_recipe_blocks_found": sum(len(re.findall(r"(?m)^TRIAGE_RECIPE_BEGIN\\s*$", value)) for value in training.values()),
        "records": records,
    }
    rendered = json.dumps(report, indent=2, sort_keys=True)
    Path("triage-report.json").write_text(rendered + "\n", encoding="utf-8")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as out:
            out.write("# Generic Teamchat issue triage\n\n")
            out.write(f"- Open issues inspected: **{len(all_open)}**\n")
            out.write(f"- New ANY AGENT handoffs: **{created}**\n")
            out.write("- Source issues closed: **No**\n")
            out.write("- Underlying resolutions claimed: **No**\n\n")
            out.write("| Source | Task | State | Agent | Blocker |\n|---:|---:|---|---|---|\n")
            for item in records:
                out.write(f"| {item.get('source_issue')} | {item.get('task_issue','—')} | "
                          f"{item.get('status')} | {item.get('assigned_to') or '—'} | "
                          f"{item.get('blocker','—')} |\n")
    print(rendered)


if __name__ == "__main__":
    main()
