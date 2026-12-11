"""Per-model quota limiter (requests/min, tokens/min, requests/day) with cooldowns.

Limits come from factory/models.json (read off the AI Studio free-tier rate-limit page).
`share` (0..1) is the fraction of a limit the factory may use, because the harness uses
the same Gemini project. Daily counts persist in a small JSON state file.
The daily reset follows the AI Studio chart axis (UTC-8 / Pacific) and should be verified.
"""
from __future__ import annotations

import json
import threading
import time
from collections import deque
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

try:
    from zoneinfo import ZoneInfo

    PT = ZoneInfo("America/Los_Angeles")
except Exception:  # tzdata missing
    PT = timezone(timedelta(hours=-8))


class QuotaLimiter:
    def __init__(self, models: list[dict[str, Any]], state_path: str | Path | None = None,
                 clock: Callable[[], float] = time.time) -> None:
        self.models = {m["name"]: m for m in models}
        self.clock = clock
        self.state_path = Path(state_path) if state_path else None
        self._lock = threading.Lock()
        self._win: dict[str, deque] = {n: deque() for n in self.models}
        self._cool: dict[str, float] = {}
        self._daily: dict[str, tuple[str, int]] = {}
        self._load()

    # -- helpers -----------------------------------------------------------
    def _day(self) -> str:
        return datetime.fromtimestamp(self.clock(), PT).strftime("%Y-%m-%d")

    def _limit(self, name: str, key: str) -> int | None:
        model = self.models[name]
        value = model.get(key)
        if value is None:
            return None
        return max(1, int(value * model.get("share", 1.0)))

    def _prune(self, name: str) -> None:
        now = self.clock()
        window = self._win[name]
        while window and now - window[0][0] >= 60:
            window.popleft()

    def _day_count(self, name: str) -> int:
        day, count = self._daily.get(name, (self._day(), 0))
        return count if day == self._day() else 0

    def _load(self) -> None:
        if not self.state_path or not self.state_path.exists():
            return
        try:
            raw = json.loads(self.state_path.read_text(encoding="utf-8"))
            self._daily = {k: (v[0], int(v[1])) for k, v in raw.items()}
        except (ValueError, OSError, IndexError, TypeError):
            self._daily = {}

    def _save(self) -> None:
        if not self.state_path:
            return
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        self.state_path.write_text(json.dumps({k: list(v) for k, v in self._daily.items()}), encoding="utf-8")

    # -- public ------------------------------------------------------------
    def acquire(self, name: str, est_tokens: int) -> tuple[list | None, str]:
        """Reserve one request. Returns (ticket, "ok") or (None, reason)."""
        with self._lock:
            if name not in self.models:
                return None, "unknown_model"
            now = self.clock()
            if self._cool.get(name, 0.0) > now:
                return None, "cooldown"
            self._prune(name)
            window = self._win[name]
            rpm, tpm, rpd = (self._limit(name, k) for k in ("rpm", "tpm", "rpd"))
            if tpm is not None and est_tokens > tpm:
                return None, "too_large"
            if rpm is not None and len(window) >= rpm:
                return None, "rpm"
            if tpm is not None and sum(e[1] for e in window) + est_tokens > tpm:
                return None, "tpm"
            if rpd is not None and self._day_count(name) >= rpd:
                return None, "rpd"
            ticket = [now, est_tokens]
            window.append(ticket)
            self._daily[name] = (self._day(), self._day_count(name) + 1)
            self._save()
            return ticket, "ok"

    def settle(self, ticket: list, actual_tokens: int) -> None:
        with self._lock:
            ticket[1] = int(actual_tokens)

    def cooldown(self, name: str, seconds: float) -> None:
        with self._lock:
            self._cool[name] = self.clock() + max(1.0, float(seconds))
