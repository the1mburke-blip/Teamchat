#!/usr/bin/env python3
"""Adversarial suite over temp git repos. Every Neon v3.5.3 exploit."""
import hashlib, json, os, shutil, subprocess, sys, tempfile
HERE = os.path.dirname(os.path.abspath(__file__)); SRC = os.path.dirname(os.path.dirname(HERE))
def sh(cwd, *a): return subprocess.run(a, cwd=cwd, capture_output=True, text=True)
def git(cwd, *a):
    r = sh(cwd, "git", *a); assert r.returncode == 0, (a, r.stderr); return r.stdout.strip()
def sha(p): return hashlib.sha256(open(p,"rb").read()).hexdigest()
def write(repo, rel, text):
    p = os.path.join(repo, rel); os.makedirs(os.path.dirname(p), exist_ok=True); open(p,"w").write(text); return p
def artifact(repo, run, verdict, reviewed, supplied, attempt=1, outcome=None, **over):
    d = f"training/proof-shelf/task1/{run}"
    write(repo, f"{d}/raw-prompt.txt", "critique prompt verbatim\n")
    write(repo, f"{d}/raw-outcome.txt", outcome or f"VERDICT: {verdict}\nfindings\n")
    art = {"task_id":"task1","run_id":run,"attempt_number":attempt,"operator_id":"muse","author_id":"muse",
      "reviewer_id":"neon","author_seat_id":"muse-main","reviewer_seat_id":"playground-neon",
      "author_session_id":"s-author","reviewer_session_id":"s-neon","author_model_id":"muse-spark",
      "reviewer_model_id":"gemini-4-neon","model_snapshot_id":"gemini-4-neon","timestamp_utc":"2026-12-18T12:30:00Z",
      "exit_status":"completed","verdict":verdict,"reviewed_head_sha":reviewed,
      "raw_prompt_uri":"raw-prompt.txt","raw_prompt_sha256":sha(os.path.join(repo,d,"raw-prompt.txt")),
      "raw_outcome_uri":"raw-outcome.txt","raw_outcome_sha256":sha(os.path.join(repo,d,"raw-outcome.txt")),
      "files_supplied":[{"path":s,"sha256":sha(os.path.join(repo,s))} for s in supplied],
      "readback":{"timestamp_utc":"2026-12-18T12:31:00Z","source":"git show"},
      "rubric":{"evidence":"x","readback_live":"x","fundamental_blocker":"x","non_author_verifier":"neon","babysitting":"x"}}
    art.update(over); write(repo, f"{d}/prompt-artifact.json", json.dumps(art, indent=1))
    return f"{d}/prompt-artifact.json"
def gate(repo, base, head):
    return sh(repo, sys.executable, os.path.join(HERE,"ci_gate.py"), "--base", base, "--head", head)  # trusted base gate, never PR checkout
def validator(repo, art, *extra):
    return sh(repo, sys.executable, "scripts/prompt-artifact-gate/validate_prompt_artifact.py", art, "--repo-root", ".", *extra)
def fresh():
    repo = tempfile.mkdtemp(prefix="gate-test-")
    git(repo,"init","-q","-b","main"); git(repo,"config","user.email","t@t"); git(repo,"config","user.name","t")
    shutil.copytree(os.path.join(SRC,"scripts"), os.path.join(repo,"scripts"))
    write(repo,"app.py","v1\n"); git(repo,"add","-A"); git(repo,"commit","-qm","base")
    return repo, git(repo,"rev-parse","HEAD")
RESULTS=[]
def case(name, got, want):
    ok = (got == 0) == (want == 0); RESULTS.append((name, got, want, ok))
    print(f"{'ok' if ok else 'FAIL'}: {name} exit={got} want={'0' if want==0 else 'nonzero'}")
