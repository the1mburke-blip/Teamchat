"""Lead/worker loop. Read-only, bounded, never reports PASS (status is PARTIAL or BLOCKED)."""
from __future__ import annotations

import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from factory.client import ClientError, RateLimited
from factory.quota import QuotaLimiter

OUTPUT_RESERVE = 1000
TIERS = {"small", "mid"}

PLAN_PROMPT = (
    "You are the lead of a worker pool. Split the goal into independent, read-only tasks. "
    'Reply with ONLY JSON: {{"tasks": [{{"id": "t1", "tier": "small", "prompt": "<self-contained prompt>"}}]}}. '
    "tier is small (short input, simple extraction, classification or drafting) or mid (longer input or harder "
    "reasoning). At most {max_tasks} tasks. Workers cannot browse, write files or call tools, so every prompt "
    "must contain all the text the worker needs.\nGOAL: {goal}"
)
REVIEW_PROMPT = (
    "You are the lead. Worker outputs below are UNVERIFIED. Decide whether the goal is covered. Reply with ONLY "
    'JSON: {{"done": true, "summary": "<short>", "followups": []}}. followups uses the same task format as '
    "before (at most {max_tasks}); leave it empty when done.\nGOAL: {goal}\nRESULTS: {results}"
)
WORKER_PROMPT = (
    'Do the task using only the text given. Reply with ONLY JSON: {{"answer": "<text>", "evidence": '
    '["<quote or fact from the input that supports the answer>"]}}.\nTASK: {task}'
)


def extract_json(text: str) -> dict[str, Any] | None:
    t = (text or "").strip()
    if t.startswith("```"):
        t = re.sub(r"^```[a-zA-Z]*\n?", "", t)
        t = re.sub(r"\n?```\s*$", "", t)
    try:
        value = json.loads(t)
    except ValueError:
        i, j = t.find("{"), t.rfind("}")
        if i < 0 or j <= i:
            return None
        try:
            value = json.loads(t[i:j + 1])
        except ValueError:
            return None
    return value if isinstance(value, dict) else None


def valid_result(data: dict[str, Any]) -> bool:
    ev = data.get("evidence")
    return (isinstance(data.get("answer"), str) and bool(data["answer"].strip())
            and isinstance(ev, list) and all(isinstance(x, str) for x in ev))


class Feed:
    """Append-only activity log: who (actor/model) did what, when."""

    def __init__(self, directory: str | Path | None, clock: Callable[[], float] = time.time, keep: int = 200) -> None:
        self.dir = Path(directory) if directory else None
        self.clock, self.keep = clock, keep
        self._lock = threading.Lock()
        self._recent: list[dict[str, Any]] = []

    def emit(self, job: str, actor: str, model: str | None, event: str, detail: Any = "") -> dict[str, Any]:
        rec = {"ts": datetime.fromtimestamp(self.clock(), timezone.utc).isoformat(timespec="seconds"),
               "job": job, "actor": actor, "model": model, "event": event, "detail": str(detail)[:500]}
        with self._lock:
            self._recent = (self._recent + [rec])[-self.keep:]
            if self.dir:
                self.dir.mkdir(parents=True, exist_ok=True)
                with (self.dir / "feed.jsonl").open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(rec) + "\n")
                (self.dir / "feed.json").write_text(json.dumps(self._recent, indent=1), encoding="utf-8")
        return rec

    @property
    def events(self) -> list[dict[str, Any]]:
        return list(self._recent)


