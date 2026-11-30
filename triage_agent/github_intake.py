"""Deterministic Teamchat issue resolver and generic agent handoff runner.

Only an explicit, matching TRIAGE_RECIPE in the canonical training sources
may authorize an automated resolution. Every other eligible open issue gets
a real task issue for ANY AVAILABLE EXECUTOR. All writes are read back.
"""
from __future__ import annotations

import base64
import json
import os
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPOSITORY = os.environ.get("GITHUB_REPOSITORY", "")
if REPOSITORY.count("/") != 1:
    raise RuntimeError("GITHUB_REPOSITORY must be owner/repository")
OWNER, REPO = REPOSITORY.split("/", 1)
API_ROOT = f"repos/{OWNER}/{REPO}"
SOURCE_MARKER = "<!-- triage-agent:v3 source={number} -->"
TASK_MARKER = "<!-- triage-agent-task:v3 source={number} -->"
PROTECTED_API = re.compile(rf"^{re.escape(API_ROOT)}/issues(?:/\d+(?:/comments)?)?$")
REPORT: dict[str, Any] = {
    "repository": REPOSITORY,
    "started_at": datetime.now(timezone.utc).isoformat(),
    "records": [],
}


def gh(method: str, endpoint: str, payload: dict[str, Any] | None = None):
    method = method.upper()
    if method not in {"GET", "POST", "PATCH"}:
        raise RuntimeError(f"Unsupported GitHub method: {method}")
    if method != "GET" and not PROTECTED_API.fullmatch(endpoint):
        raise RuntimeError(f"Write endpoint outside issue resolution scope: {endpoint}")
    command = ["gh", "api", "--method", method, endpoint]
    kwargs: dict[str, Any] = {"check": True, "capture_output": True,
                              "text": True, "timeout": 90}
    if payload is not None:
        command += ["--input", "-"]
        kwargs["input"] = json.dumps(payload)
    output = subprocess.run(command, **kwargs).stdout
    return json.loads(output) if output.strip() else {}


def pages(endpoint: str) -> list[dict[str, Any]]:
    raw = subprocess.run(
        ["gh", "api", "--paginate", "--slurp", endpoint],
        check=True, capture_output=True, text=True, timeout=180,
    ).stdout
    data = json.loads(raw)
    if not isinstance(data, list):
        raise RuntimeError("Unexpected paginated GitHub API response")
    return [item for page in data for item in page] if data and isinstance(data[0], list) else data


def read_training_sources() -> dict[str, str]:
    # These are the repository's actual canonical training sources.
    sources = {
        "TRAINING_MATRIX.md": f"{API_ROOT}/contents/TRAINING_MATRIX.md",
        "icarus/memory/learned.md": f"{API_ROOT}/contents/icarus/memory/learned.md",
    }
    loaded: dict[str, str] = {}
    for path, endpoint in sources.items():
        item = gh("GET", endpoint)
        if item.get("encoding") != "base64" or not item.get("content"):
            raise RuntimeError(f"Cannot read canonical training source: {path}")
        loaded[path] = base64.b64decode(item["content"]).decode("utf-8")
    return loaded


def recipes_for(issue: dict[str, Any], training: dict[str, str]) -> list[dict[str, str]]:
    corpus = "\n".join(training.values())
    blocks = re.findall(
        r"(?ms)^TRIAGE_RECIPE_BEGIN\s*\n(.*?)^TRIAGE_RECIPE_END\s*$", corpus
    )
    text = (str(issue.get("title") or "") + "\n" +
            str(issue.get("body") or "")).casefold()
    matches = []
    for block in blocks:
        fields = {}
        for line in block.splitlines():
            match = re.match(r"^([A-Z_]+):\s*(.*)$", line.strip())
            if match:
                fields[match.group(1)] = match.group(2).strip()
        terms = [x.strip().casefold() for x in fields.get("MATCH_TERMS", "").split(",") if x.strip()]
        if terms and all(term in text for term in terms):
            matches.append(fields)
    return matches


def issue_comments(number: int) -> list[dict[str, Any]]:
    return pages(f"{API_ROOT}/issues/{number}/comments?per_page=100")


