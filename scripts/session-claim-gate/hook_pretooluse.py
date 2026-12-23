#!/usr/bin/env python3
"""Claude Code PreToolUse hook: block mutating tools without an active ledger claim.
Env: TASK_ID, AGENT, SESSION_ID. Ledger: training/attempt-ledgers/<TASK_ID>.jsonl"""
import os,sys,json
MUTATING={"Edit","Write","Bash","NotebookEdit"}
def main():
    try: payload=json.load(sys.stdin)
    except Exception: payload={}
    if payload.get("tool_name") not in MUTATING: return 0
    tid,agent,sid=os.environ.get("TASK_ID"),os.environ.get("AGENT"),os.environ.get("SESSION_ID")
    if not (tid and agent and sid):
        print("BLOCKED: TASK_ID/AGENT/SESSION_ID not set - no claim, no mutating tools. Escalate per Rule 4/5.",file=sys.stderr); return 2
    path=f"training/attempt-ledgers/{tid}.jsonl"
    entries=[]
    if os.path.exists(path):
        entries=[json.loads(l) for l in open(path) if l.strip()]
    mine=[e for e in entries if e.get("agent")==agent and e.get("type")!="owner_exception"]
    active=[e for e in mine if e.get("session_id")==sid]
    if not active or len(mine)>3:
        print(f"BLOCKED: no active claim for session {sid} on {tid} (attempts={len(mine)}). Claim via check.py claim, or escalate.",file=sys.stderr); return 2
    return 0
if __name__=="__main__": sys.exit(main())
