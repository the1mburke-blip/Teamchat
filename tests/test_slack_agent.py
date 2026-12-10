import unittest
from datetime import datetime, timezone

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


def run_agent(slack, post=True, handoffs=None, run=RUN):
    return slack_agent.answer_pings(slack, "C1", "o/r", post=post, now=NOW,
                                    load_handoffs=lambda repo: handoffs or [],
                                    load_run=lambda repo: run)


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
        self.assertEqual(p("triage: who claimed what?", BOT), "claims")
        self.assertEqual(p(f"<@{BOT}> last run?", BOT), "run")
        self.assertEqual(p("triage: write me a poem", BOT), "help")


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


if __name__ == "__main__":
    unittest.main()
