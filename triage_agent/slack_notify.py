"""Build a Slack Block Kit payload for newly created TEAMCHAT-TRIAGE-* handoffs.

Reads triage-report.json (written by triage_agent.github_intake), keeps only
records whose handoff issue was created in this run, and writes
slack-payload.json for slackapi/slack-github-action. Sets the step output
`count` so the workflow can skip posting when nothing was created.
No secrets are read or printed here; the webhook lives in the workflow.
"""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Any

REPORT = Path("triage-report.json")
PAYLOAD = Path("slack-payload.json")
MAX_ITEMS = 10


def fresh_handoffs(report: dict[str, Any]) -> list[dict[str, Any]]:
    """Handoffs created this run (never dry-run, never re-addressed wrappers)."""
    if report.get("dry_run"):
        return []
    return [r for r in report.get("records", [])
            if r.get("status") == "AWAITING_AGENT_CLAIM"
            and r.get("task_issue") and r.get("readback_pass")]


def escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def issue_title(repo: str, number: int) -> str:
    try:
        out = subprocess.run(
            ["gh", "api", f"repos/{repo}/issues/{number}", "--jq", ".title"],
            capture_output=True, text=True, timeout=30, check=True)
        return out.stdout.strip() or f"Issue #{number}"
    except Exception:
        return f"Issue #{number}"


def build_payload(report: dict[str, Any], titles: dict[int, str] | None = None) -> dict[str, Any] | None:
    records = fresh_handoffs(report)
    if not records:
        return None
    repo = report["repository"]
    blocks: list[dict[str, Any]] = [{
        "type": "header",
        "text": {"type": "plain_text", "text": f"Teamchat triage: {len(records)} new handoff(s)"},
    }]
    for record in records[:MAX_ITEMS]:
        number = int(record["task_issue"])
        title = (titles or {}).get(number) or f"Issue #{number}"
        url = f"https://github.com/{repo}/issues/{number}"
        chair = record.get("delegated_to") or "unassigned"
        blocks.append({"type": "section", "text": {"type": "mrkdwn", "text": (
            f"*<{url}|{escape(title)}>*\n"
            f"Task ID: `TEAMCHAT-TRIAGE-{record['source_issue']}` | Chair: *{escape(str(chair))}* | "
            f"State: AWAITING_AGENT_CLAIM")}})
    if len(records) > MAX_ITEMS:
        blocks.append({"type": "context", "elements": [{
            "type": "mrkdwn", "text": f"+{len(records) - MAX_ITEMS} more in the run report"}]})
    return {"text": f"Teamchat triage: {len(records)} new handoff(s) in {repo}", "blocks": blocks}


def main() -> None:
    report = json.loads(REPORT.read_text(encoding="utf-8"))
    records = fresh_handoffs(report)
    titles = {int(r["task_issue"]): issue_title(report["repository"], int(r["task_issue"]))
              for r in records[:MAX_ITEMS]}
    payload = build_payload(report, titles)
    if payload:
        PAYLOAD.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    count = len(records)
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a", encoding="utf-8") as handle:
            handle.write(f"count={count}\n")
    print(f"slack notify: {count} new handoff(s)")


if __name__ == "__main__":
    main()
