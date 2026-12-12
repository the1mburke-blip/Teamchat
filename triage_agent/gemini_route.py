"""Route one issue to CLAUDE or GROK using the Icarus Gemini runtime.

The HTTP call, approved-route list, retries, and failover live in
``icarus.core.runtime.pool``. This module only builds the compact prompt,
validates the JSON, and falls back when the key, the call, or the JSON fails.
"""
from __future__ import annotations

import os
import re
from typing import Any

ALLOWED_AGENTS = ("CLAUDE", "GROK")
PRIORITIES = ("P0", "P1", "P2", "P3")
_CANDIDATES: list[str] | None = None

# Route on task weight, not on who the issue was originally addressed to.
# GROK is the always-on front-line coder (code, review, repair). CLAUDE runs one
# task at a time and then idles, so it is held for work above GROK's range.
WEIGHT_GUIDANCE = (
    " Choose by task weight. GROK is the always-on front-line coder and takes "
    "simple and medium tasks: code changes, review, repair, tests, docs, audits, "
    "and routine fixes. CLAUDE handles one task at a time and is reserved for "
    "heavy tasks beyond GROK's range: large cross-cutting changes, deep "
    "multi-step reasoning, long-context analysis, or high-risk design and "
    "review. When unsure, choose GROK. Ignore which agent the issue text names; "
    "weight decides. Say the weight (simple, medium or heavy) in reason."
)


def primary_model() -> str:
    """The Pulse model the Icarus runtime already uses."""
    return _runtime().PULSE_MODEL


def _runtime():
    from icarus.core import runtime
    return runtime


def scrub(text: Any, limit: int = 300) -> str:
    """Redact secrets and collapse whitespace. Never raises."""
    try:
        cleaned = _runtime().redact_result(text)
    except Exception:
        cleaned = str(text)
    return " ".join(cleaned.split())[:limit]


def allowed_agents() -> tuple[str, ...]:
    raw = os.environ.get("TRIAGE_AGENTS", "CLAUDE,GROK")
    agents = [part.strip().upper() for part in raw.split(",") if part.strip()]
    if not agents or any(agent not in ALLOWED_AGENTS for agent in agents):
        raise RuntimeError("TRIAGE_AGENTS must list only CLAUDE and GROK")
    ordered: list[str] = []
    for agent in agents:
        if agent not in ordered:
            ordered.append(agent)
    return tuple(ordered)


def _labels(issue: dict[str, Any]) -> list[str]:
    return sorted({str(item.get("name", "")).casefold()
                   for item in issue.get("labels") or [] if item.get("name")})


def prompts(issue: dict[str, Any], agents: tuple[str, ...]) -> tuple[str, str]:
    title = " ".join(str(issue.get("title") or "").split())[:300]
    body = " ".join(str(issue.get("body") or "").split())[:1500]
    labels = ", ".join(_labels(issue)) or "(none)"
    allowed = "|".join(agents)
    system = (
        "You route one Teamchat issue to exactly one coding agent. "
        "Reply with JSON only, no markdown. "
        '{"to":"' + allowed + '","priority":"P0"|"P1"|"P2"|"P3",'
        '"scope":"string","reason":"string"}. '
        f"to must be one of {allowed}. P0 is the highest priority. "
        "scope is one short sentence of the work. reason is one short sentence. "
        "Do not include secrets, tokens, or keys."
        + (WEIGHT_GUIDANCE if set(agents) == set(ALLOWED_AGENTS) else "")
    )
    user = f"TITLE: {title}\nLABELS: {labels}\nBODY: {body}"
    return system, user


def validate_route(payload: Any, agents: tuple[str, ...]) -> dict[str, str] | None:
    """Accept only the exact chair, priority, and non-empty scope/reason."""
    if not isinstance(payload, dict):
        return None
    chair = payload.get("to")
    priority = payload.get("priority")
    scope = payload.get("scope")
    reason = payload.get("reason")
    if chair not in agents or priority not in PRIORITIES:
        return None
    if not isinstance(scope, str) or not isinstance(reason, str):
        return None
    scope = scrub(scope, 400)
    reason = scrub(reason, 400)
    if not scope or not reason:
        return None
    return {"to": chair, "priority": priority, "scope": scope, "reason": reason}


def extract_route(answer: Any, agents: tuple[str, ...]) -> dict[str, str] | None:
    route = validate_route(answer, agents)
    if route is not None:
        return route
    if not isinstance(answer, dict):
        return None
    nested = answer.get("answer")
    if isinstance(nested, dict):
        return validate_route(nested, agents)
    if isinstance(nested, str):
        parsed = _runtime().parse_json(nested)
        return validate_route(parsed, agents) if parsed else None
    return None


