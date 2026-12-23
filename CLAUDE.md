# Session-claim gate (mandatory, auto-read)

Attempts bind to the task, never the session. A new session grants no new
lives. Before any mutating work: claim via
`python3 scripts/session-claim-gate/check.py claim training/attempt-ledgers/<TASK_ID>.jsonl <claim.json>`
with TASK_ID and AGENT set. Attempt over 3 for the same task+agent: do not
start, escalate per Rule 4/5. Admit every boundary and verdict immediately —
never silently respawn or silently fix a BLOCKED verdict. Full gate:
`session_claim_gate` in `training/TASK_DELEGATION_TEMPLATE.json`.
