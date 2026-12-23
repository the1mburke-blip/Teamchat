#!/usr/bin/env python3
"""R1 Measure twice, cut once — lint.
Deterministic: in a PR, the FIRST commit must touch only the measure artifact
(plans/<task>.md with Fundamental blocker + Done check sections).
Any code commit before/without it fails. Order is git history, cannot be
backdated in a PR without rewriting, which CI sees."""
import subprocess,sys
base=sys.argv[1] if len(sys.argv)>1 else "origin/main"
commits=subprocess.check_output(["git","rev-list","--reverse",f"{base}..HEAD"],text=True).split()
if not commits:
    print("R1 BLOCKED: no commits"); sys.exit(1)
first=subprocess.check_output(["git","diff-tree","--no-commit-id","--name-only","-r",commits[0]],text=True).split()
plans=[f for f in first if f.startswith("plans/") and f.endswith(".md")]
if not plans or set(first)!=set(plans):
    print(f"R1 BLOCKED: Measure twice, cut once. First commit must contain only plans/<task>.md (blocker + done check) before any code. First commit touched: {first}")
    sys.exit(1)
body=subprocess.check_output(["git","show",f"{commits[0]}:{plans[0]}"],text=True)
for sec in ["Fundamental blocker","Done check"]:
    if sec.lower() not in body.lower() or len(body)<200:
        print(f"R1 BLOCKED: {plans[0]} missing '{sec}' section or too thin (<200 chars).")
        sys.exit(1)
print("R1 PASS measure artifact first:",plans[0])
