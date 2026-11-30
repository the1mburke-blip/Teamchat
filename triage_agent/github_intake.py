"""Execute bounded GitHub-native issue triage through the TriageAgent runtime.

Eligible issues receive priority labels and one idempotent assessment comment.
The executor performs the GitHub writes; a separate verifier performs fresh
readback. This is real triage execution, not a claim that arbitrary code issues
have been fixed. Operational Icarus and explicitly external work are excluded.
"""
from __future__ import annotations

import json
import os
import subprocess
from dataclasses import asdict
from enum import Enum

from . import ExecutionResult, Task, TriageAgent, VerificationResult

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
    return None


def _assessment(issue: dict, priority: str, risk: str) -> str:
    number = issue["number"]
    return (
        f"{MARKER.format(number=number)}\n"
        "## Triage Agent assessment\n"
        f"- Priority: **{priority}**\n"
        f"- Risk: **{risk}**\n"
        "- Scope: GitHub-native triage performed; no code change or issue closure was performed.\n"
        "- Resolution: this comment records triage only; it is not a claim that the requested work is fixed.\n"
    )


def _execute_github_actions(repository: str, issue: dict, known_labels: set[str], priority: str, risk: str) -> ExecutionResult:
    number = issue["number"]
    labels = ["triage-agent", f"priority-{priority.lower()}"]
    for label in labels:
        if label not in known_labels:
            gh_api("POST", f"repos/{repository}/labels", {
                "name": label,
                "color": "ededed",
                "description": "Applied by the isolated triage agent",
            })
            known_labels.add(label)

    current_labels = {item.get("name", "").lower() for item in issue.get("labels", [])}
    to_add = [label for label in labels if label not in current_labels]
    if to_add:
        gh_api("POST", f"repos/{repository}/issues/{number}/labels", {"labels": to_add})

    marker = MARKER.format(number=number)
    comments = gh_api("GET", f"repos/{repository}/issues/{number}/comments?per_page=100")
    existing = next((item for item in comments if marker in (item.get("body") or "")), None)
    if existing is None:
        created = gh_api("POST", f"repos/{repository}/issues/{number}/comments", {
            "body": _assessment(issue, priority, risk)
        })
        comment_id = created.get("id")
    else:
        comment_id = existing.get("id")

    return ExecutionResult(
        True,
        "GitHub issue triage actions submitted",
        (f"labels_submitted:{','.join(labels)}", f"assessment_comment_id:{comment_id}"),
        {
            "issue_number": str(number),
            "expected_labels": ",".join(labels),
            "comment_marker": marker,
            "resolution_claimed": "false",
        },
    )


def _verify_github_actions(repository: str, task: Task, execution: ExecutionResult) -> VerificationResult:
    number = execution.details["issue_number"]
    expected_labels = set(filter(None, execution.details["expected_labels"].split(",")))
    marker = execution.details["comment_marker"]
    issue = gh_api("GET", f"repos/{repository}/issues/{number}")
    comments = gh_api("GET", f"repos/{repository}/issues/{number}/comments?per_page=100")
    actual_labels = {item.get("name", "").lower() for item in issue.get("labels", [])}
    label_ok = expected_labels.issubset(actual_labels)
    comment_ok = any(marker in (item.get("body") or "") for item in comments)
    evidence = (
        f"issue_readback:{number}",
        f"labels_readback:{','.join(sorted(expected_labels))}:{'pass' if label_ok else 'fail'}",
        f"comment_readback:{'pass' if comment_ok else 'fail'}",
    )
    findings = tuple(
        name for name, ok in (("labels_readback_failed", label_ok), ("comment_readback_failed", comment_ok))
        if not ok
    )
    return VerificationResult(label_ok and comment_ok, evidence, findings)


def triage_issues(repository: str, issues: list[dict]) -> list[dict]:
    known_labels_payload = gh_api("GET", f"repos/{repository}/labels?per_page=100")
    known_labels = {item.get("name", "").lower() for item in known_labels_payload}
    issues_by_number = {str(issue["number"]): issue for issue in issues}
    agent = TriageAgent(
        github_executor=lambda task: _execute_github_actions(
            repository,
            issues_by_number[task.metadata["issue_number"]],
            known_labels,
            task.metadata["priority"],
            task.metadata["risk"],
        ),
        verifier=lambda task, execution: _verify_github_actions(repository, task, execution),
    )
    records = []
    for issue in issues:
        number = issue["number"]
        skip = _skip_reason(issue)
        if skip:
            records.append({
                "issue": number,
                "status": "handoff",
                "reason": skip,
                "resolution_claimed": False,
            })
            continue

        task = Task(
            task_id=f"github-issue-{number}",
            title=issue.get("title") or "",
            description=issue.get("body") or "(empty issue body)",
            capabilities=("github.issue.read", "github.issue.triage", "github.issue.label", "github.issue.comment"),
            proposed_by=(issue.get("user") or {}).get("login") or "unknown",
            owner_approved=True,
            metadata={
                "issue_number": str(number),
                "priority": TriageAgent.classify(Task(
                    task_id=f"classify-{number}",
                    title=issue.get("title") or "",
                    description=issue.get("body") or "",
                ))[0].value,
                "risk": TriageAgent.classify(Task(
                    task_id=f"classify-{number}",
                    title=issue.get("title") or "",
                    description=issue.get("body") or "",
                ))[1].value,
            },
        )
        record = agent.intake(task)
        if record.status.value == "ready":
            record = agent.dispatch(task.task_id)
        rendered = _jsonable(record)
        rendered["issue"] = number
        rendered["resolution_claimed"] = False
        records.append(rendered)
    return records


def main() -> int:
    repository = os.environ.get("GITHUB_REPOSITORY", "").strip()
    if not repository or "/" not in repository:
        raise SystemExit("GITHUB_REPOSITORY is missing or invalid")
    issues = fetch_open_issues(repository)
    records = triage_issues(repository, issues)
    processed = sum(item.get("status") == "pass" for item in records)
    report = {
        "repository": repository,
        "open_issue_count": len(issues),
        "processed_count": processed,
        "records": records,
        "execution_policy": "TriageAgent dispatches GitHub-native label/comment actions; separate verifier reads them back",
        "resolution_policy": "triage actions only; arbitrary code issue resolution is not claimed",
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
            handle.write(f"- Issues with verified triage actions: **{processed}**\n")
            handle.write("- GitHub-native actions: **labels and assessment comments; fresh API readback**\n")
            handle.write("- Code resolution: **not claimed**\n\n")
            handle.write("| Issue | Status | Priority | Risk | Blocker |\n|---|---|---|---|---|\n")
            for item in records:
                task = item.get("task", {})
                handle.write(
                    f"| #{item['issue']} | {item['status']} | {item.get('priority', '—')} "
                    f"| {item.get('risk', '—')} | {', '.join(item.get('blockers', [])) or item.get('reason', '—')} |\n"
                )
    print(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
