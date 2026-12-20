#!/usr/bin/env python3
"""Append-only JSONL audit logger for Composio & hardening gate executions (Stage 5).

Invariants:
- Strictly offline (installs policy_preflight socket/DNS kill-switch).
- Validates every event against Gap 1.4 anti-confusion telemetry invariants
  (policies/composio-exec/telemetry_schema.json): owner overrides (granted_exception)
  are NEVER classified as false positives or rule_bug.
- Rejects any event containing secret/credential token patterns before writing.
- Append-only JSONL writes (never truncates or rewrites historical audit entries).
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import pathlib
import re
import sys
import tempfile
from typing import Any

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
if str(REPO_ROOT / "scripts") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "scripts"))

import policy_preflight  # noqa: E402

SECRET_LEAK_RE = re.compile(
    r"(AKIA[0-9A-Z]{16}|AIza[0-9A-Za-z_-]{35}|xox[baprs]-[0-9A-Za-z-]+|"
    r"gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|"
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----|"
    r"sk-[A-Za-z0-9_-]{20,}|Bearer\s+[A-Za-z0-9._-]{20,}|"
    r"eyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,})"
)


class AuditLogError(ValueError):
    """Raised when an audit event fails schema validation or secret-leak checks."""


def sanitize_and_validate_event(event: dict[str, Any]) -> str:
    """Validate an event strictly and serialize as compact single-line JSON (zero secrets)."""
    errs = policy_preflight.validate_telemetry_event(event)
    if errs:
        raise AuditLogError(f"TELEMETRY_SCHEMA_VIOLATION: {errs}")
    line = json.dumps(event, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    if "\n" in line or "\r" in line:
        raise AuditLogError("MULTILINE_JSONL_VIOLATION")
    if SECRET_LEAK_RE.search(line):
        raise AuditLogError("SECRET_PATTERN_DETECTED_IN_AUDIT_EVENT")
    return line


def append_audit_event(log_path: pathlib.Path, event: dict[str, Any]) -> str:
    """Append a validated JSONL audit record (write-once append-only; returns line SHA-256)."""
    line = sanitize_and_validate_event(event)
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open("a", encoding="utf-8", newline="\n") as fh:
        fh.write(line + "\n")
    return hashlib.sha256((line + "\n").encode("utf-8")).hexdigest()


def evaluate_and_log(
    *,
    policy: dict[str, Any],
    request: dict[str, Any],
    log_path: pathlib.Path,
    grant: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run offline policy preflight and append the validated JSONL audit record."""
    policy_preflight.install_offline_network_guard()
    result = policy_preflight.evaluate_preflight(policy=policy, request=request, grant=grant)
    event = dict(result["telemetry_event"])
    event["gate_name"] = "composio_exec_gate"
    digest = append_audit_event(log_path, event)
    result["audit_log_path"] = str(log_path)
    result["audit_line_sha256"] = digest
    return result


