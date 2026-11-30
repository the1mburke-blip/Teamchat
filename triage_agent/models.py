"""Typed records shared by triage, execution adapters, and verification."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Mapping


class Priority(str, Enum):
    P0 = "P0"
    P1 = "P1"
    P2 = "P2"
    P3 = "P3"


class RiskLevel(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class TaskStatus(str, Enum):
    RECEIVED = "received"
    REJECTED = "rejected"
    QUEUED = "queued"
    AWAITING_AUTHORIZATION = "awaiting_authorization"
    READY = "ready"
    DISPATCHED = "dispatched"
    EXECUTED = "executed"
    PASS = "pass"
    PARTIAL = "partial"
    BLOCKED = "blocked"


@dataclass(frozen=True)
class Task:
    task_id: str
    title: str
    description: str
    capabilities: tuple[str, ...] = ()
    target_paths: tuple[str, ...] = ()
    proposed_by: str = "unknown"
    owner_approved: bool = False
    evidence_required: bool = True
    metadata: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class AgentProfile:
    name: str
    capabilities: tuple[str, ...]


@dataclass(frozen=True)
class ExecutionResult:
    completed: bool
    summary: str
    evidence: tuple[str, ...] = ()
    details: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class VerificationResult:
    passed: bool
    evidence: tuple[str, ...] = ()
    findings: tuple[str, ...] = ()


@dataclass(frozen=True)
class TriageRecord:
    task: Task
    status: TaskStatus
    priority: Priority
    risk: RiskLevel
    assigned_to: str | None
    reason: str
    blockers: tuple[str, ...] = ()
    execution: ExecutionResult | None = None
    verification: VerificationResult | None = None
