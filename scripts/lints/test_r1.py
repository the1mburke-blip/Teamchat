#!/usr/bin/env python3
import subprocess,os,sys
cases=[("empty","",1),("placeholder","## Fundamental blocker\nTBD",1),
("short","## Fundamental blocker\nnone really",1),
("real","## Fundamental blocker\nThis cannot deliver session control because cloud chat has no hooks; it can deliver merge-time refusal only.",0)]
fails=0
for name,body,want in cases:
    r=subprocess.run([sys.executable,"scripts/lints/r1_measure_twice.py"],env={**os.environ,"PR_BODY":body},capture_output=True,text=True,cwd="/home/hatch/workspace/rules-revision")
    ok=r.returncode==want; print("PASS" if ok else "FAIL",name,r.returncode,r.stdout.strip()[:90])
    fails+=0 if ok else 1
sys.exit(1 if fails else 0)
