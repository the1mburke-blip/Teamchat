# Attempt ledgers

One append-only `<TASK_ID>.jsonl` per task. Every session appends its claim
line BEFORE work (see `session_claim_gate` in
`training/TASK_DELEGATION_TEMPLATE.json`). Attempt count binds to the task,
never the session: a new session grants no new lives. Validate a proposed
claim with `scripts/session-claim-gate/check.py <ledger> <claim.json>`.
