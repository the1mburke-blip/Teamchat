# Attempt ledgers

One append-only `<TASK_ID>.jsonl` per task. Every session appends its claim
line BEFORE work (see `session_claim_gate` in
`training/TASK_DELEGATION_TEMPLATE.json`). Attempt count binds to the task,
never the session: a new session grants no new lives. Validate a proposed
claim with `scripts/session-claim-gate/check.py <ledger> <claim.json>`.

Validator: `check.py verify|claim <TASK_ID>.jsonl <claim.json> [--init-task]`
(claim = atomic validate+append under lock). Tests:
`python3 scripts/session-claim-gate/test_check.py`. CI workflow
`session-claim-gate` enforces tests + append-only ledgers. Claude Code hook:
`scripts/session-claim-gate/hook_pretooluse.py` with TASK_ID/AGENT/SESSION_ID
env blocks mutating tools without an active claim. Canonical agents:
claude, grok, muse, gemini-agy, gemini-dsh, chatgpt, hermes, hybrid.
