#!/usr/bin/env python3
"""Session-claim gate validator v2. Exit 0=PASS claim may start, 1=BLOCKED."""
import json, sys, re, os, fcntl
from datetime import datetime, timezone
CAP=3; AGENT_CYCLE_CAP=3
AGENTS={"claude","grok","muse","gemini-agy","gemini-dsh","chatgpt","hermes","hybrid"}
REQ=["task_id","agent","session_id","session_started_utc","attempt_number","previous_failures","banned_approaches","approach"]
BOUNDARY_TYPES={"attempt_cap","bucket_exhausted","blocker","timeout","verifier_reject"}
def norm(s): return " ".join(str(s).lower().split())
def parse_ts(s):
    return datetime.strptime(s,"%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
def validate(ledger_path, claim, live=False, init_task=False):
    errs=[]
    if not isinstance(claim,dict): return ["claim is not a JSON object"]
    for f in REQ:
        if f not in claim: errs.append(f"missing field: {f}")
    tid=claim.get("task_id"); agent=claim.get("agent")
    if not isinstance(tid,str) or not re.fullmatch(r"[A-Z0-9][A-Z0-9_-]{2,63}",tid or ""):
        errs.append("task_id must match ^[A-Z0-9][A-Z0-9_-]{2,63}$")
    elif os.path.basename(ledger_path)!=f"{tid}.jsonl":
        errs.append("ledger filename must equal <task_id>.jsonl")
    if agent not in AGENTS: errs.append(f"agent not in canonical allowlist: {agent!r}")
    if type(claim.get("attempt_number")) is not int:
        errs.append("attempt_number must be a strict int (no float/bool)")
    if not isinstance(claim.get("session_id"),str) or not re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}",claim.get("session_id") or ""):
        errs.append("session_id must be UUIDv4")
    ts=None
    try: ts=parse_ts(claim.get("session_started_utc",""))
    except Exception: errs.append("session_started_utc must be YYYY-MM-DDTHH:MM:SSZ")
    if live and ts and abs((datetime.now(timezone.utc)-ts).total_seconds())>300:
        errs.append("session_started_utc outside +/-300s of wall clock (backdating)")
    if not isinstance(claim.get("approach"),str) or len(claim["approach"].strip())<10:
        errs.append("approach must be non-empty string >=10 chars")
    pf=claim.get("previous_failures"); ba=claim.get("banned_approaches")
    if not isinstance(pf,list) or any(not isinstance(x,str) or not x.strip() for x in pf):
        errs.append("previous_failures must be list of non-empty strings")
    if not isinstance(ba,list) or any(not isinstance(x,str) or not x.strip() for x in ba):
        errs.append("banned_approaches must be list of non-empty strings")
    entries=[]; exists=os.path.exists(ledger_path)
    if exists:
        for i,line in enumerate(open(ledger_path),1):
            line=line.strip()
            if not line: continue
            try: e=json.loads(line)
            except Exception: errs.append(f"ledger line {i} malformed JSON"); continue
            if not isinstance(e,dict): errs.append(f"ledger line {i} not an object"); continue
            entries.append(e)
    if any(e.get("task_id")!=tid for e in entries): errs.append("foreign task_id entry in ledger")
    mine=[e for e in entries if e.get("task_id")==tid and e.get("agent")==agent and e.get("type")!="owner_exception"]
    expected=len(mine)+1
    if not exists and not (claim.get("attempt_number")==1 and init_task):
        errs.append("missing ledger: only attempt 1 with --init-task may start")
    if type(claim.get("attempt_number")) is int and claim["attempt_number"]!=expected:
        errs.append(f"attempt_number {claim['attempt_number']} != ledger count+1 ({expected})")
    # owner exceptions: only workflow-verified records count; raw self-forged rejected
    cap=CAP
    for e in entries:
        if e.get("type")=="owner_exception":
            if e.get("verified_by_workflow")!="exception-approval" or e.get("owner_actor_id")!=324897963:
                errs.append("unverified owner_exception in ledger (self-forgery rejected)")
            elif e.get("task_id")==tid and e.get("agent")==agent:
                nc=e.get("new_cap")
                if type(nc) is int and nc<=6: cap=max(cap,nc)
    if type(claim.get("attempt_number")) is int and claim["attempt_number"]>cap:
        errs.append(f"attempt {claim['attempt_number']} exceeds cap {cap}: escalate, do not start")
    agents={e.get("agent") for e in entries if e.get("type")!="owner_exception"}
    if agent not in agents and len(agents)>=AGENT_CYCLE_CAP:
        errs.append("Rule 5 agent cycle cap: 3 distinct agents already, escalate to owner")
    if claim.get("session_id") in {e.get("session_id") for e in entries}:
        errs.append("duplicate session_id")
    # ledger integrity: contiguous attempts per agent, monotonic ts
    seq=[e.get("attempt_number") for e in mine]
    if seq!=list(range(1,len(mine)+1)): errs.append("ledger attempt sequence not contiguous 1..N")
    last_ts=None
    for e in entries:
        try:
            t=parse_ts(e.get("session_started_utc",""))
            if last_ts and t<last_ts: errs.append("ledger timestamps not monotonic")
            last_ts=t
        except Exception:
            if e.get("type")!="owner_exception": errs.append("ledger entry bad timestamp")
    if ts and last_ts and ts<last_ts: errs.append("claim timestamp before last ledger entry")
    if expected>1:
        if isinstance(pf,list) and len(pf)<expected-1:
            errs.append("previous_failures must summarise every prior attempt")
        b=claim.get("boundary_admission")
        if not isinstance(b,dict): errs.append("boundary_admission must be structured object on attempt>1")
        else:
            if b.get("boundary_type") not in BOUNDARY_TYPES: errs.append("boundary_type not in enum")
            if mine and b.get("prior_session_id")!=mine[-1].get("session_id"): errs.append("prior_session_id must equal last entry session_id")
            if not isinstance(b.get("evidence_ref"),str) or not b["evidence_ref"].strip(): errs.append("evidence_ref required")
            if not isinstance(b.get("plain_statement"),str) or len(b["plain_statement"].strip())<20: errs.append("plain_statement >=20 chars required")
    banned={norm(x) for e in entries if e.get("task_id")==tid for x in (e.get("banned_approaches") or []) if isinstance(x,str)}
    banned|={norm(e.get("approach","")) for e in entries if e.get("task_id")==tid}
    if isinstance(claim.get("approach"),str) and norm(claim["approach"]) in banned:
        errs.append("approach repeats a prior/banned approach")
    return errs
