"""Generic, uncapped Teamchat issue triage and any-agent handoff runner."""
from __future__ import annotations

import base64
import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

OWNER, REPO = os.environ.get("GITHUB_REPOSITORY", "").split("/", 1)
SOURCE_MARKER = "<!-- triage-agent:v2 source={number} -->"
TASK_MARKER = "<!-- triage-agent-task:v2 source={number} -->"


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
    command = ["gh", "api", "--method", method, endpoint]
    kwargs: dict[str, Any] = {
        "check": True, "capture_output": True, "text": True, "timeout": 60
    }
    if payload is not None:
        command += ["--input", "-"]
        kwargs["input"] = json.dumps(payload)
    output = subprocess.run(command, **kwargs).stdout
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
    if any(str(item.get("name", "")).casefold() == name.casefold() for item in labels):
        return
    gh("POST", f"repos/{OWNER}/{REPO}/labels", {
        "name": name, "color": "ededed", "description": description,
    })


def comments(issue_number: int) -> list[dict[str, Any]]:
    return pages(f"repos/{OWNER}/{REPO}/issues/{issue_number}/comments?per_page=100")


def read_training_sources() -> dict[str, str]:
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
    corpus = "\n".join(training.values())
    blocks = re.findall(
        r"(?ms)^TRIAGE_RECIPE_BEGIN\s*\n(.*?)^TRIAGE_RECIPE_END\s*$", corpus
    )
    issue_text = (
        str(issue.get("title") or "") + "\n" + str(issue.get("body") or "")
    ).casefold()
    for block in blocks:
        match = re.search(r"(?im)^MATCH_TERMS:\s*(.+)$", block)
        if not match:
            continue
        terms = [term.strip().casefold() for term in match.group(1).split(",") if term.strip()]
        if terms and all(term in issue_text for term in terms):
            return block
    return None


def is_generated_task(issue: dict[str, Any]) -> bool:
    return "<!-- triage-agent-task:v2 source=" in str(issue.get("body") or "")


def task_index(issues: list[dict[str, Any]]) -> dict[int, int]:
    found: dict[int, int] = {}
    for item in issues:
        if item.get("state") != "open":
            continue
        match = re.search(
            r"<!-- triage-agent-task:v2 source=(\d+) -->",
            str(item.get("body") or ""),
        )
        if match:
            found[int(match.group(1))] = int(item["number"])
    return found


def state_for_task(task: dict[str, Any]) -> tuple[str, str | None]:
    task_comments = comments(int(task["number"]))
    bodies = [str(item.get("body") or "") for item in task_comments]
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
        claimed = re.search(r"(?im)^\[STATUS\]\s*CLAIMED\b", body)
        if (
            claimed and actor and actor != "github-actions[bot]"
            and owner and principal and principal.group(1).casefold() == actor.casefold()
        ):
            return "AGENT_CLAIMED", actor
    return "AWAITING_AGENT_CLAIM", None


def active_source_claim(issue_number: int) -> str | None:
    for comment in comments(issue_number):
        body = str(comment.get("body") or "")
        actor = str((comment.get("user") or {}).get("login") or "")
        owner = re.search(r"(?im)^\[ACTIVE_OWNER\]\s*(?!NONE\b)([A-Z0-9_-]+)", body)
        principal = re.search(r"(?im)^\[?ACTOR_PRINCIPAL\]?:?\s*([^\s]+)", body)
        claimed = re.search(r"(?im)^\[STATUS\]\s*CLAIMED\b", body)
        if (
            claimed and actor and actor != "github-actions[bot]"
            and owner and principal and principal.group(1).casefold() == actor.casefold()
        ):
            return actor
    return None


