"""Build a Slack Block Kit payload for TEAMCHAT-TRIAGE-* handoff events.

Reads triage-report.json (written by triage_agent.github_intake) and writes
slack-payload.json for slackapi/slack-github-action. Two events are reported:
  * send half: handoffs created in this run (AWAITING_AGENT_CLAIM);
  * receive half: handoffs that moved to AGENT_CLAIMED, detected by the
    existing state_for_task claim rule. Each claim is announced once: after
    a successful Slack post, `--mark` leaves a hidden marker comment on the
    handoff issue so later runs skip it.
Sets the step output `count` so the workflow can skip posting when there is
nothing to say. No secrets are read or printed here; the webhook lives in
the workflow.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

REPORT = Path("triage-report.json")
PAYLOAD = Path("slack-payload.json")
MARKS = Path("slack-claim-marks.json")
MAX_ITEMS = 10
CLAIM_MARKER = "<!-- triage-slack-claim-notified -->"
# Claims older than this are not announced, so the first run after rollout
# does not replay old history. A claim missed longer than this is dropped.
CLAIM_MAX_AGE = timedelta(hours=48)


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


def claim_records(report: dict[str, Any]) -> list[dict[str, Any]]:
    """Handoffs reported as AGENT_CLAIMED (never in a dry run)."""
    if report.get("dry_run"):
        return []
    return [r for r in report.get("records", [])
            if r.get("status") == "AGENT_CLAIMED" and r.get("task_issue")]


def _parse_time(value: Any) -> datetime | None:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def pick_claim(comments: list[dict[str, Any]], now: datetime | None = None) -> dict[str, Any] | None:
    """Return the claim to announce, or None if already announced / too old.

    Mirrors github_intake.state_for_task: a real, non-bot comment with
    [STATUS] CLAIMED, an [ACTIVE_OWNER] and a matching [ACTOR_PRINCIPAL].
    """
    now = now or datetime.now(timezone.utc)
    if any(CLAIM_MARKER in str(c.get("body") or "") for c in comments):
        return None
    for comment in comments:
        body = str(comment.get("body") or "")
        actor = str((comment.get("user") or {}).get("login") or "")
        owner = re.search(r"(?im)^\[ACTIVE_OWNER\]\s*(?!NONE\b)([A-Z0-9_-]+)", body)
        principal = re.search(r"(?im)^\[?ACTOR_PRINCIPAL\]?:?\s*([^\s]+)", body)
        if (re.search(r"(?im)^\[STATUS\]\s*CLAIMED\b", body)
                and actor and actor != "github-actions[bot]"
                and owner and principal and principal.group(1).casefold() == actor.casefold()):
            when = _parse_time(comment.get("created_at"))
            if when is not None and now - when > CLAIM_MAX_AGE:
                return None
            return {"owner": owner.group(1), "actor": actor}
    return None


def _gh_json(endpoint: str, paginate: bool = False) -> Any:
    cmd = ["gh", "api"] + (["--paginate", "--slurp"] if paginate else []) + [endpoint]
    out = subprocess.run(cmd, capture_output=True, text=True, timeout=60, check=True).stdout
    data = json.loads(out)
    if paginate and data and isinstance(data[0], list):
        return [item for page in data for item in page]
    return data


def fetch_claim(repo: str, number: int) -> dict[str, Any] | None:
    """Read-only lookup of one handoff issue; None when it should not be announced."""
    try:
        comments = _gh_json(f"repos/{repo}/issues/{number}/comments?per_page=100", paginate=True)
        claim = pick_claim(comments)
        if not claim:
            return None
        issue = _gh_json(f"repos/{repo}/issues/{number}")
        chair = re.search(r"(?m)^\[TO\]\s*\[([A-Z0-9_-]+)\]", str(issue.get("body") or ""))
        claim["title"] = str(issue.get("title") or f"Issue #{number}")
        claim["chair"] = chair.group(1) if chair else "unknown"
        return claim
    except Exception:
        return None


def claims_to_notify(report: dict[str, Any],
                     fetch: Callable[[str, int], dict[str, Any] | None] = fetch_claim) -> list[dict[str, Any]]:
    found = []
    for record in claim_records(report)[:MAX_ITEMS * 3]:
        if len(found) >= MAX_ITEMS:
            break
        number = int(record["task_issue"])
        claim = fetch(report["repository"], number)
        if claim:
            found.append({**claim, "task_issue": number, "source_issue": record.get("source_issue")})
    return found


def build_payload(report: dict[str, Any], titles: dict[int, str] | None = None,
                  claims: list[dict[str, Any]] | None = None) -> dict[str, Any] | None:
    records = fresh_handoffs(report)
    claims = claims or []
    if not records and not claims:
        return None
    repo = report["repository"]
    parts = []
    if records:
        parts.append(f"{len(records)} new handoff(s)")
    if claims:
        parts.append(f"{len(claims)} claimed")
    summary = ", ".join(parts)
    blocks: list[dict[str, Any]] = [{
        "type": "header",
        "text": {"type": "plain_text", "text": f"Teamchat triage: {summary}"},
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
    for claim in claims[:MAX_ITEMS]:
        number = int(claim["task_issue"])
        url = f"https://github.com/{repo}/issues/{number}"
        task_id = f"TEAMCHAT-TRIAGE-{claim['source_issue']}" if claim.get("source_issue") else f"#{number}"
        blocks.append({"type": "section", "text": {"type": "mrkdwn", "text": (
            f"*<{url}|{escape(str(claim.get('title') or f'Issue #{number}'))}>*\n"
            f"Task ID: `{task_id}` | Chair: *{escape(str(claim.get('chair') or 'unknown'))}* | "
            f"State: AGENT_CLAIMED by *{escape(str(claim.get('owner') or 'unknown'))}* "
            f"(GitHub: {escape(str(claim.get('actor') or 'unknown'))})")}})
    return {"text": f"Teamchat triage: {summary} in {repo}", "blocks": blocks}


def mark_notified(repo: str, numbers: list[int]) -> int:
    """Leave the hidden marker so each claim is announced once. Returns count marked."""
    marked = 0
    for number in numbers:
        try:
            subprocess.run(
                ["gh", "api", "--method", "POST", f"repos/{repo}/issues/{number}/comments",
                 "--input", "-"],
                input=json.dumps({"body": f"{CLAIM_MARKER}\nSlack #agent-operations notified of this claim."}),
                capture_output=True, text=True, timeout=60, check=True)
            marked += 1
        except Exception:
            print(f"slack notify: could not mark #{number}; it may be announced again next run")
    return marked


def main() -> None:
    report = json.loads(REPORT.read_text(encoding="utf-8"))
    if "--mark" in sys.argv:
        numbers = json.loads(MARKS.read_text(encoding="utf-8")) if MARKS.exists() else []
        print(f"slack notify: marked {mark_notified(report['repository'], numbers)} claim(s)")
        return
    records = fresh_handoffs(report)
    titles = {int(r["task_issue"]): issue_title(report["repository"], int(r["task_issue"]))
              for r in records[:MAX_ITEMS]}
    claims = claims_to_notify(report)
    payload = build_payload(report, titles, claims)
    if payload:
        PAYLOAD.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        MARKS.write_text(json.dumps([c["task_issue"] for c in claims]) + "\n", encoding="utf-8")
    count = len(records) + len(claims)
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a", encoding="utf-8") as handle:
            handle.write(f"count={count}\n")
    print(f"slack notify: {len(records)} new handoff(s), {len(claims)} claim(s)")


if __name__ == "__main__":
    main()
