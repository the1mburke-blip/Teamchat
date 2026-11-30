"""Training-led deterministic GitHub triage. Processes one requested issue per run."""
from __future__ import annotations
import base64, json, os, re, subprocess
from dataclasses import asdict
from enum import Enum
from . import ExecutionResult, Task, TriageAgent, VerificationResult

MARKER = "<!-- triage-agent-loop:v2 issue={number} -->"
AGENTS = {"SOL", "LUNA", "CLAUDE", "DEEPSEEK", "PRIME"}
PROTECTED = {6, 245}
PROTECTED_TERMS = ("icarus runtime", "icarus-pulse", "icarus/", "athena.gs", "operational icarus", "credential leak", "credential rotation", "payment approval")
TRAINING_FILES = ("training.md", "learned.md", "TRAINING_MATRIX.md")

def gh(method, endpoint, payload=None):
    cmd = ["gh", "api", "--method", method, endpoint]
    kw = {"capture_output": True, "text": True, "timeout": 60}
    if payload is not None:
        cmd += ["--input", "-"]
        kw["input"] = json.dumps(payload)
    p = subprocess.run(cmd, check=True, **kw)
    return json.loads(p.stdout) if p.stdout.strip() else {}

def render(x):
    if isinstance(x, Enum): return x.value
    if hasattr(x, "__dataclass_fields__"): return {k: render(v) for k,v in asdict(x).items()}
    if isinstance(x, dict): return {k: render(v) for k,v in x.items()}
    if isinstance(x, (tuple,list)): return [render(v) for v in x]
    return x

def open_issues(repo):
    p = subprocess.run(["gh","api","--paginate","--slurp",f"repos/{repo}/issues?state=open&per_page=100"],
                       check=True,capture_output=True,text=True,timeout=90)
    pages=json.loads(p.stdout)
    pages=pages if pages and isinstance(pages[0],list) else [pages]
    return [i for page in pages for i in page if isinstance(i,dict) and "pull_request" not in i]

def training(repo):
    found=[]
    for path in TRAINING_FILES:
        try:
            raw=gh("GET",f"repos/{repo}/contents/{path}")
            found.append((path,base64.b64decode(raw["content"]).decode("utf-8")))
        except (subprocess.CalledProcessError,KeyError,ValueError):
            continue
    if not any(p=="TRAINING_MATRIX.md" for p,_ in found):
        raise RuntimeError("TRAINING_MATRIX.md unavailable; fail closed before issue writes")
    return found

def requested(i):
    return "[REQUESTED]" in (i.get("title") or "").upper() or bool(
        re.search(r"(?im)^\[STATUS\]\s*REQUESTED\s*$",i.get("body") or ""))

def skip(i):
    n=i["number"]; body=i.get("body") or ""; title=i.get("title") or ""
    objective=re.search(r"(?im)^\[OBJECTIVE\]\s*(.+)$",body)
    targets=re.search(r"(?im)^\[(?:TARGET|TARGET_PATHS)\]\s*(.+)$",body)
    requested_scope=(title+" "+(objective.group(1) if objective else "")+" "+(targets.group(1) if targets else "")).lower()
    protected_targets=("icarus-pulse","icarus runtime","operational icarus","athena.gs","icarus/athena")
    if n in PROTECTED or any(x in requested_scope for x in protected_targets):
        return "protected_scope"
    labels={x.get("name","").lower() for x in i.get("labels",[])}
    if labels & {"owner-only","do-not-triage","icarus-protected","external-handoff"}: return "protected_label"
    if not requested(i): return "not_requested"
    if re.search(r"(?im)^\[ACTIVE_OWNER\]\s*(?!NONE\b).+$",body): return "already_owned"
    return None

def words(s):
    stop={"the","and","for","with","from","this","that","issue","task","agent","owner","none","status","open","closed","requested","known","solution"}
    return {w for w in re.findall(r"[a-z0-9][a-z0-9_.-]{2,}",s.lower()) if w not in stop}

def match_training(issue, files):
    q=words((issue.get("title") or "")+"\n"+(issue.get("body") or ""))
    best={"source":"NONE FOUND","heading":"NONE FOUND","score":0,"finding":"No relevant lesson found.","action":None}
    for path,src in files:
        chunks=re.split(r"(?m)^(#{2,4}\s+.+)$",src)
        for k in range(1,len(chunks),2):
            heading=chunks[k].strip(); body=chunks[k+1] if k+1<len(chunks) else ""
            score=len(q & words(heading+"\n"+body))
            if score<=best["score"]: continue
            recovery=re.search(r"(?im)^-\s*(?:successful_recovery|recovery|fix|resolution)\s*:\s*(.+)$",body)
            finding=recovery.group(1).strip() if recovery else "No explicit successful recovery recorded."
            action=re.search(r"(?im)^\s*TRIAGE_ACTION:\s*(close_issue|comment_issue)\s*$",body)
            action=action.group(1).lower() if action and recovery and not re.search(r"(?i)\b(NONE|UNVERIFIED|PENDING)\b",finding) else None
            best={"source":path,"heading":heading,"score":score,"finding":finding[:450],"action":action}
    if best["score"]<3:
        best={"source":"NONE FOUND","heading":"NONE FOUND","score":0,"finding":"No sufficiently relevant lesson found.","action":None}
    return best

def agent_for(i):
    m=re.search(r"(?im)^\[TO\]\s*\[?([A-Z]+)\]?\s*$",i.get("body") or "")
    return m.group(1) if m and m.group(1) in AGENTS else "SOL"