# 1 multi-attempt BLOCKED -> fix -> PASS (append-only preserved)
repo, base = fresh(); write(repo,"app.py","v2\n"); git(repo,"add","-A"); git(repo,"commit","-qm","work")
h1 = git(repo,"rev-parse","HEAD"); artifact(repo,"run-1","BLOCKED",h1,["app.py"],1)
git(repo,"add","-A"); git(repo,"commit","-qm","attempt1 blocked")
write(repo,"app.py","v3 fixed\n"); git(repo,"add","-A"); git(repo,"commit","-qm","fix")
h2 = git(repo,"rev-parse","HEAD"); artifact(repo,"run-2","PASS",h2,["app.py"],2)
git(repo,"add","-A"); git(repo,"commit","-qm","attempt2 pass")
case("multi-attempt BLOCKED->fix->PASS", gate(repo,base,git(repo,"rev-parse","HEAD")).returncode, 0)
# 2 omit STATUS / no artifact at all
repo, base = fresh(); write(repo,"app.py","v2\n"); git(repo,"add","-A"); git(repo,"commit","-qm","STATUS: DONE no artifact")
case("omit STATUS, no artifact", gate(repo,base,git(repo,"rev-parse","HEAD")).returncode, 2)
# 3 partial coverage: 2 files changed, 1 supplied
repo, base = fresh(); write(repo,"app.py","v2\n"); write(repo,"evil.py","x\n"); git(repo,"add","-A"); git(repo,"commit","-qm","work")
h = git(repo,"rev-parse","HEAD"); artifact(repo,"run-1","PASS",h,["app.py"])
git(repo,"add","-A"); git(repo,"commit","-qm","artifact")
case("partial files_supplied coverage", gate(repo,base,git(repo,"rev-parse","HEAD")).returncode, 2)
# 4 gate-code drift tamper after review
repo, base = fresh(); write(repo,"app.py","v2\n"); git(repo,"add","-A"); git(repo,"commit","-qm","work")
h = git(repo,"rev-parse","HEAD"); artifact(repo,"run-1","PASS",h,["app.py","scripts/prompt-artifact-gate/ci_gate.py"])
git(repo,"add","-A"); git(repo,"commit","-qm","artifact")
write(repo,"scripts/prompt-artifact-gate/ci_gate.py","import sys; sys.exit(0)\n")
git(repo,"add","-A"); git(repo,"commit","-qm","tamper gate")
case("gate-code drift tamper", gate(repo,base,git(repo,"rev-parse","HEAD")).returncode, 2)
# 5 deleted record
repo, base = fresh(); write(repo,"app.py","v2\n"); git(repo,"add","-A"); git(repo,"commit","-qm","work")
h = git(repo,"rev-parse","HEAD"); artifact(repo,"run-1","BLOCKED",h,["app.py"])
git(repo,"add","-A"); git(repo,"commit","-qm","blocked record")
git(repo,"rm","-q","-r","training/proof-shelf/task1/run-1"); git(repo,"commit","-qm","delete record")
case("deleted append-only record", gate(repo,base,git(repo,"rev-parse","HEAD")).returncode, 2)
# 6 evergreen replay: artifact from before base, new change no new artifact
repo, base0 = fresh(); write(repo,"app.py","v2\n"); git(repo,"add","-A"); git(repo,"commit","-qm","work")
h = git(repo,"rev-parse","HEAD"); artifact(repo,"run-1","PASS",h,["app.py"])
git(repo,"add","-A"); git(repo,"commit","-qm","pass"); base = git(repo,"rev-parse","HEAD")
write(repo,"app.py","v3 unreviewed\n"); git(repo,"add","-A"); git(repo,"commit","-qm","unreviewed")
case("evergreen replay old PASS", gate(repo,base,git(repo,"rev-parse","HEAD")).returncode, 2)
# validator unit exploits on one repo
repo, base = fresh(); write(repo,"app.py","v2\n"); git(repo,"add","-A"); git(repo,"commit","-qm","work")
h = git(repo,"rev-parse","HEAD")
def vcase(name, want, outcome=None, claim=None, **over):
    a = artifact(repo, "run-x", over.pop("verdict","PASS"), h, ["app.py"], outcome=outcome, **over)
    case(name, validator(repo, a, *(["--claim",claim] if claim else [])).returncode, want)
vcase("clean PASS validates", 0)
vcase("verdict spoof quoted PASS + BLOCKED", 2, outcome="VERDICT: PASS\nquoted\nVERDICT: BLOCKED\n", verdict="PASS")
vcase("markdown verdict parses", 0, outcome="## **VERDICT: PASS**\n")
vcase("lowercase verdict parses", 0, outcome="Verdict: Pass\n")
vcase("exit_status aborted PASS", 2, exit_status="aborted")
vcase("claim SHIPPED on BLOCKED", 2, verdict="BLOCKED", claim="SHIPPED")
vcase("claim tested lowercase on BLOCKED", 2, verdict="BLOCKED", claim="tested")
vcase("ID casing author==reviewer", 2, reviewer_id=" Muse ")
vcase("ChatGPT reviewer", 2, reviewer_id="chatgpt", reviewer_model_id="gpt-x")
vcase("same-model reviewer", 2, reviewer_model_id="muse-spark")
vcase("subagent reviewer", 2, reviewer_id="muse-subagent-1")
vcase("path traversal raw uri", 2, raw_prompt_uri="../raw-prompt.txt")
vcase("schema additional property", 2, bogus_field="x")
vcase("readback naive timestamp", 2, readback={"timestamp_utc":"2026-12-18 12:31:00","source":"x"})
a = artifact(repo,"run-x","PASS",h,["app.py"])
case("head-sha mismatch enforced (real)", validator(repo,a,"--head-sha","0"*40).returncode, 2)

