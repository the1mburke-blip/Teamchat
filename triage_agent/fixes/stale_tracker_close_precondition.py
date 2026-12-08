"""Recorded fix PRECONDITION for recipe stale-compliance-tracker.

Read-only. The runner executes this before it writes an attempt marker.

Exit 75 when the issue is a compliance tracker whose task is still open.
The runner treats 75 as not applicable yet: no attempt marker, no FAILED
comment, and a later run retries. 75 is triage_agent.github_intake
NOT_APPLICABLE_EXIT; this file does not import the runner.

Exit 0 when the tracker is provably stale (tracked task closed as completed).

Exit 1 for every other mismatch. The runner records that once as FAILED.
"""
from __future__ import annotations

import os
import sys

import stale_tracker_close as action  # same directory; run as `python3 triage_agent/fixes/...`

# Must match triage_agent.github_intake.NOT_APPLICABLE_EXIT.
NOT_APPLICABLE_EXIT = 75


def main(get=action.gh_get, get_pages=action.gh_get_pages, env=os.environ) -> int:
    repo = env["GITHUB_REPOSITORY"]
    number = int(env["TRIAGE_ISSUE_NUMBER"])
    source = get(f"repos/{repo}/issues/{number}")
    verdict, tracked_number, reason = action.classify(source, lambda n: get(f"repos/{repo}/issues/{n}"))
    if verdict == "not_yet":
        print(f"NOT APPLICABLE to #{number}: {reason}. Nothing changed.")
        return NOT_APPLICABLE_EXIT
    if verdict == "applicable":
        print(f"APPLICABLE to #{number}: tracked task #{tracked_number} is closed as completed.")
        return 0
    print(f"NOT APPLICABLE to #{number}: {reason}. Nothing changed.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
