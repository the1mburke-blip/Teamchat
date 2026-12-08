"""Write a truthful resolution/handoff report from the intake runner's readbacks.

The intake runner routes issues to CLAUDE or GROK, writes the handoff, and
reads it back. This stage only publishes that report. It does not call a model
or apply a patch.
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
    queued = [record for record in records if record.get("status") == "QUEUED_FOR_NEXT_RUN"]
    created = int(triage.get("new_handoffs_created") or 0)
    eligible = int(triage.get("eligible_issues_without_existing_handoff") or 0)
    cleared = int(triage.get("source_issues_closed") or 0)
    errors = int(triage.get("errors") or 0)
    recipe_failures = int(triage.get("recipe_failures") or 0)
    routed = int(triage.get("backlog_routed") or 0)
    duplicates = int(triage.get("duplicates_closed") or 0)
    deferred = int(triage.get("deferred_to_next_run") or 0)
    if queued or errors:
        status = "PARTIAL"
    elif triage.get("dry_run"):
        status = "DRY_RUN"
    elif cleared:
        status = "FIXES_APPLIED_PENDING_VERIFICATION"
    elif created or routed or duplicates or any(
        record.get("status") == "AWAITING_AGENT_CLAIM" for record in records
    ):
        status = "HANDOFFS_RECORDED"
    else:
        status = "NO_NEW_HANDOFFS"
    verified = sum(1 for record in records if record.get("readback_pass") is True)
    report = {
        "status": status,
        "repository": triage.get("repository"),
        "dry_run": bool(triage.get("dry_run")),
        "open_issues_found": int(triage.get("open_issues_found") or 0),
        "eligible_issues_without_existing_handoff": eligible,
        "new_handoffs_created": created,
        "backlog_routed": routed,
        "duplicates_closed": duplicates,
        "deferred_to_next_run": deferred,
        "readbacks_passed": verified,
        "queued_for_next_run": len(queued),
        "resolution_claimed": cleared > 0,
        "source_issues_closed": cleared,
        "errors": errors,
        "recipe_failures": recipe_failures,
        "inference_gemini": int(triage.get("inference_gemini") or 0),
        "inference_skipped": int(triage.get("inference_skipped") or 0),
        "inference_failed": int(triage.get("inference_failed") or 0),
        "agent_route": "CLAUDE or GROK (Gemini JSON, deterministic fallback)",
        "gemini_primary_model": triage.get("gemini_primary_model"),
        "completion_rule": (
            "A handoff is not agent acceptance or issue resolution. "
            "A new handoff is recorded only after two consecutive read-backs show the chair, "
            "scope, evidence, and links. An issue is closed as cleared only when its recorded "
            "success check passes; that is a self-check pending independent verification. "
            "A certain wrapper-of-wrapper duplicate may be closed as not planned."
        ),
        "records": records,
    }
    Path("active-resolution-report.json").write_text(
        json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2, sort_keys=True))
    if queued:
        raise SystemExit(1)
    if errors:
        # Warn without failing, so the report artifact is still uploaded.
        print(f"::warning::{errors} issue(s) errored during triage; see the report")
    if recipe_failures:
        print(f"::warning::{recipe_failures} recorded-fix attempt(s) failed; see recipe_failures")


if __name__ == "__main__":
    main()