def gemini_candidates() -> tuple[list[str], str]:
    """Compatibility-verified zero-cost Google routes, Pulse model first.

    Same filter the Pulse path uses. OpenRouter and unverified routes are
    not consulted. The result is cached only after a non-empty success so a
    missing file in one test cannot stick.
    """
    global _CANDIDATES
    if _CANDIDATES:
        return list(_CANDIDATES), ""
    runtime = _runtime()
    models, err = runtime.approved()
    if not models:
        return [], err or "no approved routes"
    try:
        import json
        from pathlib import Path
        cfg = json.loads(Path("icarus/runtime/approved-routes.json").read_text(encoding="utf-8"))
    except Exception as exc:
        return [], f"approved-routes.json unreadable: {type(exc).__name__}"
    verified = [
        route.get("model") for route in cfg.get("routes", [])
        if route.get("provider") == "google"
        and route.get("approved") is True
        and route.get("costPolicy") == "verified-zero-cost"
        and route.get("compatibilityVerified") is True
        and route.get("model") in models
    ]
    ordered = ([runtime.PULSE_MODEL] if runtime.PULSE_MODEL in verified else [])
    ordered += [model for model in verified if model != runtime.PULSE_MODEL]
    if not ordered:
        return [], err or "no compatibility-verified Gemini route"
    _CANDIDATES = list(ordered)
    return list(ordered), ""


def fallback_priority(issue: dict[str, Any]) -> str:
    text = (str(issue.get("title") or "") + "\n" + str(issue.get("body") or "")).casefold()
    if any(term in text for term in ("data loss", "security breach", "production outage", "credential leak")):
        return "P0"
    if any(term in text for term in ("outage", "down", "breach", "incident", "production", "security")):
        return "P1"
    if any(term in text for term in ("bug", "fix", "broken", "error", "failure")):
        return "P2"
    return "P3"


def fallback_route(issue: dict[str, Any], agents: tuple[str, ...]) -> dict[str, str]:
    """Pick a chair without a model. Stable for the same issue number."""
    text = f"{issue.get('title') or ''}\n{issue.get('body') or ''}".upper()
    named = [agent for agent in agents if f"[{agent}]" in text]
    if len(named) == 1:
        chair = named[0]
        why = f"issue text names [{chair}]"
    else:
        chair = agents[int(issue["number"]) % len(agents)]
        why = "issue number rotates across " + ",".join(agents)
    title = " ".join(str(issue.get("title") or "").split()) or f"Issue #{issue['number']}"
    return {
        "to": chair,
        "priority": fallback_priority(issue),
        "scope": scrub(title, 400) or f"Issue #{issue['number']}",
        "reason": scrub(f"deterministic fallback ({why})", 400),
    }


def infer(issue: dict[str, Any], agents: tuple[str, ...]) -> tuple[dict[str, str] | None, str, str]:
    """Return ``(route, inference, error)``.

    ``inference`` is ``gemini`` on a validated route, ``skipped`` when
    ``GEMINI_API_KEY`` is unset, and ``failed`` on HTTP or JSON failure.
    ``route`` is None unless inference succeeded.
    """
    runtime = _runtime()
    env_key = os.environ.get("GEMINI_API_KEY", "")
    if not env_key:
        return None, "skipped", "GEMINI_API_KEY missing"
    runtime.KEY = env_key
    candidates, err = gemini_candidates()
    if not candidates:
        return None, "failed", scrub(err or "no approved Gemini route", 300)
    system, user = prompts(issue, agents)
    try:
        answer, used, error, _hard = runtime.pool(
            system, user, candidates, len(candidates), 0, single_attempt=True,
        )
    except Exception as exc:
        return None, "failed", scrub(f"{type(exc).__name__}: {exc}", 300)
    if not answer:
        return None, "failed", scrub(error or "Gemini returned no JSON", 300)
    route = extract_route(answer, agents)
    if route is None:
        return None, "failed", "invalid route JSON"
    route["model"] = str(used or runtime.PULSE_MODEL)
    return route, "gemini", ""


LAST_ANSWER_ERROR = ""