def active_claim(issue: dict[str, Any]) -> str | None:
    claim = re.compile(r"(?im)^\[STATUS\]\s*CLAIMED\b")
    owner = re.compile(r"(?im)^\[ACTIVE_OWNER\]\s*(?!NONE\b)([A-Z0-9_-]+)")
    principal = re.compile(r"(?im)^\[?ACTOR_PRINCIPAL\]?:?\s*(\S+)")
    for item in issue_comments(int(issue["number"])):
        body = str(item.get("body") or "")
        actor = str((item.get("user") or {}).get("login") or "")
        match_owner, match_principal = owner.search(body), principal.search(body)
        if (actor and actor != "github-actions[bot]" and claim.search(body)
                and match_owner and match_principal
                and match_principal.group(1).casefold() == actor.casefold()):
            return actor
    return None


def task_index(issues: list[dict[str, Any]]) -> dict[int, int]:
    index = {}
    for issue in issues:
        match = re.search(
            r"<!-- triage-agent-task:v[23] source=(\d+) -->",
            str(issue.get("body") or ""),
        )
        if match:
            index[int(match.group(1))] = int(issue["number"])
    return index


def execute_documented_recipe(issue: dict[str, Any], recipe: dict[str, str]) -> dict[str, Any]:
    """Execute only the narrow, explicit close-issue recipe contract."""
    number = int(issue["number"])
    action = recipe.get("ACTION", "").casefold()
    comment = recipe.get("COMMENT", "").strip()
    reason = recipe.get("CLOSE_REASON", "completed").casefold()
    if action != "close_issue" or not comment or reason not in {"completed", "not_planned"}:
        raise RuntimeError("Matching recipe has no supported, fully specified execution action")
    gh("POST", f"{API_ROOT}/issues/{number}/comments", {"body": comment})
    comment_readback = issue_comments(number)
    if not any(str(x.get("body") or "") == comment for x in comment_readback):
        raise RuntimeError(f"Resolution comment for issue #{number} failed readback")
    gh("PATCH", f"{API_ROOT}/issues/{number}", {
        "state": "closed", "state_reason": reason,
    })
    final = gh("GET", f"{API_ROOT}/issues/{number}")
    if final.get("state") != "closed" or final.get("state_reason") != reason:
        raise RuntimeError(f"Resolution state for issue #{number} failed readback")
    return {
        "source_issue": number,
        "status": "RESOLVED_AND_VERIFIED",
        "actions": ["posted documented resolution", "closed issue using documented reason",
                    "read back comment and final issue state"],
        "final_state": final.get("state"),
        "state_reason": final.get("state_reason"),
    }


def create_handoff(source: dict[str, Any], reason: str) -> dict[str, Any]:
    number = int(source["number"])
    marker = TASK_MARKER.format(number=number)
    title = f"[ANY AGENT][REQUESTED] Resolve Teamchat issue #{number}: {source.get('title', '')}"
    body = (
        f"{marker}\n"
        f"[TASK_ID] TEAMCHAT-TRIAGE-{number}\n"
        "[FROM] [TEAMCHAT TRIAGE]\n"
        "[TO] [ANY AVAILABLE EXECUTOR]\n"
        "[STATUS] REQUESTED\n"
        "[ACTIVE_OWNER] NONE\n"
        "[PROPOSED_BY] Teamchat triage workflow\n"
        "[OBJECTIVE] Execute the source request. Use the available tools and repository context. "
        "Record actions and evidence. If blocked, record the exact blocker and next different approach.\n\n"
        f"SOURCE ISSUE: https://github.com/{OWNER}/{REPO}/issues/{number}\n"
        f"SOURCE TITLE: {source.get('title', '')}\n\n"
        "SOURCE REQUEST:\n"
        f"{str(source.get('body') or '(no body supplied)')[:12000]}\n\n"
        f"TRIAGE RESULT: BLOCKED — {reason}\n"
        "CLAIM CONTRACT:\n"
        "- Any available agent may claim; no agent is preselected.\n"
        "- Claim only under your real identity and authenticated actor principal.\n"
        "- Record each action, endpoint, result, evidence and current state.\n"
        "- Report PASS only with independently checkable evidence.\n"
        "- Do not close the source issue until its request is resolved and verified.\n"
    )
    task = gh("POST", f"{API_ROOT}/issues", {"title": title, "body": body})
    task_number = int(task["number"])
    task_readback = gh("GET", f"{API_ROOT}/issues/{task_number}")
    if task_readback.get("state") != "open" or marker not in str(task_readback.get("body") or ""):
        raise RuntimeError(f"Task issue #{task_number} failed creation readback")
    source_marker = SOURCE_MARKER.format(number=number)
    note = (
        f"{source_marker}\n"
        f"**Handoff created and read back:** #{task_number}\n"
        "**Route:** ANY AVAILABLE EXECUTOR.\n"
        "**State:** AWAITING_AGENT_CLAIM. Creation is not acceptance or resolution.\n"
        f"**Reason:** {reason}\n"
        "Source issue remains open pending independently verified completion."
    )
    gh("POST", f"{API_ROOT}/issues/{number}/comments", {"body": note})
    if not any(source_marker in str(x.get("body") or "")
               for x in issue_comments(number)):
        raise RuntimeError(f"Source issue #{number} handoff record failed readback")
    return {
        "source_issue": number,
        "task_issue": task_number,
        "status": "AWAITING_AGENT_CLAIM",
        "assigned_to": None,
        "actions": ["created generic agent task", "read back task issue",
                    "recorded handoff on source issue", "read back source comment"],
        "resolution_claimed": False,
    }


