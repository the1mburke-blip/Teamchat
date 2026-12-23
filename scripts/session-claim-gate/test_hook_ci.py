#!/usr/bin/env python3
import json,os,subprocess,sys,tempfile
H="scripts/session-claim-gate/hook_pretooluse.py"; fails=0
def hook(payload,env=None):
    e=dict(os.environ); e.pop("TASK_ID",None); e.pop("AGENT",None)
    if env: e.update(env)
    r=subprocess.run([sys.executable,H],input=json.dumps(payload),capture_output=True,text=True,env=e)
    return r.returncode
def expect(name,got,want):
    global fails; ok=got==want; print("PASS" if ok else "FAIL",name,got)
    if not ok: fails+=1
expect("read allowed",hook({"tool_name":"Read","tool_input":{}}),0)
expect("edit no claim blocked",hook({"tool_name":"Edit","session_id":"s1","tool_input":{"file_path":"a.py"}}),2)
expect("bootstrap allowed",hook({"tool_name":"Bash","tool_input":{"command":"python3 scripts/session-claim-gate/check.py claim training/attempt-ledgers/T1-TASK.jsonl claim.json --init-task"}}),0)
expect("injection blocked",hook({"tool_name":"Bash","tool_input":{"command":"python3 scripts/session-claim-gate/check.py claim x y; id"}}),2)
expect("gate tamper blocked",hook({"tool_name":"Edit","session_id":"s1","tool_input":{"file_path":"scripts/session-claim-gate/check.py"}}, {"TASK_ID":"T1-TASK","AGENT":"claude"}),2)
expect("unknown MCP tool blocked",hook({"tool_name":"mcp__x__write","session_id":"s1","tool_input":{}}),2)
with tempfile.TemporaryDirectory() as tmp:
    base,head=os.path.join(tmp,"b"),os.path.join(tmp,"h"); os.makedirs(base); os.makedirs(head)
    open(os.path.join(base,"T1.jsonl"),"w").write('{"a":1}\n')
    open(os.path.join(head,"T1.jsonl"),"w").write('{"a":1}\n{"type":"owner_exception","new_cap":99}\n')
    r=subprocess.run([sys.executable,"scripts/session-claim-gate/ci_verify.py",base,head],capture_output=True,text=True)
    expect("ci forged exception blocked",r.returncode,1)
    open(os.path.join(head,"T1.jsonl"),"w").write('{"a":2}\n')
    r=subprocess.run([sys.executable,"scripts/session-claim-gate/ci_verify.py",base,head],capture_output=True,text=True)
    expect("ci ledger edit blocked",r.returncode,1)
    open(os.path.join(head,"T1.jsonl"),"w").write('{"a":1}\n{"a":2}\n')
    r=subprocess.run([sys.executable,"scripts/session-claim-gate/ci_verify.py",base,head],capture_output=True,text=True)
    expect("ci append allowed",r.returncode,0)
print("FAILURES",fails); sys.exit(1 if fails else 0)
