# Isolated Triage Agent Runtime

## Live runner

Every four hours `.github/workflows/triage-agent-live.yml` runs
`python3 -m triage_agent.github_intake`. The scheduled job writes to GitHub.
That is the same live behaviour as before. Set `TRIAGE_DRY_RUN=1` (or pass
`--dry-run`) to compute the same decisions and write `triage-report.json`
without creating issues, commenting, labelling, or closing.

### What one run does

1. List open issues that are not pull requests.
2. Skip protected issues (`#6`, `#99`, `#245`, owner-only / Icarus runtime
   terms, and `external-handoff`).
3. Skip anything that is already a handoff: label `agent-any` or
   `triage-agent-task`, a title starting with `[ANY AGENT]`, or a
   `<!-- triage-agent-task:v2 source=N -->` marker. Those are not wrapped again.
4. Skip a source issue that already has a delegation. An open task is a live
   delegation and is not re-picked. A claimed wrapper is not re-addressed or
   closed.
5. For up to `TRIAGE_CANDIDATE_BATCH` new issues (default 5), ask Gemini for
   JSON `{"to":"CLAUDE"|"GROK","priority":"P0"|"P1"|"P2"|"P3","scope":"...","reason":"..."}`.
   The call goes through `icarus.core.runtime.pool` (raw
   `generativelanguage.googleapis.com` `generateContent`, header
   `x-goog-api-key`, `GEMINI_API_KEY`, Pulse model `gemini-3.5-flash-lite`,
   then the other compatibility-verified Google route). The response must
   validate strictly.
6. If the key is missing, the HTTP call fails, or the JSON is invalid, pick a
   chair with a deterministic rule and record `inference` as `skipped` or
   `failed` plus `inference_error`. The run still hands the issue off.
7. Open one handoff per issue, titled `[CLAUDE]` or `[GROK]`, with scope,
   evidence, and links, and the v2 marker so it cannot be wrapped again.
   `[ANY]` is not a destination. `TRIAGE_AGENTS` may be `CLAUDE`, `GROK`, or
   `CLAUDE,GROK` (the default). The handoff is read back twice before it is
   recorded. A failed read-back is an error, not a success.
8. Re-address up to `TRIAGE_BACKLOG_BATCH` existing ANY wrappers (default 5)
   with a route comment and `agent-claude` / `agent-grok` plus `agent-routed`
   on that same issue. No new issue is opened.
9. Close a wrapper-of-wrapper only when the relationship is certain: the
   outer issue's first line is the v2 marker, its title names that same
   issue, and that issue is itself an ANY wrapper, and nobody has claimed it.
   The close reason is `not_planned`. `#432` wrapping `#431` is this case.
   A normal handoff of a real source issue is not closed.

A recorded fix in `TRAINING_MATRIX.md` or `icarus/memory/learned.md` still
runs before a new handoff. The issue is closed only when the success check
exits 0. That close is a self-check, not an agent PASS.

`PRECONDITION` is optional. It runs before the attempt marker. Exit 75 means
not applicable yet: the runner writes no marker and no FAILED comment, and
retries on a later run. Any other non-zero precondition exit is recorded once
as FAILED. The attempt marker is still written before `ACTION`, so an
interrupted mutation is not repeated. The recipe version hash covers the
block and each script's bytes, so an older attempt marker does not block the
edited recipe. A failed attempt is counted as `recipe_failures` on the run
report; it is not an intake `errors` row.

    TRIAGE_RECIPE_BEGIN
    ID: short-unique-id
    MATCH_TERMS: comma-separated terms; at least half (rounded up) must appear in the issue title or body
    PRECONDITION: triage_agent/fixes/name_precondition.py
    ACTION: triage_agent/fixes/name.py
    CHECK: triage_agent/fixes/name_check.py
    TRIAGE_RECIPE_END

Recipe matching stays a deterministic string compare. It does not call Gemini.
Chair selection does.

### Chair selection (task weight)

