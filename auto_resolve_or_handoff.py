#!/usr/bin/env python3
"""Run the repository's real issue triage executor to completion, recording every pass."""
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

REPOSITORY = os.environ.get("GITHUB_REPOSITORY", "")
REPORT = {
    "repository": REPOSITORY,
    "started_at": datetime.now(timezone.utc).isoformat(),
    "executor": "python3 -m triage_agent.github_intake",
    "passes": [],
    "status": "RUNNING",
}


def timestamp():
    return datetime.now(timezone.utc).isoformat()


def preflight():
    if REPOSITORY.count("/") != 1 or not all(REPOSITORY.split("/", 1)):
        raise RuntimeError("GITHUB_REPOSITORY must be owner/repository")
    for executable in ("python3", "gh", "git"):
        if shutil.which(executable) is None:
            raise RuntimeError(f"Required executable unavailable: {executable}")
    if not (os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")):
        raise RuntimeError("GitHub Actions token is missing")
    auth = subprocess.run(
        ["gh", "api", f"repos/{REPOSITORY}"],
        text=True,
        capture_output=True,
        timeout=60,
    )
    if auth.returncode:
        raise RuntimeError(f"GitHub repository/token preflight failed: {auth.stderr[-3000:]}")
    data = json.loads(auth.stdout)
    if data.get("full_name", "").casefold() != REPOSITORY.casefold():
        raise RuntimeError("Authenticated repository readback does not match target")
    return {"repository_readback": data["full_name"], "token_readback": "authenticated"}


def run_intake(pass_number):
    started = timestamp()
    result = subprocess.run(
        [sys.executable, "-m", "triage_agent.github_intake"],
        text=True,
        capture_output=True,
        timeout=1800,
        env=os.environ.copy(),
    )
    record = {
        "pass": pass_number,
        "started_at": started,
        "finished_at": timestamp(),
        "exit_code": result.returncode,
        "stdout": result.stdout[-30000:],
        "stderr": result.stderr[-10000:],
    }
    if result.returncode != 0:
        raise RuntimeError(
            f"Dedicated triage runner failed on pass {pass_number} with exit {result.returncode}: "
            f"{result.stderr[-3000:]}"
        )
    try:
        summary = json.loads(result.stdout)
    except json.JSONDecodeError as error:
        raise RuntimeError(f"Dedicated triage runner returned non-JSON output on pass {pass_number}") from error
    record["runner_report"] = summary
    return record


def main():
    REPORT["preflight"] = preflight()
    # github_intake.py deliberately creates at most ten handoffs per invocation.
    # Re-run the real runner until every eligible open issue has a task or is
    # explicitly excluded by its own policy. A stalled pass is a hard failure.
    for pass_number in range(1, 101):
        record = run_intake(pass_number)
        REPORT["passes"].append(record)
        summary = record["runner_report"]
        eligible = int(summary.get("eligible_issues_without_existing_handoff", -1))
        created = int(summary.get("new_handoffs_created", -1))
        if eligible < 0 or created < 0:
            raise RuntimeError(f"Runner report missing queue counters on pass {pass_number}")
        if eligible == 0:
            REPORT["status"] = "COMPLETED"
            REPORT["final_runner_report"] = summary
            break
        if created <= 0:
            raise RuntimeError(
                f"Runner stalled with {eligible} eligible issues and created {created} handoffs"
            )
    else:
        raise RuntimeError("Exceeded 100 intake passes without draining the eligible issue queue")

    REPORT["finished_at"] = timestamp()
    REPORT["passes_completed"] = len(REPORT["passes"])
    Path("auto-resolver-report.json").write_text(
        json.dumps(REPORT, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    print(json.dumps({
        "status": REPORT["status"],
        "passes_completed": REPORT["passes_completed"],
        "preflight": REPORT["preflight"],
        "final_counts": REPORT["final_runner_report"],
    }, indent=2))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as error:
        REPORT["status"] = "FAILED"
        REPORT["finished_at"] = timestamp()
        REPORT["error"] = f"{type(error).__name__}: {error}"
        Path("auto-resolver-report.json").write_text(
            json.dumps(REPORT, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        print(json.dumps(REPORT, indent=2, ensure_ascii=False), file=sys.stderr)
        sys.exit(1)
