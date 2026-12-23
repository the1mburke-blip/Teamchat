#!/usr/bin/env python3
import os,sys,json
sys.path.insert(0,os.path.dirname(__file__))
def lines(p): return [l for l in open(p).read().splitlines() if l.strip()] if os.path.exists(p) else []
base,head=sys.argv[1],sys.argv[2]; errs=[]
for fn in sorted(os.listdir(head)) if os.path.isdir(head) else []:
    if not fn.endswith(".jsonl"): continue
    b=lines(os.path.join(base,fn)); h=lines(os.path.join(head,fn))
    if h[:len(b)]!=b: errs.append(f"{fn}: ledger lines deleted/modified/reordered")
    for l in h[len(b):]:
        try: e=json.loads(l)
        except Exception: errs.append(f"{fn}: malformed appended line"); continue
        if not isinstance(e,dict): errs.append(f"{fn}: appended line not object"); continue
        if e.get("type")=="owner_exception": errs.append(f"{fn}: owner_exception introduced in PR (forgery rejected)")
for fn in sorted(os.listdir(base)) if os.path.isdir(base) else []:
    if fn.endswith(".jsonl") and not os.path.exists(os.path.join(head,fn)):
        errs.append(f"{fn}: ledger deleted")
if errs:
    print("BLOCKED"); [print("-",e) for e in errs]; sys.exit(1)
print("PASS ledgers append-only, no PR-introduced exceptions")