def main() -> None:
    if not (os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")):
        raise RuntimeError("GitHub Actions token missing")
    repository = gh("GET", API_ROOT)
    if str(repository.get("full_name", "")).casefold() != REPOSITORY.casefold():
        raise RuntimeError("Authenticated repository readback mismatch")
    training = read_training_sources()
    all_issues = [x for x in pages(f"{API_ROOT}/issues?state=all&per_page=100")
                  if "pull_request" not in x]
    open_issues = [x for x in all_issues if x.get("state") == "open"]
    existing_tasks = task_index(all_issues)
    REPORT["preflight"] = {
        "repository": repository.get("full_name"),
        "training_sources_read": list(training.keys()),
        "open_issues_read": len(open_issues),
    }
    for issue in open_issues:
        number = int(issue["number"])
        body = str(issue.get("body") or "")
        if re.search(r"<!-- triage-agent-task:v[23] source=\d+ -->", body):
            REPORT["records"].append({"source_issue": number, "status": "TRIAGE_TASK_ISSUE"})
            continue
        if number in existing_tasks:
            task = gh("GET", f"{API_ROOT}/issues/{existing_tasks[number]}")
            REPORT["records"].append({
                "source_issue": number,
                "task_issue": int(task["number"]),
                "status": "EXISTING_HANDOFF_OPEN" if task.get("state") == "open" else "EXISTING_HANDOFF_CLOSED",
                "actions": ["read existing task issue state"],
            })
            continue
        claim = active_claim(issue)
        if claim:
            REPORT["records"].append({
                "source_issue": number, "status": "AGENT_CLAIMED",
                "assigned_to": claim, "actions": ["verified authenticated agent claim"],
            })
            continue
        matches = recipes_for(issue, training)
        if len(matches) == 1:
            try:
                REPORT["records"].append(execute_documented_recipe(issue, matches[0]))
                continue
            except Exception as error:
                reason = f"documented recipe execution failed: {type(error).__name__}: {error}"
        elif len(matches) > 1:
            reason = "multiple documented recipes match; human/agent selection required"
        else:
            reason = "no matching executable resolution exists in the canonical training sources"
        REPORT["records"].append(create_handoff(issue, reason))

    REPORT["finished_at"] = datetime.now(timezone.utc).isoformat()
    counts: dict[str, int] = {}
    for record in REPORT["records"]:
        state = str(record.get("status", "UNKNOWN"))
        counts[state] = counts.get(state, 0) + 1
    REPORT["counts"] = counts
    REPORT["status"] = "COMPLETED"
    rendered = json.dumps(REPORT, indent=2, ensure_ascii=False, sort_keys=True)
    Path("triage-report.json").write_text(rendered + "\n", encoding="utf-8")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as output:
            output.write("# Teamchat issue triage results\n\n")
            output.write(f"- Open issues inspected: **{len(open_issues)}**\n")
            output.write(f"- Results: **{json.dumps(counts, sort_keys=True)}**\n")
            output.write("- Every resolution and handoff write was read back.\n")
    print(rendered)


if __name__ == "__main__":
    main()
