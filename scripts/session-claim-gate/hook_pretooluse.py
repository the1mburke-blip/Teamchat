#!/usr/bin/env python3
"""PreToolUse hook: fail closed. Read-only tools pass; mutating tools need active claim.
Bootstrap: only exact check.py claim command allowed without claim."""
import os,sys,json,re
READONLY={"Read","Glob","Grep","LS","WebFetch","WebSearch","TodoRead"}
PROTECTED=("training/attempt-ledgers/","scripts/session-claim-gate/",".claude/","CLAUDE.md")
def main():
    try:
        payload=json.load(sys.stdin); tool=payload.get("tool_name","")
        if tool in READONLY: return 0
        inp=payload.get("tool_input") or {}
        cmd=str(inp.get("command",""))
        if tool=="Bash" and re.fullmatch(r"python3 scripts/session-claim-gate/check\.py claim [A-Za-z0-9_./-]+ [A-Za-z0-9_./-]+( --init-task)?",cmd.strip()):
            return 0
        target=str(inp.get("file_path") or inp.get("path") or cmd)
        if any(p in target for p in PROTECTED):
            print("BLOCKED: gate files are protected; claim via check.py only.",file=sys.stderr); return 2
        tid,agent=os.environ.get("TASK_ID"),os.environ.get("AGENT")
        sid=payload.get("session_id") or os.environ.get("SESSION_ID")
        if not (tid and agent and sid) or not re.fullmatch(r"[A-Z0-9][A-Z0-9_-]{2,63}",tid):
            print("BLOCKED: TASK_ID/AGENT/session_id missing. No claim, no mutating tools.",file=sys.stderr); return 2
        root=os.popen("git rev-parse --show-toplevel 2>/dev/null").read().strip() or "."
        path=os.path.join(root,"training/attempt-ledgers",f"{tid}.jsonl")
        entries=[json.loads(l) for l in open(path) if l.strip()]
        mine=[e for e in entries if e.get("agent")==agent and e.get("type")!="owner_exception"]
        if not any(e.get("session_id")==sid for e in mine) or len(mine)>3:
            print(f"BLOCKED: no active claim session {sid} task {tid} attempts={len(mine)}. Escalate Rule 4/5.",file=sys.stderr); return 2
        return 0
    except Exception as e:
        print(f"BLOCKED: gate hook error {e}",file=sys.stderr); return 2
if __name__=="__main__": sys.exit(main())
