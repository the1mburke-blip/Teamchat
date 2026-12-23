import contextlib
import io
import unittest
from datetime import datetime, timezone
from unittest import mock

from triage_agent import slack_agent

BOT = "UBOT"
NOW = datetime(2026, 12, 10, 20, 0, tzinfo=timezone.utc)


def handoff(n, state, actor=None, title="Fix <it>"):
    return {"number": n, "title": title, "url": f"https://github.com/o/r/issues/{n}",
            "task_id": f"TEAMCHAT-TRIAGE-{n}", "state": state, "actor": actor}


RUN = {"conclusion": "success", "event": "schedule", "run_started_at": "2026-12-10T16:07:00Z",
       "run_number": 69, "html_url": "https://github.com/o/r/actions/runs/1"}


class FakeSlack:
    def __init__(self, messages, replies=None):
        self.messages, self.replies, self.posts = messages, replies or {}, []

    def __call__(self, method, params=None, post=False):
        if method == "auth.test":
            return {"ok": True, "user_id": BOT, "bot_id": "BBOT"}
        if method == "conversations.history":
            return {"ok": True, "messages": self.messages}
        if method == "conversations.replies":
            return {"ok": True, "messages": self.replies.get(params["ts"], [{"ts": params["ts"]}])}
        if method == "chat.postMessage":
            self.posts.append(params)
            return {"ok": True}
        raise AssertionError(method)


def run_agent(slack, post=True, handoffs=None, run=RUN, ask_gemini=lambda q, c: None):
    return slack_agent.answer_pings(slack, "C1", "o/r", post=post, now=NOW,
                                    load_handoffs=lambda repo: handoffs or [],
                                    load_run=lambda repo: run,
                                    ask_gemini=ask_gemini, wait_route=lambda repo: "absent")


class PingDetectionTests(unittest.TestCase):
    def test_mention_and_prefix_are_pings(self):
        self.assertTrue(slack_agent.is_ping({"text": f"<@{BOT}> status"}, BOT))
        self.assertTrue(slack_agent.is_ping({"text": "Triage: status"}, BOT))
        self.assertTrue(slack_agent.is_ping({"text": "  triage, what is open?", "subtype": "bot_message"}, BOT))

    def test_other_messages_own_posts_and_edits_are_not(self):
        self.assertFalse(slack_agent.is_ping({"text": "triage is slow today"}, BOT))
        self.assertFalse(slack_agent.is_ping({"text": "triage: status", "user": BOT}, BOT))
        self.assertFalse(slack_agent.is_ping({"text": "triage: status", "bot_id": "BBOT"}, BOT, "BBOT"))
        self.assertFalse(slack_agent.is_ping({"text": "triage: status", "subtype": "message_changed"}, BOT))
        self.assertFalse(slack_agent.is_ping({"text": "no ping here"}, BOT))

    def test_parse_command(self):
        p = slack_agent.parse_command
        self.assertEqual(p(f"<@{BOT}>", BOT), "status")
        self.assertEqual(p("triage: status", BOT), "status")
        self.assertEqual(p("triage: claims", BOT), "claims")
        self.assertEqual(p("triage: who claimed what?", BOT), "ask")
        self.assertEqual(p("triage: how many code issues remain open?", BOT), "ask")
        self.assertEqual(p(f"<@{BOT}> last run?", BOT), "run")
        self.assertEqual(p("triage: help", BOT), "help")
        self.assertEqual(p("triage: what should happen next?", BOT), "ask")


