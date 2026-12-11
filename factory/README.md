# Gemini factory (pilot)

> **LEGACY / FROZEN.** The live implementation is the browser page `docs/factory/index.html` (lead chain, stall/rethink, search grounding, per-model timeouts). This Python engine was never run against the live API and is no longer developed; its mocked tests remain so it does not rot silently. Do not add features here.


One lead model plans and reviews; a pool of workers executes in parallel. Read-only, bounded, €0.

## Status

STATUS: PARTIAL. The engine, quota limiter and feed are covered by mocked tests (`tests/test_factory.py`).
The live HTTP path (`factory/client.py`) has never called the real API. `api_id` is `null` for every model in
`models.json`; fill each from the live model list (do not guess). The Slack/harness pane that would display
`runs/feed.json` is not built.

The live implementation is the browser page `docs/factory/index.html` (workers reply in labelled text, not JSON). This Python engine still uses the JSON worker protocol and has never run live.

## Roles (from the AI Studio free-tier page, Default Gemini Project, 2026-12-11)

| Role | Model | Limits (RPM / TPM / RPD) |
|---|---|---|
| Lead | Gemini 4 Hydrogen | 5 / 250K / 20 (3 lead calls per job) |
| Small workers | Gemma 4 26B, Gemma 4 31B | 30 / 16K / 14.4K each |
| Mid workers, small fallback, half share | Gemini 3.1 Flash Lite, Gemini 3.5 Flash Lite | 15 / 250K / 500 (the harness shares these) |

The 3.6, 3.8 and 3 Flash models are excluded: they run at 20 requests a day and were already over their caps.

## Rules the code enforces

- Quota limiter per model (RPM, TPM, RPD, cooldown after a 429). No blind retries: a rate-limited model is skipped.
- Workers return JSON `{answer, evidence[]}`; anything else is rejected and the next model is tried.
- Hard stops: `max_rounds`, `max_tasks`, `max_worker_calls`, wall clock, and a `factory/STOP` file (kill switch).
- The lead never falls back to a worker model. If the lead is out of quota the job is BLOCKED.
- Status is only PARTIAL or BLOCKED. Results are marked NOT VERIFIED and need an independent check.
- Nothing writes to GitHub, Slack, Buffer or the filesystem outside `factory/runs` and `factory/state.json`.

## Run (on the laptop, after filling `api_id`)

    GEMINI_API_KEY=... python -m factory.cli "goal"

Free-tier content may be used by Google to improve its products. Send no credentials or private data.
