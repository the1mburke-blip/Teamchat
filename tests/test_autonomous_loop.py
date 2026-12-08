"""The verify-and-automerge job must not squash-merge a pull request whose tests failed."""

from pathlib import Path


def test_automerge_step_runs_only_when_pytest_passes():
    text = Path(".github/workflows/autonomous-loop.yml").read_text(encoding="utf-8")
    job = text.split("  verify-and-automerge:", 1)[1].split("  update-live-status-log:", 1)[0]
    checks, merge = job.split("      - name: Enable Auto-Merge on Passing PR", 1)

    assert "pytest || true" not in checks
    assert "pip install pytest -q && pytest\n" in checks
    # GitHub skips a step whose if is success() when an earlier step failed.
    assert merge.startswith("\n        if: success()\n")
    assert "if: always()" not in merge
    assert "continue-on-error" not in job
    assert 'gh pr merge "$PR_URL" --auto --squash --delete-branch' in merge
