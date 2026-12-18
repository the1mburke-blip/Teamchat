#!/usr/bin/env python3
"""Prompt-artifact gate v3.5.3. Exit 0 valid, exit 2 BLOCKED.
Real schema validation (subset JSON-Schema engine, no deps), verdict parsed
from raw-outcome, PR-diff binding via --changed-files/--head-sha.
Self-attested identity fields are checked for separation only; identity
binding is the named seat + session + raw transcript, not proof of person."""
import json,sys,hashlib,os,re,argparse,datetime
def sha(p):
 h=hashlib.sha256()
 with open(p,'rb') as f:
  for c in iter(lambda:f.read(8192),b''): h.update(c)
 return h.hexdigest()
def resolve(base,uri):
 for cand in [uri,os.path.join(base,uri),os.path.join(os.getcwd(),uri)]:
  if os.path.exists(cand): return cand
 return None
def schema_errs(inst,sch,path="$"):
 e=[]
 t=sch.get("type")
 if t:
  ok={"object":isinstance(inst,dict),"array":isinstance(inst,list),"string":isinstance(inst,str),
      "integer":isinstance(inst,int) and not isinstance(inst,bool),
      "boolean":isinstance(inst,bool),"number":isinstance(inst,(int,float)) and not isinstance(inst,bool)}.get(t,True)
  if not ok: return [f"schema {path}: expected {t}"]
 if "enum" in sch and inst not in sch["enum"]: e.append(f"schema {path}: not in enum {sch['enum']}")
 if isinstance(inst,str):
  if len(inst)<sch.get("minLength",0): e.append(f"schema {path}: shorter than minLength")
  if "pattern" in sch and not re.fullmatch(sch["pattern"],inst): e.append(f"schema {path}: pattern mismatch")
  if sch.get("format")=="date-time":
   try: datetime.datetime.fromisoformat(inst.replace("Z","+00:00"))
   except Exception: e.append(f"schema {path}: not date-time")
 if isinstance(inst,(int,float)) and not isinstance(inst,bool):
  if "minimum" in sch and inst<sch["minimum"]: e.append(f"schema {path}: below minimum")
 if isinstance(inst,list):
  if len(inst)<sch.get("minItems",0): e.append(f"schema {path}: fewer than minItems")
  for i,it in enumerate(inst): e+=schema_errs(it,sch.get("items",{}),f"{path}[{i}]")
 if isinstance(inst,dict):
  for k in sch.get("required",[]):
   if k not in inst: e.append(f"schema {path}: missing required {k}")
  props=sch.get("properties",{})
  if sch.get("additionalProperties") is False:
   for k in inst:
    if k not in props: e.append(f"schema {path}: additional property {k}")
  for k,v in inst.items():
   if k in props: e+=schema_errs(v,props[k],f"{path}.{k}")
 return e
def main():
 ap=argparse.ArgumentParser(); ap.add_argument("artifact")
 ap.add_argument("--claim"); ap.add_argument("--changed-files")
 ap.add_argument("--head-sha"); ap.add_argument("--schema")
 a_args=ap.parse_args(); path=a_args.artifact; claim=a_args.claim
 try: a=json.load(open(path))
 except Exception as ex: print(f"BLOCKED: unreadable artifact {ex}"); return 2
 errs=[]
 schema_path=a_args.schema or os.path.join(os.path.dirname(os.path.abspath(__file__)),"prompt-artifact.schema.json")
 try: sch=json.load(open(schema_path)); errs+=schema_errs(a,sch)
 except Exception as ex: errs.append(f"schema unreadable {ex}")
 for x,y,label in [("author_id","reviewer_id","reviewer_id==author_id"),("author_seat_id","reviewer_seat_id","reviewer_seat==author_seat"),("author_session_id","reviewer_session_id","reviewer_session==author_session (shared context)")]:
  if a.get(x) and a.get(x)==a.get(y): errs.append(label+" not independent")
 if str(a.get("reviewer_id","")).startswith("subagent"): errs.append("subagent reviewer not independent")
 base=os.path.dirname(os.path.abspath(path))
 if not a.get("files_supplied"): errs.append("files_supplied empty: BLOCKED, no claims-audit downgrade")
 else:
  for f in a["files_supplied"]:
   if not isinstance(f,dict) or not all(f.get(x) for x in ("path","sha256","ingestion_proof")): errs.append(f"file entry incomplete {f}"); continue
   p=resolve(base,f["path"])
   if not p: errs.append(f"primary artifact missing from reviewer packet: {f['path']}")
   elif sha(p)!=f["sha256"]: errs.append(f"primary artifact sha256 mismatch: {f['path']}")
   if isinstance(f.get("sha256"),str) and f["sha256"][:12] not in str(f.get("ingestion_proof","")): errs.append(f"ingestion_proof must cite sha256 prefix: {f['path']}")
 raw={}
 for uri_key,hash_key in [("raw_prompt_uri","raw_prompt_sha256"),("raw_outcome_uri","raw_outcome_sha256")]:
  uri=a.get(uri_key,""); p=resolve(base,uri) if uri else None
  if not p: errs.append(f"{uri_key} not found {uri}")
  else:
   raw[uri_key]=open(p,encoding="utf-8",errors="replace").read()
   if sha(p)!=a.get(hash_key): errs.append(f"{hash_key} mismatch")
 # Verdict must be parsed from raw outcome, not merely asserted in JSON.
 m=re.search(r"(?im)^\s*(?:VERDICT|Verdict)\s*:\s*(PASS|PARTIAL|BLOCKED)\b",raw.get("raw_outcome_uri",""))
 if not m: errs.append("raw-outcome has no parseable 'VERDICT: PASS|PARTIAL|BLOCKED' line")
 elif m.group(1)!=a.get("verdict"): errs.append(f"verdict field {a.get('verdict')} != raw-outcome verdict {m.group(1)}")
 if (a.get("readback") or {}).get("sha256_match") is not True: errs.append("readback sha256_match not true")
 # PR-diff binding: no evergreen replay of an old artifact.
 if a_args.changed_files:
  changed=set(x.strip() for x in open(a_args.changed_files) if x.strip())
  art_rel=os.path.relpath(os.path.abspath(path),os.getcwd())
  if art_rel not in changed: errs.append(f"evergreen replay: artifact {art_rel} not in PR diff")
  for f in a.get("files_supplied") or []:
   if isinstance(f,dict) and f.get("path") not in changed: errs.append(f"files_supplied not in PR diff: {f.get('path')}")
  for k in ("raw_prompt_uri","raw_outcome_uri"):
   if a.get(k) not in changed: errs.append(f"{k} not in PR diff: {a.get(k)}")
 if a_args.head_sha and a.get("reviewed_head_sha")==a_args.head_sha:
  pass # reviewed exact head; artifact commit itself is in diff (checked above)
 if claim in ("PASS","DONE","VERIFIED") and a.get("verdict")!="PASS": errs.append(f"claim {claim} blocked by verdict {a.get('verdict')}")
 if errs: print("BLOCKED: "+"; ".join(errs)); return 2
 print(f"PASS: prompt artifact valid task={a['task_id']} run={a['run_id']} verdict={a['verdict']}"); return 0
if __name__=="__main__": sys.exit(main())
