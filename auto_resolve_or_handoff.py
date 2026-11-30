#!/usr/bin/env python3
"""Execute an issue's explicit command and verification contract, or hand it to an agent."""
import json, os, re, subprocess, sys
from datetime import datetime, timezone
from pathlib import Path

REPO=os.environ["GITHUB_REPOSITORY"]
ROOT=f"repos/{REPO}"
REPORT={"repository":REPO,"started_at":datetime.now(timezone.utc).isoformat(),"processed":[]}
def stamp(): return datetime.now(timezone.utc).isoformat()
def api(args, payload=None):
    cmd=["gh","api",*args]
    if payload is not None: cmd += ["--input","-"]
    p=subprocess.run(cmd,input=json.dumps(payload) if payload is not None else None,text=True,capture_output=True,timeout=90)
    if p.returncode: raise RuntimeError(f"GitHub API exit {p.returncode}: {p.stderr[-3000:]}")
    return json.loads(p.stdout) if p.stdout.strip() else {}
def pages(path):
    p=subprocess.run(["gh","api","--paginate","--slurp",path],text=True,capture_output=True,timeout=180)
    if p.returncode: raise RuntimeError(f"GitHub list exit {p.returncode}: {p.stderr[-3000:]}")
    data=json.loads(p.stdout or "[]")
    return [v for page in data for v in page] if data and isinstance(data[0],list) else data
def contract(body,name):
    m=re.search(r"(?ms)^\x60\x60\x60"+re.escape(name)+r"\s*\n(.*?)\n\x60\x60\x60",body)
    if not m: return None
    v=json.loads(m.group(1))
    if not isinstance(v,list) or not v or not all(isinstance(x,str) and x for x in v):
        raise ValueError(name+" must be a non-empty JSON argv array")
    return v
def execute(argv):
    env=os.environ.copy()
    for k in ("GH_TOKEN","GITHUB_TOKEN","ACTIONS_RUNTIME_TOKEN"): env.pop(k,None)
    started=stamp()
    try:
        p=subprocess.run(argv,cwd=os.getcwd(),env=env,text=True,capture_output=True,timeout=300)
        return {"started_at":started,"finished_at":stamp(),"argv":argv,"exit_code":p.returncode,"stdout":p.stdout[-10000:],"stderr":p.stderr[-10000:]}
    except subprocess.TimeoutExpired as e:
        return {"started_at":started,"finished_at":stamp(),"argv":argv,"exit_code":124,"stdout":str(e.stdout or "")[-10000:],"stderr":(str(e.stderr or "")+"\nTIMEOUT after 300 seconds")[-10000:]}
def handoff(issue,reason,attempts,open_issues):
    n=int(issue["number"]); marker=f"<!-- auto-resolver-handoff:issue-{n} -->"; when=stamp()
    body=(f"{marker}\nSource issue: #{n} ({issue.get('html_url','')})\n\n"
          f"**Exact blocker**\n{reason}\n\n**Timestamped attempts (UTC)**\n"
          f"```json\n{json.dumps(attempts,indent=2)}\n```\n\n"
          "**Next action:** An available agent must inspect the source issue, obtain missing tools, permissions or credentials through its authorized route, complete the work, and report physical evidence on the source issue. Keep the source open until independently verified.\n"
          f"Created: {when}")
    prior=next((x for x in open_issues if marker in str(x.get("body") or "")),None)
    task=prior or api(["--method","POST",f"{ROOT}/issues"],{"title":f"[HANDOFF] Blocker on Issue #{n}","body":body})
    tn=int(task["number"]); url=task.get("html_url") or f"https://github.com/{REPO}/issues/{tn}"
    api(["--method","POST",f"{ROOT}/issues/{tn}/comments"],{"body":f"Handoff record updated {when}.\n\n{body}"})
    api(["--method","POST",f"{ROOT}/issues/{n}/comments"],{"body":f"Execution handoff created/updated: {url}\nExact blocker: {reason}"})
    return {"handoff_issue":tn,"handoff_url":url,"reason":reason}
def main():
    all_issues=pages(f"{ROOT}/issues?state=open&per_page=100")
    open_issues=[x for x in all_issues if "pull_request" not in x]
    for issue in open_issues:
        title=str(issue.get("title") or "")
        labels={str(x.get("name") or "").casefold() for x in issue.get("labels",[])}
        if title.startswith("[HANDOFF]") or "agent-handoff" in labels: continue
        n=int(issue["number"]); marker=f"<!-- auto-resolver-handoff:issue-{n} -->"\n        if any(marker in str(x.get("body") or "") for x in open_issues):\n            print(json.dumps({"issue":n,"status":"AWAITING_EXISTING_HANDOFF"}),flush=True)\n            continue\n        row={"issue":n,"title":title,"started_at":stamp(),"attempts":[]}
        try:
            body=str(issue.get("body") or "")
            cmd=contract(body,"AUTO_RESOLVE_COMMAND")
            verify=contract(body,"AUTO_RESOLVE_VERIFY")
            if cmd is None:
                row.update({"status":"HANDOFF",**handoff(issue,"No explicit AUTO_RESOLVE_COMMAND execution contract is present.",row["attempts"],open_issues)})
            elif verify is None:
                row.update({"status":"HANDOFF",**handoff(issue,"AUTO_RESOLVE_VERIFY is missing; execution cannot be accepted as resolved.",row["attempts"],open_issues)})
            else:
                result=execute(cmd); row["attempts"].append(result)
                if result["exit_code"] != 0:
                    row.update({"status":"HANDOFF",**handoff(issue,f"Resolution command exited {result['exit_code']}.",row["attempts"],open_issues)})
                else:
                    check=execute(verify); row["attempts"].append(check)
                    if check["exit_code"] != 0:
                        row.update({"status":"HANDOFF",**handoff(issue,f"Verification command exited {check['exit_code']}.",row["attempts"],open_issues)})
                    else:
                        closed=api(["--method","PATCH",f"{ROOT}/issues/{n}"],{"state":"closed","state_reason":"completed"})
                        if closed.get("state")!="closed": raise RuntimeError("Issue close readback did not confirm closed")
                        row.update({"status":"RESOLVED_VERIFIED","closed_at":stamp()})
        except Exception as e:
            row.update({"status":"ERROR","error":f"{type(e).__name__}: {e}"})
        row["finished_at"]=stamp(); REPORT["processed"].append(row); print(json.dumps(row),flush=True)
    counts={}
    for x in REPORT["processed"]: counts[x["status"]]=counts.get(x["status"],0)+1
    REPORT.update({"finished_at":stamp(),"counts":counts,"status":"COMPLETED" if counts.get("ERROR",0)==0 else "COMPLETED_WITH_ERRORS"})
    Path("auto-resolver-report.json").write_text(json.dumps(REPORT,indent=2)+"\n")
    print(json.dumps({"status":REPORT["status"],"counts":counts}),flush=True)
    return 1 if counts.get("ERROR",0) else 0
if __name__=="__main__":
    try: sys.exit(main())
    except Exception as e:
        print(json.dumps({"status":"FATAL","error":f"{type(e).__name__}: {e}"}),file=sys.stderr); sys.exit(1)
