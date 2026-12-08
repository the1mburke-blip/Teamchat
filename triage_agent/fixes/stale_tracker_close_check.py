"""Recorded fix CHECK for recipe stale-compliance-tracker.

Reads GitHub fresh and exits 0 only when the issue is still a provably stale
compliance tracker (its tracked task issue is closed as completed) AND the
action's evidence comment is present on it. Read-only.
"""
from __future__ import annotations

import os
import sys

import stale_tracker_close as action  # same directory; run as `python3 triage_agent/fixes/...`


def main(get=action.gh_get, get_pages=action.gh_get_pages, env=os.environ) -> int:
    repo = env["GITHUB_REPOSITORY"]
    number = int(env["TRIAGE_ISSUE_NUMBER"])
    source = get(f"repos/{repo}/issues/{number}")
    tracked_number, reason = action.evaluate(source, lambda n: get(f"repos/{repo}/issues/{n}"))
    if tracked_number is None:
        print(f"CHECK FAILED for #{number}: {reason}.")
        return 1
    marker = action.MARKER.format(source=number, tracked=tracked_number)
    comments = get_pages(f"repos/{repo}/issues/{number}/comments?per_page=100")
    if not any(marker in str(c.get("body") or "") for c in comments):
        print(f"CHECK FAILED for #{number}: evidence comment not found on read-back.")
        return 1
    print(f"CHECK PASSED for #{number}: tracked task #{tracked_number} closed as completed; "
          "evidence comment read back.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
