#!/usr/bin/env python3
"""Hard-block PASS/DONE/VERIFIED claims lacking valid prompt artifact. Exit 2=BLOCKED."""
import json,sys,hashlib,os,re
def sha(p):
 h=hashlib.sha256()
 with open(p,'rb') as f:
  for c in iter(lambda:f.read(8192),b''): h.update(c)
 return h.hexdigest()
def main():
 if len(sys.argv)<2: print("BLOCKED: no artifact"); return 2
 path=sys.argv[1]; claim=None
 if '--claim' in sys.argv: claim=sys.argv[sys.argv.index('--claim')+1]
 try: a=json.load(open(path))
 except Exception as e: print(f"BLOCKED: unreadable artifact {e}"); return 2
 errs=[]
 req=["task_id","run_id","attempt_number","operator_id","author_id","reviewer_id","model_snapshot_id","seat_id","timestamp_utc","raw_prompt_uri","raw_prompt_sha256","files_supplied","raw_outcome_uri","raw_outcome_sha256","exit_status","verdict","readback"]
 for k in req:
  if k not in a or a[k] in (None,"",[]): errs.append(f"missing {k}")
 if a.get("author_id")==a.get("reviewer_id"): errs.append("reviewer_id==author_id not independent")
 if not a.get("files_supplied"): errs.append("files_supplied empty: BLOCKED, no claims-audit downgrade")
 else:
  for f in a["files_supplied"]:
   if not all(f.get(x) for x in ("path","sha256","ingestion_proof")): errs.append(f"file entry incomplete {f}")
   elif not re.fullmatch(r"[a-f0-9]{64}",f["sha256"]): errs.append("file sha256 malformed")
 base=os.path.dirname(os.path.abspath(path))
 for uri_key,hash_key in [("raw_prompt_uri","raw_prompt_sha256"),("raw_outcome_uri","raw_outcome_sha256")]:
  uri=a.get(uri_key,"")
  if uri and not uri.startswith(("http://","https://")):
   p=uri if os.path.isabs(uri) else os.path.join(base,uri)
   if not os.path.exists(p): errs.append(f"{uri_key} not found {uri}")
   elif sha(p)!=a.get(hash_key): errs.append(f"{hash_key} mismatch")
 if a.get("verdict") not in ("PASS","PARTIAL","BLOCKED"): errs.append("verdict invalid")
 rb=a.get("readback") or {}
 if rb.get("sha256_match") is not True: errs.append("readback sha256_match not true")
 if claim in ("PASS","DONE","VERIFIED") and a.get("verdict")!="PASS": errs.append(f"claim {claim} blocked by verdict {a.get('verdict')}")
 if errs:
  print("BLOCKED: "+"; ".join(errs)); return 2
 print(f"PASS: prompt artifact valid task={a['task_id']} run={a['run_id']} verdict={a['verdict']}"); return 0
if __name__=="__main__": sys.exit(main())
