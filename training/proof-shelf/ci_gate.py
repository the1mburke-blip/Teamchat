#!/usr/bin/env python3
"""CI gate v3.5.3: PR-diff scoped. Old PASS artifacts outside the diff
cannot satisfy a STATUS: PASS claim (no evergreen replay). Claim text is
read from PR title/body AND every commit message in the PR range."""
import os,re,subprocess,sys,tempfile,glob
def run(cmd): return subprocess.check_output(cmd,text=True)
def main():
 base=os.environ["BASE_SHA"]; head=os.environ["HEAD_SHA"]
 changed=run(["git","diff","--name-only",f"{base}...{head}"]).splitlines()
 with tempfile.NamedTemporaryFile("w",delete=False) as tf:
  tf.write("\n".join(changed)); cf=tf.name
 claim_text=os.environ.get("PR_TITLE","")+"\n"+os.environ.get("PR_BODY","")+"\n"+run(["git","log","--format=%B",f"{base}..{head}"])
 claims_pass=bool(re.search(r"STATUS:\s*PASS\b",claim_text))
 artifacts=[p for p in changed if re.fullmatch(r"training/proof-shelf/(?!fixtures/).+/prompt-artifact\.json",p)]
 fail=0; pass_ok=False
 for art in artifacts:
  import json
  try: reviewed=json.load(open(art)).get("reviewed_head_sha","")
  except Exception: reviewed=""
  # reviewed sha must be in PR range and no non-proof-shelf file may
  # change between reviewed sha and head (review binds to exact code).
  if reviewed:
   anc=subprocess.call(["git","merge-base","--is-ancestor",reviewed,head])==0
   drift=[p for p in run(["git","diff","--name-only",f"{reviewed}..{head}"]).splitlines() if not p.startswith("training/proof-shelf/")] if anc else ["<reviewed sha not ancestor>"]
   if drift: print(f"BLOCKED: reviewed_head_sha {reviewed} drift/non-ancestor: {drift}"); fail=1
  r=subprocess.call([sys.executable,"training/proof-shelf/validate_prompt_artifact.py",art,"--changed-files",cf,"--head-sha",head]+(["--claim","PASS"] if claims_pass else []))
  if r!=0: fail=1
  else:
   import json
   if json.load(open(art)).get("verdict")=="PASS": pass_ok=True
 if claims_pass and not pass_ok:
  print("BLOCKED: STATUS: PASS claim without a valid PASS prompt artifact IN THIS PR DIFF"); fail=1
 print(f"changed={len(changed)} artifacts_in_diff={artifacts} claims_pass={claims_pass} pass_ok={pass_ok}")
 return fail
if __name__=="__main__": sys.exit(main())