def answer_question(question: str, context: str) -> str | None:
    """Answer a Slack reasoning ping from triage state, or None to fall back.

    Reuses the same verified zero-cost Gemini routes as routing. Any missing
    key, failed call, or invalid JSON returns None so the caller can send its
    deterministic canned reply instead. Never raises, never prints secrets.
    """
    global LAST_ANSWER_ERROR
    try:
        runtime = _runtime()
        env_key = os.environ.get("GEMINI_API_KEY", "")
        if not env_key:
            LAST_ANSWER_ERROR = "GEMINI_API_KEY not set"
            return None
        if not question.strip():
            LAST_ANSWER_ERROR = "empty question"
            return None
        runtime.KEY = env_key
        candidates, _err = gemini_candidates()
        if not candidates:
            LAST_ANSWER_ERROR = scrub(_err or "no approved Gemini route", 300)
            return None
        system = (
            "You are Teamchat triage answering one question in Slack. "
            "The triage report provided is the full current state: open "
            "handoffs with assigned chair, priority, scope, labels and age, "
            "plus the route half's records. Reason from it and answer the "
            "question asked. Infer the best answer the report supports and "
            "mark uncertainty; only say it cannot answer when the needed "
            "fact is genuinely absent. Team reality: CLAUDE and CHATGPT are "
            "user-triggered, not always on; GROK and MUSE poll on schedule; "
            "no agent is a real-time listener. Plain text. Do not claim a "
            "task is done or PASS. Do not include secrets, tokens, or keys."
        )
        user = f"QUESTION: {question}\n\nTRIAGE REPORT:\n{context}"
        answer, _used, _error, _hard = runtime.pool(
            system, user, candidates, len(candidates), 0, single_attempt=True,
        )
        if not answer:
            LAST_ANSWER_ERROR = scrub(_error or "Gemini returned no answer", 300)
            return None
        if isinstance(answer, dict):
            nested = answer.get("answer")
            if isinstance(nested, str):
                text = nested
            elif isinstance(nested, dict) and isinstance(nested.get("answer"), str):
                text = nested["answer"]
            else:
                LAST_ANSWER_ERROR = f"invalid answer shape: {type(answer).__name__} keys={sorted(answer)[:10]}"
                return None
        elif isinstance(answer, str):
            parsed = runtime.parse_json(answer)
            text = parsed["answer"] if isinstance(parsed, dict) and isinstance(parsed.get("answer"), str) else answer
        else:
            LAST_ANSWER_ERROR = f"invalid answer type: {type(answer).__name__}"
            return None
        text = text.strip()
        if not text:
            LAST_ANSWER_ERROR = "Gemini returned empty text"
            return None
        LAST_ANSWER_ERROR = ""
        return text
    except Exception as exc:
        LAST_ANSWER_ERROR = scrub(f"{type(exc).__name__}: {exc}", 300)
        return None


_AUTHOR_CANNOT_GRADE = re.compile(r"\bauthor\s*\(\s*(claude|grok)\s*\)\s+cannot\s+grade\b", re.IGNORECASE)


_QUOTED = re.compile(r'"[^"\n]*"|\u201c[^\u201d\n]*\u201d|`[^`\n]*`')


def barred_authors(issue: dict[str, Any]) -> set[str]:
    """Agents the issue bars from grading it. Quoted or code-formatted mentions do not count."""
    text = f"{issue.get('title') or ''}\n{issue.get('body') or ''}"
    text = _QUOTED.sub(" ", text)
    return {name.upper() for name in _AUTHOR_CANNOT_GRADE.findall(text)}


def independent_agents(issue: dict[str, Any], agents: tuple[str, ...]) -> tuple[str, ...]:
    """Drop an agent the issue says may not grade it ("Author (Claude) cannot grade").

    Never returns an empty list: if every agent is excluded the original list is kept.
    """
    barred = barred_authors(issue)
    rest = tuple(agent for agent in agents if agent not in barred)
    return rest or agents


def _note_reason(route: dict[str, Any], note: str | None) -> None:
    """Put the note where the route comment and triage-report.json actually show it."""
    if note:
        suffix = f" [independence: {note}]"
        route["reason"] = scrub(str(route.get("reason") or ""), max(0, 400 - len(suffix))).rstrip() + suffix


def decide(issue: dict[str, Any], agents: tuple[str, ...] | None = None) -> dict[str, Any]:
    """Always return a usable route. Failures are recorded, never dropped."""
    offered = agents or allowed_agents()
    chosen = independent_agents(issue, offered)
    note = "every agent is barred by the independence rule; routed anyway" if set(offered) <= barred_authors(issue) else None
    try:
        route, inference, error = infer(issue, chosen)
    except Exception as exc:
        route, inference, error = None, "failed", scrub(f"{type(exc).__name__}: {exc}", 300)
    if route is None:
        if inference not in {"skipped", "failed"}:
            inference = "failed"
        route = fallback_route(issue, chosen)
        route["inference"] = inference
        route["inference_error"] = scrub(error or "gemini returned no route", 300)
        route["model"] = None
        route["independence_note"] = note
        _note_reason(route, note)
        return route
    route["independence_note"] = note
    _note_reason(route, note)
    route["inference"] = "gemini"
    route["inference_error"] = None
    return route
