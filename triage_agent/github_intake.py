"""Training-led issue triage: documented response or explicit, verified SOL handoff."""
from __future__ import annotations
import json, os, re, subprocess
from pathlib import Path
from typing import Any
from triage_agent import AgentProfile, ExecutionResult, Task, TaskStatus, TriageAgent, VerificationResult

HANDOFF_AGENT="SOL"
HANDOFF_CAPABILITY="agent.issue.handoff"
HANDOFF_MARKER="<!-- triage-handoff:v2 issue={number} -->"
RECIPE_MARKER="<!-- triage-recipe:v1 issue={number} -->"
PROTECTED_ISSUES={6,245}
PROTECTED_TERMS=("icarus","athena","dsh/cordis","owner-only","owner only")
TRAINING_DIR=Path("training")
LEARNED_FILE=Path("icarus/memory/learned.md")

def gh(method: str, endpoint: str, payload: dict[str,Any]|None=None):
    method=method.upper()
    if method not in {"GET","POST"}: raise RuntimeError("Only reads and issue comments are permitted")
    if method=="POST" and not re.fullmatch(r"repos/[^/]+/[^/]+/issues/\d+/comments",endpoint):
        raise RuntimeError("Only issue comments are permitted")
    cmd=["gh","api","--method",method,endpoint]
    kw={"check":True,"capture_output":True,"text":True,"timeout":60}
    if payload is not None: cmd += ["--input","-"]; kw["input"]=json.dumps(payload)
    out=subprocess.run(cmd,**kw).stdout
    return json.loads(out) if out.strip() else {}

def paginated(endpoint: str):
    raw=subprocess.run(["gh","api","--paginate","--slurp",endpoint],check=True,capture_output=True,text=True,timeout=120).stdout
    pages=json.loads(raw)
    if not isinstance(pages,list): raise RuntimeError("Unexpected paginated GitHub API response")
    return [x for page in pages for x in page] if pages and isinstance(pages[0],list) else pages

def read_knowledge():
    if not TRAINING_DIR.is_dir() or not LEARNED_FILE.is_file(): raise RuntimeError("Training or learned memory missing; fail-closed")
    docs=[(str(p),p.read_text(encoding="utf-8")) for p in sorted(TRAINING_DIR.glob("*.md"))]
    docs.append((str(LEARNED_FILE),LEARNED_FILE.read_text(encoding="utf-8")))
    return docs

def recipes_from(docs):
    found=[]
    for source,content in docs:
        for block in re.findall(r"<!-- TRIAGE_RECIPE_BEGIN -->(.*?)<!-- TRIAGE_RECIPE_END -->",content,re.S):
            fields={}
            for line in block.splitlines():
                m=re.match(r"^\s*(ISSUE_MATCH|ACTION|RESOLUTION):\s*(.*?)\s*$",line)
                if m: fields[m.group(1)]=m.group(2)
            if all(fields.get(k) for k in ("ISSUE_MATCH","ACTION","RESOLUTION")): found.append({"source":source,**fields})
    return found

def matches(issue,recipes):
    title=str(issue.get("title") or "").casefold(); out=[]
    for recipe in recipes:
        sel=recipe["ISSUE_MATCH"]
        if sel.startswith("number:") and sel[7:].strip()==str(issue.get("number")): out.append(recipe)
        elif sel.startswith("title_contains:") and sel[len("title_contains:"):].strip().casefold() in title: out.append(recipe)
    return out

def skip_reason(issue):
    if issue.get("number") in PROTECTED_ISSUES: return "protected_issue"
    labels={str(x.get("name","")).casefold() for x in issue.get("labels",[])}
    if labels.intersection({"external-handoff","external_handoff","owner-only","owner_only"}): return "protected_or_preassigned"
    text=(str(issue.get("title") or "")+"\n"+str(issue.get("body") or "")).casefold()
    if any(term in text for term in PROTECTED_TERMS): return "protected_or_owner_only"
    return None

def comment_exists(repo,number,marker):
    return any(marker in str(c.get("body") or "") for c in paginated(f"repos/{repo}/issues/{number}/comments?per_page=100"))

