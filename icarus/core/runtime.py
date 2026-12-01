#!/usr/bin/env python3
"""Icarus off-laptop runtime v0.

Host: GitHub Actions (EUR 0 within free minutes). Model: Gemini Flash-class via GEMINI_API_KEY
(free tier). Memory: read-only from icarus/memory/. Output: append-only receipt in icarus/runs/.

Constitutional rules enforced here:
- The model never self-awards PASS. Verdict is binary and comes only from deterministic gates
  (VERIFY_FILE / VERIFY_URL lines in the task). No gate supplied => FAIL (unverified).
- No blind retries: each model attempt uses a different candidate model; approved routes only (icarus/runtime/approved-routes.json); one 90s cooldown retry on 429/503 for every model; pool exhausted => 180s break then reset the pool (max 3 rounds).
- No secrets are printed. Memory is never rewritten, only a new receipt file is added.
"""
import os, re, json, time, base64, pathlib, datetime, urllib.request, urllib.error, urllib.parse
import sys
from difflib import SequenceMatcher

KEY = os.environ.get("GEMINI_API_KEY", "")
OR_KEY = os.environ.get("OPENROUTER_API_KEY", "")
GH_TOKEN = os.environ.get("GITHUB_TOKEN", "")
REPO = os.environ.get("GITHUB_REPOSITORY", "")
LOG = []
OR_BASE = "https://openrouter.ai/api/v1"
PROVIDER = {}
RPD = {}
USAGE = {}  # model id -> provider, filled by approved()
SKIPPED = []
BASE = "https://generativelanguage.googleapis.com/v1beta"
RAW = os.environ.get("COMMENT_BODY", "")
CID = os.environ.get("COMMENT_ID", "0")
ACTOR = os.environ.get("COMMENT_ACTOR", "unknown")
NOW = datetime.datetime.now(datetime.timezone.utc)
MAX_CALLS = 12
COOLDOWN = 90  # seconds; per-minute peak window reset: one cooldown retry on 429/503 for EVERY model in EVERY round
POOL_BREAK = 180  # seconds; when the whole pool is exhausted: take a break, then reset the pool and go again
MAX_ROUNDS = 3  # initial pass + 2 pool resets (bounded so the job cannot run forever on free Actions minutes)
CALL_TIMEOUT = 60
FAILOVER_CODES = (0, 404, 408, 429, 500, 502, 503, 504)  # 0 = network/timeout
MAX_RUNNER_CALLS_PER_DAY = 10
PULSE_QUOTA_PREFIX = "icarus-pulse-quota-"
PULSE_MODEL = "gemini-3.5-flash-lite"
PULSE_DAY = None


def redact(s):
    for k in (KEY, OR_KEY, GH_TOKEN):
        if k:
            s = s.replace(k, "[REDACTED]")
    return s


_SECRET_SHAPES = [
    (re.compile(r"(?i)github_pat_[A-Za-z0-9_]{20,}"), "[REDACTED]"),
    (re.compile(r"(?i)\bgh[pousr]_[A-Za-z0-9]{20,}"), "[REDACTED]"),
    (re.compile(r"\bAIza[0-9A-Za-z_\-]{30,}"), "[REDACTED]"),
    (re.compile(r"(?i)\bsk-[A-Za-z0-9_\-]{20,}"), "[REDACTED]"),
    (re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=\-]{8,}"), r"\1 [REDACTED]"),
    (re.compile(r"""(?i)([\w-]*(?:authorization|api[_-]?key|token|secret|passw(?:or)?d|credential)[\w-]*)(["']?\s*[:=]\s*)("(?:\\.|[^"\\])*(?:"|$)|'(?:\\.|[^'\\])*(?:'|$)|[^\s"',;]{6,})"""), r"\1\2[REDACTED]"),
]


def redact_result(s):
    """redact() plus common secret shapes, for tool results echoed into receipts (redact-then-truncate).

    Best-effort pattern matching, NOT guaranteed secret detection: a secret in an unrecognised format that is not
    one of the three env values can pass through. Known limit: a tool that RAISES (rather than returning an error
    string) crashes the run before any receipt is written; tool_results are only diagnostic for returned failures.
    """
    s = redact(str(s))
    for rx, rep in _SECRET_SHAPES:
        s = rx.sub(rep, s)
    return s


def read(path, head=0, tail=0):
    p = pathlib.Path(path)
    if not p.is_file():
        return ""
    t = p.read_text(encoding="utf-8", errors="replace")
    if head + tail and len(t) > head + tail:
        return t[:head] + "\n[...trimmed...]\n" + t[-tail:]
    return t


RECALLED = []  # receipt trail: which entries keyword-recall pulled this run
BLOCKER_RECALLS = {"n": 0}
_STOP = set("this that with from have been were will would should could there their what when where which about into your only also than then them they does done make made must need needs more most some such very each both over under after before again task rule rules read file files state states".split())


