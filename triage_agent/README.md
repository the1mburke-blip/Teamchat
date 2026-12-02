# Isolated Triage Agent Runtime

## Recorded fixes (live runner)

Every four hours the runner takes each open issue in turn. If a recorded fix
matches, it runs the fix once and closes the issue only when the success check
exits 0. Otherwise it records why, hands the issue off and moves on. Handed-off
issues that nobody has claimed (or that were reported blocked) also get newly
recorded fixes. Protected, externally handed-off and claimed issues are skipped.
No model or outside service is used; only the repository token.

A recorded fix is a block in `TRAINING_MATRIX.md` or `icarus/memory/learned.md`:

    TRIAGE_RECIPE_BEGIN
    ID: short-unique-id
    MATCH_TERMS: comma-separated terms; at least half (rounded up) must appear in the issue title or body
    ACTION: triage_agent/fixes/name.py
    CHECK: triage_agent/fixes/name_check.py
    TRIAGE_RECIPE_END

In the training file, start each line at the left margin. Both scripts are
committed on `main`, get `TRIAGE_ISSUE_NUMBER`, `GITHUB_REPOSITORY` and
`GH_TOKEN`, and have 300 seconds. CHECK must read the real effect and exit
non-zero unless the issue is resolved. A changed block or script is tried again;
an unchanged one is not.

The notes below describe the separate `TriageAgent` library, not the live runner.

This package is a standalone task coordinator. It does not import, invoke, or
modify the operational Icarus runtime, GAS project, existing Icarus triggers,
or existing Icarus workflows.

## Live GitHub execution

The scheduled GitHub Actions runner:
1. Reads open issues from the repository.
2. Leaves operational Icarus/owner-only issues untouched.
3. Marks tasks requiring an explicitly external service for external handoff.
4. Routes eligible GitHub-native issue triage through `TriageAgent.intake()`
   and `TriageAgent.dispatch()`.
5. Applies `triage-agent` and priority labels.
6. Posts one idempotent assessment comment per issue.
7. Runs a separate verifier that fetches the issue and comments again and
   confirms the labels and assessment comment are present.

The live workflow has `issues: write` and `contents: read`. It cannot modify
source files, create branches/commits/PRs, change workflows, or close issues.
A verified triage action is not a claim that the underlying code request has
been fixed. No arbitrary code-resolution capability is claimed.

## Runtime contract

- GitHub-native execution requires an injected executor; no synthetic
  executor result is generated when one is absent.
- PASS requires a separate verifier and non-empty readback evidence.
- External handoff is reserved for explicitly external capabilities.
- Protected operational Icarus/owner-only work is excluded from automatic
  execution and is not modified.
- Repeated runs do not duplicate assessment comments; each action is checked
  by fresh GitHub API readback.

## Hard boundary

The policy rejects write targets under `icarus/`, `.github/`,
`dsh/cordis/`, `.git/`, and local environment-secret files. The live
workflow's contents permission is read-only.

## Tests

    python -m pytest -q tests/test_triage_agent.py
