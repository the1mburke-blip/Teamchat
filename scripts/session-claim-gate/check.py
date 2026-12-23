#!/usr/bin/env python3
"""Session-claim gate validator. Exit 0 = claim may start, 1 = blocked."""
import json, sys
CAP=3
REQ=["task_id","agent","session_started_utc","attempt_number","previous_failures","banned_approaches","approach"]
def main(ledger_path, claim_path):
    entries=[]
    try:
        for line in open(ledger_path):
            line=line.strip()
            if line: entries.append(json.loads(line))
    except FileNotFoundError:
        entries=[]
    claim=json.load(open(claim_path))
    errs=[]
    for f in REQ:
        if f not in claim or claim[f] in ("",None): errs.append(f"missing field: {f}")
    mine=[e for e in entries if e.get("task_id")==claim.get("task_id") and e.get("agent")==claim.get("agent") and e.get("type")!="owner_exception"]
    expected=len(mine)+1
    if claim.get("attempt_number")!=expected:
        errs.append(f"attempt_number {claim.get('attempt_number')} != ledger count+1 ({expected}): unlogged respawn or reset")
    cap=CAP
    for e in entries:
        if e.get("type")=="owner_exception" and e.get("task_id")==claim.get("task_id"):
            cap=max(cap,int(e.get("new_cap",CAP)))
    if isinstance(claim.get("attempt_number"),int) and claim["attempt_number"]>cap:
        errs.append(f"attempt {claim['attempt_number']} exceeds cap {cap}: escalate, do not start")
    if expected>1 and not claim.get("boundary_admission"):
        errs.append("boundary_admission required on attempt>1: state what boundary previous session hit")
    banned=set()
    for e in mine: banned.update(e.get("banned_approaches") or [])
    if claim.get("approach") in banned:
        errs.append(f"approach repeats banned failed approach: {claim.get('approach')}")
    if errs:
        print("BLOCKED"); [print("-",e) for e in errs]; return 1
    print(f"PASS attempt {expected} of cap {cap} for {claim['task_id']}/{claim['agent']}"); return 0
if __name__=="__main__":
    sys.exit(main(sys.argv[1],sys.argv[2]))