def recall(query, maxchars=6000, k=5, tag="task"):
    """Keyword recall over lessons: split learned.md, TRAINING_MATRIX.md and memory/lessons/*.md into
    '## ' entries; score by task keywords weighted by rarity (idf), heading hits and adjacent-word phrase hits
    count extra, long entries are damped; return the best few (capped). Never raises; read-only."""
    try:
        import math
        words = []
        for w in re.findall(r"[a-z0-9][a-z0-9_.\-]{3,}", str(query).lower()):
            w = w.strip(".-_")
            if len(w) >= 4 and w not in _STOP:
                words.append(w)
        uniq = list(dict.fromkeys(words))[:60]
        if not uniq:
            return ""
        pairs = list(dict.fromkeys(f"{a} {b}" for a, b in zip(words, words[1:])))[:60]
        srcs = ["icarus/memory/learned.md", "TRAINING_MATRIX.md"]
        ld = pathlib.Path("icarus/memory/lessons")
        if ld.is_dir():
            srcs += sorted(str(p) for p in ld.glob("*.md"))
        entries = []
        for sp in srcs:
            txt = read(sp)
            if not txt:
                continue
            for part in re.split(r"(?m)^(?=## )", txt):
                if part.startswith("## "):
                    entries.append((sp, part.splitlines()[0][3:].strip(), part))
        if not entries:
            return ""
        low = [(h.lower(), p.lower()) for _s, h, p in entries]
        n_ent = len(entries)
        idf = {w: max(0.0, math.log((n_ent + 1) / (sum(1 for _h, b in low if w in b) + 0.5))) for w in uniq}
        scored = []
        for idx, ((sp, head, part), (hl, bl)) in enumerate(zip(entries, low)):
            s = sum(idf[w] * (4 * (w in hl) + (w in bl)) for w in uniq if idf[w] > 0)
            for pr in pairs:
                if pr in hl:
                    s += 8
                elif pr in bl:
                    s += 4
            s = s / (1 + math.log10(max(len(part), 200) / 200.0))
            if s > 0:
                scored.append((s, idx, sp, head, part))
        scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
        out, used = [], 0
        for s, _i, sp, head, part in scored[:k]:
            chunk = part.strip()[:1800]
            if used + len(chunk) > maxchars:
                break
            out.append(f"[{sp}] {chunk}")
            used += len(chunk)
            RECALLED.append(f"{tag}:{sp.split('/')[-1]} > {head[:60]} (score {s:.0f})")
        return "\n\n".join(out)
    except Exception as ex:
        RECALLED.append(f"{tag}:recall error {type(ex).__name__}")
        return ""


def http(method, url, body=None, timeout=60):
    headers = {}
    if url.startswith(BASE):
        headers = {"x-goog-api-key": KEY, "content-type": "application/json"}
    elif url.startswith("https://api.github.com/") and GH_TOKEN:
        headers = {"Authorization": "Bearer " + GH_TOKEN, "Accept": "application/vnd.github+json", "User-Agent": "icarus-runtime", "content-type": "application/json"}
    elif url.startswith(OR_BASE):
        headers = {"Authorization": "Bearer " + OR_KEY, "content-type": "application/json"}
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, method=method, data=data, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")
    except Exception as e:  # network/timeout
        return 0, str(e)


def approved():
    """Only routes listed in icarus/runtime/approved-routes.json (owner-edited). No model discovery."""
    try:
        cfg = json.loads(pathlib.Path("icarus/runtime/approved-routes.json").read_text(encoding="utf-8"))
    except Exception as ex:
        return [], f"approved-routes.json unreadable: {ex}"
    out, seen = [], set()
    for r in cfg.get("routes", []):
        prov = r.get("provider")
        ok = prov in ("google", "openrouter") and r.get("model") and r.get("approved") is True and r.get("costPolicy") == "verified-zero-cost"
        if ok and prov == "openrouter" and not str(r["model"]).endswith(":free"):
            ok = False  # OpenRouter: free (:free) variants only
        if not ok or r["model"] in seen:
            return [], f"invalid route entry: {r}"
        seen.add(r["model"])
        if prov == "openrouter" and not OR_KEY:
            SKIPPED.append(r["model"])
            continue
        PROVIDER[r["model"]] = prov
        if isinstance(r.get("rpd"), int):
            RPD[r["model"]] = r["rpd"]
        out.append(r["model"])
    return out, ("" if out else "no approved routes")


