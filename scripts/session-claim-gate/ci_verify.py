#!/usr/bin/env python3
"""CI: ledger append-only vs base, no forged exceptions. Usage: ci_verify.py <base_dir> <head_dir>"""
import os,sys,json
def lines(p):
    return [l for l in open(p).read().splitlines() if l.strip()] if os.path.exists(p) else []
base,head=sys.argv[1],sys.argv[2]; errs=[]
for fn in os.listdir(base) if os.path.isdir(base) else []:
    if fn.endswith(".jsonl"):
        b=lines(os.path.join(base,fn)); h=lines(os.path.join(head,fn))
        if h[:len(b)]!=b: errs.append(f"{fn}: existing ledger lines deleted/modified/reordered")
for fn in os.listdir(head) if os.path.isdir(head) else []:
    if fn.endswith(".jsonl"):
        for l in lines(os.path.join(head,fn)):
            e=json.loads(l)
            if e.get("type")=="owner_exception" and e.get("verified_by_workflow")!="exception-approval":
                errs.append(f"{fn}: forged owner_exception")
if errs:
    print("BLOCKED"); [print("-",e) for e in errs]; sys.exit(1)
print("PASS ledgers append-only, no forged exceptions")
