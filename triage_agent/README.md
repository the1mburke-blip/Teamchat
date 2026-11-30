# Isolated Triage Agent Runtime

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