START = time.time()
STATE = {"calls": 0}
DEFAULT_CFG = {
    "dailyRunCap": 30,
    "maxApiCallsPerRun": 24,
    "maxRuntimeSeconds": 3000,
    "verifyUrlHosts": ["github.com", "raw.githubusercontent.com", "api.github.com"],
    "tools": ["read_file", "list_dir", "read_issue", "list_issues", "write_file", "delete_file", "delegate"],
    "maxToolCalls": 6,
    "maxPlanSteps": 4,
    "readPathPrefixes": [""],
    "denyPathPrefixes": [".git/"],
    "writeDenyPathPrefixes": [".git/", ".github/workflows/", "icarus/runtime/enforcement.json", "icarus/runtime/icarus_run.py", "icarus/core/"],
    "maxWrites": 8,
    "delegateTargets": ["LUNA", "SOL", "PRIME", "DEEPSEEK", "CLAUDE", "CODEX"],
    "maxDelegations": 2,
    "wakeIssue": 8,
    "maxWriteBytes": 100000,
    "readChunkChars": 4000,
    "writeBack": True,
    "riskyActionPattern": r"\b(publish|post to|send (?:an? )?(?:email|message|dm)|delete|purchase|buy|pay|transfer|deploy|force.push|wipe)\b",
}


def load_cfg():
    cfg = dict(DEFAULT_CFG)
    try:
        cfg.update(json.loads(pathlib.Path("icarus/runtime/enforcement.json").read_text(encoding="utf-8")))
    except Exception:
        pass
    return cfg


CFG = load_cfg()


def over_budget(extra=0):
    if PULSE_DAY is not None:
        deadline = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(seconds=CALL_TIMEOUT)
        if deadline.date() != PULSE_DAY:
            return "Pulse reservation would cross the UTC quota boundary"
    if STATE["calls"] >= CFG["maxApiCallsPerRun"]:
        return f"call budget exhausted ({STATE['calls']}/{CFG['maxApiCallsPerRun']})"
    if time.time() - START + extra > CFG["maxRuntimeSeconds"]:
        return f"runtime budget would be exceeded ({int(time.time() - START)}s + {extra}s > {CFG['maxRuntimeSeconds']}s)"
    return ""


def parse_json(s):
    s = (s or "").strip()
    m = re.search(r"```(?:json)?\s*(.*?)```", s, re.S)
    if m:
        s = m.group(1).strip()
    try:
        v = json.loads(s)
        return v if isinstance(v, dict) else None
    except Exception:
        return None


def gate(line):
    kind, _, val = line.partition(":")
    kind, val = kind.strip(), val.strip()
    if kind == "VERIFY_FILE":
        ok = (".." not in val) and (not val.startswith("/")) and pathlib.Path(val).is_file()
        return ok, f"VERIFY_FILE {val}: exists={ok}"
    if kind == "VERIFY_URL":
        if not val.startswith("https://"):
            return False, f"VERIFY_URL {val}: rejected (https only)"
        host = urllib.parse.urlparse(val).hostname or ""
        if host not in CFG["verifyUrlHosts"]:
            return False, f"VERIFY_URL {val}: host '{host}' not on the allowlist (icarus/runtime/enforcement.json)"
        c, _ = http("GET", val, timeout=20)
        return c == 200, f"VERIFY_URL {val}: HTTP {c}"
    if kind == "VERIFY_PR_MERGED":
        if not val.isdigit():
            return False, f"VERIFY_PR_MERGED {val}: rejected (PR number only)"
        c, t = http("GET", f"https://api.github.com/repos/{REPO}/pulls/{val}", timeout=20)
        try:
            d = json.loads(t) if c == 200 else {}
        except Exception:
            d = {}
        ok = bool(d.get("merged")) if isinstance(d, dict) else False
        return ok, f"VERIFY_PR_MERGED #{val}: HTTP {c}, merged={ok}"
    if kind == "VERIFY_CONTAINS":
        path, sep, needle = val.partition("::")
        path, needle = path.strip(), needle.strip()
        ok = False
        if sep and needle and ".." not in path and not path.startswith(("/", ".git")) and pathlib.Path(path).is_file():
            ok = needle in pathlib.Path(path).read_text(encoding="utf-8", errors="replace")
        return ok, f"VERIFY_CONTAINS {path}: contains {needle[:60]!r}={ok}"
    if kind == "VERIFY_ISSUE_HAS":
        num, sep, needle = val.partition("::")
        num, needle = num.strip().lstrip("#"), needle.strip()
        if not (num.isdigit() and sep and needle):
            return False, f"VERIFY_ISSUE_HAS {val}: rejected (use: <issue number> :: <text>)"
        c, t = http("GET", f"https://api.github.com/repos/{REPO}/issues/{num}/comments?per_page=100", timeout=20)
        try:
            rows = json.loads(t) if c == 200 else []
        except Exception:
            rows = []
        ok = any(needle.lower() in str(x.get("body", "")).lower() for x in rows
                 if not str(x.get("body", "")).startswith(("# Icarus run", "[ICARUS via runtime]", "ICARUS_RUN")))
        return ok, f"VERIFY_ISSUE_HAS #{num}: HTTP {c}, a comment not written by ICARUS or the ping contains {needle[:50]!r}={ok}"
    return False, f"unknown gate {kind}"


