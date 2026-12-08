"""Recorded fix ACTION: stale compliance tracker (recipe stale-compliance-tracker).

Applies only to an open issue whose title says "Compliance tracker for task #N"
when task issue #N is already closed as completed. The action posts one
idempotent evidence comment on the tracker; the triage runner closes the
tracker only if the separate CHECK script then exits 0.

The matching PRECONDITION script decides "task still open" before the runner
writes an attempt marker. This action still exits non-zero, changing nothing,
when the issue is not such a tracker or the tracked task is still open, is a
pull request, or was not closed as completed.
Uses only GitHub reads and one issue comment; never edits, labels or closes.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from typing import Any, Callable

TITLE = re.compile(r"compliance tracker for task #(\d+)\b", re.IGNORECASE)
MARKER = "<!-- triage-recipe:stale-compliance-tracker source={source} tracked={tracked} -->"


def gh_get(endpoint: str) -> Any:
    out = subprocess.run(["gh", "api", endpoint], check=True, capture_output=True,
                         text=True, timeout=60).stdout
    return json.loads(out) if out.strip() else {}


def gh_get_pages(endpoint: str) -> list[dict[str, Any]]:
    out = subprocess.run(["gh", "api", "--paginate", "--slurp", endpoint], check=True,
                         capture_output=True, text=True, timeout=120).stdout
    data = json.loads(out)
    return [item for page in data for item in page] if data and isinstance(data[0], list) else data


def gh_post(endpoint: str, payload: dict[str, Any]) -> Any:
    out = subprocess.run(["gh", "api", "--method", "POST", endpoint, "--input", "-"],
                         input=json.dumps(payload), check=True, capture_output=True,
                         text=True, timeout=60).stdout
    return json.loads(out) if out.strip() else {}


def classify(source: dict[str, Any], tracked_lookup: Callable[[int], dict[str, Any]]) -> tuple[str, int | None, str]:
    """Return (verdict, tracked_number, reason).

    verdict is ``applicable`` when the tracker is provably stale,
    ``not_yet`` when it matches but the tracked task is still open,
    and ``reject`` for every other mismatch.
    """
    if source.get("pull_request"):
        return "reject", None, "source is a pull request, not an issue"
    if source.get("state") != "open":
        return "reject", None, f"source issue is {source.get('state')}, not open"
    match = TITLE.search(str(source.get("title") or ""))
    if not match:
        return "reject", None, "title does not name 'Compliance tracker for task #N'"
    tracked_number = int(match.group(1))
    if tracked_number == int(source["number"]):
        return "reject", None, "tracker names itself"
    tracked = tracked_lookup(tracked_number)
    if tracked.get("pull_request"):
        return "reject", None, f"#{tracked_number} is a pull request, not a task issue"
    if tracked.get("state") == "open":
        return "not_yet", None, f"tracked task #{tracked_number} is still open"
    if tracked.get("state") != "closed":
        return "reject", None, f"tracked task #{tracked_number} is still {tracked.get('state')}"
    if tracked.get("state_reason") != "completed":
        return "reject", None, (f"tracked task #{tracked_number} was closed as "
                                 f"{tracked.get('state_reason')}, not completed")
    return "applicable", tracked_number, ""


def evaluate(source: dict[str, Any], tracked_lookup: Callable[[int], dict[str, Any]]) -> tuple[int | None, str]:
    """Return (tracked_number, "") when the tracker is provably stale, else (None, reason)."""
    verdict, tracked_number, reason = classify(source, tracked_lookup)
    if verdict == "applicable":
        return tracked_number, ""
    return None, reason


def main(get=gh_get, get_pages=gh_get_pages, post=gh_post, env=os.environ) -> int:
    repo = env["GITHUB_REPOSITORY"]
    number = int(env["TRIAGE_ISSUE_NUMBER"])
    source = get(f"repos/{repo}/issues/{number}")
    tracked_number, reason = evaluate(source, lambda n: get(f"repos/{repo}/issues/{n}"))
    if tracked_number is None:
        print(f"NOT APPLICABLE to #{number}: {reason}. Nothing changed.")
        return 1
    tracked = get(f"repos/{repo}/issues/{tracked_number}")
    marker = MARKER.format(source=number, tracked=tracked_number)
    existing = get_pages(f"repos/{repo}/issues/{number}/comments?per_page=100")
    if any(marker in str(c.get("body") or "") for c in existing):
        print(f"Evidence comment already present on #{number}; not posted again.")
        return 0
    post(f"repos/{repo}/issues/{number}/comments", {"body": (
        f"{marker}\n"
        f"**Stale compliance tracker:** tracked task #{tracked_number} is closed as completed "
        f"(closed_at {tracked.get('closed_at')}). This tracker has no open task left to track.\n"
        "Read back by recipe `stale-compliance-tracker`; the triage runner closes this tracker "
        "only if the separate success check passes."
    )})
    print(f"Posted evidence comment on #{number}: tracked task #{tracked_number} is closed as completed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
