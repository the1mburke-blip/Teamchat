#!/usr/bin/env python3
"""Validate a prompt-artifact record. Exit 0 valid, 2 BLOCKED.
Self-reported IDs cannot prove personhood; platform witness (non-author PR
approval) is required separately before claiming independent verification."""
import argparse, datetime, hashlib, json, os, re, sys
CLAIMS = {"PASS", "DONE", "VERIFIED", "SHIPPED", "TESTED"}
def sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for c in iter(lambda: f.read(65536), b""): h.update(c)
    return h.hexdigest()
def norm(s): return str(s).strip().casefold()
def strict_dt(s):
    if not isinstance(s, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?Z", s): return False
    try: datetime.datetime.strptime(s[:19], "%Y-%m-%dT%H:%M:%S"); return True
    except ValueError: return False
def schema_check(inst, sch, path="$", errs=None):
    errs = [] if errs is None else errs
    t = sch.get("type")
    ok = {"object": isinstance(inst, dict), "array": isinstance(inst, list),
          "string": isinstance(inst, str), "integer": isinstance(inst, int) and not isinstance(inst, bool)}.get(t, True)
    if t and not ok: errs.append(f"{path}: expected {t}"); return errs
    if "enum" in sch and inst not in sch["enum"]: errs.append(f"{path}: {inst!r} not in enum")
    if isinstance(inst, str):
        if len(inst) < sch.get("minLength", 0): errs.append(f"{path}: too short")
        if "pattern" in sch and not re.fullmatch(sch["pattern"], inst): errs.append(f"{path}: pattern mismatch")
        if sch.get("format") == "date-time" and not strict_dt(inst): errs.append(f"{path}: not strict UTC date-time")
    if isinstance(inst, int) and "minimum" in sch and inst < sch["minimum"]: errs.append(f"{path}: below minimum")
    if isinstance(inst, list):
        if len(inst) < sch.get("minItems", 0): errs.append(f"{path}: too few items")
        for i, x in enumerate(inst): schema_check(x, sch.get("items", {}), f"{path}[{i}]", errs)
    if isinstance(inst, dict):
        for r in sch.get("required", []):
            if r not in inst: errs.append(f"{path}.{r}: required missing")
        if sch.get("additionalProperties") is False:
            for k in inst:
                if k not in sch.get("properties", {}): errs.append(f"{path}.{k}: additional property")
        for k, sub in sch.get("properties", {}).items():
            if k in inst: schema_check(inst[k], sub, f"{path}.{k}", errs)
    return errs
def safe_join(root, rel):
    if os.path.isabs(rel) or ".." in rel.split("/"): return None
    p = os.path.realpath(os.path.join(root, rel))
    return p if p == os.path.realpath(root) or p.startswith(os.path.realpath(root) + os.sep) else None
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("artifact"); ap.add_argument("--claim"); ap.add_argument("--changed-files")
    ap.add_argument("--head-sha"); ap.add_argument("--repo-root", default=".")
    ap.add_argument("--require-coverage", action="store_true"); ap.add_argument("--structural", action="store_true", help="superseded attempt: skip supplied-file hash/coverage")
    a = ap.parse_args(); errs = []
    try: art = json.load(open(a.artifact))
    except Exception as e: print(f"BLOCKED: artifact unreadable {e}"); return 2
    sch = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "prompt-artifact.schema.json")))
    errs += schema_check(art, sch)
    if errs:
        [print("BLOCKED:", e) for e in errs]; return 2
    adir = os.path.dirname(os.path.abspath(a.artifact)); root = os.path.abspath(a.repo_root)
    for x, y, label in [("author_id","reviewer_id","id"),("author_seat_id","reviewer_seat_id","seat"),
                        ("author_session_id","reviewer_session_id","session"),("author_model_id","reviewer_model_id","model")]:
        if norm(art[x]) == norm(art[y]): errs.append(f"author==reviewer {label}")
    # whitespace / structural / allowlist hardening (Neon v3.5.4)
    def walk_strings(o,path="$"):
        if isinstance(o,str):
            if not o.strip(): errs.append(f"{path}: whitespace-only string")
            elif o!=o.strip(): errs.append(f"{path}: leading/trailing whitespace")
        elif isinstance(o,dict):
            for k,v in o.items(): walk_strings(v,f"{path}.{k}")
        elif isinstance(o,list):
            for i,v in enumerate(o): walk_strings(v,f"{path}[{i}]")
    walk_strings(art)
    if a.structural and a.claim: errs.append("structural validation cannot support a claim")
    rev = " ".join(norm(art[k]) for k in ("reviewer_id","reviewer_seat_id","reviewer_model_id"))
    if "subagent" in rev: errs.append("subagent reviewer is not independent")
    if "chatgpt" in rev or "gpt" in norm(art["reviewer_model_id"]): errs.append("ChatGPT reviewer forbidden (NEVER_CHATGPT)")
    ALLOW=("neon","gemini","claude")
    if not any(x in rev for x in ALLOW): errs.append(f"reviewer not on allowlist {ALLOW}: {rev}")
    if "muse" in rev: errs.append("Muse reviewer is author seat, not independent")
    if art["exit_status"] != "completed" and art["verdict"] != "BLOCKED": errs.append("non-completed run verdict must be BLOCKED")
    if a.claim and art["exit_status"] != "completed": errs.append("non-completed run cannot support claim")
    if a.claim and norm(a.claim).upper() in CLAIMS and art["verdict"] != "PASS":
        errs.append(f"claim {a.claim} requires verdict PASS, got {art['verdict']}")
    if a.head_sha and art["reviewed_head_sha"] != a.head_sha: errs.append("reviewed_head_sha != --head-sha")
    raw = {}
    for uri_k, sha_k in [("raw_prompt_uri","raw_prompt_sha256"),("raw_outcome_uri","raw_outcome_sha256")]:
        expect = "raw-prompt.txt" if uri_k=="raw_prompt_uri" else "raw-outcome.txt"
        if art[uri_k] != expect: errs.append(f"{uri_k} must be exactly {expect}: {art[uri_k]}"); continue
        p = safe_join(adir, art[uri_k])
        if not p or not os.path.isfile(p) or os.path.islink(p): errs.append(f"{uri_k} missing/symlink/escapes: {art[uri_k]}"); continue
        raw[uri_k] = open(p, encoding="utf-8", errors="replace").read()
        if sha(p) != art[sha_k]: errs.append(f"{uri_k} sha256 mismatch")
    if "raw_outcome_uri" in raw:
        lines=[]; infence=False
        for ln in raw["raw_outcome_uri"].splitlines():
            if ln.strip().startswith("```"): infence=not infence; continue
            if infence or ln.startswith(">") or ln.startswith("    ") or ln.startswith("\t"): continue
            lines.append(ln)
        ms = [m.upper() for m in re.findall(r"(?im)^\s{0,3}(?:#{1,6}\s*)?(?:\*\*)?\s*VERDICT\s*:\s*(PASS|PARTIAL|BLOCKED)\s*(?:\*\*)?\s*$", "\n".join(lines))]
        if not ms: errs.append("no VERDICT line in raw outcome")
        elif len(set(ms)) > 1: errs.append(f"conflicting VERDICT lines {sorted(set(ms))}")
        elif ms[0] != art["verdict"]: errs.append(f"verdict field {art['verdict']} != raw outcome {ms[0]}")
    supplied = []
    for f in art["files_supplied"]:
        supplied.append(f["path"])
        if f["path"]!=os.path.normpath(f["path"]) or "\\" in f["path"] or f["path"].startswith("/") or f["path"].startswith("training/proof-shelf/"):
            errs.append(f"files_supplied non-canonical/record path: {f['path']}"); continue
        p = safe_join(root, f["path"])
        if not p or not os.path.isfile(p) or os.path.islink(p): errs.append(f"files_supplied missing/symlink/escapes: {f['path']}"); continue
        if not a.structural and sha(p) != f["sha256"]: errs.append(f"files_supplied sha256 mismatch: {f['path']}")
    if len(supplied)!=len(set(supplied)): errs.append("duplicate files_supplied paths")
    deleted_supplied=[f["path"] for f in art.get("files_deleted",[])]
    if len(deleted_supplied)!=len(set(deleted_supplied)): errs.append("duplicate files_deleted paths")
    if set(supplied)&set(deleted_supplied): errs.append("path both supplied and deleted")
    if a.changed_files:
        changed = [l.strip() for l in open(a.changed_files) if l.strip()]
        for s in supplied+deleted_supplied:
            if s not in changed: errs.append(f"supplied/deleted not in changed: {s}")
        if a.require_coverage:
            rec = re.compile(r"^training/proof-shelf/[^/]+/[^/]+/(prompt-artifact\.json|raw-prompt\.txt|raw-outcome\.txt)$")
            for c in changed:
                if not rec.match(c) and c not in supplied and c not in deleted_supplied: errs.append(f"changed file not supplied to reviewer: {c}")
    if errs:
        [print("BLOCKED:", e) for e in errs]; return 2
    print(f"VALID: {a.artifact} verdict={art['verdict']} attempt={art['attempt_number']}")
    return 0
if __name__ == "__main__": sys.exit(main())
