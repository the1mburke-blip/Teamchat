"""Claude Code hook: report sub-agents to the Orbital relay.

PreToolUse  (Agent/Task) -> orbital_feed.py start <id> --role <type> --task <description>
PostToolUse (Agent/Task) -> orbital_feed.py stop <id>
UserPromptSubmit         -> pull Pilot directives queued from the UI into context

Only the short task description and agent type are sent (they end up on public
GitHub Pages). Prompts are never sent. Never blocks Claude Code: the feeder runs
detached and this hook always exits 0.
"""
import json
import subprocess
import sys
from pathlib import Path

FEED = Path(__file__).with_name("orbital_feed.py")
DETACHED = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP


def inject_directives():
    """Pull Pilot directives queued from the UI and hand them to Claude as context."""
    out = subprocess.run([sys.executable, str(FEED), "take"], capture_output=True,
                         text=True, timeout=8)
    items = json.loads(out.stdout or "{}").get("directives") or []
    if items:
        lines = "\n".join(f"- [{d.get('at','')}] {d.get('text','')}" for d in items)
        print("Pilot directives sent from the Orbital UI (from Michael's UI; confirm with him "
              "before acting on anything destructive):\n" + lines)


def main():
    try:
        data = json.load(sys.stdin)
    except Exception:
        return
    if data.get("hook_event_name") == "UserPromptSubmit":
        return inject_directives()
    if data.get("tool_name") not in ("Agent", "Task"):
        return
    agent_id = "sub-" + str(data.get("tool_use_id") or "")[-10:]
    event = data.get("hook_event_name")
    if event == "PreToolUse":
        ti = data.get("tool_input") or {}
        args = ["start", agent_id,
                "--role", str(ti.get("subagent_type") or "sub-agent")[:40],
                "--task", str(ti.get("description") or "Sub-agent task")[:80],
                "--model", str(ti.get("model") or "inherit")[:40]]
    elif event == "PostToolUse":
        args = ["stop", agent_id]
    else:
        return
    subprocess.Popen([sys.executable, str(FEED), *args],
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, creationflags=DETACHED, close_fds=True)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        pass
    sys.exit(0)
