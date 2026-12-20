#!/usr/bin/env python3
"""Strictly offline policy preflight evaluator & telemetry validator (Gap 1.2 + Gap 1.4).

Hard-Wall Invariants:
- ZERO outbound network packets, HTTP/HEAD probes, DNS lookups, or sockets.
  Enforced at startup via an active socket/DNS kill-switch (`install_offline_network_guard`).
- Evaluates local rule & Composio allowlists strictly offline and returns one of:
    ALLOW             (exit 0)
    HARD_WALL         (exit 2) - non-overridable even with an owner exception grant
    APPROVAL_REQUIRED (exit 3) - requires main-pinned scoped exception grant
- Rejects self-authorizing request/packet fields and wildcard exception targets.
- Emits JSONL telemetry strictly separating denied | granted_exception | rule_bug | allowed,
  never classifying owner overrides (granted_exception) as false positives.
"""

from __future__ import annotations

import argparse
import datetime
import fnmatch
import hashlib
import hmac
import json
import pathlib
import re
import socket
import sys
import uuid
from typing import Any


class OfflineNetworkViolationError(RuntimeError):
    """Raised if any code path attempts a socket or DNS operation during preflight."""


class TelemetrySecretLeakError(ValueError):
    """Raised if a telemetry record matches a secret/credential pattern before output."""


SECRET_LEAK_RE = re.compile(
    r"(AKIA[0-9A-Z]{16}|AIza[0-9A-Za-z_-]{35}|xox[baprs]-[0-9A-Za-z-]+|"
    r"gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|"
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----|"
    r"sk-[A-Za-z0-9_-]{20,}|Bearer\s+[A-Za-z0-9._-]{20,}|"
    r"eyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,})"
)


def serialize_telemetry_line(event: dict[str, Any]) -> str:
    """Validate telemetry schema and reject secret patterns before JSONL output (CRIT-S5-05)."""
    errs = validate_telemetry_event(event)
    if errs:
        raise ValueError(f"TELEMETRY_SCHEMA_VIOLATION: {errs}")
    line = json.dumps(event, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    if "\n" in line or "\r" in line:
        raise ValueError("MULTILINE_JSONL_VIOLATION")
    if SECRET_LEAK_RE.search(line):
        raise TelemetrySecretLeakError("SECRET_PATTERN_DETECTED_IN_TELEMETRY_EVENT")
    return line


_NETWORK_GUARD_INSTALLED = False


def install_offline_network_guard() -> None:
    """Disable all Python socket and DNS entry points to enforce zero-packet offline execution."""
    global _NETWORK_GUARD_INSTALLED
    if _NETWORK_GUARD_INSTALLED:
        return

    def _blocked(*_args: Any, **_kwargs: Any) -> Any:
        raise OfflineNetworkViolationError(
            "HARD_WALL: outbound network/socket/DNS calls are strictly forbidden during policy preflight"
        )

    for attr in (
        "socket",
        "create_connection",
        "create_server",
        "getaddrinfo",
        "gethostbyname",
        "gethostbyname_ex",
        "gethostbyaddr",
        "getfqdn",
        "socketpair",
        "fromfd",
    ):
        if hasattr(socket, attr):
            setattr(socket, attr, _blocked)

    _NETWORK_GUARD_INSTALLED = True


FORBIDDEN_SELF_AUTH_KEYS = frozenset({
    "approved",
    "granted",
    "auto_approve",
    "preapproved",
    "owner_approved",
    "bypass_approval",
    "override_hard_wall",
    "approval_token",
})
CANONICAL_FIELDS = ("task_id", "exact_target", "method", "max_calls", "expires_at")
TASK_ID_RE = re.compile(r"^[A-Za-z0-9_.:-]{3,128}$")
EVENT_ID_RE = re.compile(r"^[A-Za-z0-9_.:-]{8,128}$")
ISO_UTC_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$")
HEX64_RE = re.compile(r"^[0-9a-f]{64}$")
SCHEME_PREFIX_RE = re.compile(r"^([a-z][a-z0-9+.-]*)://(.+)$")
VALID_GATE_NAMES = frozenset({
    "diff_scope_gate",
    "isolated_verifier",
    "policy_preflight",
    "exception_approval",
    "risk_hmac_audit",
    "composio_exec_gate",
})

EXIT_ALLOW = 0
EXIT_ERROR = 1
EXIT_HARD_WALL = 2
EXIT_APPROVAL_REQUIRED = 3


def _unique_object_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    obj: dict[str, Any] = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError(f"DUPLICATE_JSON_KEY: {key}")
        obj[key] = value
    return obj


def _reject_constant(value: str) -> Any:
    raise ValueError(f"NON_FINITE_JSON_CONSTANT: {value}")


def parse_strict_json(raw: str) -> Any:
    return json.loads(raw, object_pairs_hook=_unique_object_pairs, parse_constant=_reject_constant)


def _match_segments(path_parts: list[str], pat_parts: list[str]) -> bool:
    if not pat_parts:
        return not path_parts
    head = pat_parts[0]
    if head == "**":
        return _match_segments(path_parts, pat_parts[1:]) or (
            bool(path_parts) and _match_segments(path_parts[1:], pat_parts)
        )
    if not path_parts:
        return False
    if fnmatch.fnmatchcase(path_parts[0], head):
        return _match_segments(path_parts[1:], pat_parts[1:])
    return False


def validate_exact_target(exact_target: Any) -> tuple[bool, str]:
    """Fail-closed target validator blocking wildcards, backslashes, traversal, and empty segments."""
    if not isinstance(exact_target, str) or not exact_target or exact_target != exact_target.strip():
        return False, "INVALID_TARGET_EMPTY_OR_WHITESPACE"
    if any(ch in exact_target for ch in ("*", "?", "\\", "\n", "\r", "\t", "\x00", " ")):
        return False, "INVALID_TARGET_WILDCARD_BACKSLASH_OR_CONTROL"
    lowered = exact_target.lower()
    if "%2e" in lowered or "%2f" in lowered or "%5c" in lowered:
        return False, "INVALID_TARGET_PERCENT_ENCODED_TRAVERSAL"
    m = SCHEME_PREFIX_RE.match(exact_target)
    if m:
        path_part = m.group(2)
    else:
        if "://" in exact_target or exact_target.startswith("/"):
            return False, "INVALID_TARGET_SCHEME_OR_ABSOLUTE_PATH"
        path_part = exact_target
    parts = path_part.split("/")
    if any(p in ("", ".", "..") for p in parts):
        return False, "INVALID_TARGET_DOT_OR_EMPTY_SEGMENT"
    return True, "OK"


def target_matches_pattern(target: str, pattern: str, *, case_insensitive: bool = True) -> bool:
    t = target.lower() if case_insensitive else target
    p = pattern.lower() if case_insensitive else pattern
    if "/" not in p and "**" not in p:
        return fnmatch.fnmatchcase(t, p)
    return _match_segments(t.split("/"), p.split("/"))


def target_matches_allowed_prefix(target: str, prefix: str) -> bool:
    """Segment-boundary-aware prefix matcher (prevents Teamchat-attacker or FILE.md.bak bypass)."""
    if prefix.endswith("/"):
        return target.startswith(prefix) and len(target) > len(prefix)
    return target == prefix or target.startswith(prefix + "/")


def parse_utc(ts: str) -> datetime.datetime:
    if not isinstance(ts, str) or not ISO_UTC_RE.match(ts):
        raise ValueError(f"INVALID_UTC_TIMESTAMP: {ts!r}")
    return datetime.datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=datetime.timezone.utc)


