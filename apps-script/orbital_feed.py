"""Report the Pilot and its sub-agents to the Orbital UI's Apps Script relay.

Config (never commit the key): env ORBITAL_RELAY_URL + ORBITAL_FEED_KEY,
or the file ~/.orbital_relay.json  {"url": "...", "key": "..."}.

  python orbital_feed.py pilot running "last prompt"
  python orbital_feed.py start <id> --role ROLE --task TASK --model MODEL [--state running]
  python orbital_feed.py stop <id>
  python orbital_feed.py clear
  python orbital_feed.py show

`start` keeps the sub-agent alive with a background heartbeat every 10s until `stop`
(the relay drops any sub-agent silent for 30s, so a crashed run leaves no ghost planet).
"""
import argparse
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import time
import urllib.request

HEARTBEAT_SECONDS = 10
MARKER_DIR = pathlib.Path(tempfile.gettempdir()) / "orbital_feed"


def load_config():
    url = os.environ.get("ORBITAL_RELAY_URL")
    key = os.environ.get("ORBITAL_FEED_KEY")
    cfg_file = pathlib.Path.home() / ".orbital_relay.json"
    if (not url or not key) and cfg_file.exists():
        cfg = json.loads(cfg_file.read_text(encoding="utf-8-sig"))
        url = url or cfg.get("url")
        key = key or cfg.get("key")
    if not url or not key:
        sys.exit("orbital_feed: set ORBITAL_RELAY_URL/ORBITAL_FEED_KEY or ~/.orbital_relay.json")
    return url, key


def post(payload):
    url, key = load_config()
    data = json.dumps({**payload, "key": key}).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def get():
    url, _ = load_config()
    with urllib.request.urlopen(url, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


PAGES_REPO = "the1mburke-blip/Teamchat"
PAGES_PATH = "docs/data/relay.json"
SIG_FILE = MARKER_DIR / "_last_published.sig"


def publish_pages(view):
    """Write relay.json for GitHub Pages using the machine's existing `gh` login.

    Only publishes when pilot/agents changed (Pages allows ~10 builds an hour).
    Returns 'published', 'unchanged' or 'failed: ...'.
    """
    import base64
    doc = {"timestamp": view.get("timestamp"), "pilot": view.get("pilot"), "agents": view.get("agents", [])}
    sig = json.dumps({"pilot": doc["pilot"], "agents": doc["agents"]}, sort_keys=True)
    MARKER_DIR.mkdir(parents=True, exist_ok=True)
    if SIG_FILE.exists() and SIG_FILE.read_text(encoding="utf-8") == sig:
        return "unchanged"
    content = base64.b64encode((json.dumps(doc, indent=2) + "\n").encode("utf-8")).decode("ascii")
    api = f"repos/{PAGES_REPO}/contents/{PAGES_PATH}"
    err = ""
    for _ in range(3):  # retry on sha races between concurrent feeders
        sha = subprocess.run(["gh", "api", api, "--jq", ".sha"], capture_output=True, text=True).stdout.strip()
        r = subprocess.run(["gh", "api", "-X", "PUT", api, "-f", "message=relay: update orbital status",
                            "-f", f"content={content}", "-f", f"sha={sha}", "-f", "branch=main", "--silent"],
                           capture_output=True, text=True)
        if r.returncode == 0:
            SIG_FILE.write_text(sig, encoding="utf-8")
            return "published"
        err = (r.stderr or "").strip()[:200]
        time.sleep(1)
    return "failed: " + err


def marker(agent_id):
    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in agent_id)
    return MARKER_DIR / f"{safe}.json"


def beat_loop(agent_id):
    m = marker(agent_id)
    while m.exists():
        time.sleep(HEARTBEAT_SECONDS)
        if not m.exists():
            break
        try:
            out = post({"action": "heartbeat", **json.loads(m.read_text(encoding="utf-8"))})
            if out.get("ok"):
                publish_pages(out["view"])  # catches other agents expiring
        except Exception:
            pass


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("pilot"); p.add_argument("status"); p.add_argument("last_prompt", nargs="?", default="")
    s = sub.add_parser("start"); s.add_argument("id")
    s.add_argument("--role", default="SUB-AGENT"); s.add_argument("--task", default="")
    s.add_argument("--model", default="unknown-model"); s.add_argument("--state", default="running")
    st = sub.add_parser("stop"); st.add_argument("id")
    b = sub.add_parser("_beat"); b.add_argument("id")
    sub.add_parser("clear"); sub.add_parser("show"); sub.add_parser("take")
    d = sub.add_parser("directive"); d.add_argument("text")
    a = ap.parse_args()

    if a.cmd == "pilot":
        out = post({"action": "pilot", "status": a.status, "lastPrompt": a.last_prompt})
    elif a.cmd == "start":
        agent = {"id": a.id, "role": a.role, "task": a.task, "model": a.model, "state": a.state}
        out = post({"action": "start", **agent})
        MARKER_DIR.mkdir(parents=True, exist_ok=True)
        marker(a.id).write_text(json.dumps(agent), encoding="utf-8")
        flags = 0x00000008 | 0x00000200 if os.name == "nt" else 0  # DETACHED_PROCESS | NEW_PROCESS_GROUP
        subprocess.Popen([sys.executable, os.path.abspath(__file__), "_beat", a.id],
                         creationflags=flags, stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)
    elif a.cmd == "stop":
        marker(a.id).unlink(missing_ok=True)
        out = post({"action": "stop", "id": a.id})
    elif a.cmd == "_beat":
        beat_loop(a.id)
        return
    elif a.cmd == "clear":
        for m in MARKER_DIR.glob("*.json"):
            m.unlink(missing_ok=True)
        out = post({"action": "clear"})
    elif a.cmd == "directive":
        out = post({"action": "directive", "text": a.text})
    elif a.cmd == "take":
        out = post({"action": "take"})
    else:
        out = get()
    if a.cmd in ("pilot", "start", "stop", "clear") and out.get("ok") and out.get("published") != "published":
        out["pages"] = publish_pages(out["view"])
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
