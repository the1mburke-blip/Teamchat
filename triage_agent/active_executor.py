"""Write a truthful resolution/handoff report from the intake runner's readbacks.

The intake runner creates and independently reads back generic ANY AGENT task issues.
This stage must not invent an executor, call an external model, or apply an unreviewed patch.
"""
from __future__ import annotations
import json
from pathlib import Path


def main() -> None:
    source = Path("triage-report.json")
    if not source.is_file():
        raise RuntimeError("triage-report.json is missing; refusing to publish an empty report")
    triage = json.loads(source.read_text(encoding="utf-8"))
    records = triage.get("records")
    if not isinstance(records, list):
        raise RuntimeError("triage-report.json has no records array")
    queued = [r for r in records if r.get("status") == "QUEUED_FOR_NEXT_RUN"]
    created = int(triage.get("new_handoffs_created", 0))
    eligible = int(triage.get("eligible_issues_without_existing_handoff", 0))
    if queued:
        status = "PARTIAL"
    elif created or any(r.get("status") == "AWAITING_AGENT_CLAIM" for r in records):
        status = "HANDOFFS_RECORDED"
    else:
        status = "NO_NEW_HANDOFFS"
    report = {
        "status": status,
        "repository": triage.get("repository"),
        "open_issues_found": int(triage.get("open_issues_found", 0)),
        "eligible_issues_without_existing_handoff": eligible,
        "new_handoffs_created": created,
        "queued_for_next_run": len(queued),
        "resolution_claimed": False,
        "source_issues_closed": 0,
        "agent_route": "ANY AVAILABLE EXECUTOR (agent-any)",
        "completion_rule": "A handoff is not agent acceptance or issue resolution; source issues remain open until an agent completes and verifies the work.",
        "records": records,
    }
    Path("active-resolution-report.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2, sort_keys=True))
    if queued:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