def verify_comment(repo,number,marker):
    if not comment_exists(repo,number,marker): return VerificationResult(False,(),("comment_readback_missing",))
    issue=gh("GET",f"repos/{repo}/issues/{number}")
    if issue.get("state")!="open": return VerificationResult(False,(f"issue_state:{issue.get('state')}",),("issue_not_open",))
    return VerificationResult(True,(f"issue:{number}",f"comment_marker:{marker}","issue_state:open"),())

def process_issue(repo,issue,recipes):
    number=int(issue["number"]); skip=skip_reason(issue)
    if skip: return {"issue":number,"status":"SKIPPED","assigned_to":None,"resolution_claimed":False,"blockers":[skip]}
    found=matches(issue,recipes)
    if len(found)==1 and found[0]["ACTION"].casefold()=="comment":
        recipe=found[0]; marker=RECIPE_MARKER.format(number=number)
        body=marker+"\nDocumented training response (issue remains open).\n"+recipe["RESOLUTION"]+"\nKnowledge source: "+recipe["source"]
        if not comment_exists(repo,number,marker): gh("POST",f"repos/{repo}/issues/{number}/comments",{"body":body})
        verified=verify_comment(repo,number,marker)
        return {"issue":number,"status":"ACTION_VERIFIED" if verified.passed else "PARTIAL","assigned_to":"triage_agent","knowledge_source":recipe["source"],"verification":list(verified.evidence),"blockers":list(verified.findings),"resolution_claimed":False}
    reason="no unique exact training recipe matched" if not found else "multiple matches or recipe action is not the safe comment action"
    marker=HANDOFF_MARKER.format(number=number)
    body=marker+"\nBLOCKED — assigned to SOL.\nReason: "+reason+".\nNo issue closure, labels, or underlying task changes were made. Please inspect and resolve."
    task=Task(task_id=f"triage-handoff-{number}",title=f"Resolve issue #{number}: {issue.get('title','')}",description=reason,
        capabilities=(HANDOFF_CAPABILITY,),proposed_by="triage-agent",owner_approved=True,evidence_required=True,
        metadata={"repository":repo,"issue_number":str(number),"handoff_marker":marker})
    def handoff(_task):
        if not comment_exists(repo,number,marker): gh("POST",f"repos/{repo}/issues/{number}/comments",{"body":body})
        return ExecutionResult(True,"Posted explicit handoff request to SOL",(f"issue:{number}",f"handoff_comment:{marker}"))
    def verify(_task,_result): return verify_comment(repo,number,marker)
    agent=TriageAgent(profiles=(AgentProfile(name=HANDOFF_AGENT,capabilities=(HANDOFF_CAPABILITY,)),),adapters={HANDOFF_AGENT:handoff},verifier=verify)
    initial=agent.intake(task); final=agent.dispatch(task.task_id) if initial.status is TaskStatus.READY else initial
    return {"issue":number,"status":final.status.value.upper(),"assigned_to":final.assigned_to,"resolution_claimed":False,
        "execution":final.execution.summary if final.execution else None,
        "verification":list(final.verification.evidence) if final.verification else [],"blockers":list(final.blockers)}

def main():
    repo=os.environ.get("GITHUB_REPOSITORY","").strip()
    if not repo or "/" not in repo: raise RuntimeError("GITHUB_REPOSITORY is missing")
    docs=read_knowledge(); recipes=recipes_from(docs)
    issues=[x for x in paginated(f"repos/{repo}/issues?state=open&per_page=100") if "pull_request" not in x]
    records=[process_issue(repo,x,recipes) for x in issues]
    report={"repository":repo,"open_issues_found":len(issues),"knowledge_sources_read":[x[0] for x in docs],
        "recipes_found":len(recipes),"handoffs_verified":sum(x["status"]=="HANDED_OFF" and not x["blockers"] for x in records),
        "actions_verified":sum(x["status"]=="ACTION_VERIFIED" for x in records),"resolution_claimed":False,"records":records}
    rendered=json.dumps(report,indent=2,sort_keys=True); Path("triage-report.json").write_text(rendered+"\n",encoding="utf-8")
    summary=os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary,"a",encoding="utf-8") as out:
            out.write("# Training-led issue triage\n\n")
            out.write(f"- Open issues: **{len(issues)}**\n- Recipes found: **{len(recipes)}**\n- Verified SOL handoffs: **{report['handoffs_verified']}**\n- Verified response comments: **{report['actions_verified']}**\n- Closures/resolutions claimed: **No**\n")
    print(rendered)

if __name__=="__main__": main()