def canonical_request_and_hash(req: dict[str, Any]) -> tuple[dict[str, Any], str]:
    canonical = {
        "task_id": req["task_id"],
        "exact_target": req["exact_target"],
        "method": req["method"],
        "max_calls": req["max_calls"],
        "expires_at": req["expires_at"],
    }
    encoded = json.dumps(canonical, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    return canonical, hashlib.sha256(encoded).hexdigest()


def validate_telemetry_event(event: dict[str, Any]) -> list[str]:
    """Validate an event strictly against Gap 1.4 anti-confusion telemetry invariants."""
    errors: list[str] = []
    required = {
        "schema_version",
        "event_id",
        "timestamp_utc",
        "task_id",
        "gate_name",
        "decision",
        "outcome_category",
        "is_owner_override",
        "counts_as_false_positive",
        "toolkit",
        "method",
        "exact_target",
        "policy_rule_id",
        "reason_code",
        "exception_hash",
        "rule_bug_ref",
    }
    allowed_keys = required | {"offline_verified"}
    missing = sorted(required - set(event.keys()))
    extra = sorted(set(event.keys()) - allowed_keys)
    if missing:
        errors.append(f"MISSING_KEYS: {missing}")
    if extra:
        errors.append(f"EXTRA_KEYS: {extra}")
    if errors:
        return errors

    if event["schema_version"] != "1.0.0":
        errors.append("INVALID_SCHEMA_VERSION")
    if not isinstance(event["event_id"], str) or not EVENT_ID_RE.match(event["event_id"]):
        errors.append("INVALID_EVENT_ID")
    if not isinstance(event["timestamp_utc"], str) or not ISO_UTC_RE.match(event["timestamp_utc"]):
        errors.append("INVALID_TIMESTAMP_UTC")
    if not isinstance(event["task_id"], str) or not TASK_ID_RE.match(event["task_id"]):
        errors.append("INVALID_TASK_ID")
    if event["gate_name"] not in VALID_GATE_NAMES:
        errors.append("INVALID_GATE_NAME")
    if event["decision"] not in ("ALLOW", "APPROVAL_REQUIRED", "HARD_WALL"):
        errors.append("INVALID_DECISION")
    cat = event["outcome_category"]
    if cat not in ("denied", "granted_exception", "rule_bug", "allowed"):
        errors.append("INVALID_OUTCOME_CATEGORY")

    is_override = event["is_owner_override"]
    is_fp = event["counts_as_false_positive"]
    if type(is_override) is not bool or type(is_fp) is not bool:
        errors.append("BOOLEAN_FLAGS_REQUIRED")
        return errors

    # Core Gap 1.4 invariants: owner overrides MUST NEVER count as false positives or rule_bug
    if is_override and is_fp:
        errors.append("METRIC_CONFLATION_VIOLATION: owner override cannot count as false positive")
    if is_override and cat != "granted_exception":
        errors.append("METRIC_CONFLATION_VIOLATION: is_owner_override requires outcome_category == granted_exception")

    if cat == "granted_exception":
        if event["decision"] != "ALLOW":
            errors.append("GRANTED_EXCEPTION_REQUIRES_ALLOW_DECISION")
        if not is_override or is_fp:
            errors.append("GRANTED_EXCEPTION_FLAG_MISMATCH")
        eh = event["exception_hash"]
        if not isinstance(eh, str) or not HEX64_RE.match(eh):
            errors.append("GRANTED_EXCEPTION_REQUIRES_VALID_SHA256")
        if event["rule_bug_ref"] is not None:
            errors.append("GRANTED_EXCEPTION_CANNOT_HAVE_RULE_BUG_REF")
    elif cat == "denied":
        if event["decision"] not in ("APPROVAL_REQUIRED", "HARD_WALL"):
            errors.append("DENIED_REQUIRES_BLOCKING_DECISION")
        if is_override or is_fp or event["rule_bug_ref"] is not None:
            errors.append("DENIED_FLAG_MISMATCH")
    elif cat == "rule_bug":
        if is_override or not is_fp:
            errors.append("RULE_BUG_FLAG_MISMATCH")
        ref = event["rule_bug_ref"]
        if not isinstance(ref, str) or len(ref) < 3:
            errors.append("RULE_BUG_REQUIRES_REF")
        if event["exception_hash"] is not None:
            errors.append("RULE_BUG_CANNOT_HAVE_EXCEPTION_HASH")
    elif cat == "allowed":
        if event["decision"] != "ALLOW" or is_override or is_fp:
            errors.append("ALLOWED_FLAG_MISMATCH")
        if event["exception_hash"] is not None or event["rule_bug_ref"] is not None:
            errors.append("ALLOWED_CANNOT_HAVE_EXCEPTION_OR_BUG_REF")

    if event["decision"] == "HARD_WALL":
        if cat != "denied" or is_override or is_fp or event["exception_hash"] is not None:
            errors.append("HARD_WALL_CANNOT_BE_OVERRIDDEN")

    return errors


def _make_telemetry_event(
    *,
    now_utc: datetime.datetime,
    task_id: str,
    decision: str,
    outcome_category: str,
    is_owner_override: bool,
    counts_as_false_positive: bool,
    toolkit: str,
    method: str,
    exact_target: str,
    policy_rule_id: str,
    reason_code: str,
    exception_hash: str | None = None,
    rule_bug_ref: str | None = None,
) -> dict[str, Any]:
    event = {
        "schema_version": "1.0.0",
        "event_id": f"evt-{uuid.uuid4().hex[:16]}",
        "timestamp_utc": now_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "task_id": task_id if TASK_ID_RE.match(task_id or "") else "INVALID-TASK-ID",
        "gate_name": "policy_preflight",
        "decision": decision,
        "outcome_category": outcome_category,
        "is_owner_override": is_owner_override,
        "counts_as_false_positive": counts_as_false_positive,
        "toolkit": toolkit or "unknown",
        "method": method or "unknown",
        "exact_target": exact_target or "unknown",
        "policy_rule_id": policy_rule_id,
        "reason_code": reason_code,
        "exception_hash": exception_hash,
        "rule_bug_ref": rule_bug_ref,
        "offline_verified": _NETWORK_GUARD_INSTALLED,
    }
    schema_errs = validate_telemetry_event(event)
    if schema_errs:
        raise RuntimeError(f"INTERNAL_TELEMETRY_SCHEMA_ERROR: {schema_errs}")
    return event


def evaluate_preflight(
    *,
    policy: dict[str, Any],
    request: dict[str, Any],
    grant: dict[str, Any] | None = None,
    now_utc: datetime.datetime | None = None,
) -> dict[str, Any]:
    """Evaluate a local action request strictly offline -> ALLOW | APPROVAL_REQUIRED | HARD_WALL."""
    if now_utc is None:
        now_utc = datetime.datetime.now(datetime.timezone.utc)

    if not isinstance(request, dict):
        raise ValueError("REQUEST_MUST_BE_JSON_OBJECT")

    task_id = str(request.get("task_id", ""))
    toolkit = str(request.get("toolkit", "")).strip()
    method = str(request.get("method", "")).strip()
    exact_target = str(request.get("exact_target", "")).strip()

    if not toolkit and "." in method:
        toolkit = method.split(".", 1)[0]

    def _finish(
        decision: str,
        outcome_category: str,
        is_owner_override: bool,
        policy_rule_id: str,
        reason_code: str,
        *,
        exception_hash: str | None = None,
        canonical_req: dict[str, Any] | None = None,
        canonical_sha256: str | None = None,
        approval_command: str | None = None,
    ) -> dict[str, Any]:
        telem = _make_telemetry_event(
            now_utc=now_utc,
            task_id=task_id,
            decision=decision,
            outcome_category=outcome_category,
            is_owner_override=is_owner_override,
            counts_as_false_positive=False,
            toolkit=toolkit,
            method=method,
            exact_target=exact_target,
            policy_rule_id=policy_rule_id,
            reason_code=reason_code,
            exception_hash=exception_hash,
        )
        res: dict[str, Any] = {
            "decision": decision,
            "outcome_category": outcome_category,
            "policy_rule_id": policy_rule_id,
            "reason_code": reason_code,
            "offline_network_guard_active": _NETWORK_GUARD_INSTALLED,
            "telemetry_event": telem,
        }
        if canonical_req is not None and approval_command is not None:
            res["non_authorizing_request_only"] = True
            res["canonical_request"] = canonical_req
            res["canonical_sha256"] = canonical_sha256
            res["approval_command"] = approval_command
        return res

    # 1. Self-authorizing request/packet fields -> immediate HARD_WALL
    bad_keys = sorted(FORBIDDEN_SELF_AUTH_KEYS.intersection(request.keys()))
    if bad_keys:
        return _finish("HARD_WALL", "denied", False, "hard_wall_anti_self_auth", f"SELF_AUTHORIZING_FIELDS:{','.join(bad_keys)}")
    if "non_authorizing_request_only" in request and request["non_authorizing_request_only"] is not True:
        return _finish("HARD_WALL", "denied", False, "hard_wall_anti_self_auth", "NON_AUTHORIZING_REQUEST_ONLY_MUST_BE_TRUE")

    # 2. Structural field validation (fail closed -> HARD_WALL on control chars/wildcards/backslashes/traversal)
    if not TASK_ID_RE.match(task_id):
        return _finish("HARD_WALL", "denied", False, "hard_wall_input_validation", "INVALID_TASK_ID")
    if not method or any(ch in method for ch in ("*", "?", "\\", " ", "\n", "\r", "\t", "\x00")):
        return _finish("HARD_WALL", "denied", False, "hard_wall_input_validation", "INVALID_METHOD_OR_WILDCARD")

    # Reject explicit toolkit mismatch against method namespace (CRIT-S3-02)
    raw_toolkit = str(request.get("toolkit", "")).strip()
    if raw_toolkit and "." in method:
        method_ns = method.split(".", 1)[0]
        if raw_toolkit != method_ns:
            return _finish(
                "HARD_WALL",
                "denied",
                False,
                "hard_wall_toolkit_mismatch",
                f"TOOLKIT_METHOD_MISMATCH:{raw_toolkit}!={method_ns}",
            )

    target_ok, target_reason = validate_exact_target(request.get("exact_target"))
    if not target_ok:
        return _finish("HARD_WALL", "denied", False, "hard_wall_input_validation", target_reason)

    # 3. HARD_WALL supremacy checks (checked BEFORE allowlists and BEFORE any owner exception grant)
    # Case-insensitive method matching prevents mixed-case bypasses (CRIT-S5-04).
    method_lower = method.lower()
    toolkit_lower = toolkit.lower()

    global_hw_lower = {
        m.lower() for m in policy.get("hard_wall_methods", []) if isinstance(m, str)
    }
    if method_lower in global_hw_lower:
        return _finish("HARD_WALL", "denied", False, "hard_wall_global_method", f"HARD_WALL_METHOD:{method}")

    toolkits_cfg = policy.get("toolkits") or {}
    # Scan ALL toolkits' hard_wall_methods unconditionally & case-insensitively (CRIT-S3-02, CRIT-S5-04)
    for tk_name, cfg in toolkits_cfg.items():
        if isinstance(cfg, dict):
            tk_hw_lower = {
                m.lower() for m in cfg.get("hard_wall_methods", []) if isinstance(m, str)
            }
            if method_lower in tk_hw_lower:
                return _finish("HARD_WALL", "denied", False, f"hard_wall_{tk_name}_method", f"HARD_WALL_METHOD:{method}")

    tk_cfg = toolkits_cfg.get(toolkit)
    tk_key = toolkit
    if tk_cfg is None:
        for k, v in toolkits_cfg.items():
            if isinstance(k, str) and k.lower() == toolkit_lower:
                tk_cfg = v
                tk_key = k
                break

    # Enforce INACTIVE_DENIED toolkits as non-overridable HARD_WALL (CRIT-S5-01)
    if isinstance(tk_cfg, dict) and tk_cfg.get("blast_radius") == "INACTIVE_DENIED":
        return _finish(
            "HARD_WALL",
            "denied",
            False,
            f"hard_wall_inactive_toolkit_{tk_key}",
            f"INACTIVE_TOOLKIT_DENIED:{tk_key}",
        )

    for pat in policy.get("hard_wall_target_patterns", []):
        if target_matches_pattern(exact_target, pat, case_insensitive=True):
            return _finish("HARD_WALL", "denied", False, "hard_wall_target_pattern", f"HARD_WALL_TARGET:{pat}")

    # 4. Normal local allowlist check (ALLOW) with strict segment-boundary prefix matching (CRIT-S3-04)
    if isinstance(tk_cfg, dict) and method in tk_cfg.get("allow_methods", []):
        prefixes = tk_cfg.get("allowed_target_prefixes", [])
        if not prefixes or any(target_matches_allowed_prefix(exact_target, pfx) for pfx in prefixes):
            return _finish("ALLOW", "allowed", False, f"allowlist_{toolkit}", "ALLOWLIST_MATCH")

    # 5. Scoped exception grant check (owner-approved grant -> ALLOW + granted_exception, NEVER false positive)
    max_calls = request.get("max_calls", 1)
    expires_at = request.get("expires_at")
    canonical_req: dict[str, Any] | None = None
    req_hash: str | None = None
    if type(max_calls) is int and 1 <= max_calls <= int(policy.get("max_exception_calls", 100)) and isinstance(expires_at, str) and ISO_UTC_RE.match(expires_at):
        canonical_req, req_hash = canonical_request_and_hash({
            "task_id": task_id,
            "exact_target": exact_target,
            "method": method,
            "max_calls": max_calls,
            "expires_at": expires_at,
        })

    if grant is not None:
        if not isinstance(grant, dict):
            return _finish("APPROVAL_REQUIRED", "denied", False, "grant_validation", "INVALID_GRANT_OBJECT")
        owner_login = policy.get("owner")
        owner_id = policy.get("owner_github_id")
        g_sha = grant.get("request_sha256", "")
        g_calls_used = grant.get("calls_used", 0)
        g_canon = grant.get("canonical_request") if isinstance(grant.get("canonical_request"), dict) else {}
        g_max_calls = g_canon.get("max_calls")
        g_exp = g_canon.get("expires_at")

        grant_ok = (
            req_hash is not None
            and isinstance(g_sha, str)
            and HEX64_RE.match(g_sha) is not None
            and hmac.compare_digest(g_sha, req_hash)
            and grant.get("approved_by_login") == owner_login
            and type(grant.get("approved_by_id")) is int
            and grant.get("approved_by_id") == owner_id
            and type(g_max_calls) is int
            and 1 <= g_max_calls <= int(policy.get("max_exception_calls", 100))
            and type(g_calls_used) is int
            and 0 <= g_calls_used < g_max_calls
            and isinstance(g_exp, str)
            and ISO_UTC_RE.match(g_exp) is not None
        )
        if grant_ok:
            exp_dt = parse_utc(g_exp)
            ttl = (exp_dt - now_utc).total_seconds()
            if 0 < ttl <= int(policy.get("max_exception_ttl_seconds", 86400)):
                return _finish(
                    "ALLOW",
                    "granted_exception",
                    True,
                    "scoped_exception_grant",
                    "VALID_OWNER_SCOPED_EXCEPTION",
                    exception_hash=req_hash,
                )
            return _finish(
                "APPROVAL_REQUIRED",
                "denied",
                False,
                "grant_validation",
                "EXCEPTION_GRANT_EXPIRED_OR_TTL_INVALID",
                exception_hash=None,
                canonical_req=canonical_req,
                canonical_sha256=req_hash,
                approval_command=f"/approve-exception {req_hash}" if req_hash else None,
            )
        return _finish(
            "APPROVAL_REQUIRED",
            "denied",
            False,
            "grant_validation",
            "EXCEPTION_GRANT_MISMATCH_OR_EXHAUSTED",
            exception_hash=None,
            canonical_req=canonical_req,
            canonical_sha256=req_hash,
            approval_command=f"/approve-exception {req_hash}" if req_hash else None,
        )

    # 6. Default fail-closed -> APPROVAL_REQUIRED (with non-authorizing canonical hash proposal)
    rule_id = f"approval_required_{toolkit}" if isinstance(tk_cfg, dict) else "default_unknown_toolkit"
    reason = "APPROVAL_REQUIRED_ACTION" if isinstance(tk_cfg, dict) else "UNKNOWN_TOOLKIT_OR_ACTION"
    return _finish(
        "APPROVAL_REQUIRED",
        "denied",
        False,
        rule_id,
        reason,
        exception_hash=None,
        canonical_req=canonical_req,
        canonical_sha256=req_hash,
        approval_command=f"/approve-exception {req_hash}" if req_hash else None,
    )


def run_self_test(policy_path: pathlib.Path) -> int:
    """Run deterministic offline self-tests proving zero sockets + all decision & telemetry invariants."""
    install_offline_network_guard()
    policy = parse_strict_json(policy_path.read_text(encoding="utf-8"))
    now = datetime.datetime(2026, 12, 19, 22, 0, 0, tzinfo=datetime.timezone.utc)
    valid_exp = "2026-12-20T10:00:00Z"
    expired_exp = "2026-12-19T21:00:00Z"

    # 1. Prove outbound socket & DNS calls are blocked at runtime
    for fn, args in (
        (socket.socket, ()),
        (socket.getaddrinfo, ("example.com", 443)),
        (socket.create_connection, (("1.1.1.1", 443), 1)),
    ):
        try:
            fn(*args)
            raise AssertionError(f"Network guard failed to block {fn}")
        except OfflineNetworkViolationError:
            pass

    # 2. ALLOW on allowlisted Buffer read
    r_allow = evaluate_preflight(
        policy=policy,
        request={
            "task_id": "HARDEN-GH-COMP-20261219-01",
            "toolkit": "buffer",
            "method": "buffer.queue.list",
            "exact_target": "buffer://queue/main",
        },
        now_utc=now,
    )
    assert r_allow["decision"] == "ALLOW" and r_allow["outcome_category"] == "allowed"

    # 3. APPROVAL_REQUIRED on Buffer publish without grant
    pub_req = {
        "task_id": "HARDEN-GH-COMP-20261219-01",
        "toolkit": "buffer",
        "method": "buffer.post.publish",
        "exact_target": "buffer://queue/post-42",
        "max_calls": 1,
        "expires_at": valid_exp,
        "non_authorizing_request_only": True,
    }
    r_req = evaluate_preflight(policy=policy, request=pub_req, now_utc=now)
    assert r_req["decision"] == "APPROVAL_REQUIRED" and r_req["outcome_category"] == "denied"
    assert r_req["approval_command"].startswith("/approve-exception ")
    _, pub_hash = canonical_request_and_hash(pub_req)

    # 4. Valid owner scoped grant -> ALLOW + granted_exception (counts_as_false_positive == False!)
    valid_grant = {
        "grant_id": "exc-test-001",
        "request_sha256": pub_hash,
        "canonical_request": {k: pub_req[k] for k in CANONICAL_FIELDS},
        "approved_by_login": "the1mburke-blip",
        "approved_by_id": 324897963,
        "calls_used": 0,
    }
    r_granted = evaluate_preflight(policy=policy, request=pub_req, grant=valid_grant, now_utc=now)
    assert r_granted["decision"] == "ALLOW"
    assert r_granted["outcome_category"] == "granted_exception"
    assert r_granted["telemetry_event"]["is_owner_override"] is True
    assert r_granted["telemetry_event"]["counts_as_false_positive"] is False

    # 5. Expired grant rejected
    exp_req = dict(pub_req, expires_at=expired_exp)
    _, exp_hash = canonical_request_and_hash(exp_req)
    exp_grant = dict(valid_grant, request_sha256=exp_hash, canonical_request={k: exp_req[k] for k in CANONICAL_FIELDS})
    r_exp = evaluate_preflight(policy=policy, request=exp_req, grant=exp_grant, now_utc=now)
    assert r_exp["decision"] == "APPROVAL_REQUIRED" and "EXPIRED" in r_exp["reason_code"]

    # 6. Exhausted call budget rejected
    used_grant = dict(valid_grant, calls_used=1)
    r_used = evaluate_preflight(policy=policy, request=pub_req, grant=used_grant, now_utc=now)
    assert r_used["decision"] == "APPROVAL_REQUIRED"

    # 7. HARD_WALL cannot be overridden even with a matching owner grant!
    hw_req = {
        "task_id": "HARDEN-GH-COMP-20261219-01",
        "toolkit": "github",
        "method": "github.pull_request.merge",
        "exact_target": "the1mburke-blip/Teamchat/pull/547",
        "max_calls": 1,
        "expires_at": valid_exp,
    }
    _, hw_hash = canonical_request_and_hash(hw_req)
    hw_grant = dict(valid_grant, request_sha256=hw_hash, canonical_request={k: hw_req[k] for k in CANONICAL_FIELDS})
    r_hw = evaluate_preflight(policy=policy, request=hw_req, grant=hw_grant, now_utc=now)
    assert r_hw["decision"] == "HARD_WALL" and r_hw["outcome_category"] == "denied"

    # 8. Self-authorizing request field rejected as HARD_WALL
    r_self = evaluate_preflight(policy=policy, request=dict(pub_req, approved=True), now_utc=now)
    assert r_self["decision"] == "HARD_WALL" and "SELF_AUTHORIZING" in r_self["reason_code"]

    # 9. Protected target & normalization/traversal bypass regressions (CRIT-S3-01) -> HARD_WALL
    for bad_target in (
        ".github/CODEOWNERS",
        "app/.env.local",
        "https://aistudio.google.com/app",
        "docs/..\\..\\.env",
        "docs/..\\.github\\CODEOWNERS",
        "dsh/../.github/CODEOWNERS",
        "./.github/CODEOWNERS",
        ".github\\CODEOWNERS",
        ".github//CODEOWNERS",
        ".GITHUB/CODEOWNERS",
        "hooks\\pre-commit",
        "docs/%2e%2e/.env",
    ):
        for test_method in ("local_repo.file.read", "local_repo.file.write"):
            r_t = evaluate_preflight(
                policy=policy,
                request={
                    "task_id": "HARDEN-GH-COMP-20261219-01",
                    "toolkit": "local_repo",
                    "method": test_method,
                    "exact_target": bad_target,
                },
                now_utc=now,
            )
            assert r_t["decision"] == "HARD_WALL", f"Expected HARD_WALL for {test_method} on {bad_target}, got {r_t}"

    # 10. Toolkit-mismatch HARD_WALL bypass regressions (CRIT-S3-02) -> HARD_WALL even with matching grant
    for spoof_method in (
        "googledrive.file.delete_permanent",
        "local_repo.git.merge_main",
        "local_repo.git.force_push_main",
    ):
        sp_req = {
            "task_id": "HARDEN-GH-COMP-20261219-01",
            "toolkit": "buffer",
            "method": spoof_method,
            "exact_target": "buffer://queue/item-1",
            "max_calls": 1,
            "expires_at": valid_exp,
        }
        _, sp_hash = canonical_request_and_hash(sp_req)
        sp_grant = dict(valid_grant, request_sha256=sp_hash, canonical_request={k: sp_req[k] for k in CANONICAL_FIELDS})
        r_sp = evaluate_preflight(policy=policy, request=sp_req, grant=sp_grant, now_utc=now)
        assert r_sp["decision"] == "HARD_WALL", f"Expected HARD_WALL for spoofed toolkit on {spoof_method}, got {r_sp}"

    # 11. Allowlist prefix-boundary bypass regressions (CRIT-S3-04) -> NOT ALLOW
    r_pfx1 = evaluate_preflight(
        policy=policy,
        request={
            "task_id": "HARDEN-GH-COMP-20261219-01",
            "toolkit": "github",
            "method": "github.repo.read",
            "exact_target": "the1mburke-blip/Teamchat-attacker",
        },
        now_utc=now,
    )
    assert r_pfx1["decision"] == "APPROVAL_REQUIRED", f"Prefix boundary bypass on github: {r_pfx1}"
    r_pfx2 = evaluate_preflight(
        policy=policy,
        request={
            "task_id": "HARDEN-GH-COMP-20261219-01",
            "toolkit": "local_repo",
            "method": "local_repo.file.read",
            "exact_target": "TRAINING_MATRIX.md.bak",
        },
        now_utc=now,
    )
    assert r_pfx2["decision"] == "APPROVAL_REQUIRED", f"Prefix boundary bypass on local_repo: {r_pfx2}"

    # 12. Telemetry anti-confusion schema rejects owner override marked as false positive & invalid gate_name
    bad_event = dict(r_granted["telemetry_event"], counts_as_false_positive=True)
    assert validate_telemetry_event(bad_event), "Must reject owner override marked as false positive"
    bad_gate = dict(r_granted["telemetry_event"], gate_name="rogue_gate")
    assert validate_telemetry_event(bad_gate), "Must reject unknown gate_name"

    # 13. Valid rule_bug telemetry event accepted (only non-override with rule_bug_ref)
    bug_event = _make_telemetry_event(
        now_utc=now,
        task_id="HARDEN-GH-COMP-20261219-01",
        decision="APPROVAL_REQUIRED",
        outcome_category="rule_bug",
        is_owner_override=False,
        counts_as_false_positive=True,
        toolkit="buffer",
        method="buffer.queue.list",
        exact_target="buffer://queue/main",
        policy_rule_id="allowlist_buffer",
        reason_code="PREFIX_TYPO_FIXED",
        rule_bug_ref="BUG-2026-001",
    )
    assert validate_telemetry_event(bug_event) == []

    # 14. Case-variant HARD_WALL bypass regressions (CRIT-S5-04) -> HARD_WALL even with valid grant
    for cv_tk, cv_method in (("github", "github.REPO.delete"), ("GITHUB", "GITHUB.repo.delete")):
        cv_req = {
            "task_id": "HARDEN-GH-COMP-20261219-01",
            "toolkit": cv_tk,
            "method": cv_method,
            "exact_target": "the1mburke-blip/Teamchat",
            "max_calls": 1,
            "expires_at": valid_exp,
        }
        _, cv_hash = canonical_request_and_hash(cv_req)
        cv_grant = dict(valid_grant, request_sha256=cv_hash, canonical_request={k: cv_req[k] for k in CANONICAL_FIELDS})
        r_cv = evaluate_preflight(policy=policy, request=cv_req, grant=cv_grant, now_utc=now)
        assert r_cv["decision"] == "HARD_WALL", f"Case-variant HARD_WALL bypass for {cv_tk}/{cv_method}: {r_cv}"

    # 15. INACTIVE_DENIED toolkit enforcement (CRIT-S5-01) -> non-overridable HARD_WALL even with valid grant
    inactive_tks = [
        k for k, v in (policy.get("toolkits") or {}).items()
        if isinstance(v, dict) and v.get("blast_radius") == "INACTIVE_DENIED"
    ]
    if inactive_tks:
        for inact_tk in inactive_tks[:3]:
            inact_req = {
                "task_id": "HARDEN-GH-COMP-20261219-01",
                "toolkit": inact_tk,
                "method": f"{inact_tk}.orders.list",
                "exact_target": f"{inact_tk.replace('_', '-')}://resource/1",
                "max_calls": 1,
                "expires_at": valid_exp,
            }
            _, inact_hash = canonical_request_and_hash(inact_req)
            inact_grant = dict(
                valid_grant,
                request_sha256=inact_hash,
                canonical_request={k: inact_req[k] for k in CANONICAL_FIELDS},
            )
            r_inact = evaluate_preflight(policy=policy, request=inact_req, grant=inact_grant, now_utc=now)
            assert r_inact["decision"] == "HARD_WALL", f"Inactive toolkit bypass for {inact_tk}: {r_inact}"
            assert r_inact["telemetry_event"]["reason_code"] == f"INACTIVE_TOOLKIT_DENIED:{inact_tk}", (
                f"Expected INACTIVE_TOOLKIT_DENIED:{inact_tk}, got {r_inact['telemetry_event']['reason_code']}"
            )

    # 16. Telemetry secret-leak guard rejects PATs, sk-proj keys, PKCS#8 PEM, and JWTs (CRIT-S5-05)
    for bad_secret in (
        "github_pat_11ABCDEFGH0123456789_abcdefghijklmnop",
        "sk-proj-abcdefghijklmnopqrstuvwxyz123456",
        "-----BEGIN PRIVATE KEY-----MIIEvQIBADANBgkqhkiG9w0BAQE",
        "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abcdef0123456789",
    ):
        leak_ev = dict(r_allow["telemetry_event"], exact_target=bad_secret)
        try:
            serialize_telemetry_line(leak_ev)
            raise AssertionError(f"Telemetry secret-leak guard missed pattern: {bad_secret[:20]}")
        except TelemetrySecretLeakError:
            pass

    print(json.dumps({
        "self_test": "PASS",
        "tests_passed": 16,
        "offline_network_guard_active": _NETWORK_GUARD_INSTALLED,
        "decisions_verified": ["ALLOW", "APPROVAL_REQUIRED", "HARD_WALL"],
        "telemetry_categories_verified": ["allowed", "denied", "granted_exception", "rule_bug"],
    }, indent=2))
    return EXIT_ALLOW


def main(argv: list[str] | None = None) -> int:
    install_offline_network_guard()
    parser = argparse.ArgumentParser(description="Strictly offline policy preflight evaluator (zero network).")
    parser.add_argument(
        "--policy",
        default="policies/composio-exec/baseline_policy.json",
        help="Path to local policy JSON file",
    )
    parser.add_argument("--request", help="Path to action request JSON file")
    parser.add_argument("--grant", help="Optional path to owner-approved scoped exception grant JSON file")
    parser.add_argument("--telemetry-out", help="Optional JSONL file path to append telemetry event")
    parser.add_argument("--self-test", action="store_true", help="Run built-in deterministic offline self-test suite")
    args = parser.parse_args(argv)

    policy_path = pathlib.Path(args.policy)
    if args.self_test:
        return run_self_test(policy_path)

    if not args.request:
        parser.error("--request is required unless --self-test is set")

    policy = parse_strict_json(policy_path.read_text(encoding="utf-8"))
    request = parse_strict_json(pathlib.Path(args.request).read_text(encoding="utf-8"))
    grant = parse_strict_json(pathlib.Path(args.grant).read_text(encoding="utf-8")) if args.grant else None

    result = evaluate_preflight(policy=policy, request=request, grant=grant)
    print(json.dumps(result, indent=2))

    if args.telemetry_out:
        line = serialize_telemetry_line(result["telemetry_event"])
        out_p = pathlib.Path(args.telemetry_out)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        with out_p.open("a", encoding="utf-8", newline="\n") as fh:
            fh.write(line + "\n")

    dec = result["decision"]
    if dec == "ALLOW":
        return EXIT_ALLOW
    if dec == "HARD_WALL":
        return EXIT_HARD_WALL
    return EXIT_APPROVAL_REQUIRED


if __name__ == "__main__":
    sys.exit(main())
