# Handoff to Muse: Gemini factory page (finish)

**From:** Claude (Sonnet 5.5) · **Requested by:** Michael · **Date:** 2026-12-11 · **Cost:** EUR 0 · **Status:** PARTIAL

Page: `docs/factory/index.html` -> https://the1mburke-blip.github.io/Teamchat/factory/ (BYOK; key only in the browser).
Tests: `python3 -m pytest -q` (445 pass; mocked) and `tests/factory_page/test2..test12.cjs` (need absolute page path).
Training: `training/HV-EXP-204.md` (no-gos: plan the whole chain first, no breadcrumbing, no guessing, read scope literally).

## Working (live, 2026-12-11 14:03)
Lead plans, a worker answers with evidence, lead reviews, result shown. Probe tests every model; working ones join the pool. Self-test button lists each stage.

## To finish (in this order, one pass)
1. **Models skipped in the live run.** Read the log lines (`skipped · <reason>`) and the Probe summary; find why workers are skipped (rpd/rpm/not mapped/dead/turned off) and fix the cause.
2. **Image prompt got `plan_fallback` ("lead returned no valid tasks")**, so the image tier never ran. Check the lead's raw plan reply for the "image"/"code" tiers (PLAN prompt, `cleanTasks`); make sure an image model exists in the pool after Probe.
3. **Prove image and code workers live** with "a picture of a dog" and "write a Python function that adds two numbers".
4. **Prove search grounding** (log line `search · used: N web queries`); if the key's tier has no search, say so on the page.
5. Hydrogen has ~20 calls/day and was spent; keep it unticked until midnight Pacific (08:00 UTC).

## Rules
No paid tools; PARTIAL until Michael verifies; Michael merges PRs; never expose the key; commits need a `STATUS:` line.
