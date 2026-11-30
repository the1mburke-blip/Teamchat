"""Deterministic triage coordinator with pluggable execution and verification.

Intake never executes work. Dispatch is a separate, explicitly authorised call.
The default configuration has no adapters, so tasks remain queued until a real
harness adapter is deliberately registered.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from threading import RLock

from .models import (
    AgentProfile, ExecutionResult, Priority, RiskLevel, Task, TaskStatus,
    TriageRecord, VerificationResult,
)
from .policy import PolicyViolation, TriagePolicy


Executor = Callable[[Task], ExecutionResult]
Verifier = Callable[[Task, ExecutionResult], VerificationResult]


class TriageAgent:
    def __init__(
        self,
        profiles: tuple[AgentProfile, ...] = (),
        adapters: Mapping[str, Executor] | None = None,
        verifier: Verifier | None = None,
        policy: TriagePolicy | None = None,
    ) -> None:
        self._profiles = tuple(profiles)
        self._adapters = dict(adapters or {})
        self._verifier = verifier
        self._policy = policy or TriagePolicy()
        self._records: dict[str, TriageRecord] = {}
        self._lock = RLock()

    @staticmethod
    def classify(task: Task) -> tuple[Priority, RiskLevel]:
        text = f"{task.title}\n{task.description}".lower()
        critical_terms = ("data loss", "security breach", "production outage", "credential leak")
        high_terms = ("production", "security", "payment", "delete", "migration")
        urgent_terms = ("outage", "down", "data loss", "breach", "blocked", "incident")
        if any(term in text for term in critical_terms):
            return Priority.P0, RiskLevel.CRITICAL
        if any(term in text for term in urgent_terms):
            return Priority.P1, RiskLevel.HIGH
        if any(term in text for term in high_terms):
            return Priority.P1, RiskLevel.HIGH
        if task.target_paths:
            return Priority.P2, RiskLevel.MEDIUM
        return Priority.P3, RiskLevel.LOW

    def _select_executor(self, task: Task) -> str | None:
        requested = set(task.capabilities)
        for profile in self._profiles:
            if requested.issubset(set(profile.capabilities)) and profile.name in self._adapters:
                return profile.name
        return None

    def intake(self, task: Task) -> TriageRecord:
        """Validate, classify and queue/prepare a task. Never invokes an adapter."""
        with self._lock:
            existing = self._records.get(task.task_id)
            if existing is not None:
                if existing.task != task:
                    raise PolicyViolation("task_id collision: existing task differs")
                return existing

            try:
                self._policy.validate_task(task)
            except PolicyViolation as error:
                record = TriageRecord(
                    task, TaskStatus.REJECTED, Priority.P0, RiskLevel.CRITICAL,
                    None, "Rejected by fail-closed policy", (str(error),),
                )
                self._records[task.task_id] = record
                return record

            priority, risk = self.classify(task)
            executor = self._select_executor(task)
            if executor is None:
                record = TriageRecord(
                    task, TaskStatus.QUEUED, priority, risk, None,
                    "No connected execution adapter satisfies the requested capabilities",
                    ("executor_unavailable",),
                )
            elif not task.owner_approved:
                record = TriageRecord(
                    task, TaskStatus.AWAITING_AUTHORIZATION, priority, risk, executor,
                    "A compatible adapter exists; owner authorization is still required",
                    ("owner_authorization_required",),
                )
            else:
                record = TriageRecord(
                    task, TaskStatus.READY, priority, risk, executor,
                    "Validated and assigned; awaiting an explicit dispatch call",
                )
            self._records[task.task_id] = record
            return record

    def dispatch(self, task_id: str) -> TriageRecord:
        """Run an approved task and independently verify its returned evidence."""
        with self._lock:
            record = self._records.get(task_id)
            if record is None:
                raise KeyError(f"unknown task: {task_id}")
            if record.status is not TaskStatus.READY:
                return record
            if not record.task.owner_approved:
                return self._replace(
                    record, status=TaskStatus.AWAITING_AUTHORIZATION,
                    blockers=("owner_authorization_required",),
                )
            if record.assigned_to is None or record.assigned_to not in self._adapters:
                return self._replace(
                    record, status=TaskStatus.QUEUED, assigned_to=None,
                    blockers=("executor_unavailable",),
                )
            try:
                self._policy.validate_task(record.task)
            except PolicyViolation as error:
                return self._replace(
                    record, status=TaskStatus.REJECTED, blockers=(str(error),),
                )

            adapter = self._adapters[record.assigned_to]
            dispatched = self._replace(record, status=TaskStatus.DISPATCHED, blockers=())
            try:
                result = adapter(record.task)
            except Exception as error:
                return self._replace(
                    dispatched, status=TaskStatus.BLOCKED,
                    reason="Execution adapter raised an exception",
                    blockers=(f"adapter_error:{type(error).__name__}",),
                )
            if not isinstance(result, ExecutionResult):
                return self._replace(
                    dispatched, status=TaskStatus.BLOCKED,
                    reason="Execution adapter returned an invalid result",
                    blockers=("invalid_execution_result",),
                )
            executed = self._replace(
                dispatched, status=TaskStatus.EXECUTED,
                execution=result, reason=result.summary,
            )
            if not result.completed:
                return self._replace(
                    executed, status=TaskStatus.BLOCKED,
                    blockers=("execution_incomplete",),
                )
            if self._verifier is None:
                return self._replace(
                    executed, status=TaskStatus.PARTIAL,
                    blockers=("independent_verifier_unavailable",),
                )
            try:
                verification = self._verifier(record.task, result)
            except Exception as error:
                return self._replace(
                    executed, status=TaskStatus.PARTIAL,
                    blockers=(f"verification_error:{type(error).__name__}",),
                )
            if not isinstance(verification, VerificationResult):
                return self._replace(
                    executed, status=TaskStatus.PARTIAL,
                    blockers=("invalid_verification_result",),
                )
            if not verification.passed:
                return self._replace(
                    executed, status=TaskStatus.PARTIAL,
                    blockers=verification.findings or ("verification_failed",),
                    verification=verification,
                )
            evidence = tuple(item for item in verification.evidence if item.strip())
            if record.task.evidence_required and not evidence:
                return self._replace(
                    executed, status=TaskStatus.PARTIAL,
                    blockers=("verification_evidence_missing",),
                    verification=verification,
                )
            return self._replace(
                executed, status=TaskStatus.PASS, blockers=(),
                verification=verification,
                reason="Independent verification passed with evidence",
            )

    def get(self, task_id: str) -> TriageRecord | None:
        with self._lock:
            return self._records.get(task_id)

    def snapshot(self) -> tuple[TriageRecord, ...]:
        with self._lock:
            return tuple(self._records.values())

    def _replace(self, record: TriageRecord, **changes) -> TriageRecord:
        updated = TriageRecord(**{**record.__dict__, **changes})
        self._records[record.task.task_id] = updated
        return updated