APPROVED = {"v": False}
WRITES = {"n": 0}
COMMENTS_POSTED = []  # (issue number, body) of comments read back this run
SELF_TOOLS = ["read_file", "list_dir", "read_issue", "list_issues", "list_prs", "read_pr", "comment_issue"]
EFFECTS = []  # successful write_file/delete_file mutations, re-read before the verdict (Athena executionIntegrity_)
ACT_EVENTS = []  # (loop step, tool, succeeded) for the ACT check (Athena ACT_STEP_NO_ACTION)
TOOL_RESULTS = []  # redacted, truncated tool results, written to the receipt so a failed action is diagnosable
CUR_STEP = {"n": 0}
TOUCHED = {}  # path -> written/deleted this run; reads of these go to GitHub, not the stale checkout
BRANCH = os.environ.get("GITHUB_REF_NAME") or "main"


def _norm(p):
    p = str(p or "").strip()
    return p[2:] if p.startswith("./") else p


def _bad_path(p):
    return (not p) or p.startswith("/") or "\\" in p or "\x00" in p or ".." in p.split("/")


def _denied(p, prefixes):
    q = p.rstrip("/") + "/"
    return next((d for d in prefixes if q.startswith(d) or p.startswith(d)), "")


def _int(v, default=0):
    try:
        return int(v)
    except Exception:
        return default


def _gh_get(p):
    url = f"https://api.github.com/repos/{REPO}/contents/{urllib.parse.quote(p)}?ref={urllib.parse.quote(BRANCH)}"
    c, t = http("GET", url, timeout=20)
    if c != 200:
        return c, None
    try:
        return c, json.loads(t)
    except Exception:
        return c, None


def _gh_read(p):
    c, j = _gh_get(p)
    if c == 404:
        return None, f"NOT FOUND (GitHub readback: no such file on {BRANCH})"
    if c != 200 or not isinstance(j, dict) or j.get("type") != "file":
        return None, f"GitHub readback failed: HTTP {c}"
    try:
        return base64.b64decode(j.get("content", "")).decode("utf-8", "replace"), ""
    except Exception as ex:
        return None, f"decode error: {ex}"


def tool_read_file(args):
    p = _norm(args.get("path", ""))
    if _bad_path(p) or not any(p == x or p.startswith(x) for x in CFG["readPathPrefixes"]):
        return "DENIED: path is not on the read allowlist"
    hit = _denied(p, CFG["denyPathPrefixes"])
    if hit:
        return f"DENIED: '{hit}' is never readable"
    off = max(0, _int(args.get("offset", 0)))
    cap = max(500, _int(CFG["readChunkChars"], 4000))
    ln = _int(args.get("length", 0))
    ln = min(ln if ln > 0 else cap, 2 * cap)
    if p in TOUCHED:
        t, why = _gh_read(p)
        if t is None:
            return why
    else:
        f = pathlib.Path(p)
        if not f.is_file():
            return "NOT FOUND"
        t = f.read_text(encoding="utf-8", errors="replace")
    total = len(t)
    chunk = t[off:off + ln]
    end = off + len(chunk)
    note = f"call read_file again with offset={end} for more]" if end < total else "end of file]"
    return redact(f"[{p} chars {off}-{end} of {total}; {note}\n" + chunk)


def tool_list_dir(args):
    p = _norm(args.get("path", "")).strip("/")
    if p == ".":
        p = ""
    if p and _bad_path(p):
        return "DENIED: path must be repo-relative with no '..'"
    q = p + "/" if p else ""
    if not any(q.startswith(x) or x.startswith(q) for x in CFG["readPathPrefixes"]):
        return "DENIED: path is not on the read allowlist"
    if p and _denied(p, CFG["denyPathPrefixes"]):
        return "DENIED: path is never readable"
    if any(k.startswith(q) for k in TOUCHED):
        c, j = _gh_get(p)
        if c == 404:
            return f"NOT FOUND (GitHub readback: no such directory on {BRANCH})"
        if c != 200 or not isinstance(j, list):
            return f"GitHub readback failed: HTTP {c}"
        names = sorted(x.get("name", "?") + ("/" if x.get("type") == "dir" else "") for x in j)
    else:
        d = pathlib.Path(p or ".")
        if not d.is_dir():
            return "NOT FOUND"
        names = sorted(x.name + ("/" if x.is_dir() else "") for x in d.iterdir() if x.name != ".git")
    off = max(0, _int(args.get("offset", 0)))
    page = names[off:off + 100]
    if not names:
        return "(empty)"
    if not page:
        return f"(no entries at offset {off}; total {len(names)})"
    end = off + len(page)
    note = f"call list_dir again