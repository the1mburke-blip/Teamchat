#!/usr/bin/env python3
"""Prompt-artifact gate v3.5.2. Exit 0 valid, exit 2 BLOCKED.
Mechanical independence: distinct author/reviewer id, seat AND session;
reviewer packet primary artifacts must exist locally with matching sha256."""
import json,sys,hashlib,os,re
def sha(p):
 h=hashlib.sha256()
 with open(p,'rb') as f:
  for c in iter(lambda:f.read(8192),b''): h.update(c)
 return h.hexdigest()
def resolve(base,uri):
 for cand in [uri, os.path.join(base,uri), os.path.join(os.getcwd(),uri)]:
  if os.path.exists(cand): return cand
 return None
def main():
 if len(sys.argv)<2: print("BLOCKED: no artifact"); return 2
 path=sys.argv[1]; claim=sys.argv[sys.argv.index('--claim')+1] if '--claim' in sys.argv else None
 try: a=json.load(open(path))
 except Exception as e: print(f"BLOCKED: unreadable artifact {e}"); return 2
 errs=[]
 req=["task_id","run_id","attempt_number","operator_id","author_id","reviewer_id","author_seat_id","reviewer_seat_id","author_session_id","reviewer_session_id","model_snapshot_id","timestamp_utc","raw_prompt_uri","raw_prompt_sha256","files_supplied","raw_outcome_uri","raw_outcome_sha256","exit_status","verdict","readback"]
 for k in req:
  if k not in a or a[k] in (None,"",[]): errs.append(f"missing {k}")
 for x,y,label in [("author_id","reviewer_id","reviewer_id==author_id"),("author_seat_id","reviewer_seat_id","reviewer_seat==author_seat"),("author_session_id","reviewer_session_id","reviewer_session==author_session (shared context)")]:
  if a.get(x) and a.get(x)==a.get(y): errs.append(label+" not independent")
 if str(a.get("reviewer_id","")).startswith("subagent"): errs.append("subagent reviewer not independent")
 base=os.path.dirname(os.path.abspath(path))
 if not a.get("files_supplied"): errs.append("files_supplied empty: BLOCKED, no claims-audit downgrade")
 else:
  for f in a["files_supplied"]:
   if not all(f.get(x) for x in ("path","sha256","ingestion_proof")): errs.append(f"file entry incomplete {f}"); continue
   if not re.fullmatch(r"[a-f0-9]{64}",f["sha256"]): errs.append("file sha256 malformed"); continue
   p=resolve(base,f["path"])
   if not p: errs.append(f"primary artifact missing from reviewer packet: {f['path']}")
   elif sha(p)!=f["sha256"]: errs.append(f"primary artifact sha256 mismatch: {f['path']}")
   if f["sha256"][:12] not in f["ingestion_proof"]: errs.append(f"ingestion_proof must cite sha256 prefix: {f['path']}")
 for uri_key,hash_key in [("raw_prompt_uri","raw_prompt_sha256"),("raw_outcome_uri","raw_outcome_sha256")]:
  uri=a.get(uri_key,""); p=resolve(base,uri) if uri else None
  if not p: errs.append(f"{uri_key} not found {uri}")
  elif sha(p)!=a.get(hash_key): errs.append(f"{hash_key} mismatch")
 if a.get("verdict") not in ("PASS","PARTIAL","BLOCKED"): errs.append("verdict invalid")
 if (a.get("readback") or {}).get("sha256_match") is not True: errs.append("readback sha256_match not true")
 if claim in ("PASS","DONE","VERIFIED") and a.get("verdict")!="PASS": errs.append(f"claim {claim} blocked by verdict {a.get('verdict')}")
 if errs: print("BLOCKED: "+"; ".join(errs)); return 2
 print(f"PASS: prompt artifact valid task={a['task_id']} run={a['run_id']} verdict={a['verdict']}"); return 0
if __name__=="__main__": sys.exit(main())
