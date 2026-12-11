"""Make a public-safe copy of the factory feed for the GitHub Pages viewer.

The repo (and therefore the page) is public. The public feed keeps who/what/when only:
no goals, prompts, answers or free-text error bodies.

    python -m factory.publish factory/runs/feed.json out/feed.json
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

# Events whose detail is a short machine code (quota reason, cooldown), safe to show.
DETAIL_OK = {"skipped", "rate_limited", "worker_result"}
KEEP = ("ts", "job", "actor", "model", "event")


def sanitize(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for e in events:
        rec = {k: e.get(k) for k in KEEP}
        detail = str(e.get("detail", ""))
        if e.get("event") in DETAIL_OK:
            rec["detail"] = detail[:60]
        elif e.get("event") == "job_finished":
            rec["detail"] = detail.split(":", 1)[0][:20]  # PARTIAL or BLOCKED only
        else:
            rec["detail"] = ""
        out.append(rec)
    return out


def main(argv: list[str] | None = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    if len(args) != 2:
        print("usage: python -m factory.publish <feed.json> <out.json>", file=sys.stderr)
        return 2
    events = json.loads(Path(args[0]).read_text(encoding="utf-8"))
    Path(args[1]).parent.mkdir(parents=True, exist_ok=True)
    Path(args[1]).write_text(json.dumps(sanitize(events), indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