def create_handoff(
    source: dict[str, Any],
    recipe: str | None,
    available_tools: list[str],
) -> dict[str, Any]:
    number = int(source["number"])
    marker = TASK_MARKER.format(number=number)
    title = f"[ANY AGENT][REQUESTED] Resolve Teamchat issue #{number}: {source.get('title', '')}"
    if recipe:
        recipe_context = (
            "\nMATCHING DOCUMENTED TRAINING RECIPE (context only; executor performs its own preflight):\n"
            + recipe
        )
    else:
        recipe_context = (
            "\nTRAINING REVIEW: canonical training sources were read; "
            "no matching executable recipe was found.\n"
        )
    tool_context = "\nAVAILABLE_TOOLS:\n" + "\n".join(
        f"- {item}" for item in available_tools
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
        "If you cannot complete it with the available tools, record BLOCKED with evidence "
        "and the next distinct action.\n\n"
        f"SOURCE ISSUE: https://github.com/{OWNER}/{REPO}/issues/{number}\n"
        f"SOURCE TITLE: {source.get('title', '')}\n\n"
        "SOURCE REQUEST:\n"
        f"{str(source.get('body') or '(no body supplied)')[:12000]}\n"
        f"{recipe_context}\n"
        f"{tool_context}\n"
        "CLAIM CONTRACT:\n"
        "- Any eligible agent may claim; this task is not assigned to a named agent.\n"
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
    gh("POST", f"repos/{OWNER}/{REPO}/issues/{task_number}/labels", {
        "labels": ["agent-any", "triage-agent-task", "task"]
    })
    readback = gh("GET", f"repos/{OWNER}/{REPO}/issues/{task_number}")
    if readback.get("state") != "open" or marker not in str(readback.get("body") or ""):
        raise RuntimeError(f"Task issue #{task_number} failed creation readback")
    read_labels = {
        str(item.get("name", "")).casefold()
        for item in readback.get("labels", [])
    }
    if not {"agent-any", "triage-agent-task", "task"}.issubset(read_labels):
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
    if not any(source_marker in str(item.get("body") or "") for item in source_comments):
        raise RuntimeError(f"Source issue #{number} handoff comment readback failed")

    return {
        "source_issue": number,
        "task_issue": task_number,
        "status": "AWAITING_AGENT_CLAIM",
        "assigned_to": None,
        "actions": [
            "created generic task issue",
            "applied agent-any/task labels",
            "posted source issue handoff comment",
            "read back task and source",
        ],
        "resolution_claimed": False,
    }


def main() -> None:
    if not OWNER or not REPO:
        raise RuntimeError("GITHUB_REPOSITORY must be owner/repository")

    ensure_label("agent-any", "Open task available to any eligible agent")
    ensure_label("triage-agent-task", "Created by the generic Teamchat triage workflow")
    training = read_training_sources()

    all_issues = [
        item for item in pages(f"repos/{OWNER}/{REPO}/issues?state=all&per_page=100")
        if "pull_request" not in item
    ]
    open_issues = [item for item in all_issues if item.get("state") == "open"]
    existing_tasks = task_index(all_issues)

    available_tools = [
        f"GitHub CLI (gh): {'available' if shutil.which('gh') else 'not found'}; "
        "read issues/comments and create issues/comments/labels with the workflow token",
        f"Python 3: {'available' if shutil.which('python3') else 'not found'}; "
        "parse training sources and write the triage report",
        "Training context: TRAINING_MATRIX.md and icarus/memory/learned.md (read-only)",
    ]

    records: list[dict[str, Any]] = []
    created = 0
    eligible = 0
    for issue in open_issues:
        number = int(issue["number"])
        if is_generated_task(issue):
            continue
        if number in existing_tasks:
            task = gh("GET", f"repos/{OWNER}/{REPO}/issues/{existing_tasks[number]}")
            status, actor = state_for_task(task)
            records.append({
                "source_issue": number,
                "task_issue": int(task["number"]),
                "status": status,
                "assigned_to": actor,
                "resolution_claimed": False,
                "actions": ["read existing handoff task", "read agent claim/status comments"],
            })
            continue

        actor = active_source_claim(number)
        if actor:
            records.append({
                "source_issue": number,
                "status": "AGENT_CLAIMED",
                "assigned_to": actor,
                "resolution_claimed": False,
                "actions": ["read source issue claim comment", "verified actor principal matches active owner"],
            })
            continue

        recipe = documented_recipe_for(issue, training)
        eligible += 1
        records.append(create_handoff(issue, recipe, available_tools))
        created += 1

    recipe_count = sum(
        len(re.findall(r"(?m)^TRIAGE_RECIPE_BEGIN\s*$", value))
        for value in training.values()
    )
    report = {
        "status": "PROCESSED" if records else "NO_OPEN_ISSUES",
        "repository": f"{OWNER}/{REPO}",
        "open_issues_found": len(open_issues),
        "source_issues_inspected": len(records),
        "eligible_issues_without_open_handoff": eligible,
        "new_handoffs_created": created,
        "per_run_handoff_cap": None,
        "resolution_claimed": False,
        "source_issues_closed": 0,
        "available_tools": available_tools,
        "training_sources_read": list(training.keys()),
        "documented_recipe_blocks_found": recipe_count,
        "records": records,
    }
    rendered = json.dumps(report, indent=2, sort_keys=True)
    Path("triage-report.json").write_text(rendered + "\n", encoding="utf-8")

    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as out:
            out.write("# Training-led issue triage and agent handoff\n\n")
            out.write(f"- Open issues inspected: **{len(open_issues)}**\n")
            out.write(f"- New ANY AGENT handoffs: **{created}**\n")
            out.write("- Per-run handoff cap: **None**\n")
            out.write("- Source issues closed: **No**\n")
            out.write("- Underlying resolutions claimed: **No**\n\n")
            out.write("| Source | Task | State | Agent | Blocker |\n|---:|---:|---|---|---|\n")
            for item in records:
                out.write(
                    f"| {item.get('source_issue')} | {item.get('task_issue', '—')} | "
                    f"{item.get('status')} | {item.get('assigned_to') or '—'} | "
                    f"{item.get('blocker', '—')} |\n"
                )
    print(rendered)


if __name__ == "__main__":
    main()
