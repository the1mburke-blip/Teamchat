"""Triage as a Slack agent (NOT-74, v1): answer pings in #agent-operations.

Run every 5 minutes by .github/workflows/triage-slack-agent.yml. One run:
  1. reads the last WINDOW of top-level messages in the channel;
  2. picks pings addressed to triage: an @-mention of the Teamchat Triage bot
     or a message starting with `triage:` / `triage,` (case-insensitive);
  3. skips a ping that already has a reply from the bot (once-only, checked
     in Slack itself, so there is no state file);
  4. answers in a thread under the ping, read-only, live from GitHub:
     handoffs by state (existing state_for_task rule) and the latest run of
     triage-agent-live.yml.

Out of scope for v1: starting runs, claiming, pings inside threads, any write
to GitHub. SLACK_BOT_TOKEN is read from the environment and never printed;
without it the run exits 0 and does nothing.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

SLACK_API = "https://slack.com/api/"
DEFAULT_CHANNEL = "C0CJRV90R0U"  # #agent-operations
WINDOW = timedelta(hours=2)  # older pings are never answered
MAX_PINGS = 5  # answers per run
MAX_LIST = 5   # handoffs listed per state
PREFIX = re.compile(r"^\s*triage\s*[:,]", re.I)
# Messages Slack marks with any other subtype (joins, edits, deletes) are not pings.
PING_SUBTYPES = {None, "bot_message"}
STATE_ORDER = (
    ("AWAITING_AGENT_CLAIM", "Awaiting claim"),
    ("AGENT_CLAIMED", "Claimed"),
    ("AGENT_REPORTED_BLOCKED", "Blocked"),
    ("AGENT_REPORTED_PASS_PENDING_VERIFICATION", "PASS reported, awaiting verification"),
)
HELP = "I answer: `triage: status`, `triage: claims`, `triage: last run`. I only read GitHub; I do not start runs or claim tasks."

Api = Callable[..., dict[str, Any]]


def slack_api(token: str) -> Api:
    """Return api(method, params=None, post=False). Errors name the Slack error only."""
    def call(method: str, params: dict[str, Any] | None = None, post: bool = False) -> dict[str, Any]:
        headers = {"Authorization": f"Bearer {token}"}
        if post:
            data = json.dumps(params or {}).encode()
            headers["Content-Type"] = "application/json; charset=utf-8"
            req = urllib.request.Request(SLACK_API + method, data=data, headers=headers, method="POST")
        else:
            query = urllib.parse.urlencode(params or {})
            req = urllib.request.Request(f"{SLACK_API}{method}?{query}", headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                body = json.loads(resp.read().decode())
        except (urllib.error.URLError, TimeoutError, ValueError) as exc:
            raise RuntimeError(f"Slack {method} failed: {type(exc).__name__}") from None
        if not body.get("ok"):
            raise RuntimeError(f"Slack {method} error: {body.get('error', 'unknown')}")
        return body
    return call


def escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def is_ping(message: dict[str, Any], bot_user: str, bot_id: str | None = None) -> bool:
    if message.get("subtype") not in PING_SUBTYPES:
        return False
    if message.get("user") == bot_user or (bot_id and message.get("bot_id") == bot_id):
        return False
    text = str(message.get("text") or "")
    return f"<@{bot_user}" in text or bool(PREFIX.match(text))


def parse_command(text: str, bot_user: str) -> str:
    """Return 'status', 'claims', 'run' or 'help'."""
    t = re.sub(rf"<@{re.escape(bot_user)}(\|[^>]*)?>", " ", text)
    t = PREFIX.sub(" ", t).lower()
    t = re.sub(r"[^a-z0-9 ]+", " ", t).strip()
    if not t:
        return "status"
    if "claim" in t:
        return "claims"
    if re.search(r"\b(run|runs|outcome|latest|last)\b", t):
        return "run"
    if re.search(r"\b(status|awaiting|open|handoffs?|queue|backlog|blocked|pending)\b", t):
        return "status"
    return "help"


def has_bot_reply(replies: list[dict[str, Any]], bot_user: str, bot_id: str | None, ping_ts: str) -> bool:
    return any(r.get("ts") != ping_ts and (r.get("user") == bot_user or (bot_id and r.get("bot_id") == bot_id))
               for r in replies)


def _gh_json(endpoint: str) -> Any:
    out = subprocess.run(["gh", "api", endpoint], capture_output=True, text=True, timeout=60, check=True)
    return json.loads(out.stdout)


def fetch_handoffs(repo: str) -> list[dict[str, Any]]:
    """Open TEAMCHAT-TRIAGE handoffs with their state (existing state_for_task rule)."""
    from triage_agent import github_intake as gi  # reads GITHUB_REPOSITORY at import
    issues = gi.pages(f"repos/{repo}/issues?state=open&labels=triage-agent-task&per_page=100")
    found = []
    for issue in issues:
        if issue.get("pull_request"):
            continue
        state, actor = gi.state_for_task(issue)
        match = gi.MARKER_LINE.search(str(issue.get("body") or ""))
        found.append({"number": issue["number"], "title": str(issue.get("title") or ""),
                      "url": issue.get("html_url") or f"https://github.com/{repo}/issues/{issue['number']}",
                      "task_id": f"TEAMCHAT-TRIAGE-{match.group(1)}" if match else f"#{issue['number']}",
                      "state": state, "actor": actor})
    return found


def fetch_last_run(repo: str) -> dict[str, Any] | None:
    data = _gh_json(f"repos/{repo}/actions/workflows/triage-agent-live.yml/runs?per_page=1")
    runs = data.get("workflow_runs") or []
    return runs[0] if runs else None


def _line(item: dict[str, Any]) -> str:
    who = f" by *{escape(str(item['actor']))}*" if item.get("actor") else ""
    return f"• <{item['url']}|{escape(item['task_id'])}> {escape(item['title'][:80])}{who}"


def _run_line(run: dict[str, Any] | None) -> str:
    if not run:
        return "Latest triage run: none found."
    outcome = run.get("conclusion") or run.get("status") or "unknown"
    return (f"Latest triage run: *{escape(str(outcome))}* ({escape(str(run.get('event', '?')))}, "
            f"started {escape(str(run.get('run_started_at') or run.get('created_at') or '?'))}) "
            f"<{run.get('html_url', '')}|run #{run.get('run_number', '?')}>")


def render(command: str, handoffs: list[dict[str, Any]], run: dict[str, Any] | None) -> str:
    if command == "help":
        return HELP
    if command == "run":
        return _run_line(run)
    wanted = STATE_ORDER[1:2] if command == "claims" else STATE_ORDER
    lines = [f"*Teamchat triage* — {len(handoffs)} open handoff(s)"]
    for state, label in wanted:
        items = [h for h in handoffs if h["state"] == state]
        if command == "claims" and not items:
            lines.append("Nothing is claimed right now.")
        if not items:
            continue
        lines.append(f"*{label}* ({len(items)})")
        lines += [_line(i) for i in items[:MAX_LIST]]
        if len(items) > MAX_LIST:
            lines.append(f"…and {len(items) - MAX_LIST} more")
    if command == "status":
        lines.append(_run_line(run))
    return "\n".join(lines)


def answer_pings(api: Api, channel: str, repo: str, post: bool = True, now: datetime | None = None,
                 load_handoffs: Callable[[str], list[dict[str, Any]]] = fetch_handoffs,
                 load_run: Callable[[str], dict[str, Any] | None] = fetch_last_run) -> list[dict[str, Any]]:
    """Answer each unanswered ping once. Returns a record per ping (for logs/tests)."""
    now = now or datetime.now(timezone.utc)
    who = api("auth.test", {})
    bot_user, bot_id = who["user_id"], who.get("bot_id")
    history = api("conversations.history", {
        "channel": channel, "limit": 100, "oldest": f"{(now - WINDOW).timestamp():.6f}"})
    pings = [m for m in reversed(history.get("messages", [])) if is_ping(m, bot_user, bot_id)]
    results: list[dict[str, Any]] = []
    cache: dict[str, Any] = {}
    for message in pings:
        if len([r for r in results if r["action"] in {"answered", "would_answer"}]) >= MAX_PINGS:
            break
        ts = message["ts"]
        replies = api("conversations.replies", {"channel": channel, "ts": ts, "limit": 100}).get("messages", [])
        if has_bot_reply(replies, bot_user, bot_id, ts):
            results.append({"ts": ts, "action": "already_answered"})
            continue
        command = parse_command(str(message.get("text") or ""), bot_user)
        if command in {"status", "claims"} and "handoffs" not in cache:
            cache["handoffs"] = load_handoffs(repo)
        if command in {"status", "run"} and "run" not in cache:
            cache["run"] = load_run(repo)
        text = render(command, cache.get("handoffs", []), cache.get("run"))
        if post:
            api("chat.postMessage", {"channel": channel, "thread_ts": ts, "text": text,
                                     "unfurl_links": False, "unfurl_media": False}, post=True)
        results.append({"ts": ts, "command": command, "action": "answered" if post else "would_answer", "text": text})
    return results


def main() -> int:
    token = os.environ.get("SLACK_BOT_TOKEN", "").strip()
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    if not token:
        print("SLACK_BOT_TOKEN is not set; nothing to do.")
        return 0
    if "/" not in repo:
        print("GITHUB_REPOSITORY must be owner/repo", file=sys.stderr)
        return 2
    dry = os.environ.get("TRIAGE_DRY_RUN", "").strip().lower() in {"1", "true", "yes", "on"} or "--dry-run" in sys.argv
    channel = os.environ.get("SLACK_CHANNEL_ID", DEFAULT_CHANNEL)
    try:
        results = answer_pings(slack_api(token), channel, repo, post=not dry)
    except (RuntimeError, subprocess.SubprocessError) as exc:
        print(f"triage slack agent failed: {exc}", file=sys.stderr)
        return 1
    for r in results:
        print(f"ping {r['ts']}: {r['action']}" + (f" ({r['command']})" if "command" in r else ""))
    print(f"pings seen: {len(results)}{' (dry run, nothing posted)' if dry else ''}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
