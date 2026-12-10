import unittest
from datetime import datetime, timedelta, timezone

from triage_agent import slack_notify

NOW = datetime(2026, 12, 10, 20, 0, tzinfo=timezone.utc)


def comment(body, login="the1mburke-blip", age_hours=1, **kw):
    when = (NOW - timedelta(hours=age_hours)).isoformat()
    return {"body": body, "user": {"login": login}, "created_at": when, **kw}


CLAIM_BODY = "[STATUS] CLAIMED\n[ACTIVE_OWNER] CLAUDE\n[ACTOR_PRINCIPAL] the1mburke-blip\n"


def record(**kw):
    base = {"source_issue": 7, "task_issue": 99, "status": "AWAITING_AGENT_CLAIM",
            "readback_pass": True, "delegated_to": "CLAUDE"}
    base.update(kw)
    return base


class SlackNotifyTests(unittest.TestCase):
    def test_dry_run_and_non_created_are_ignored(self):
        self.assertIsNone(slack_notify.build_payload({"repository": "o/r", "dry_run": True, "records": [record()]}))
        report = {"repository": "o/r", "dry_run": False, "records": [
            record(status="ALREADY_ROUTED"), record(readback_pass=False), record(task_issue=None)]}
        self.assertIsNone(slack_notify.build_payload(report))

    def test_created_handoff_payload(self):
        report = {"repository": "o/r", "dry_run": False, "records": [record()]}
        payload = slack_notify.build_payload(report, {99: "Fix <thing> & more"})
        text = payload["blocks"][1]["text"]["text"]
        self.assertIn("https://github.com/o/r/issues/99", text)
        self.assertIn("TEAMCHAT-TRIAGE-7", text)
        self.assertIn("Fix &lt;thing&gt; &amp; more", text)

    def test_cap(self):
        records = [record(task_issue=100 + i) for i in range(12)]
        payload = slack_notify.build_payload({"repository": "o/r", "dry_run": False, "records": records})
        self.assertEqual(len(payload["blocks"]), 1 + slack_notify.MAX_ITEMS + 1)

    def test_claim_is_picked_with_owner_and_actor(self):
        claim = slack_notify.pick_claim([comment("hello"), comment(CLAIM_BODY)], NOW)
        self.assertEqual(claim, {"owner": "CLAUDE", "actor": "the1mburke-blip"})

    def test_claim_ignores_bot_unmatched_principal_and_none_owner(self):
        self.assertIsNone(slack_notify.pick_claim([comment(CLAIM_BODY, login="github-actions[bot]")], NOW))
        self.assertIsNone(slack_notify.pick_claim([comment(CLAIM_BODY.replace("the1mburke-blip", "someone"))], NOW))
        self.assertIsNone(slack_notify.pick_claim([comment(CLAIM_BODY.replace("CLAUDE", "NONE"))], NOW))
        self.assertIsNone(slack_notify.pick_claim([comment("[STATUS] PASS")], NOW))

    def test_claim_announced_once_and_not_when_stale(self):
        marked = [comment(CLAIM_BODY), comment(slack_notify.CLAIM_MARKER + "\nnotified")]
        self.assertIsNone(slack_notify.pick_claim(marked, NOW))
        self.assertIsNone(slack_notify.pick_claim([comment(CLAIM_BODY, age_hours=49)], NOW))
        self.assertIsNotNone(slack_notify.pick_claim([comment(CLAIM_BODY, age_hours=47)], NOW))

    def test_claims_to_notify_skips_dry_run_and_filters_fetch(self):
        claimed = record(status="AGENT_CLAIMED", task_issue=50, assigned_to="the1mburke-blip")
        other = record(status="AGENT_CLAIMED", task_issue=51)
        fetch = lambda repo, n: ({"owner": "GROK", "actor": "a", "title": "T", "chair": "GROK"} if n == 50 else None)
        self.assertEqual(slack_notify.claims_to_notify({"repository": "o/r", "dry_run": True, "records": [claimed]}, fetch), [])
        found = slack_notify.claims_to_notify({"repository": "o/r", "dry_run": False, "records": [claimed, other]}, fetch)
        self.assertEqual([c["task_issue"] for c in found], [50])

    def test_claim_payload(self):
        claim = {"task_issue": 50, "source_issue": 7, "title": "Fix <it>", "chair": "CLAUDE",
                 "owner": "CLAUDE", "actor": "the1mburke-blip"}
        payload = slack_notify.build_payload({"repository": "o/r", "dry_run": False, "records": []}, None, [claim])
        self.assertIn("1 claimed", payload["blocks"][0]["text"]["text"])
        text = payload["blocks"][1]["text"]["text"]
        self.assertIn("https://github.com/o/r/issues/50", text)
        self.assertIn("TEAMCHAT-TRIAGE-7", text)
        self.assertIn("AGENT_CLAIMED by *CLAUDE*", text)
        self.assertIn("Fix &lt;it&gt;", text)

    def test_handoffs_and_claims_together_and_nothing(self):
        report = {"repository": "o/r", "dry_run": False, "records": [record()]}
        claim = {"task_issue": 50, "source_issue": 7, "title": "T", "chair": "GROK", "owner": "GROK", "actor": "a"}
        payload = slack_notify.build_payload(report, {99: "New"}, [claim])
        self.assertIn("1 new handoff(s), 1 claimed", payload["blocks"][0]["text"]["text"])
        self.assertIsNone(slack_notify.build_payload({"repository": "o/r", "dry_run": False, "records": []}, None, []))


if __name__ == "__main__":
    unittest.main()