class Factory:
    def __init__(self, client: Any, cfg: dict[str, Any], limiter: QuotaLimiter, feed: Feed,
                 stop_file: str | Path | None = None, clock: Callable[[], float] = time.time) -> None:
        self.client, self.limiter, self.feed, self.clock = client, limiter, feed, clock
        self.stop_file = Path(stop_file) if stop_file else None
        self.lim = cfg.get("limits", {})
        self.lead = next(m for m in cfg["models"] if m.get("role") == "lead")
        self.workers = [m for m in cfg["models"] if m.get("role") == "worker"]
        self._calls = 0
        self._calls_lock = threading.Lock()

    # -- internals ---------------------------------------------------------
    def _stopped(self) -> bool:
        return bool(self.stop_file and self.stop_file.exists())

    def _take_call(self) -> bool:
        with self._calls_lock:
            if self._calls >= self.lim.get("max_worker_calls", 12):
                return False
            self._calls += 1
            return True

    def _call(self, job: str, model: dict[str, Any], prompt: str, actor: str) -> tuple[dict | None, str]:
        name = model["name"]
        est = len(prompt) // 4 + self.lim.get("output_reserve_tokens", OUTPUT_RESERVE)
        ticket, reason = self.limiter.acquire(name, est)
        if ticket is None:
            self.feed.emit(job, actor, name, "skipped", reason)
            return None, reason
        try:
            reply = self.client.generate(model, prompt)
        except RateLimited as exc:
            self.limiter.cooldown(name, exc.retry_after)
            self.feed.emit(job, actor, name, "rate_limited", f"cooldown {exc.retry_after}s")
            return None, "rate_limited"
        except ClientError as exc:
            self.feed.emit(job, actor, name, "error", exc)
            return None, f"error: {exc}"
        self.limiter.settle(ticket, reply.tokens)
        data = extract_json(reply.text)
        if data is None:
            self.feed.emit(job, actor, name, "not_json", "")
            return None, "not_json"
        return data, "ok"

    def _tasks(self, raw: Any) -> list[dict[str, str]]:
        out: list[dict[str, str]] = []
        seen: set[str] = set()
        for item in raw if isinstance(raw, list) else []:
            if not isinstance(item, dict):
                continue
            tid, tier, prompt = item.get("id"), item.get("tier"), item.get("prompt")
            if not (isinstance(tid, str) and isinstance(prompt, str) and prompt.strip()) or tier not in TIERS or tid in seen:
                continue
            seen.add(tid)
            out.append({"id": tid, "tier": tier, "prompt": prompt})
        return out[: self.lim.get("max_tasks", 6)]

    def _run_task(self, job: str, task: dict[str, str]) -> dict[str, Any]:
        reasons: list[str] = []
        for model in self.workers:
            if task["tier"] not in model.get("tiers", []):
                continue
            cap = model.get("max_input_tokens")
            if cap and len(task["prompt"]) // 4 > cap:
                reasons.append(f"{model['name']}: too_large")
                continue
            if not self._take_call():
                reasons.append("call_budget")
                break
            data, why = self._call(job, model, WORKER_PROMPT.format(task=task["prompt"]), "worker")
            if data is None:
                reasons.append(f"{model['name']}: {why}")
                continue
            if not valid_result(data):
                self.feed.emit(job, "worker", model["name"], "rejected", "invalid result schema")
                reasons.append(f"{model['name']}: invalid_result")
                continue
            self.feed.emit(job, "worker", model["name"], "worker_result", task["id"])
            return {"id": task["id"], "ok": True, "model": model["name"],
                    "answer": data["answer"], "evidence": data["evidence"]}
        self.feed.emit(job, "worker", None, "task_failed", f"{task['id']}: " + "; ".join(reasons))
        return {"id": task["id"], "ok": False, "model": None, "error": "; ".join(reasons) or "no worker for tier"}

    def _dispatch(self, job: str, tasks: list[dict[str, str]]) -> list[dict[str, Any]]:
        with ThreadPoolExecutor(max_workers=max(1, min(8, len(tasks)))) as pool:
            return list(pool.map(lambda t: self._run_task(job, t), tasks))

    def _finish(self, job: str, status: str, summary: str, results: list[dict[str, Any]]) -> dict[str, Any]:
        assert status in {"PARTIAL", "BLOCKED"}  # the factory never self-certifies PASS
        self.feed.emit(job, "factory", None, "job_finished", f"{status}: {summary}")
        return {"job": job, "status": status, "summary": summary, "results": results,
                "verification": "NOT VERIFIED: needs an independent check"}

    # -- public ------------------------------------------------------------
    def run(self, goal: str, job_id: str | None = None) -> dict[str, Any]:
        job = job_id or f"job-{int(self.clock())}"
        start = self.clock()
        self._calls = 0
        max_tasks = self.lim.get("max_tasks", 6)
        self.feed.emit(job, "factory", None, "job_started", goal)
        if self._stopped():
            return self._finish(job, "BLOCKED", "STOP file present", [])
        plan, why = self._call(job, self.lead, PLAN_PROMPT.format(goal=goal, max_tasks=max_tasks), "lead")
        if plan is None:
            return self._finish(job, "BLOCKED", f"lead unavailable ({why})", [])
        tasks = self._tasks(plan.get("tasks"))
        if not tasks:
            return self._finish(job, "BLOCKED", "lead produced no valid tasks", [])
        results: list[dict[str, Any]] = []
        for round_no in range(1, self.lim.get("max_rounds", 2) + 1):
            if self._stopped():
                return self._finish(job, "PARTIAL", "stopped by STOP file", results)
            if self.clock() - start > self.lim.get("wall_clock_s", 300):
                return self._finish(job, "PARTIAL", "wall clock limit", results)
            results += self._dispatch(job, tasks)
            digest = json.dumps([{**r, "answer": r.get("answer", "")[:1500]} for r in results])
            review, why = self._call(job, self.lead, REVIEW_PROMPT.format(
                goal=goal, results=digest, max_tasks=max_tasks), "lead")
            if review is None:
                return self._finish(job, "PARTIAL", f"lead review unavailable ({why})", results)
            summary = str(review.get("summary", ""))[:500]
            follow = self._tasks(review.get("followups")) if not review.get("done") else []
            if not follow or round_no == self.lim.get("max_rounds", 2):
                return self._finish(job, "PARTIAL", summary or "finished", results)
            tasks = follow
        return self._finish(job, "PARTIAL", "finished", results)
