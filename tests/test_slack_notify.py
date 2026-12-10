import unittest

from triage_agent import slack_notify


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


if __name__ == "__main__":
    unittest.main()
