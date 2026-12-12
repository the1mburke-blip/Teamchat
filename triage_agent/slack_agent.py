"""Triage as a Slack agent (NOT-74, v1): answer pings in #agent-operations.

Run every 5 minutes by the slack job in .github/workflows/triage.yml. One run:
  1. reads the last WINDOW of top-level messages in the channel;
  2. picks pings addressed to triage: an @-mention of the Teamchat Triage bot
     or a message starting with `triage:` / `triage,` (case-insensitive);
  3. skips a ping that already has a reply from the bot (once-only, checked
     in Slack itself, so there is no state file);
  4. answers in a thread under the ping, read-only, live from GitHub:
     handoffs by state (existing state_for_task rule) and the latest run of
     triage.yml. Non-keyword reasoning pings may be answered by the
     existing Gemini step from that state, with the canned help reply as
     deterministic fallback when the key, call, or JSON fails.

Out of scope for v1: starting runs, claiming, pings inside threads, any write
to GitHub. SLACK_BOT_TOKEN is read from the environment and never printed;
without it the run exits 0 and does nothing.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import time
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
HELP = "I answer: `triage: status`, `triage: claims`, `triage: last run`, or a question about the queue. I only read GitHub; I do not start runs or claim tasks."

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
    """Exact commands only get canned replies; everything else is a
    question for Gemini reasoning. No keyword triggers gating reasoning."""
    t = re.sub(rf"<@{re.escape(bot_user)}(\|[^>]*)?>", " ", text)
    t = PREFIX.sub(" ", t).lower()
    t = re.sub(r"[^a-z0-9 ]+", " ", t).strip()
    t = re.sub(r"\s+", " ", t)
    if t in {"", "status"}:
        return "status"
    if t in {"claims", "claimed"}:
        return "claims"
    if t in {"run", "last run", "latest run"}:
        return "run"
    if t in {"help", "commands"}:
        return "help"
    return "ask"


def question_text(text: str, bot_user: str) -> str:
    """The ping text with the mention/prefix stripped, for the Gemini step."""
    t = re.sub(rf"<@{re.escape(bot_user)}(\|[^>]*)?>", " ", text)
    return PREFIX.sub(" ", t).strip()


LAST_GEMINI_ERROR = ""


def gemini_answer(question: str, context: str) -> str | None:
    """Lazy import so keyword replies never depend on the Gemini runtime."""
    global LAST_GEMINI_ERROR
    try:
        from triage_agent import gemini_route
        answer = gemini_route.answer_question(question, context)
        LAST_GEMINI_ERROR = "" if answer else "answer_question returned None (missing key, no candidates, failed call, or empty/invalid answer)"
        return answer
    except Exception as exc:
        LAST_GEMINI_ERROR = f"{type(exc).__name__}: {exc}"
        print(f"gemini_answer failed: {LAST_GEMINI_ERROR}", file=sys.stderr)
        return None


def has_bot_reply(replies: list[dict[str, Any]], bot_user: str, bot_id: str | None, ping_ts: str) -> bool:
    return any(str(r.get("ts", "")) > ping_ts and (r.get("user") == bot_user or (bot_id and r.get("bot_id") == bot_id))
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
        body = str(issue.get("body") or "")
        match = gi.MARKER_LINE.search(body)
        chair = re.search(r"(?m)^\[TO\]\s*\[([A-Z0-9_ -]+)\]", body)
        priority = re.search(r"(?m)^\[PRIORITY\]\s*(\S+)", body)
        scope = re.search(r"(?m)^\[SCOPE\]\s*(.+)$", body)
        found.append({"number": issue["number"], "title": str(issue.get("title") or ""),
                      "url": issue.get("html_url") or f"https://github.com/{repo}/issues/{issue['number']}",
                      "task_id": f"TEAMCHAT-TRIAGE-{match.group(1)}" if match else f"#{issue['number']}",
                      "state": state, "actor": actor,
                      "chair": chair.group(1).strip() if chair else "unassigned",
                      "priority": priority.group(1) if priority else "?",
                      "scope": scope.group(1).strip()[:200] if scope else "",
                      "labels": sorted(gi.label_set(issue)),
                      "created_at": issue.get("created_at") or "",
                      "updated_at": issue.get("updated_at") or ""})
    return found


def fetch_last_run(repo: str) -> dict[str, Any] | None:
    data = _gh_json(f"repos/{repo}/actions/workflows/triage.yml/runs?per_page=1")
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


def wait_for_route_job(repo: str, run_id: str | None = None,
                       timeout_seconds: int = 1500, poll_seconds: int = 20,
                       sleep: Callable[[float], None] = time.sleep) -> str:
    """Block until this run's route job completes, so slack never answers
    from pre-route state. Jobs run in parallel; without this the slack job
    finishes in seconds while route is still working. Returns route
    conclusion, 'skipped'/'absent' when route is not in this run (slack-only
    schedule/dispatch), or 'timeout'. Never raises: on API failure return
    'unknown' and let the caller answer from latest available report."""
    run_id = os.environ.get("GITHUB_RUN_ID", "") if run_id is None else run_id
    if not run_id:
        return "absent"
    waited = 0
    while True:
        try:
            data = _gh_json(f"repos/{repo}/actions/runs/{run_id}/jobs?per_page=20")
        except Exception:
            return "unknown"
        jobs = data.get("jobs") or []
        route = next((j for j in jobs if str(j.get("name", "")).strip().lower() == "route"), None)
        if route is None:
            return "absent"
        if route.get("status") == "completed":
            return str(route.get("conclusion") or "completed")
        if waited >= timeout_seconds:
            return "timeout"
        sleep(poll_seconds)
        waited += poll_seconds


def fetch_latest_report(repo: str) -> dict[str, Any] | None:
    """Latest route-half report artifact (triage-report.json), or None.

    This is the shared report: route twin writes it, reasoning twin reads
    it. Slack job has actions:read, so no workflow change is needed."""
    import io
    import zipfile
    try:
        data = _gh_json(f"repos/{repo}/actions/artifacts?per_page=20")
        arts = [a for a in data.get("artifacts", [])
                if str(a.get("name", "")).startswith("training-led-triage-")
                and not a.get("expired")]
        run_id = os.environ.get("GITHUB_RUN_ID", "")
        if run_id:
            arts.sort(key=lambda a: str((a.get("workflow_run") or {}).get("id")) != run_id)
        if not arts:
            return None
        out = subprocess.run(
            ["gh", "api", f"repos/{repo}/actions/artifacts/{arts[0]['id']}/zip"],
            capture_output=True, timeout=60, check=True).stdout
        with zipfile.ZipFile(io.BytesIO(out)) as zf:
            return json.loads(zf.read("triage-report.json").decode("utf-8"))
    except Exception:
        return None


def report_lines(report: dict[str, Any] | None, limit: int | None = None) -> list[str]:
    if not report:
        return ["Route report: none available yet."]
    lines = [f"Route report: generated={report.get('generated_at') or report.get('timestamp') or '?'} "
             f"dry_run={report.get('dry_run')} records={len(report.get('records', []))}",
             "Route records (source | task | status | delegated_to | priority | scope | reason):"]
    for r in report.get("records", [])[:limit] if limit else report.get("records", []):
        route = r.get("route") or {}
        lines.append(
            f"#{r.get('source_issue')} | #{r.get('task_issue')} | {r.get('status')} | "
            f"{r.get('delegated_to') or route.get('to') or 'unassigned'} | "
            f"{route.get('priority') or '?'} | {str(route.get('scope') or '')[:120]} | "
            f"{str(route.get('reason') or r.get('blocker') or '')[:160]}")
    return lines


def build_ask_context(handoffs: list[dict[str, Any]], run: dict[str, Any] | None,
                      report: dict[str, Any] | None = None,
                      limit: int | None = None) -> str:
    """Rich report context for Gemini reasoning: the same issue data the
    route half sees (chair, priority, scope, labels, age), not just counts.
    Awaiting-claim handoffs first, then claimed, then blocked."""
    order = {"AWAITING_AGENT_CLAIM": 0, "AGENT_CLAIMED": 1, "BLOCKED": 2}
    ranked = sorted(handoffs, key=lambda h: (order.get(h.get("state"), 3),
                                             str(h.get("priority") or "?"),
                                             str(h.get("created_at") or "")))
    counts: dict[str, int] = {}
    for h in handoffs:
        counts[h.get("state", "?")] = counts.get(h.get("state", "?"), 0) + 1
    lines = [f"Open handoffs: {len(handoffs)}; by state: {counts}",
             _run_line(run).replace("*", ""),
             "Handoffs (task | issue | state | assigned chair | priority | created | labels | title | scope):"]
    for h in ranked[:limit] if limit else ranked:
        lines.append(
            f"{h.get('task_id')} | #{h.get('number')} | {h.get('state')} | "
            f"chair={h.get('chair') or 'unassigned'} | {h.get('priority') or '?'} | "
            f"{h.get('created_at') or '?'} | {','.join(h.get('labels') or [])} | "
            f"{str(h.get('title') or '')[:120]} | {str(h.get('scope') or '')[:160]}")
    if limit and len(ranked) > limit:
        lines.append(f"...and {len(ranked) - limit} more handoffs not listed")
    lines += report_lines(report, limit)
    return "\n".join(lines)


def answer_pings(api: Api, channel: str, repo: str, post: bool = True, now: datetime | None = None,
                 load_handoffs: Callable[[str], list[dict[str, Any]]] = fetch_handoffs,
                 load_run: Callable[[str], dict[str, Any] | None] = fetch_last_run,
                 load_report: Callable[[str], dict[str, Any] | None] = fetch_latest_report,
                 ask_gemini: Callable[[str, str], str | None] = gemini_answer,
                 wait_route: Callable[[str], str] = wait_for_route_job) -> list[dict[str, Any]]:
    """Answer each unanswered ping once. Returns a record per ping (for logs/tests)."""
    now = now or datetime.now(timezone.utc)
    who = api("auth.test", {})
    bot_user, bot_id = who["user_id"], who.get("bot_id")
    history = api("conversations.history", {
        "channel": channel, "limit": 100, "oldest": f"{(now - WINDOW).timestamp():.6f}"})
    # Pings count top-level and inside threads (Michael asked in-thread
    # 16:45Z and got silence). Each ping carries its thread parent ts.
    pings: list[tuple[dict[str, Any], str]] = []
    thread_replies: dict[str, list[dict[str, Any]]] = {}
    for m in reversed(history.get("messages", [])):
        if is_ping(m, bot_user, bot_id):
            pings.append((m, m["ts"]))
        if m.get("reply_count"):
            replies = api("conversations.replies",
                          {"channel": channel, "ts": m["ts"], "limit": 100}).get("messages", [])
            thread_replies[m["ts"]] = replies
            for r in replies:
                if r.get("ts") != m["ts"] and is_ping(r, bot_user, bot_id):
                    pings.append((r, m["ts"]))
    pings.sort(key=lambda item: str(item[0].get("ts", "")))
    results: list[dict[str, Any]] = []
    cache: dict[str, Any] = {}
    if pings:
        cache["route_wait"] = wait_route(repo)  # route half first, then answer
    for message, thread_ts in pings:
        if len([r for r in results if r["action"] in {"answered", "would_answer"}]) >= MAX_PINGS:
            break
        ts = message["ts"]
        replies = thread_replies.get(thread_ts) or api(
            "conversations.replies", {"channel": channel, "ts": thread_ts, "limit": 100}).get("messages", [])
        if has_bot_reply(replies, bot_user, bot_id, ts):
            results.append({"ts": ts, "action": "already_answered"})
            continue
        command = parse_command(str(message.get("text") or ""), bot_user)
        if command in {"status", "claims", "ask"} and "handoffs" not in cache:
            cache["handoffs"] = load_handoffs(repo)
        if command in {"status", "run", "ask"} and "run" not in cache:
            cache["run"] = load_run(repo)
        if command == "ask":
            if "report" not in cache:
                cache["report"] = load_report(repo)
            context = build_ask_context(cache.get("handoffs", []), cache.get("run"),
                                        cache.get("report"))
            answer = ask_gemini(question_text(str(message.get("text") or ""), bot_user), context)
            text = f"*Teamchat triage* — {escape(answer)}" if answer else "*Teamchat triage* — reasoning failed: Gemini returned no answer. Question not answered, not a canned reply."
        else:
            text = render(command, cache.get("handoffs", []), cache.get("run"))
        if post:
            api("chat.postMessage", {"channel": channel, "thread_ts": thread_ts, "text": text,
                                     "unfurl_links": False, "unfurl_media": False}, post=True)
        results.append({"ts": ts, "command": command, "action": "answered" if post else "would_answer", "text": text})
    return results



UI_QUESTION_LABEL = "triage-question"
UI_ANSWER_MARKER = "[TRIAGE-ANSWER]"


def _gh_write(endpoint: str, method: str, fields: dict[str, str]) -> Any:
    args = ["gh", "api", "-X", method, endpoint]
    for k, v in fields.items():
        args += ["-f", f"{k}={v}"]
    out = subprocess.run(args, capture_output=True, text=True, timeout=60, check=True)
    return json.loads(out.stdout) if out.stdout.strip() else {}


def answer_ui_questions(repo: str, post: bool = True, api: Api | None = None, channel: str = DEFAULT_CHANNEL,
                        load_handoffs: Callable[[str], list[dict[str, Any]]] = fetch_handoffs,
                        load_run: Callable[[str], dict[str, Any] | None] = fetch_last_run,
                        load_report: Callable[[str], dict[str, Any] | None] = fetch_latest_report,
                        ask_gemini: Callable[[str, str], str | None] = gemini_answer) -> list[dict[str, Any]]:
    """Answer Triage UI questions filed as GitHub issues labelled
    triage-question. The hybrid does the work on GitHub; the static page
    polls the issue comments and shows the answer. Once-only via marker."""
    issues = _gh_json(f"repos/{repo}/issues?state=open&labels={UI_QUESTION_LABEL}&per_page=20")
    results: list[dict[str, Any]] = []
    context: str | None = None
    for issue in issues:
        if issue.get("pull_request"):
            continue
        number = issue["number"]
        comments = _gh_json(f"repos/{repo}/issues/{number}/comments?per_page=20")
        if any(UI_ANSWER_MARKER in str(c.get("body") or "") and "Gemini reasoning failed" not in str(c.get("body") or "") for c in comments):
            results.append({"issue": number, "action": "already_answered"})
            continue
        if context is None:
            context = build_ask_context(load_handoffs(repo), load_run(repo), load_report(repo))
        question = str(issue.get("title") or "").replace("[TRIAGE-QUESTION]", "").strip()
        body_q = str(issue.get("body") or "").strip()
        if body_q:
            question = f"{question}\n{body_q}"
        answer = ask_gemini(question, context)
        if not answer:
            # Failure stays visible and retryable: no marker, no close.
            failure = LAST_GEMINI_ERROR or "Gemini reasoning returned no answer"
            if post:
                _gh_write(f"repos/{repo}/issues/{number}/comments", "POST",
                          {"body": f"[TRIAGE-FAILED] Exact failure: {failure}. Question stays open for the next run."})
                if api is not None:
                    api("chat.postMessage", {"channel": channel,
                        "text": f"*Teamchat triage* — UI question #{number} FAILED. Exact failure: {escape(failure)}",
                        "unfurl_links": False, "unfurl_media": False}, post=True)
            results.append({"issue": number, "action": "failed_open"})
            continue
        text = f"{UI_ANSWER_MARKER}\n{answer}"
        if post:
            _gh_write(f"repos/{repo}/issues/{number}/comments", "POST", {"body": text})
            _gh_write(f"repos/{repo}/issues/{number}", "PATCH", {"state": "closed"})
            if api is not None:
                api("chat.postMessage", {"channel": channel,
                    "text": f"*Teamchat triage* — UI question #{number}: {escape(answer)}",
                    "unfurl_links": False, "unfurl_media": False}, post=True)
        results.append({"issue": number, "action": "answered" if post else "would_answer", "text": text})
        if len(results) >= MAX_PINGS:
            break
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
        ui_results = answer_ui_questions(repo, post=not dry, api=slack_api(token), channel=channel)
        for r in ui_results:
            print(f"ui question #{r['issue']}: {r['action']}")
    except (RuntimeError, subprocess.SubprocessError) as exc:
        print(f"triage slack agent failed: {exc}", file=sys.stderr)
        return 1
    for r in results:
        print(f"ping {r['ts']}: {r['action']}" + (f" ({r['command']})" if "command" in r else ""))
    print(f"pings seen: {len(results)}{' (dry run, nothing posted)' if dry else ''}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
