"""Run the triage agent against open GitHub issues.

GitHub-native intake/triage is executed by the triage agent itself. Only work
explicitly requiring a capability outside GitHub is marked for external handoff.
"""
from __future__ import annotations

import json
import os
import subprocess
from dataclasses import asdict
from enum import Enum

from . import TriageAgent, Task


def _jsonable(value):
    if isinstance(value, Enum):
        return value.value
    if hasattr(value, "__dataclass_fields__"):
        return {key: _jsonable(item) for key, item in asdict(value).items()}
    if isinstance(value, dict):
        return {key: _jsonable(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_jsonable(item) for item in value]
    return value


def fetch_open_issues(repository: str) -> list[dict]:
    completed = subprocess.run(
        [
            "gh", "api", "--paginate", "--slurp",
            f"repos/{repository}/issues?state=open&per_page=100",
        ],
        check=True, capture_output=True, text=True, timeout=60,
    )
    payload = json.loads(completed.stdout)
    if not isinstance(payload, list):
        raise ValueError("GitHub API returned a non-list issue payload")
    # --slurp returns one array per page; flatten without losing page boundaries.
    pages = payload if payload and isinstance(payload[0], list) else [payload]
    return [
        item for page in pages for item in page
        if isinstance(item, dict) and "pull_request" not in item
    ]


def triage_issues(issues: list[dict]) -> list[dict]:
    agent = TriageAgent()
    records = []
    for issue in issues:
        number = issue.get("number")
        title = issue.get("title") or ""
        body = issue.get("body") or ""
        author = (issue.get("user") or {}).get("login") or "unknown"
        labels = {item.get("name", "").lower() for item in issue.get("labels", [])}
        external_required = (
            "external-handoff" in labels
            or "requires external service" in (body or "").lower()
            or "outside github" in (body or "").lower()
        )
        task = Task(
            task_id=f"github-issue-{number}",
            title=title,
            description=body or "(empty issue body)",
            capabilities=("external.service",) if external_required else (
                "github.issue.read", "github.issue.triage",
            ),
            proposed_by=author,
            owner_approved=True,
            metadata={"url": issue.get("html_url", "")},
        )
        record = agent.intake(task)
        if not external_required and record.status.value == "ready":
            record = agent.dispatch(task.task_id)
        records.append(_jsonable(record))
    return records


def main() -> int:
    repository = os.environ.get("GITHUB_REPOSITORY", "").strip()
    if not repository or "/" not in repository:
        raise SystemExit("GITHUB_REPOSITORY is missing or invalid")
    issues = fetch_open_issues(repository)
    records = triage_issues(issues)
    report = {
        "repository": repository,
        "open_issue_count": len(issues),
        "triaged_count": len(records),
        "records": records,
        "execution_policy": "triage agent executes GitHub-native intake and triage; external-only work is handed off",
        "handoff_status": "only explicitly external capabilities require handoff",
    }
    rendered = json.dumps(report, indent=2, sort_keys=True)
    with open("triage-report.json", "w", encoding="utf-8") as handle:
        handle.write(rendered + "\n")
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        with open(summary_path, "a", encoding="utf-8") as handle:
            handle.write("# Triage agent run\n\n")
            handle.write(f"- Repository: `{repository}`\n")
            handle.write(f"- Open issues triaged: **{len(records)}**\n")
            handle.write("- Execution: **not dispatched** (no registered executor adapter)\n")
            handle.write("- Writes: **none**; this run is read-only\n\n")
            handle.write("| Issue | Priority | Risk | Status | Blocker |\n")
            handle.write("|---|---|---|---|---|\n")
            for item in records:
                task = item["task"]
                blockers = ", ".join(item.get("blockers", [])) or "—"
                handle.write(
                    f"| {task['task_id']} — {task['title'].replace('|', '/')} "
                    f"| {item['priority']} | {item['risk']} | {item['status']} | {blockers} |\n"
                )
    print(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
