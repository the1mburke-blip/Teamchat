"""Execute bounded GitHub-native triage for eligible open issues.

The agent reads issues, classifies priority/risk, applies its own triage labels,
posts one idempotent assessment comment, and verifies both mutations by readback.
It does not claim to resolve arbitrary code tasks. Explicitly assigned T1 work,
owner-only/operational Icarus work, and external-service tasks are handed off or
left untouched rather than being silently claimed.
"""
from __future__ import annotations

import json
import os
import subprocess
from dataclasses import asdict
from enum import Enum


MARKER = "<!-- triage-agent:v1 issue={number} -->"
PROTECTED_TERMS = (
    "icarus runtime", "icarus-pulse", "icarus_cloud", "athena.gs",
    "operational icarus", "owner-only",
)
PROTECTED_LABELS = {"owner-only", "do-not-triage", "icarus-protected"}
EXTERNAL_LABELS = {"external-handoff"}


def gh_api(method: str, endpoint: str, payload: dict | None = None):
    command = ["gh", "api", "--method", method, endpoint]
    kwargs = {"capture_output": True, "text": True, "timeout": 30}
    if payload is not None:
        command += ["--input", "-"]
        kwargs["input"] = json.dumps(payload)
    result = subprocess.run(command, check=True, **kwargs)
    return json.loads(result.stdout) if result.stdout.strip() else {}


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
        ["gh", "api", "--paginate", "--slurp",
         f"repos/{repository}/issues?state=open&per_page=100"],
        check=True, capture_output=True, text=True, timeout=60,
    )
    payload = json.loads(completed.stdout)
    if not isinstance(payload, list):
        raise ValueError("GitHub API returned a non-list issue payload")
    pages = payload if payload and isinstance(payload[0], list) else [payload]
    return [item for page in pages for item in page
            if isinstance(item, dict) and "pull_request" not in item]


def _skip_reason(issue: dict) -> str | None:
    labels = {item.get("name", "").lower() for item in issue.get("labels", [])}
    title = issue.get("title") or ""
    body = issue.get("body") or ""
    combined = f"{title}\n{body}".lower()
    if labels & PROTECTED_LABELS or any(term in combined for term in PROTECTED_TERMS):
        return "protected_or_owner_only"
    if labels & EXTERNAL_LABELS or "requires external service" in combined or "outside github" in combined:
        return "external_handoff_required"
    # Preserve explicitly routed work; do not steal another agent's task.
    if "[t1]" in title.lower() or "[to] [" in combined or "[icarus supervisory directive]" in combined:
        return "explicitly_assigned_task"
    return None


def _assessment(issue: dict, priority: str, risk: str) -> str:
    number = issue["number"]
    return (
        f"{MARKER.format(number=number)}\n"
        "## Triage Agent assessment\n"
        f"- Priority: **{priority}**\n"
        f"- Risk: **{risk}**\n"
        "- Scope: GitHub-native triage completed; no code change or issue closure was performed.\n"
        "- Next step: a task-specific executor must inspect the requested change and produce a reviewed PR; "
        "this assessment is not a resolution claim.\n"
    )


def execute_issue_triage(repository: str, issue: dict, known_labels: set[str]) -> dict:
    from . import TriageAgent

    number = issue["number"]
    reason = _skip_reason(issue)
    if reason:
        return {"issue": number, "status": "handoff", "reason": reason}

    title = issue.get("title") or ""
    body = issue.get("body") or ""
    from .models import Task
    task = Task(
        task_id=f"github-issue-{number}",
        title=title,
        description=body or "(empty issue body)",
        proposed_by=(issue.get("user") or {}).get("login") or "unknown",
    )
    priority, risk = TriageAgent.classify(task)
    labels = ["triage-agent", f"priority-{priority.value.lower()}"]
    missing = [label for label in labels if label not in known_labels]
    for label in missing:
        gh_api("POST", f"repos/{repository}/labels", {
            "name": label, "color": "ededed",
            "description": "Applied by the isolated triage agent",
        })
        known_labels.add(label)

    current_labels = {item.get("name", "").lower() for item in issue.get("labels", [])}
    to_add = [label for label in labels if label not in current_labels]
    if to_add:
        gh_api("POST", f"repos/{repository}/issues/{number}/labels", {"labels": to_add})

    comments = gh_api("GET", f"repos/{repository}/issues/{number}/comments?per_page=100")
    marker = MARKER.format(number=number)
    existing = next((item for item in comments if marker in (item.get("body") or "")), None)
    if existing is None:
        created = gh_api("POST", f"repos/{repository}/issues/{number}/comments", {
            "body": _assessment(issue, priority.value, risk.value)
        })
        comment_id = created.get("id")
    else:
        comment_id = existing.get("id")

    readback_issue = gh_api("GET", f"repos/{repository}/issues/{number}")
    readback_comments = gh_api("GET", f"repos/{repository}/issues/{number}/comments?per_page=100")
    readback_labels = {item.get("name", "").lower() for item in readback_issue.get("labels", [])}
    verified_comment = any(
        marker in (item.get("body") or "") for item in readback_comments
    )
    verified_labels = set(labels).issubset(readback_labels)
    return {
        "issue": number,
        "status": "pass" if verified_comment and verified_labels else "partial",
        "priority": priority.value,
        "risk": risk.value,
        "comment_id": comment_id,
        "labels_verified": verified_labels,
        "comment_verified": verified_comment,
        "resolution_claimed": False,
    }


def main() -> int:
    repository = os.environ.get("GITHUB_REPOSITORY", "").strip()
    if not repository or "/" not in repository:
        raise SystemExit("GITHUB_REPOSITORY is missing or invalid")
    issues = fetch_open_issues(repository)
    label_payload = gh_api("GET", f"repos/{repository}/labels?per_page=100")
    known_labels = {item.get("name", "").lower() for item in label_payload}
    records = [execute_issue_triage(repository, issue, known_labels) for issue in issues]
    report = {
        "repository": repository,
        "open_issue_count": len(issues),
        "processed_count": sum(item["status"] in {"pass", "partial"} for item in records),
        "records": records,
        "execution_policy": "GitHub-native labels/comments with independent API readback",
        "resolution_policy": "triage only; code resolution is not claimed",
    }
    rendered = json.dumps(report, indent=2, sort_keys=True)
    with open("triage-report.json", "w", encoding="utf-8") as handle:
        handle.write(rendered + "\n")
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        with open(summary_path, "a", encoding="utf-8") as handle:
            handle.write("# Triage agent execution\n\n")
            handle.write(f"- Repository: `{repository}`\n")
            handle.write(f"- Open issues scanned: **{len(issues)}**\n")
            handle.write(f"- Issues processed: **{report['processed_count']}**\n")
            handle.write("- GitHub-native actions: **labels and assessment comments; each read back**\n")
            handle.write("- Code resolution: **not claimed**\n\n")
            handle.write("| Issue | Status | Priority | Risk | Verified actions |\n|---|---|---|---|---|\n")
            for item in records:
                handle.write(
                    f"| #{item['issue']} | {item['status']} | {item.get('priority', '—')} "
                    f"| {item.get('risk', '—')} | "
                    f"{'labels + comment' if item.get('labels_verified') and item.get('comment_verified') else item.get('reason', 'verification incomplete')} |\n"
                )
    print(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
