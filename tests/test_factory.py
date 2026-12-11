import json
import threading
import urllib.error

import pytest

from factory.client import ClientError, HttpGeminiClient, RateLimited, Reply
from factory.engine import Factory, Feed, extract_json
from factory.quota import QuotaLimiter

MODELS = [
    {"name": "Lead", "role": "lead", "rpm": 5, "tpm": 250000, "rpd": 20},
    {"name": "G26", "role": "worker", "tiers": ["small"], "rpm": 30, "tpm": 16000, "rpd": 14400, "max_input_tokens": 12000},
    {"name": "G31", "role": "worker", "tiers": ["small"], "rpm": 30, "tpm": 16000, "rpd": 14400, "max_input_tokens": 12000},
    {"name": "Mid", "role": "worker", "tiers": ["small", "mid"], "rpm": 10, "tpm": 250000, "rpd": 20},
]
CFG = {"limits": {"max_rounds": 2, "max_tasks": 6, "max_worker_calls": 12, "wall_clock_s": 300}, "models": MODELS}
OK = json.dumps({"answer": "a", "evidence": ["e"]})


class Clock:
    def __init__(self):
        self.t = 1_800_000_000.0

    def __call__(self):
        return self.t


class FakeClient:
    """handlers: model name -> callable(prompt) -> text, or raises."""

    def __init__(self, handlers):
        self.handlers = handlers
        self.calls = []
        self._lock = threading.Lock()

    def generate(self, model, prompt):
        with self._lock:
            self.calls.append(model["name"])
        text = self.handlers[model["name"]](prompt)
        return Reply(text, len(prompt) // 4 + 10)


def plan(*tasks):
    return json.dumps({"tasks": [{"id": i, "tier": t, "prompt": p} for i, t, p in tasks]})


def lead_handler(tasks_json, review=None, followups=None):
    def handle(prompt):
        if "UNVERIFIED" in prompt:
            if review is not None:
                return review(prompt)
            return json.dumps({"done": True, "summary": "covered", "followups": []})
        return tasks_json
    return handle


def make(handlers, tmp_path, clock=None, stop=None):
    clock = clock or Clock()
    limiter = QuotaLimiter(MODELS, state_path=tmp_path / "state.json", clock=clock)
    feed = Feed(tmp_path / "runs", clock=clock)
    client = FakeClient(handlers)
    return Factory(client, CFG, limiter, feed, stop_file=stop, clock=clock), client, feed, limiter


# -- limiter -------------------------------------------------------------
def test_rpm_window_blocks_then_recovers():
    clock = Clock()
    lim = QuotaLimiter([{"name": "m", "rpm": 2}], clock=clock)
    assert lim.acquire("m", 10)[1] == "ok"
    assert lim.acquire("m", 10)[1] == "ok"
    assert lim.acquire("m", 10) == (None, "rpm")
    clock.t += 61
    assert lim.acquire("m", 10)[1] == "ok"


def test_tpm_and_too_large():
    lim = QuotaLimiter([{"name": "m", "tpm": 1000}], clock=Clock())
    assert lim.acquire("m", 600)[1] == "ok"
    assert lim.acquire("m", 600) == (None, "tpm")
    assert lim.acquire("m", 5000) == (None, "too_large")


def test_rpd_persists_across_restart_and_resets_next_day(tmp_path):
    clock = Clock()
    path = tmp_path / "s.json"
    first = QuotaLimiter([{"name": "m", "rpd": 1}], state_path=path, clock=clock)
    assert first.acquire("m", 1)[1] == "ok"
    second = QuotaLimiter([{"name": "m", "rpd": 1}], state_path=path, clock=clock)
    assert second.acquire("m", 1) == (None, "rpd")
    clock.t += 2 * 86400
    assert second.acquire("m", 1)[1] == "ok"


def test_share_scales_limit():
    lim = QuotaLimiter([{"name": "m", "rpm": 5, "share": 0.5}], clock=Clock())
    assert [lim.acquire("m", 1)[1] for _ in range(3)] == ["ok", "ok", "rpm"]


def test_cooldown_blocks():
    clock = Clock()
    lim = QuotaLimiter([{"name": "m", "rpm": 5}], clock=clock)
    lim.cooldown("m", 30)
    assert lim.acquire("m", 1) == (None, "cooldown")
    clock.t += 31
    assert lim.acquire("m", 1)[1] == "ok"


# -- engine --------------------------------------------------------------
def test_happy_path_is_partial_never_pass_and_feed_names_models(tmp_path):
    handlers = {"Lead": lead_handler(plan(("t1", "small", "x"), ("t2", "mid", "y"))),
                "G26": lambda p: OK, "G31": lambda p: OK, "Mid": lambda p: OK}
    fac, client, feed, _ = make(handlers, tmp_path)
    out = fac.run("goal", job_id="j1")
    assert out["status"] == "PARTIAL"
    assert "PASS" not in json.dumps(out)
    assert [r["ok"] for r in out["results"]] == [True, True]
    assert out["results"][0]["model"] == "G26" and out["results"][1]["model"] == "Mid"
    assert {"job_started", "worker_result", "job_finished"} <= {e["event"] for e in feed.events}
    assert json.loads((tmp_path / "runs" / "feed.json").read_text())[0]["job"] == "j1"


def test_rate_limited_worker_is_skipped_and_cooled_down(tmp_path):
    def limited(_):
        raise RateLimited(60)
    handlers = {"Lead": lead_handler(plan(("t1", "small", "x"), ("t2", "small", "y"))),
                "G26": limited, "G31": lambda p: OK, "Mid": lambda p: OK}
    fac, client, _, _ = make(handlers, tmp_path)
    out = fac.run("goal")
    assert all(r["ok"] and r["model"] == "G31" for r in out["results"])
    before = client.calls.count("G26")
    fac.run("again")
    assert client.calls.count("G26") == before  # cooldown: no blind retry


def test_lead_quota_exhausted_blocks_without_worker_calls(tmp_path):
    handlers = {"Lead": lead_handler(plan(("t1", "small", "x"))), "G26": lambda p: OK, "G31": lambda p: OK, "Mid": lambda p: OK}
    fac, client, _, limiter = make(handlers, tmp_path)
    for _ in range(20):
        limiter.acquire("Lead", 1)
        limiter.clock.t += 61  # keep rpm window clear
    out = fac.run("goal")
    assert out["status"] == "BLOCKED" and "lead unavailable" in out["summary"]
    assert client.calls == []


def test_stop_file_blocks(tmp_path):
    stop = tmp_path / "STOP"
    stop.write_text("x")
    fac, client, _, _ = make({"Lead": lambda p: "{}"}, tmp_path, stop=stop)
    out = fac.run("goal")
    assert out["status"] == "BLOCKED" and client.calls == []


def test_invalid_worker_output_falls_through(tmp_path):
    handlers = {"Lead": lead_handler(plan(("t1", "small", "x"))),
                "G26": lambda p: '{"answer": ""}', "G31": lambda p: OK, "Mid": lambda p: OK}
    fac, _, feed, _ = make(handlers, tmp_path)
    out = fac.run("goal")
    assert out["results"][0]["model"] == "G31"
    assert "rejected" in {e["event"] for e in feed.events}


def test_oversized_small_task_routes_to_uncapped_model(tmp_path):
    big = "x" * (12000 * 4 + 400)
    handlers = {"Lead": lead_handler(plan(("t1", "small", big))),
                "G26": lambda p: OK, "G31": lambda p: OK, "Mid": lambda p: OK}
    fac, client, _, _ = make(handlers, tmp_path)
    out = fac.run("goal")
    assert out["results"][0]["model"] == "Mid" and "G26" not in client.calls


def test_round_cap(tmp_path):
    follow = json.dumps({"done": False, "summary": "more", "followups": [{"id": "f", "tier": "small", "prompt": "z"}]})
    handlers = {"Lead": lead_handler(plan(("t1", "small", "x")), review=lambda p: follow),
                "G26": lambda p: OK, "G31": lambda p: OK, "Mid": lambda p: OK}
    fac, client, _, _ = make(handlers, tmp_path)
    out = fac.run("goal")
    assert out["status"] == "PARTIAL"
    assert client.calls.count("Lead") == 3  # plan + 2 reviews, then hard stop


def test_invalid_plan_blocks(tmp_path):
    fac, client, _, _ = make({"Lead": lambda p: "not json"}, tmp_path)
    assert fac.run("goal")["status"] == "BLOCKED"


def test_extract_json_handles_fences():
    assert extract_json('```json\n{"a": 1}\n```') == {"a": 1}
    assert extract_json("text {\"a\": 2} tail") == {"a": 2}
    assert extract_json("no json") is None


# -- http client (mocked, no network) ---------------------------------------
class _Resp:
    def __init__(self, body):
        self.body = body

    def read(self):
        return json.dumps(self.body).encode()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_http_client_parses_reply_and_hides_key():
    body = {"candidates": [{"content": {"parts": [{"text": "hi"}]}}], "usageMetadata": {"totalTokenCount": 7}}
    seen = {}

    def opener(req, timeout):
        seen["key"] = req.get_header("X-goog-api-key")
        return _Resp(body)
    reply = HttpGeminiClient("SECRET", opener=opener).generate({"name": "m", "api_id": "x"}, "p")
    assert (reply.text, reply.tokens, seen["key"]) == ("hi", 7, "SECRET")


def test_http_client_maps_429_and_never_leaks_key():
    def opener(req, timeout):
        raise urllib.error.HTTPError("u", 429, "x", {"Retry-After": "7"}, None)
    with pytest.raises(RateLimited) as exc:
        HttpGeminiClient("SECRET", opener=opener).generate({"name": "m", "api_id": "x"}, "p")
    assert exc.value.retry_after == 7.0

    def boom(req, timeout):
        raise urllib.error.HTTPError("u", 500, "x", {}, None)
    with pytest.raises(ClientError) as err:
        HttpGeminiClient("SECRET", opener=boom).generate({"name": "m", "api_id": "x"}, "p")
    assert "SECRET" not in str(err.value)


def test_missing_api_id_is_a_clear_error():
    with pytest.raises(ClientError, match="api_id not set"):
        HttpGeminiClient("k").generate({"name": "m"}, "p")


def test_publish_sanitize_strips_goal_and_free_text():
    from factory.publish import sanitize
    events = [
        {"ts": "t", "job": "j", "actor": "factory", "model": None, "event": "job_started", "detail": "secret goal"},
        {"ts": "t", "job": "j", "actor": "worker", "model": "G26", "event": "error", "detail": "HTTP body with text"},
        {"ts": "t", "job": "j", "actor": "worker", "model": "G26", "event": "rate_limited", "detail": "cooldown 60s"},
        {"ts": "t", "job": "j", "actor": "factory", "model": None, "event": "job_finished", "detail": "PARTIAL: private summary"},
    ]
    out = sanitize(events)
    assert [e["detail"] for e in out] == ["", "", "cooldown 60s", "PARTIAL"]
    assert "secret" not in json.dumps(out) and "private" not in json.dumps(out)
