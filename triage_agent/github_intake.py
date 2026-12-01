import base64
import hashlib
import json
import math
import os
import re
import subprocess
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any

OWNER, _, REPO = os.environ.get("GITHUB_REPOSITORY", "").partition("/")
GH_TOKEN = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN", "")
API = "https://api.github.com"

PROTECTED_ISSUES = {6, 99, 245}
PROTECTED_TERMS = (
    "icarus", "athena", "dsh", "cordis", "workflow", "github action",
    "github_intake", "triage_agent", ".env", "secret", "token", "credential",
)
EXTERNAL_HANDOFF_LABEL = "external-handoff"
FIX_PATH = re.compile(r"triage_agent/fixes/[A-Za-z0-9_]+\.py")
ANY_AGENT_PREFIX = "[ANY AGENT][REQUESTED]"


def gh(method: str, endpoint: str, payload: dict | None = None) -> Any:
    url = f"{API}{endpoint}"
    data = json.dumps(payload).encode() if payload is not None else None
    request = urllib.request.Request(url, data=data, method=method)
    request.add_header("Authorization", f"Bearer {GH_TOKEN}")
    request.add_header("Accept", "application/vnd.github+json")
    with urllib.request.urlopen(request, timeout=30) as response:
        body = response.read()
        return json.loads(body) if body else {}


def pages(endpoint: str) -> list:
    results: list = []
    url = endpoint
    while url:
        separator = "&" if "?" in url else "?"
        request = urllib.request.Request(f"{API}{url}", method="GET")
        request.add_header("Authorization", f"Bearer {GH_TOKEN}")
        request.add_header("Accept", "application/vnd.github+json")
        with urllib.request.urlopen(request, timeout=30) as response:
            results.extend(json.loads(response.read()))
            link = response.headers.get("Link", "")
        next_match = re.search(r'<([^>]+)>;\s*rel="next"', link)
        url = next_match.group(1).replace(API, "") if next_match else None
        if url:
            url = url if url.startswith("/") else "/" + url
    return results


def skip_reason(issue: dict) -> str | None:
    """skip_reason() is the current entry point; it returns descriptive
    strings, not short codes."""
    number = issue.get("number")
    labels = {label["name"] for label in issue.get("labels", [])}
    if EXTERNAL_HANDOFF_LABEL in labels:
        return "explicit external handoff already exists"
    if number in PROTECTED_ISSUES:
        return "protected operational or owner-only scope"
    text = ((issue.get("title") or "") + " " + (issue.get("body") or "")).casefold()
    if any(term in text for term in PROTECTED_TERMS):
        return "protected operational or owner-only scope"
    comments = pages(f"/repos/{OWNER}/{REPO}/issues/{number}/comments?per_page=100")
    if any("[to] [claude]" in (comment.get("body") or "").casefold() for comment in comments):
        return None
    return None


