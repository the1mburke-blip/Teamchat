#!/usr/bin/env python3
"""CI gate: any PR changing non-record files requires a PASS prompt-artifact
IN THIS DIFF covering every changed non-record file. No claim-sniffing:
omitting STATUS cannot bypass. Multi-attempt: all artifacts validated
structurally; at least one PASS with reviewed_head_sha in base..head and
zero drift outside its own run-record dir. Gate code lives in scripts/,
never drift-exempt. Exit 0 pass, 2 BLOCKED."""
import argparse, json, os, re, subprocess, sys, tempfile
HERE = os.path.dirname(os.path.abspath(__file__))
REC = re.compile(r"^training/proof-shelf/[^/]+/[^/]+/(prompt-artifact\.json|raw-prompt\.txt|raw-outcome\.txt)$")
def run(args, check=False):
    r = subprocess.run(args, capture_output=True, text=True)
    if check and r.returncode: raise SystemExit(f"BLOCKED: {' '.join(args)} -> {r.stderr.strip()}")
    return r
def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--base", required=True); ap.add_argument("--head", required=True)
    ap.add_argument("--repo-root", default="."); a = ap.parse_args(); os.chdir(a.repo_root)
    changed = run(["git","diff","--name-only","--diff-filter=d",f"{a.base}...{a.head}"], True).stdout.splitlines()
    deleted = run(["git","diff","--name-only","--diff-filter=D",f"{a.base}...{a.head}"], True).stdout.splitlines()
    fail = 0
    for d in deleted:
        if REC.match(d): print(f"BLOCKED: append-only record deleted: {d}"); fail = 1
    nonrec = [c for c in changed if not REC.match(c)]
    if not nonrec:
        print("PASS: record-only diff, no code change to review"); return 2 if fail else 0
    arts = [c for c in changed if c.endswith("/prompt-artifact.json") and REC.match(c)]
    if not arts:
        print(f"BLOCKED: {len(nonrec)} non-record file(s) changed, no prompt-artifact in diff"); return 2
    with tempfile.NamedTemporaryFile("w", delete=False) as tf:
        tf.write("\n".join(changed)); cf = tf.name
    passing = 0
    for art_path in arts:
        try: verdict = json.load(open(art_path)).get("verdict")
        except Exception: verdict = None
        extra = ["--changed-files",cf,"--require-coverage"] if verdict == "PASS" else ["--structural"]
        v = run([sys.executable, os.path.join(HERE,"validate_prompt_artifact.py"), art_path,
                 "--repo-root","."] + extra)
        print(v.stdout, end=""); print(v.stderr, end="", file=sys.stderr)
        try: art = json.load(open(art_path))
        except Exception: fail = 1; continue
        if v.returncode: fail = 1; continue
        if art.get("verdict") != "PASS": continue
        reviewed = art["reviewed_head_sha"]
        in_range = run(["git","merge-base","--is-ancestor",a.base,reviewed]).returncode == 0 and \
                   run(["git","merge-base","--is-ancestor",reviewed,a.head]).returncode == 0
        if not in_range:
            print(f"BLOCKED: {art_path} reviewed_head_sha not in base..head"); fail = 1; continue
        own = os.path.dirname(art_path) + "/"
        drift = [p for p in run(["git","diff","--name-only",f"{reviewed}..{a.head}"], True).stdout.splitlines()
                 if not (p.startswith(own) and REC.match(p))]
        if drift:
            print(f"BLOCKED: {art_path} drift after review: {drift}"); fail = 1; continue
        passing += 1
    if not passing:
        print("BLOCKED: no valid PASS artifact covering this diff"); fail = 1
    print("CI GATE:", "BLOCKED" if fail else "PASS")
    return 2 if fail else 0
if __name__ == "__main__": sys.exit(main())