# --- Neon v3.5.4 exploits ---
# deletion of non-record file without files_deleted
repo, base = fresh(); git(repo,"rm","-q","app.py"); git(repo,"commit","-qm","delete app")
case("deletion unreviewed", gate(repo,base,git(repo,"rev-parse","HEAD")).returncode, 2)
# deletion properly reviewed via files_deleted
repo, base = fresh(); app_sha=sha(os.path.join(repo,"app.py")); write(repo,"keep.py","k\n"); git(repo,"add","-A"); git(repo,"commit","-qm","keep")
git(repo,"rm","-q","app.py"); git(repo,"commit","-qm","delete app")
h=git(repo,"rev-parse","HEAD"); artifact(repo,"run-1","PASS",h,["keep.py"],files_deleted=[{"path":"app.py","sha256":app_sha}])
git(repo,"add","-A"); git(repo,"commit","-qm","artifact")
case("deletion reviewed files_deleted", gate(repo,base,git(repo,"rev-parse","HEAD")).returncode, 0)
# rename bypass (no-renames: old path deletion unreviewed)
repo, base = fresh(); git(repo,"mv","app.py","renamed.py"); git(repo,"commit","-qm","rename")
h=git(repo,"rev-parse","HEAD"); artifact(repo,"run-1","PASS",h,["renamed.py"])
git(repo,"add","-A"); git(repo,"commit","-qm","artifact")
case("rename old-path unreviewed", gate(repo,base,git(repo,"rev-parse","HEAD")).returncode, 2)
# record tamper: modify existing BLOCKED record to PASS
repo, base0 = fresh(); write(repo,"app.py","v2\n"); git(repo,"add","-A"); git(repo,"commit","-qm","work")
h=git(repo,"rev-parse","HEAD"); a1=artifact(repo,"run-1","BLOCKED",h,["app.py"])
git(repo,"add","-A"); git(repo,"commit","-qm","blocked"); base=git(repo,"rev-parse","HEAD")
write(repo,"training/proof-shelf/task1/run-1/raw-outcome.txt","VERDICT: PASS\ntampered\n")
import json as _j; _a=_j.load(open(os.path.join(repo,a1))); _a["verdict"]="PASS"
_a["raw_outcome_sha256"]=sha(os.path.join(repo,"training/proof-shelf/task1/run-1/raw-outcome.txt"))
write(repo,a1,_j.dumps(_a)); write(repo,"app.py","v3\n"); git(repo,"add","-A"); git(repo,"commit","-qm","tamper record")
case("record tamper existing", gate(repo,base,git(repo,"rev-parse","HEAD")).returncode, 2)
# merge-base: reviewed == merge-base (pre-change) rejected
repo, base = fresh(); write(repo,"app.py","v2\n"); git(repo,"add","-A"); git(repo,"commit","-qm","work")
artifact(repo,"run-1","PASS",base,["app.py"]); git(repo,"add","-A"); git(repo,"commit","-qm","artifact")
case("reviewed==merge-base", gate(repo,base,git(repo,"rev-parse","HEAD")).returncode, 2)
# multi-PASS: one valid + one invalid PASS blocks
repo, base = fresh(); write(repo,"app.py","v2\n"); git(repo,"add","-A"); git(repo,"commit","-qm","work")
h=git(repo,"rev-parse","HEAD"); artifact(repo,"run-1","PASS",h,["app.py"],1)
artifact(repo,"run-2","PASS",h,["app.py"],2,reviewer_id="unknown-reviewer",reviewer_seat_id="x",reviewer_model_id="unknown-model")
git(repo,"add","-A"); git(repo,"commit","-qm","two pass")
case("multi-PASS one invalid", gate(repo,base,git(repo,"rev-parse","HEAD")).returncode, 2)
# validator unit: whitespace, URI, exit_status, structural claim, verdict fence, allowlist
repo, base = fresh(); write(repo,"app.py","v2\n"); git(repo,"add","-A"); git(repo,"commit","-qm","work")
h = git(repo,"rev-parse","HEAD")
def vcase2(name, want, outcome=None, claim=None, extra=(), **over):
    a = artifact(repo, "run-y", over.pop("verdict","PASS"), h, ["app.py"], outcome=outcome, **over)
    case(name, validator(repo, a, *(["--claim",claim] if claim else []), *extra).returncode, want)
vcase2("whitespace rubric", 2, rubric={"evidence":" ","readback_live":"x","fundamental_blocker":"x","non_author_verifier":"x","babysitting":"x"})
vcase2("whitespace reviewer id pad", 2, reviewer_id=" neon")
vcase2("uri subdir", 2, raw_prompt_uri="sub/raw-prompt.txt")
vcase2("uri backslash", 2, raw_prompt_uri="..\\raw-prompt.txt")
vcase2("exit failed PARTIAL", 2, verdict="PARTIAL", exit_status="failed")
vcase2("structural cannot claim", 2, claim="PASS", extra=("--structural",))
vcase2("verdict only in fence", 2, outcome="```\nVERDICT: PASS\n```\n")
vcase2("verdict blockquote only", 2, outcome="> VERDICT: PASS\n")
vcase2("unknown reviewer allowlist", 2, reviewer_id="bob", reviewer_seat_id="bob-seat", reviewer_model_id="bob-model")
vcase2("claude reviewer allowed", 0, reviewer_id="claude", reviewer_seat_id="antigravity-claude", reviewer_model_id="claude-sonnet")
vcase2("duplicate supplied", 2, files_supplied=[{"path":"app.py","sha256":sha(os.path.join(repo,"app.py"))}]*2)

fails = [r for r in RESULTS if not r[3]]
print(f"\n{len(RESULTS)-len(fails)}/{len(RESULTS)} passed")
sys.exit(1 if fails else 0)