class RenderTests(unittest.TestCase):
    def test_status_groups_states_and_escapes(self):
        text = slack_agent.render("status", [
            handoff(1, "AWAITING_AGENT_CLAIM"), handoff(2, "AGENT_CLAIMED", "the1mburke-blip")], RUN)
        self.assertIn("2 open handoff(s)", text)
        self.assertIn("*Awaiting claim* (1)", text)
        self.assertIn("*Claimed* (1)", text)
        self.assertIn("by *the1mburke-blip*", text)
        self.assertIn("Fix &lt;it&gt;", text)
        self.assertIn("Latest triage run: *success*", text)

    def test_claims_only_and_empty(self):
        self.assertIn("Nothing is claimed", slack_agent.render("claims", [handoff(1, "AWAITING_AGENT_CLAIM")], RUN))
        self.assertNotIn("Awaiting claim", slack_agent.render("claims", [handoff(1, "AWAITING_AGENT_CLAIM")], RUN))

    def test_long_lists_are_capped_and_run_missing(self):
        many = [handoff(i, "AWAITING_AGENT_CLAIM") for i in range(1, 14)]
        text = slack_agent.render("status", many, None)
        self.assertIn("…and 8 more", text)
        self.assertIn("none found", text)


class AnswerTests(unittest.TestCase):
    def test_answers_ping_in_thread_once(self):
        slack = FakeSlack([{"ts": "1.1", "text": "triage: status", "user": "UMUSE"}])
        results = run_agent(slack, handoffs=[handoff(1, "AWAITING_AGENT_CLAIM")])
        self.assertEqual([r["action"] for r in results], ["answered"])
        self.assertEqual(slack.posts[0]["thread_ts"], "1.1")
        self.assertIn("TEAMCHAT-TRIAGE-1", slack.posts[0]["text"])

    def test_already_answered_ping_is_skipped(self):
        slack = FakeSlack([{"ts": "1.1", "text": "triage: status"}],
                          {"1.1": [{"ts": "1.1"}, {"ts": "1.2", "user": BOT}]})
        self.assertEqual(run_agent(slack)[0]["action"], "already_answered")
        self.assertEqual(slack.posts, [])

    def test_dry_run_posts_nothing(self):
        slack = FakeSlack([{"ts": "1.1", "text": f"<@{BOT}> last run"}])
        results = run_agent(slack, post=False)
        self.assertEqual(results[0]["action"], "would_answer")
        self.assertIn("run #69", results[0]["text"])
        self.assertEqual(slack.posts, [])

    def test_non_pings_and_own_messages_are_ignored(self):
        slack = FakeSlack([{"ts": "1.1", "text": "hello"}, {"ts": "1.2", "text": "triage: status", "user": BOT}])
        self.assertEqual(run_agent(slack), [])

    def test_per_run_cap(self):
        slack = FakeSlack([{"ts": f"1.{i}", "text": "triage: help"} for i in range(8)])
        self.assertEqual(len(run_agent(slack)), slack_agent.MAX_PINGS)

    def test_missing_token_is_a_noop(self):
        import os
        old = os.environ.pop("SLACK_BOT_TOKEN", None)
        try:
            self.assertEqual(slack_agent.main(), 0)
        finally:
            if old is not None:
                os.environ["SLACK_BOT_TOKEN"] = old

    def _main_with(self, auth_error):
        calls = []

        def api(method, params=None, post=False):
            calls.append(method)
            if method == "auth.test" and auth_error:
                raise RuntimeError(auth_error)
            if method == "conversations.list":
                return {"ok": True, "channels": []}
            return FakeSlack([])(method, params, post)

        env = {"SLACK_BOT_TOKEN": "test", "GITHUB_REPOSITORY": "o/r", "TRIAGE_DRY_RUN": "1"}
        with mock.patch.dict("os.environ", env), \
                mock.patch.object(slack_agent, "slack_api", lambda token: api), \
                contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()):
            return slack_agent.main(), calls, out.getvalue()

    def test_rejected_token_fails_the_run(self):
        for code in slack_agent.DEAD_TOKEN_ERRORS:
            with self.subTest(code):
                rc, calls, out = self._main_with(f"Slack auth.test error: {code}")
                self.assertEqual(rc, 1)
                self.assertEqual(calls, ["auth.test"])
                self.assertIn(f"::{code}.", out)

    def test_working_token_and_transient_error_do_not_fail_the_run(self):
        self.assertEqual(self._main_with(None)[0], 0)
        self.assertEqual(self._main_with("Slack auth.test failed: URLError")[0], 0)


if __name__ == "__main__":
    unittest.main()


