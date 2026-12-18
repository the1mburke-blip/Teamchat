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
    mb = run(["git","merge-base",a.base,a.head], True).stdout.strip()
    if not mb: print("BLOCKED: no merge-base"); return 2
    # --no-renames: rename = delete+add, both must be reviewed. Deletions are changes.
    ns = run(["git","diff","--no-renames","--name-status",f"{mb}..{a.head}"], True).stdout.splitlines()
    status = {}
    for ln in ns:
        parts=ln.split("\t")
        if len(parts)>=2: status[parts[1]]=parts[0][0]
    changed = sorted(status)
    deleted = [c for c,s in status.items() if s=="D"]
    fail = 0
    for c,s in status.items():
        if REC.match(c) and s!="A":
            print(f"BLOCKED: append-only record {s} (tamper/delete/modify existing record): {c}"); fail = 1
    # new record dirs must be complete trios
    recdirs={}
    for c in changed:
        if REC.match(c): recdirs.setdefault(os.path.dirname(c),set()).add(os.path.basename(c))
    for d,files in recdirs.items():
        if files!={"prompt-artifact.json","raw-prompt.txt","raw-outcome.txt"}:
            print(f"BLOCKED: incomplete record trio {d}: {sorted(files)}"); fail=1
    nonrec = [c for c in changed if not REC.match(c)]
    if not nonrec:
        print("PASS: record-only diff, no code change to review"); return 2 if fail else 0
    arts = [c for c in changed if c.endswith("/prompt-artifact.json") and REC.match(c) and status.get(c)=="A"]
    if not arts:
        print(f"BLOCKED: {len(nonrec)} non-record file(s) changed, no prompt-artifact in diff"); return 2
    with tempfile.NamedTemporaryFile("w", delete=False) as tf:
        tf.write("\n".join(changed)); cf = tf.name
    passing = 0; pass_total = 0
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
        pass_total += 1
        reviewed = art["reviewed_head_sha"]
        in_range = reviewed != mb and run(["git","merge-base","--is-ancestor",mb,reviewed]).returncode == 0 and \
                   run(["git","merge-base","--is-ancestor",reviewed,a.head]).returncode == 0
        if not in_range:
            print(f"BLOCKED: {art_path} reviewed_head_sha not in base..head"); fail = 1; continue
        own = os.path.dirname(art_path) + "/"
        drift = [p for p in run(["git","diff","--no-renames","--name-only",f"{reviewed}..{a.head}"], True).stdout.splitlines()
                 if not (p.startswith(own) and REC.match(p))]
        # deletions reviewed: files_deleted hashes must match merge-base blobs
        import hashlib
        for f in art.get("files_deleted",[]):
            blob=subprocess.run(["git","show",f"{mb}:{f['path']}"],capture_output=True)
            if blob.returncode or hashlib.sha256(blob.stdout).hexdigest()!=f["sha256"]:
                print(f"BLOCKED: files_deleted hash != merge-base blob: {f['path']}"); drift.append(f["path"])
        for d in deleted:
            if not REC.match(d) and d not in [f["path"] for f in art.get("files_deleted",[])]:
                print(f"BLOCKED: deletion not in files_deleted: {d}"); drift.append(d)
        if drift:
            print(f"BLOCKED: {art_path} drift after review: {drift}"); fail = 1; continue
        passing += 1
    if not passing or passing != pass_total:
        print(f"BLOCKED: PASS artifacts valid {passing}/{pass_total}, every PASS must validate+cover"); fail = 1
    print("CI GATE:", "BLOCKED" if fail else "PASS")
    return 2 if fail else 0
if __name__ == "__main__": sys.exit(main())
