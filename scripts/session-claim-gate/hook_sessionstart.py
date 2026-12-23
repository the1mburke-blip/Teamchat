#!/usr/bin/env python3
import os,json,glob
print("SESSION-CLAIM GATE: attempts bind to task, not session. New session grants no new lives. Claim before mutating work: python3 scripts/session-claim-gate/check.py claim training/attempt-ledgers/<TASK_ID>.jsonl <claim.json>. Attempt>3 = escalate, do not start. Admit every boundary/verdict immediately.")
for p in sorted(glob.glob("training/attempt-ledgers/*.jsonl")):
    n=sum(1 for l in open(p) if l.strip())
    print(f"ledger {os.path.basename(p)}: {n} entries")