Gemini routes each issue by task weight, not by who the issue names. GROK is
the always-on front-line coder and takes simple and medium tasks (code,
review, repair, tests, docs). CLAUDE runs one task at a time, so it is held for
heavy tasks beyond GROK's range, and Gemini is told to choose GROK when unsure.
The guidance lives in `WEIGHT_GUIDANCE` in `triage_agent/gemini_route.py` and is
added only when both agents are allowed. The deterministic fallback (used when
Gemini fails or the key is missing) is unchanged and still rotates by issue
number.

### One-chair backstop

Each run routes two batches: existing ANY wrappers (`TRIAGE_BACKLOG_BATCH`) and
new handoffs (`TRIAGE_CANDIDATE_BATCH`). Routes are decided for the whole batch
before any is written. If every route in a batch of two or more lands on one
chair, `rebalance_batch` in `triage_agent/gemini_route.py` re-splits it by
issue-number parity (`number % 2`: even to CLAUDE, odd to GROK, the same
rotation as the deterministic fallback). It runs only when both agents are
allowed. An issue that names its own chair with `[TO] [CLAUDE]` / `[TO] [GROK]`
(or carries a `triage-agent-route:v1` marker) is left as routed, and an issue
that bars an agent from grading it is never moved to that agent. If the movable
issues all share one parity, they alternate in number order so the other chair
still gets a share. A moved route keeps its route marker, labels, and handoff
`[TO]` line consistent with the new chair, records `rebalanced_from`, and
appends `[rebalanced: ...]` to its reason. A batch that is already split is not
touched. The run report counts moved routes as `routes_rebalanced`.

### Gemini

`triage_agent/gemini_route.py` imports `icarus.core.runtime` and calls
`pool()` with `single_attempt=True`. It does not reimplement the REST call.
Primary model: `gemini-3.5-flash-lite`. Failover uses the other
`compatibilityVerified` Google route in `icarus/runtime/approved-routes.json`
(`gemma-4-26b-a4b-it`). OpenRouter is not used.

The workflow passes `GEMINI_API_KEY` from the repository secret. The key is
not written into the report. Errors go through the runtime redactor.

### Duty runner pickup

`#442` added `[GROK]` and made `[ANY]` resolve to Claude or Grok. `#443`
admits a handoff whose `[TO]` is `[CLAUDE]` or `[GROK]` with `agent-claude`
or `agent-grok` plus `triage-agent-task`. The older
`[TO] [ANY AVAILABLE EXECUTOR]` plus `agent-any` form still resolves by issue
number. A comment `<!-- triage-agent-route:v1 issue=N to=CLAUDE|GROK -->` on
that wrapper is the chair that is dispatched, ahead of the body `[TO]` line.

## TriageAgent library

The notes below describe the separate `TriageAgent` library, not the live runner.

This package is a standalone task coordinator. It does not import, invoke, or
modify the operational Icarus runtime, GAS project, existing Icarus triggers,
or existing Icarus workflows. The live intake runner is the exception: it
calls `icarus.core.runtime.pool` for chair selection only.

## Live GitHub execution

The scheduled GitHub Actions runner:
1. Reads open issues from the repository.
2. Leaves operational Icarus/owner-only issues untouched.
3. Marks tasks requiring an explicitly external service for external handoff.
4. Routes eligible issues to CLAUDE or GROK and writes one handoff, or
   re-addresses an existing ANY wrapper in place.
5. Applies the chair label, `triage-agent-task`, and `task`.
6. Reads the handoff back twice before recording it.

The live workflow has `issues: write`, `pull-requests: write`, and
`contents: write`. A verified triage handoff is not a claim that the
underlying code request has been fixed.

## Runtime contract

- GitHub-native execution of the library requires an injected executor; no
  synthetic executor result is generated when one is absent.
- PASS requires a separate verifier and non-empty readback evidence.
- The live runner's handoff read-back is two consecutive GETs. It does not
  award PASS on the source issue.
- External handoff is reserved for explicitly external capabilities.
- Protected operational Icarus/owner-only work is excluded from automatic
  execution and is not modified.
- Repeated runs do not create a second handoff for a live delegation.

## Hard boundary

The policy rejects write targets under `icarus/`, `.github/`,
`dsh/cordis/`, `.git/`, and local environment-secret files.

## Tests

    python -m pytest -q tests/test_triage_agent.py

The tests mock `gh` / `pages` and the Gemini HTTP call. They do not use the
network.