def ensure_label(repo,label):
    try: gh("GET",f"repos/{repo}/labels/{label}")
    except subprocess.CalledProcessError:
        gh("POST",f"repos/{repo}/labels",{"name":label,"color":"ededed","description":"Agent route from training-led triage"})

def assign(repo,i,lesson):
    n=i["number"]; agent=agent_for(i); label="agent-"+agent.lower()
    ensure_label(repo,label)
    labels={x.get("name","").lower() for x in i.get("labels",[])}
    if label not in labels: gh("POST",f"repos/{repo}/issues/{n}/labels",{"labels":[label]})
    marker=MARKER.format(number=n)
    comments=gh("GET",f"repos/{repo}/issues/{n}/comments?per_page=100")
    existing=next((c for c in comments if marker in (c.get("body") or "")),None)
    if not existing:
        body=(f"{marker}\n## Training-led triage assignment\n"
              f"- Agent route: [{agent}]\n"
              f"- Training lookup: {lesson['source']} / {lesson['heading']} (match score {lesson['score']})\n"
              f"- Finding: {lesson['finding']}\n"
              "- No safe explicit executable GitHub recipe matched. Agent to perform the requested work and post verifiable evidence or a blocker.\n"
              "- Assignment request only; acceptance and resolution are not claimed.")
        created=gh("POST",f"repos/{repo}/issues/{n}/comments",{"body":body})
        cid=created.get("id")
    else: cid=existing.get("id")
    return ExecutionResult(True,"Existing requested issue routed to agent",(f"label:{label}",f"comment:{cid}"),
                           {"issue":str(n),"agent":agent,"label":label,"marker":marker})

def execute_recipe(repo,i,lesson):
    n=i["number"]; action=lesson["action"]
    if action=="close_issue":
        gh("PATCH",f"repos/{repo}/issues/{n}",{"state":"closed","state_reason":"completed"})
    elif action=="comment_issue":
        gh("POST",f"repos/{repo}/issues/{n}/comments",{"body":f"Training-directed action: {lesson['source']} {lesson['heading']} — {lesson['finding']}"})
    else: raise RuntimeError("No permitted training action")
    return ExecutionResult(True,"Training-directed GitHub action executed",(f"action:{action}",),{"issue":str(n),"action":action})

def verify(repo,task,result):
    n=result.details["issue"]; issue=gh("GET",f"repos/{repo}/issues/{n}")
    if "agent" in result.details:
        labels={x.get("name","").lower() for x in issue.get("labels",[])}
        comments=gh("GET",f"repos/{repo}/issues/{n}/comments?per_page=100")
        a=result.details["label"] in labels
        b=any(result.details["marker"] in (c.get("body") or "") for c in comments)
        return VerificationResult(a and b,(f"label_readback:{a}",f"assignment_comment_readback:{b}"),
                                  tuple(x for x,ok in (("label",a),("comment",b)) if not ok))
    ok=issue.get("state")=="closed" if result.details["action"]=="close_issue" else True
    return VerificationResult(ok,(f"issue_state_readback:{issue.get('state')}",),() if ok else ("resolution_not_verified",))

def run_one(repo,issues,files):
    eligible=[i for i in issues if skip(i) is None]
    eligible.sort(key=lambda i:(i.get("created_at",""),i["number"]))
    if not eligible: return {"status":"idle","reason":"no_unowned_requested_issue","scanned":len(issues)}
    issue=eligible[0]; lesson=match_training(issue,files); recipe=bool(lesson["action"])
    task=Task(task_id=f"issue-{issue['number']}",title=issue.get("title") or "",
              description=issue.get("body") or "(empty)",
              capabilities=("github.issue.read","github.issue.triage","github.issue.label","github.issue.comment"),
              proposed_by=(issue.get("user") or {}).get("login") or "unknown",owner_approved=True,
              metadata={"issue":str(issue["number"])})
    executor=lambda _: execute_recipe(repo,issue,lesson) if recipe else assign(repo,issue,lesson)
    runtime=TriageAgent(github_executor=executor,verifier=lambda t,r:verify(repo,t,r))
    record=runtime.intake(task)
    if record.status.value=="ready": record=runtime.dispatch(task.task_id)
    return {"issue":issue["number"],"title":issue.get("title"),"training":lesson,
            "assigned_agent":None if recipe else agent_for(issue),"record":render(record),
            "resolution_claimed":bool(recipe and record.status.value=="pass")}

def main():
    repo=os.environ.get("GITHUB_REPOSITORY","").strip()
    if "/" not in repo: raise SystemExit("GITHUB_REPOSITORY missing or invalid")
    issues=open_issues(repo); files=training(repo); result=run_one(repo,issues,files)
    report={"repository":repo,"open_issue_count":len(issues),"result":result,
            "loop":["find requested issue","retrieve training","execute explicit known recipe or assign agent","fresh readback","report"]}
    rendered=json.dumps(report,indent=2,sort_keys=True)
    with open("triage-report.json","w",encoding="utf-8") as f: f.write(rendered+"\n")
    summary=os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary,"a",encoding="utf-8") as f:
            f.write("# Training-led triage\n\n"+f"- Open issues scanned: {len(issues)}\n")
            f.write(f"- Result: {result.get('status',result.get('record',{}).get('status','unknown'))}\n")
            if result.get("issue"):
                f.write(f"- Issue: #{result['issue']} — {result.get('title','')}\n")
                f.write(f"- Training: {result['training']['source']} / {result['training']['heading']}\n")
                f.write(f"- Agent: {result.get('assigned_agent') or 'training-directed action'}\n")
    print(rendered); return 0

if __name__=="__main__": raise SystemExit(main())