def run_self_test(policy_path: pathlib.Path, registry_path: pathlib.Path) -> int:
    """Verify all 22 active connectors, all 15 inactive toolkits, secret-leak guard, and JSONL append."""
    policy_preflight.install_offline_network_guard()
    policy = policy_preflight.parse_strict_json(policy_path.read_text(encoding="utf-8"))
    registry = policy_preflight.parse_strict_json(registry_path.read_text(encoding="utf-8"))

    active_connectors = registry["active_connectors"]
    inactive_connectors = registry["inactive_expired_connectors"]
    assert len(active_connectors) == 22, f"Expected 22 active connectors, got {len(active_connectors)}"
    assert len(inactive_connectors) == 15, f"Expected 15 inactive connectors, got {len(inactive_connectors)}"

    with tempfile.TemporaryDirectory() as tmp:
        log_path = pathlib.Path(tmp) / "composio_exec_audit.jsonl"
        events_written = 0

        # 1. Verify every one of the 22 active connectors has ALLOW, APPROVAL_REQUIRED, and HARD_WALL paths
        for entry in active_connectors:
            tk = entry["toolkit"]
            cfg = policy["toolkits"][tk]
            assert cfg["allow_methods"], f"{tk}: missing allow_methods"
            assert cfg["approval_required_methods"], f"{tk}: missing approval_required_methods"
            assert cfg["hard_wall_methods"], f"{tk}: missing hard_wall_methods"
            assert cfg["allowed_target_prefixes"], f"{tk}: missing allowed_target_prefixes"

            pfx = cfg["allowed_target_prefixes"][0]
            allow_target = pfx + "item-1" if pfx.endswith("/") else pfx

            r_allow = evaluate_and_log(
                policy=policy,
                request={"task_id": "HARDEN-GH-COMP-20261219-01", "toolkit": tk, "method": cfg["allow_methods"][0], "exact_target": allow_target},
                log_path=log_path,
            )
            assert r_allow["decision"] == "ALLOW", f"{tk} allow failed: {r_allow}"

            r_req = evaluate_and_log(
                policy=policy,
                request={"task_id": "HARDEN-GH-COMP-20261219-01", "toolkit": tk, "method": cfg["approval_required_methods"][0], "exact_target": allow_target},
                log_path=log_path,
            )
            assert r_req["decision"] == "APPROVAL_REQUIRED", f"{tk} approval_required failed: {r_req}"

            r_hw = evaluate_and_log(
                policy=policy,
                request={"task_id": "HARDEN-GH-COMP-20261219-01", "toolkit": tk, "method": cfg["hard_wall_methods"][0], "exact_target": allow_target},
                log_path=log_path,
            )
            assert r_hw["decision"] == "HARD_WALL", f"{tk} hard_wall failed: {r_hw}"
            events_written += 3

        # 2. Verify all 15 inactive/expired connectors have zero ALLOW methods and non-overridable HARD_WALL
        #    even for non-placeholder methods with a matching valid owner grant & valid RFC-3986 scheme (CRIT-S5-01)
        valid_exp = (
            datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(hours=12)
        ).strftime("%Y-%m-%dT%H:%M:%SZ")
        for inact in inactive_connectors:
            cfg = policy["toolkits"][inact]
            assert cfg["allow_methods"] == [], f"{inact} must have empty allow_methods"
            assert cfg.get("blast_radius") == "INACTIVE_DENIED", f"{inact} must have blast_radius=INACTIVE_DENIED"
            rfc_scheme = inact.replace("_", "-")
            inact_req = {
                "task_id": "HARDEN-GH-COMP-20261219-01",
                "toolkit": inact,
                "method": f"{inact}.orders.list",
                "exact_target": f"{rfc_scheme}://blocked/1",
                "max_calls": 1,
                "expires_at": valid_exp,
            }
            canon_req, req_hash = policy_preflight.canonical_request_and_hash(inact_req)
            inact_grant = {
                "request_sha256": req_hash,
                "canonical_request": canon_req,
                "approved_by_login": policy["owner"],
                "approved_by_id": policy["owner_github_id"],
                "calls_used": 0,
            }
            r_inact = evaluate_and_log(
                policy=policy,
                request=inact_req,
                grant=inact_grant,
                log_path=log_path,
            )
            assert r_inact["decision"] == "HARD_WALL", f"{inact} non-placeholder method must be HARD_WALL: {r_inact}"
            assert r_inact["telemetry_event"]["reason_code"] == f"INACTIVE_TOOLKIT_DENIED:{inact}", (
                f"{inact} must fail at Step 3 with INACTIVE_TOOLKIT_DENIED:{inact}, got {r_inact['telemetry_event']['reason_code']}"
            )
            events_written += 1

        # 3. Verify secret-leak guard rejects all credential token patterns (CRIT-S5-05)
        for idx, secret_sample in enumerate((
            "ghp_1234567890abcdefghij1234567890",
            "github_pat_11ABCDEFGH0123456789_abcdefghijklmnop",
            "sk-proj-abcdefghijklmnopqrstuvwxyz123456",
            "-----BEGIN PRIVATE KEY-----MIIEvQIBADANBgkqhkiG9w0BAQE",
            "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abcdef0123456789",
        ), start=1):
            bad_secret_event = {
                "schema_version": "1.0.0",
                "event_id": f"evt-secretleaktest0{idx}",
                "timestamp_utc": "2026-12-20T10:00:00Z",
                "task_id": "HARDEN-GH-COMP-20261219-01",
                "gate_name": "composio_exec_gate",
                "decision": "HARD_WALL",
                "outcome_category": "denied",
                "is_owner_override": False,
                "counts_as_false_positive": False,
                "toolkit": "github",
                "method": "github.repo.read",
                "exact_target": secret_sample,
                "policy_rule_id": "test",
                "reason_code": "TEST",
                "exception_hash": None,
                "rule_bug_ref": None,
            }
            try:
                append_audit_event(log_path, bad_secret_event)
                raise AssertionError(f"Secret-leak guard failed to block sample #{idx}")
            except AuditLogError as exc:
                assert "SECRET_PATTERN_DETECTED" in str(exc)

        lines = log_path.read_text(encoding="utf-8").splitlines()
        assert len(lines) == events_written, f"Expected {events_written} JSONL lines, got {len(lines)}"
        for ln in lines:
            ev = json.loads(ln)
            assert policy_preflight.validate_telemetry_event(ev) == []

    print(json.dumps({
        "audit_logger_self_test": "PASS",
        "active_connectors_verified": len(active_connectors),
        "inactive_connectors_verified": len(inactive_connectors),
        "jsonl_events_verified": events_written,
        "secret_leak_guard_verified": True,
    }, indent=2))
    return 0


def main(argv: list[str] | None = None) -> int:
    policy_preflight.install_offline_network_guard()
    parser = argparse.ArgumentParser(description="Append-only JSONL audit logger for Composio policies.")
    parser.add_argument("--policy", default="policies/composio-exec/baseline_policy.json")
    parser.add_argument("--registry", default="policies/composio-exec/connectors_registry.json")
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args(argv)
    if args.self_test:
        return run_self_test(pathlib.Path(args.policy), pathlib.Path(args.registry))
    parser.error("Pass --self-test or import evaluate_and_log()/append_audit_event() as a module.")
    return 1


if __name__ == "__main__":
    sys.exit(main())