class GeminiAskTests(unittest.TestCase):
    def test_reasoning_ping_uses_gemini_answer_escaped(self):
        slack = FakeSlack([{"ts": "1.1", "text": "triage: what should happen next?"}])
        seen = {}
        def ask(question, context):
            seen["q"], seen["c"] = question, context
            return "Two handoffs await claim <@channel>."
        results = run_agent(slack, handoffs=[handoff(1, "AWAITING_AGENT_CLAIM")], ask_gemini=ask)
        self.assertEqual(results[0]["command"], "ask")
        self.assertIn("what should happen next?", seen["q"])
        self.assertIn("TEAMCHAT-TRIAGE-1", seen["c"])
        self.assertIn("&lt;@channel&gt;", slack.posts[0]["text"])

    def test_ask_context_carries_chair_priority_scope(self):
        item = handoff(7, "AWAITING_AGENT_CLAIM")
        item.update({"chair": "GROK", "priority": "P1", "scope": "fix router",
                     "labels": ["agent-grok"], "created_at": "2026-12-01T00:00:00Z"})
        context = slack_agent.build_ask_context([item], RUN)
        self.assertIn("chair=GROK", context)
        self.assertIn("P1", context)
        self.assertIn("fix router", context)
        self.assertIn("#7", context)

    def test_gemini_failure_is_reported_not_canned(self):
        slack = FakeSlack([{"ts": "1.1", "text": "triage: what should happen next?"}])
        run_agent(slack, ask_gemini=lambda q, c: None)
        self.assertIn("reasoning failed", slack.posts[0]["text"])

    def test_keyword_pings_never_call_gemini(self):
        slack = FakeSlack([{"ts": "1.1", "text": "triage: status"}])
        def boom(q, c):
            raise AssertionError("gemini must not be called for keyword pings")
        results = run_agent(slack, ask_gemini=boom)
        self.assertEqual(results[0]["action"], "answered")

    def test_answer_question_without_key_returns_none(self):
        import os
        from triage_agent import gemini_route
        old = os.environ.pop("GEMINI_API_KEY", None)
        try:
            self.assertIsNone(gemini_route.answer_question("why?", "state"))
        finally:
            if old is not None:
                os.environ["GEMINI_API_KEY"] = old


class WaitForRouteTests(unittest.TestCase):
    def test_blocks_until_route_completes(self):
        calls = []
        states = [{"jobs": [{"name": "route", "status": "in_progress"},
                             {"name": "slack", "status": "in_progress"}]},
                  {"jobs": [{"name": "route", "status": "completed", "conclusion": "success"}]}]
        orig = slack_agent._gh_json
        slack_agent._gh_json = lambda path: states.pop(0)
        try:
            out = slack_agent.wait_for_route_job("o/r", run_id="42", poll_seconds=1,
                                                 sleep=lambda sec: calls.append(sec))
        finally:
            slack_agent._gh_json = orig
        self.assertEqual(out, "success")
        self.assertEqual(calls, [1])

    def test_absent_when_slack_only(self):
        orig = slack_agent._gh_json
        slack_agent._gh_json = lambda path: {"jobs": [{"name": "slack", "status": "in_progress"}]}
        try:
            self.assertEqual(slack_agent.wait_for_route_job("o/r", run_id="42"), "absent")
        finally:
            slack_agent._gh_json = orig
        self.assertEqual(slack_agent.wait_for_route_job("o/r", run_id=""), "absent")


class ThreadPingTests(unittest.TestCase):
    def test_ping_inside_thread_is_answered_in_thread(self):
        parent = {"ts": "100.0", "user": "U1", "text": "triage: status", "reply_count": 2}
        replies = [parent,
                   {"ts": "101.0", "user": BOT, "bot_id": "BBOT", "text": "old answer"},
                   {"ts": "102.0", "user": "U1", "text": "Triage: how many code issues open?"}]
        slack = FakeSlack([parent], replies={"100.0": replies})
        results = run_agent(slack, handoffs=[])
        answered = [r for r in results if r["action"] == "answered"]
        self.assertEqual([r["ts"] for r in answered], ["102.0"])
        self.assertEqual(slack.posts[0]["thread_ts"], "100.0")