def documented_recipe_for(issue: dict[str, Any], training: dict[str, str]) -> str | None:
    """Only explicit TRIAGE_RECIPE blocks are executable; prose is not a recipe.

    A recipe matches when at least half of its MATCH_TERMS (rounded up, minimum
    one) appear as casefolded substrings in the issue text -- not every term.
    This is still pure deterministic string matching; no model or outside
    service is consulted to judge similarity.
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
        hits = sum(1 for term in terms if term in issue_text)
        if hits >= required:
            return block
    return None


def parse_recipe(block: str) -> dict[str, str] | None:
    recipe_id = re.search(r"(?im)^ID:\s*(.+)$", block)
    action = re.search(r"(?im)^ACTION:\s*(.+)$", block)
    check = re.search(r"(?im)^CHECK:\s*(.+)$", block)
    if not (recipe_id and action and check):
        return None
    action_path = action.group(1).strip()
    check_path = check.group(1).strip()
    if not (FIX_PATH.fullmatch(action_path) and FIX_PATH.fullmatch(check_path)):
        return None
    if action_path == check_path:
        return None
    return {"id": recipe_id.group(1).strip(), "action": action_path, "check": check_path}


def attempt_fix(recipe: dict[str, str], issue_number: int) -> dict[str, Any]:
    env = dict(os.environ)
    env["TRIAGE_ISSUE_NUMBER"] = str(issue_number)
    env["GITHUB_REPOSITORY"] = f"{OWNER}/{REPO}"
    env["GH_TOKEN"] = GH_TOKEN
    try:
        action_result = subprocess.run(
            ["python3", recipe["action"]], env=env, capture_output=True, timeout=300, text=True,
        )
        check_result = subprocess.run(
            ["python3", recipe["check"]], env=env, capture_output=True, timeout=300, text=True,
        )
        return {
            "attempted": True,
            "action_exit": action_result.returncode,
            "check_exit": check_result.returncode,
            "resolved": check_result.returncode == 0,
            "action_output": (action_result.stdout + action_result.stderr)[-2000:],
            "check_output": (check_result.stdout + check_result.stderr)[-2000:],
        }
    except Exception as error:  # noqa: BLE001
        return {"attempted": True, "resolved": False, "error": f"{type(error).__name__}: {error}"}


def create_handoff(issue: dict[str, Any]) -> int:
    number = issue["number"]
    title = f"{ANY_AGENT_PREFIX} Handle issue #{number}: {issue.get('title', '')}"
    body = (
        f"Source issue: #{number}\n\n"
        f"{issue.get('body', '')}\n\n"
        "---\n"
        "No documented recipe matched this issue closely enough to attempt "
        "automatically. Any agent with capacity may claim this task."
    )
    created = gh("POST", f"/repos/{OWNER}/{REPO}/issues", {"title": title, "body": body})
    task_number = created["number"]
    readback = gh("GET", f"/repos/{OWNER}/{REPO}/issues/{task_number}")
    if readback.get("state") != "open":
        raise RuntimeError(f"failed creation readback for handoff issue #{task_number}")
    return task_number


def main() -> None:
    if not OWNER or not REPO:
        raise RuntimeError("GITHUB_REPOSITORY must be owner/repository")

    training_raw = {}
    for path in ("TRAINING_MATRIX.md", "icarus/memory/learned.md"):
        try:
            content = gh("GET", f"/repos/{OWNER}/{REPO}/contents/{path}")
            training_raw[path] = base64.b64decode(content["content"]).decode()
        except urllib.error.HTTPError:
            training_raw[path] = ""

    issues = pages(f"/repos/{OWNER}/{REPO}/issues?state=all&per_page=100")
    records = []
    new_handoffs = 0
    errors = 0

    for issue in issues:
        if "pull_request" in issue:
            continue
        if issue.get("state") != "open":
            continue
        reason = skip_reason(issue)
        if reason is not None:
            continue
        recipe_block = documented_recipe_for(issue, training_raw)
        recipe = parse_recipe(recipe_block) if recipe_block else None
        try:
            if recipe:
                result = attempt_fix(recipe, issue["number"])
                records.append({
                    "source_issue": issue["number"],
                    "status": "RESOLVED" if result.get("resolved") else "ATTEMPTED_UNRESOLVED",
                    "recipe_id": recipe["id"],
                    "result": result,
                })
            else:
                task_number = create_handoff(issue)
                new_handoffs += 1
                records.append({
                    "source_issue": issue["number"],
                    "status": "AWAITING_AGENT_CLAIM",
                    "assigned_to": None,
                    "resolution_claimed": False,
                    "task_issue": task_number,
                })
        except Exception as error:  # noqa: BLE001
            errors += 1
            records.append({
                "source_issue": issue["number"],
                "status": "ERROR",
                "blocker": str(error),
            })

    report = {
        "new_handoffs_created": new_handoffs,
        "errors": errors,
        "records": records,
        "generated_at": int(time.time()),
    }
    with open("triage-report.json", "w") as handle:
        json.dump(report, handle, indent=2)


if __name__ == "__main__":
    main()
