# HV-EXP-204 — Gemini factory page: build the whole chain first, never breadcrumb

**Date:** 2026-12-11
**Proposed by:** Michael
**Executed / recorded by:** Claude (Sonnet 5.5), Claude Code session
**Status:** PARTIAL (mocked tests pass; first live run works, models still get skipped)

## Failure being trained against (NO-GOs)
1. **No end-to-end plan.** The page was built feature by feature and fixed one symptom per merge (PRs #476-#485). Michael: "You're building as you go. Plan the build end to end first. You're the architect." "End to end is query to result, not just this step."
2. **Breadcrumbing.** One small fix, one check, one ask at a time. Each live check spent Hydrogen's 20-calls-a-day allowance and Michael's usage. Michael: "You're breadcrumbing me."
3. **Guessing instead of testing.** Model limits and availability were assumed. Michael: "put all the models in and see what works instead of GUESSING."
4. **Building the wrong thing.** A read-only text "librarian" was built where Michael wanted factory workers that make things (pictures, code). Asking him to choose instead of building the obvious answer repeated the breadcrumbing.
5. **Partial implementation of an instruction.** "ALL the models" was first done as "some" (name filter, cap of 16).

## Required method next time (GO)
- Before the first line: write the full chain query -> plan -> dispatch -> worker output -> review -> result on screen, list every worker TYPE wanted (text, search, image, code), every failure per stage, and the one live proof (a self-test showing each stage).
- Ship it in one pass with tests for the whole chain, not per feature.
- Test the real environment early (probe all models) instead of assuming.
- Treat an instruction's scope literally ("all" means all).
- Do not spend a rate-limited resource on repeated live checks; one planned run.

## Learning curve (what was proven, in order)
1. Static BYOK page, lead plans, workers answer, lead reviews (mocked).
2. Live failures drove: dead-model handling, text protocol repair, stall -> rethink, lead failover, wait-for-cooldown, no recall of stalled workers, Hydrogen only for the plan.
3. Search grounding on web tasks only; 429 reason logging; per-day 429 parks a model until Pacific midnight.
4. Probe tests every model; working ones join the pool; persisted.
5. Self-test button shows stage-by-stage checks.
6. Image and code worker types added.
7. First live end-to-end run (2026-12-11 14:03): plan fallback -> worker -> review -> result worked.

## Still open
- Models are being skipped in the live run (cause not yet read from the log).
- Lead returned no valid tasks for the image prompt (plan_fallback); image/code tiers not yet proven live.
- Search use by Gemini workers unproven; Hydrogen out of daily quota.
