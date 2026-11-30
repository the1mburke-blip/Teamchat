"""Fail-closed GitHub issue triage runner.

This runner performs issue triage only: labels and one assessment comment.
It never closes issues, executes the underlying task, or claims resolution.
Every PASS is backed by a separate GitHub API readback of labels and comment.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any

from triage_agent import ExecutionResult, Task, TriageAgent, VerificationResult

TRIAGE_LABEL = "triage-agent"
MARKER = "<!-- triage-agent:v1 issue={number} -->"
PROTECTED_ISSUES = {6, 245}
PROTECTED_TERMS = (
    "icarus", "athena", "dsh/cordis", "owner-only", "owner only",
)
ALLOWED_POST_PATTERNS = (
    re.compile(r"^repos/[^/]+/[^/]+/labels$"),
    re.compile(r"^repos/[^/]+/[^/]+/issues/\d+/labels$"),
    re.compile(r"^repos/[^/]+/[^/]+/issues/\d+/comments$"),
)


def gh_api(method: str, endpoint: str, payload: dict[str, Any] | None = None):
    """Minimal GitHub CLI adapter; writes are restricted to triage metadata."""
    method = method.upper()
    if method not in {"GET", "POST"}:
        raise RuntimeError("Triage runner is not permitted to change issue state")
    if method == "POST" and not any(p.fullmatch(endpoint) for p in ALLOWED_POST_PATTERNS):
        raise RuntimeError("Triage runner may only create labels, apply labels, and comment")
    cmd = ["gh", "api", "--method", method, endpoint]
    kwargs: dict[str, Any] = {
        "check": True, "capture_output": True, "text": True, "timeout": 60,
    }
    if payload is not None:
        cmd += ["--input", "-"]
        kwargs["input"] = json.dumps(payload)
    output = subprocess.run(cmd, **kwargs).stdout
    return json.loads(output) if output.strip() else {}


def gh_paginated(endpoint: str):
    cmd = ["gh", "api", "--paginate", "--slurp", endpoint]
    raw = subprocess.run(
        cmd, check=True, capture_output=True, text=True, timeout=120
    ).stdout
    pages = json.loads(raw)
    if not isinstance(pages, list):
        raise RuntimeError("Unexpected paginated GitHub API response")
    if pages and isinstance(pages[0], list):
        return [item for page in pages for item in page]
    return pages


def _skip_reason(issue: dict[str, Any]) -> str | None:
    number = issue.get("number")
    if number in PROTECTED_ISSUES:
        return "protected_or_owner_only"
    labels = {
        str(label.get("name", "")).casefold()
        for label in issue.get("labels", [])
    }
    if "external-handoff" in labels or "external_handoff" in labels:
        return "external_handoff_required"
    text = "\n".join((issue.get("title") or "", issue.get("body") or "")).casefold()
    if any(term in text for term in PROTECTED_TERMS):
        return "protected_or_owner_only"
    return None


def _ensure_labels(repo: str, priority_label: str) -> None:
    existing = gh_api("GET", f"repos/{repo}/labels?per_page=100")
    names = {str(label.get("name", "")).casefold() for label in existing}
    for name, description in (
        (TRIAGE_LABEL, "Issue assessed by the fail-closed triage agent"),
        (priority_label, f"Triage priority {priority_label.removeprefix('priority-').upper()}"),
    ):
        if name.casefold() not in names:
            gh_api("POST", f"repos/{repo}/labels", {
                "name": name, "color": "ededed", "description": description,
            })


def triage_issues(repo: str, issues: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Triage eligible issues through TriageAgent and independent readback."""
    records: list[dict[str, Any]] = []
    for issue in issues:
        number = issue["number"]
        reason = _skip_reason(issue)
        if reason:
            records.append({
                "issue": number, "status": "skipped", "assigned_to": None,
                "resolution_claimed": False, "blockers": [reason],
            })
            continue

        task = Task(
            task_id=f"github-issue-triage-{number}",
            title=f"Triage GitHub issue #{number}: {issue.get('title', '')}",
            description=(
                "Assess issue metadata only. Apply priority/triage labels and one "
                "assessment comment. Do not execute or claim resolution of the issue."
            ),
            capabilities=("github.issue.read", "github.issue.triage"),
            proposed_by=str((issue.get("user") or {}).get("login") or "github-issue-author"),
            owner_approved=True,
            evidence_required=True,
            metadata={"issue_number": str(number), "repository": repo},
        )

        state: dict[str, Any] = {"priority_label": "priority-p3"}

        def execute(_task: Task) -> ExecutionResult:
            priority, _risk = TriageAgent.classify(_task)
            priority_label = f"priority-{priority.value.casefold()}"
            state["priority_label"] = priority_label
            _ensure_labels(repo, priority_label)
            marker = MARKER.format(number=number)
            comments = gh_api(
                "GET", f"repos/{repo}/issues/{number}/comments?per_page=100"
            )
            if not any(marker in (comment.get("body") or "") for comment in comments):
                gh_api("POST", f"repos/{repo}/issues/{number}/comments", {
                    "body": (
                        f"{marker}\n"
                        "**Triage assessment only — no resolution claimed.**\n"
                        f"Priority: **{priority.value}**.\n"
                        "The triage agent has not executed the requested work. "
                        "This issue remains open until the work is completed and independently verified."
                    )
                })
            gh_api("POST", f"repos/{repo}/issues/{number}/labels", {
                "labels": [TRIAGE_LABEL, priority_label],
            })
            return ExecutionResult(
                True,
                "Issue triage metadata submitted; underlying task not executed",
                (f"issue:{number}", f"labels_requested:{TRIAGE_LABEL},{priority_label}",
                 f"comment_marker:{marker}"),
            )

        def verify(_task: Task, _result: ExecutionResult) -> VerificationResult:
            marker = MARKER.format(number=number)
            fresh_issue = gh_api("GET", f"repos/{repo}/issues/{number}")
            fresh_comments = gh_api(
                "GET", f"repos/{repo}/issues/{number}/comments?per_page=100"
            )
            labels = {
                str(label.get("name", "")).casefold()
                for label in fresh_issue.get("labels", [])
            }
            expected = {TRIAGE_LABEL, state["priority_label"]}
            missing_labels = sorted(expected - labels)
            comment_ok = any(
                marker in (comment.get("body") or "") for comment in fresh_comments
            )
            findings = []
            if missing_labels:
                findings.append("labels_readback_failed")
            if not comment_ok:
                findings.append("comment_readback_failed")
            evidence = (
                f"github_issue_readback:{number}",
                f"labels_readback:{','.join(sorted(labels))}",
                f"comment_readback:{'present' if comment_ok else 'missing'}",
            )
            return VerificationResult(not findings, evidence, tuple(findings))

        agent = TriageAgent(
            github_executor=execute,
            verifier=verify,
        )
        intake = agent.intake(task)
        final = agent.dispatch(task.task_id) if intake.status.value == "ready" else intake
        execution = final.execution
        verification = final.verification
        records.append({
            "issue": number,
            "status": final.status.value,
            "assigned_to": final.assigned_to,
            "execution": {
                "completed": bool(execution and execution.completed),
                "summary": execution.summary if execution else None,
                "evidence": list(execution.evidence) if execution else [],
            },
            "verification": {
                "passed": bool(verification and verification.passed),
                "evidence": list(verification.evidence) if verification else [],
                "findings": list(verification.findings) if verification else [],
            },
            "resolution_claimed": False,
            "blockers": list(final.blockers),
        })
    return records