def main(argv):
    mode=argv[1] if len(argv)>1 else ""
    if mode not in ("verify","claim") or len(argv)<4:
        print("BLOCKED\n- usage: check.py verify|claim <ledger> <claim.json> [--init-task]"); return 1
    ledger,claim_path=argv[2],argv[3]; init="--init-task" in argv
    try: claim=json.load(open(claim_path))
    except Exception as e: print(f"BLOCKED\n- claim unreadable: {e}"); return 1
    if mode=="claim":
        os.makedirs(os.path.dirname(ledger) or ".",exist_ok=True)
        lock=open(ledger+".lock","w"); fcntl.flock(lock,fcntl.LOCK_EX)
        errs=validate(ledger,claim,live=True,init_task=init)
        if errs:
            print("BLOCKED"); [print("-",e) for e in errs]; return 1
        with open(ledger,"a") as fh:
            fh.write(json.dumps(claim,sort_keys=True)+"\n"); fh.flush(); os.fsync(fh.fileno())
        print(f"PASS claim appended attempt {claim['attempt_number']} {claim['task_id']}/{claim['agent']}"); return 0
    errs=validate(ledger,claim,live=False,init_task=init)
    if errs:
        print("BLOCKED"); [print("-",e) for e in errs]; return 1
    print(f"PASS attempt {claim['attempt_number']} {claim['task_id']}/{claim['agent']}"); return 0
if __name__=="__main__": sys.exit(main(sys.argv))
