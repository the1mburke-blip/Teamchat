"""Run one factory job from the laptop: GEMINI_API_KEY=... python -m factory.cli "goal"."""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from factory.client import HttpGeminiClient
from factory.engine import Factory, Feed
from factory.quota import QuotaLimiter

HERE = Path(__file__).parent


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run one Gemini factory job.")
    parser.add_argument("goal")
    parser.add_argument("--config", default=str(HERE / "models.json"))
    args = parser.parse_args(argv)
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not key:
        print("GEMINI_API_KEY is not set; nothing to do.")
        return 0
    cfg = json.loads(Path(args.config).read_text(encoding="utf-8"))
    limiter = QuotaLimiter(cfg["models"], state_path=HERE / "state.json")
    factory = Factory(HttpGeminiClient(key), cfg, limiter, Feed(HERE / "runs"), stop_file=HERE / "STOP")
    result = factory.run(args.goal)
    print(json.dumps(result, indent=2))
    return 0 if result["status"] == "PARTIAL" else 1


if __name__ == "__main__":
    sys.exit(main())