def main() -> None:
    repo = os.environ.get("GITHUB_REPOSITORY", "").strip()
    if not repo or "/" not in repo:
        raise RuntimeError("GITHUB_REPOSITORY is missing")
    issues = gh_paginated(f"repos/{repo}/issues?state=open&per_page=100")
    issues = [item for item in issues if "pull_request" not in item]
    records = triage_issues(repo, issues)
    report = {
        "repository": repo,
        "open_issues_found": len(issues),
        "triaged_and_independently_verified": sum(
            item["status"] == "pass" and item["verification"]["passed"]
            for item in records if "verification" in item
        ),
        "resolution_claimed": False,
        "records": records,
    }
    rendered = json.dumps(report, indent=2, sort_keys=True)
    Path("triage-report.json").write_text(rendered + "\n", encoding="utf-8")
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        with open(summary_path, "a", encoding="utf-8") as summary:
            summary.write("# GitHub issue triage\n\n")
            summary.write(f"- Issues found: **{len(issues)}**\n")
            summary.write(
                f"- Triage actions independently verified: **{report['triaged_and_independently_verified']}**\n"
            )
            summary.write("- Underlying issue resolutions claimed: **No**\n\n")
            summary.write("| Issue | Status | Blockers |\n|---|---|---|\n")
            for item in records:
                summary.write(
                    f"| #{item['issue']} | {item['status']} | {', '.join(item.get('blockers', []))} |\n"
                )
    print(rendered)


if __name__ == "__main__":
    main()
