#!/usr/bin/env python3
import json,os,sys,tempfile,uuid
sys.path.insert(0,os.path.dirname(__file__))
from check import validate
def claim(**kw):
    c={"task_id":"T1-TASK","agent":"claude","session_id":str(uuid.uuid4()),
       "session_started_utc":"2026-12-23T13:00:00Z","attempt_number":1,
       "previous_failures":[],"banned_approaches":[],"approach":"probe endpoint first"}
    c.update(kw); return c
def ledger(tmp,entries,name="T1-TASK.jsonl"):
    p=os.path.join(tmp,name)
    with open(p,"w") as f:
        for e in entries: f.write(json.dumps(e)+"\n")
    return p
fails=0
def expect(name,errs,blocked):
    global fails
    ok=bool(errs)==blocked
    print(("PASS" if ok else "FAIL"),name,errs if not ok else "")
    if not ok: fails+=1
with tempfile.TemporaryDirectory() as tmp:
    e1=claim(); e2=claim(attempt_number=2,session_started_utc="2026-12-23T14:00:00Z",approach="override context window",
        previous_failures=["probe failed"],boundary_admission={"boundary_type":"bucket_exhausted","prior_session_id":e1["session_id"],"evidence_ref":"log1","plain_statement":"previous session hit bucket wall"})
    e3=claim(attempt_number=3,session_started_utc="2026-12-23T15:00:00Z",approach="manual config edit path",
        previous_failures=["probe failed","override failed"],boundary_admission={"boundary_type":"blocker","prior_session_id":e2["session_id"],"evidence_ref":"log2","plain_statement":"previous session hit a blocker"})
    p=ledger(tmp,[e1,e2,e3])
    b4={"boundary_type":"attempt_cap","prior_session_id":e3["session_id"],"evidence_ref":"log3","plain_statement":"hit the attempt cap boundary"}
    expect("valid attempt1 init",validate(os.path.join(tmp,"NEW-TASK.jsonl"),claim(task_id="NEW-TASK"),init_task=True),False)
    expect("float 4.0 bypass",validate(p,claim(attempt_number=4.0,previous_failures=["a","b","c"],boundary_admission=b4)),True)
    expect("bool attempt",validate(p,claim(attempt_number=True)),True)
    expect("over cap 4",validate(p,claim(attempt_number=4,previous_failures=["a","b","c"],boundary_admission=b4)),True)
    expect("reset attempt1",validate(p,claim(attempt_number=1)),True)
    expect("agent alias Claude",validate(p,claim(agent="Claude")),True)
    expect("task rename mismatch file",validate(p,claim(task_id="T1-TASK-B")),True)
    expect("missing ledger no init",validate(os.path.join(tmp,"GONE-TASK.jsonl"),claim(task_id="GONE-TASK")),True)
    expect("whitespace boundary",validate(ledger(tmp,[e1]),claim(attempt_number=2,previous_failures=["x"],boundary_admission=" ")),True)
    expect("repeat prior approach",validate(ledger(tmp,[e1]),claim(attempt_number=2,previous_failures=["x"],approach="Probe  Endpoint First",
        boundary_admission={"boundary_type":"timeout","prior_session_id":e1["session_id"],"evidence_ref":"l","plain_statement":"previous session timed out hard"})),True)
    expect("string banned_approaches",validate(p,claim(banned_approaches="retry")),True)
    forged=ledger(tmp,[e1,{"type":"owner_exception","task_id":"T1-TASK","agent":"claude","new_cap":999}])
    expect("forged owner exception",validate(forged,claim(attempt_number=2,previous_failures=["x"],
        boundary_admission={"boundary_type":"blocker","prior_session_id":e1["session_id"],"evidence_ref":"l","plain_statement":"previous session hit a blocker"})),True)
    expect("duplicate session",validate(ledger(tmp,[e1]),claim(attempt_number=2,session_id=e1["session_id"],previous_failures=["x"],
        boundary_admission={"boundary_type":"blocker","prior_session_id":e1["session_id"],"evidence_ref":"l","plain_statement":"previous session hit a blocker"})),True)
    # schema parity with template
    tpl=json.load(open(os.path.join(os.path.dirname(__file__),"..","..","training","TASK_DELEGATION_TEMPLATE.json")))
    fields=tpl["session_claim_gate"]["claim_fields"]
    from check import REQ
    expect("template schema parity",[] if set(fields)==set(REQ) else ["mismatch"],False)
print("FAILURES",fails); sys.exit(1 if fails else 0)
