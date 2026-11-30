import json, os, re, subprocess, time, urllib.request
from urllib.error import HTTPError
from pathlib import Path, PurePosixPath
REPO=os.environ["GITHUB_REPOSITORY"]
MODEL="particle-ai/particle-1:free"
DENIED={".git",".github","icarus","dsh","secrets"}
def run(a,data=None,timeout=90):
 return subprocess.run(a,input=data,text=True,capture_output=True,timeout=timeout)
def api(p):
 r=run(["gh","api",p],timeout=60)
 if r.returncode: raise RuntimeError(r.stderr[-1000:])
 return json.loads(r.stdout)
def pages(p):
 r=run(["gh","api","--paginate","--slurp",p],timeout=120)
 if r.returncode: raise RuntimeError(r.stderr[-1000:])
 data=json.loads(r.stdout)
 return [item for page in data for item in page] if data and isinstance(data[0],list) else data
def request_completion(payload,key):
 url="https://openrouter.ai/api/v1/chat/completions"
 for attempt in range(3):
  req=urllib.request.Request(url,data=json.dumps(payload).encode(),headers={"Authorization":"Bearer "+key,"Content-Type":"application/json","HTTP-Referer":"https://github.com/"+REPO})
  try:
   with urllib.request.urlopen(req,timeout=120) as res: return json.loads(res.read().decode())
  except HTTPError as e:
   if e.code not in (429,503) or attempt==2: raise
   retry=e.headers.get("Retry-After") if e.headers else None
   try: delay=max(1,min(180,float(retry))) if retry else 60*(attempt+1)
   except (TypeError,ValueError): delay=60*(attempt+1)
   time.sleep(delay)
 raise RuntimeError("OpenRouter retries exhausted")
def validate_repo_path(p):
 q=PurePosixPath(str(p).replace("\\","/"))
 if not p or q.is_absolute() or any(x in ("",".","..") for x in q.parts) or q.parts[0].lower() in DENIED or q.name.startswith(".env") or q.suffix in {".pem",".key"}: raise ValueError("protected/noncanonical path")
 return str(q)
def main():
 report={"status":"NO_ELIGIBLE_ISSUE","repository":REPO,"results":[]}
 try:
  issues=pages(f"repos/{REPO}/issues?state=open&per_page=100&sort=created&direction=asc")
  for issue in issues:
   n=int(issue["number"]); body=str(issue.get("body") or ""); title=str(issue.get("title") or "")
   labels={str(x.get("name","")).casefold() for x in issue.get("labels",[])}
   if "pull_request" in issue or issue.get("assignees") or n in {6,99,182,245} or "triage-agent-task:v2 source=" in body or labels & {"external-handoff","triage-agent-active"}: continue
   if any(x in (title+"\n"+body).lower() for x in ("icarus runtime","icarus harness","owner-only","owner only","athena","dsh/cordis")): continue
   cs=pages(f"repos/{REPO}/issues/{n}/comments?per_page=100")
   if not any(f"<!-- triage-agent:v2 source={n} -->" in str(c.get("body") or "") for c in cs): continue
   attempts=[(i,c) for i,c in enumerate(cs) if "<!-- triage-agent-handoff:v1 -->" in str(c.get("body") or "")]
   if attempts:
    last_i,_=attempts[-1]
    if not any(str(c.get("user",{}).get("login",""))!="github-actions[bot]" for c in cs[last_i+1:]): continue
   tasks=[t for t in issues if f"triage-agent-task:v2 source={n}" in str(t.get("body") or "")]
   claimed=False
   for task in tasks:
    tcs=pages(f"repos/{REPO}/issues/{task['number']}/comments?per_page=100")
    for c in tcs:
     cb=str(c.get("body") or ""); actor=str(c.get("user",{}).get("login") or "")
     owner=re.search(r"(?im)^\[ACTIVE_OWNER\]\s*(?!NONE\b)([A-Z0-9_-]+)",cb)
     principal=re.search(r"(?im)^\[?ACTOR_PRINCIPAL\]?:?\s*(\S+)",cb)
     if actor and actor!="github-actions[bot]" and re.search(r"(?im)^\[STATUS\]\s*CLAIMED\b",cb) and owner and principal and principal.group(1).casefold()==actor.casefold(): claimed=True
   if claimed: continue
   prior=re.search(r"(?im)^Active resolution PR: #([0-9]+)\s*$","\n".join(str(c.get("body") or "") for c in cs))
   if prior:
    pr=api(f"repos/{REPO}/pulls/{prior.group(1)}")
    if pr.get("state")=="open" and not pr.get("merged_at"): continue
   words=[w for w in re.findall(r"[a-zA-Z_][a-zA-Z0-9_]{2,}",(title+" "+body).lower()) if w not in {"the","and","for","with","from","this","that","issue","teamchat","please","need","should","add","fix","update"}]
   paths=[]
   for word in words[:8]:
    g=run(["git","grep","-Il","-e",word,"--",":(exclude).github",":(exclude)icarus",":(exclude)dsh"],timeout=20)
    for p in g.stdout.splitlines():
     try: p=validate_repo_path(p)
     except ValueError: continue
     if p not in paths and Path(p).is_file(): paths.append(p)
     if len(paths)>=6: break
    if len(paths)>=6: break
   snippets=[]
   for p in paths:
    snippets.append("\n--- "+p+" ---\n"+Path(p).read_text(encoding="utf-8",errors="replace")[:6000])
   prompt={"repo":REPO,"issue":n,"title":title,"body":body[:9000],"comments":"\n".join(str(c.get("body") or "")[:1500] for c in cs[-8:]),"tree":run(["git","ls-files"]).stdout[:10000],"source":"\n".join(snippets)[:30000]}
   key=os.environ["OPENROUTER_API_KEY"]
   payload={"model":MODEL,"temperature":0.1,"max_tokens":7000,"response_format":{"type":"json_object"},"messages":[{"role":"system","content":"Actively solve this GitHub issue. Return JSON only: requires_handoff boolean, summary string, patch string. If the issue requires external account access, live service checks, credentials, or clarification outside this repository, set requires_handoff true and return an empty patch. Otherwise provide a unified git diff for repository work. Minimal changes only. Never touch .github, icarus, dsh, secrets, credentials or owner-only scope. Never delete or rename files. Never claim tests ran."},{"role":"user","content":json.dumps(prompt)}]}
   try:
    answer=request_completion(payload,key)
   except HTTPError as e:
    if e.code not in (429,503): raise
    summary=f"Automated resolution was rate-limited by OpenRouter (HTTP {e.code}) after bounded Retry-After-aware retries. Existing triage task remains available for another agent; no resolution was claimed."
    task_refs=", ".join("#"+str(t["number"]) for t in tasks) or "none found"
    note="<!-- triage-agent-handoff:v1 -->\n[STATUS] HANDOFF_REQUIRED\n"+summary+"\nExisting handoff task issue(s): "+task_refs
    posted=run(["gh","api","--method","POST",f"repos/{REPO}/issues/{n}/comments","-f","body="+note])
    if posted.returncode: raise RuntimeError("rate-limit handoff receipt failed: "+posted.stderr[-1000:])
    check=api(f"repos/{REPO}/issues/{n}/comments?per_page=100")
    if not any("<!-- triage-agent-handoff:v1 -->" in str(c.get("body") or "") and summary in str(c.get("body") or "") for c in check): raise RuntimeError("rate-limit handoff receipt readback failed")
    report["results"].append({"issue":n,"status":"HANDOFF_REQUIRED","summary":summary,"task_issues":[int(t["number"]) for t in tasks]})
    continue
   proposal=json.loads(answer["choices"][0]["message"]["content"])
   patch=str(proposal.get("patch") or "")
   if proposal.get("requires_handoff") or not patch:
    summary=str(proposal.get("summary") or "This issue needs work or information outside the repository.")[:1500]
    note="<!-- triage-agent-handoff:v1 -->\\n[STATUS] HANDOFF_REQUIRED\\n"+summary
    posted=run(["gh","api","--method","POST",f"repos/{REPO}/issues/{n}/comments","-f","body="+note])
    if posted.returncode: raise RuntimeError("handoff receipt failed: "+posted.stderr[-1000:])
    check=api(f"repos/{REPO}/issues/{n}/comments?per_page=100")
    if not any("<!-- triage-agent-handoff:v1 -->" in str(c.get("body") or "") and summary in str(c.get("body") or "") for c in check): raise RuntimeError("handoff receipt readback failed")
    report["results"].append({"issue":n,"status":"HANDOFF_REQUIRED","summary":summary})
    continue
   if not patch.startswith("diff --git ") or len(patch)>50000 or "deleted file mode" in patch or "rename from " in patch: raise RuntimeError("invalid/deleting patch")
   for line in patch.splitlines():
    if line.startswith(("diff --git ","--- ","+++ ")):
     for t in line.split()[2:]:
      p=t[2:] if t.startswith(("a/","b/")) else t
      if p!="/dev/null": validate_repo_path(p)
   chk=run(["git","apply","--check","-"],patch)
   if chk.returncode: raise RuntimeError("patch check: "+chk.stderr[-1000:])
   app=run(["git","apply","-"],patch)
   if app.returncode: raise RuntimeError("patch apply: "+app.stderr[-1000:])
   changed=sorted(set(run(["git","diff","--name-only"]).stdout.splitlines()+run(["git","ls-files","--others","--exclude-standard"]).stdout.splitlines()))
   if not changed: raise RuntimeError("empty patch")
   if run(["git","diff","--check"]).returncode: raise RuntimeError("diff check failed")
   py=[p for p in changed if p.endswith(".py")]
   if py and run(["python","-m","py_compile",*py],timeout=90).returncode: raise RuntimeError("python compile failed")
   branch=f"triage-agent/issue-{n}-active-{os.getenv('GITHUB_RUN_ID','manual')}"
   title_pr=f"Resolve issue #{n}: {title[:100]}"
   summary=str(proposal.get("summary") or "Implementation proposed for review.")[:2500]
   for cmd in (["git","checkout","-b",branch],["git","add","--",*changed],["git","commit","-m",title_pr],["git","push","origin",branch]):
    r=run(cmd,timeout=180)
    if r.returncode: raise RuntimeError("publish failed: "+r.stderr[-1200:])
   pr=run(["gh","pr","create","--base","main","--head",branch,"--title",title_pr,"--body",f"{summary}\n\nRefs #{n}; source issue remains open pending review and verification."],timeout=120)
   if pr.returncode: raise RuntimeError("PR create failed: "+pr.stderr[-1200:])
   url=pr.stdout.strip().splitlines()[-1]
   read=run(["gh","pr","view",url,"--json","number,url,state,headRefName,baseRefName"])
   if read.returncode: raise RuntimeError("PR readback failed")
   data=json.loads(read.stdout)
   if data.get("state")!="OPEN" or data.get("baseRefName")!="main": raise RuntimeError("PR readback mismatch")
   marker="<!-- triage-agent-active-pr:v1 -->"
   note=f"{marker}\n[STATUS] ACTIVE_RESOLUTION_PR_OPEN\nActive resolution PR: #{data['number']}\nExecutor: Teamchat active triage ({MODEL})\nSummary: {summary}\nSource issue remains open pending review, merge and post-merge verification."
   posted=run(["gh","api","--method","POST",f"repos/{REPO}/issues/{n}/comments","-f","body="+note])
   if posted.returncode: raise RuntimeError("issue receipt failed")
   check=api(f"repos/{REPO}/issues/{n}/comments?per_page=100")
   if not any(marker in str(c.get("body") or "") and f"#{data['number']}" in str(c.get("body") or "") for c in check): raise RuntimeError("receipt readback failed")
   report["results"].append({"issue":n,"status":"PR_OPEN","pr_number":data["number"],"pr_url":data["url"],"summary":summary,"changed_files":changed})
  if report["results"]:
   report["status"]="PROCESSED"
  else:
   report["status"]="NO_ELIGIBLE_ISSUE"
 except Exception as e:
  report={"status":"BLOCKED","repository":REPO,"error":type(e).__name__+": "+str(e)[:1500]}
 Path("active-resolution-report.json").write_text(json.dumps(report,indent=2)+"\n")
 print(json.dumps(report,indent=2))
 if report["status"]=="BLOCKED": raise SystemExit(1)
if __name__=="__main__": main()
