"""Triage agent with explicit external assignment and verified handoff semantics."""
from __future__ import annotations
from collections.abc import Callable, Mapping
from threading import RLock
from .models import AgentProfile, ExecutionResult, Priority, RiskLevel, Task, TaskStatus, TriageRecord, VerificationResult
from .policy import PolicyViolation, TriagePolicy

Executor=Callable[[Task], ExecutionResult]
Verifier=Callable[[Task, ExecutionResult], VerificationResult]

class TriageAgent:
    GITHUB_NATIVE_CAPABILITIES={"github.issue.read","github.issue.triage","github.repo.read","github.branch.create","github.commit.create","github.pull_request.create","github.issue.comment","github.issue.label"}
    def __init__(self, profiles: tuple[AgentProfile,...]=(), adapters: Mapping[str,Executor]|None=None, verifier: Verifier|None=None, policy: TriagePolicy|None=None, github_executor: Executor|None=None):
        self._profiles=tuple(profiles); self._adapters=dict(adapters or {}); self._verifier=verifier
        self._github_executor=github_executor; self._policy=policy or TriagePolicy()
        self._records={}; self._lock=RLock()
    @staticmethod
    def classify(task: Task):
        text=(task.title+"\n"+task.description).lower()
        if any(x in text for x in ("data loss","security breach","production outage","credential leak")): return Priority.P0,RiskLevel.CRITICAL
        if any(x in text for x in ("outage","down","breach","blocked","incident","production","security","payment","delete","migration")): return Priority.P1,RiskLevel.HIGH
        if task.target_paths: return Priority.P2,RiskLevel.MEDIUM
        return Priority.P3,RiskLevel.LOW
    def _select_executor(self, task: Task):
        requested=set(task.capabilities)
        if requested and requested.issubset(self.GITHUB_NATIVE_CAPABILITIES) and self._github_executor is not None: return "triage_agent"
        for profile in self._profiles:
            if requested and requested.issubset(set(profile.capabilities)) and profile.name in self._adapters: return profile.name
        return None
    def intake(self, task: Task):
        with self._lock:
            old=self._records.get(task.task_id)
            if old:
                if old.task!=task: raise PolicyViolation("task_id collision")
                return old
            try: self._policy.validate_task(task)
            except PolicyViolation as e:
                rec=TriageRecord(task,TaskStatus.REJECTED,Priority.P0,RiskLevel.CRITICAL,None,"Rejected by fail-closed policy",(str(e),))
                self._records[task.task_id]=rec; return rec
            priority,risk=self.classify(task); executor=self._select_executor(task)
            if executor is None:
                native=bool(task.capabilities) and set(task.capabilities).issubset(self.GITHUB_NATIVE_CAPABILITIES)
                blocker="github_native_executor_unavailable" if native else "external_handoff_adapter_unavailable"
                reason="GitHub-native executor unavailable" if native else "No matching external profile and adapter configured"
                rec=TriageRecord(task,TaskStatus.QUEUED,priority,risk,None,reason,(blocker,))
            elif not task.owner_approved:
                rec=TriageRecord(task,TaskStatus.AWAITING_AUTHORIZATION,priority,risk,executor,"Owner authorization required",("owner_authorization_required",))
            else:
                rec=TriageRecord(task,TaskStatus.READY,priority,risk,executor,"Assigned; awaiting explicit dispatch")
            self._records[task.task_id]=rec; return rec
    def dispatch(self, task_id: str):
        with self._lock:
            rec=self._records.get(task_id)
            if rec is None: raise KeyError("unknown task: "+task_id)
            if rec.status is not TaskStatus.READY: return rec
            if not rec.task.owner_approved: return self._replace(rec,status=TaskStatus.AWAITING_AUTHORIZATION,blockers=("owner_authorization_required",))
            try: self._policy.validate_task(rec.task)
            except PolicyViolation as e: return self._replace(rec,status=TaskStatus.REJECTED,blockers=(str(e),))
            sent=self._replace(rec,status=TaskStatus.DISPATCHED,blockers=())
            try:
                if rec.assigned_to=="triage_agent": result=self._github_executor(rec.task)
                else:
                    adapter=self._adapters.get(rec.assigned_to)
                    if adapter is None: return self._replace(sent,status=TaskStatus.BLOCKED,blockers=("external_executor_unavailable",))
                    result=adapter(rec.task)
            except Exception as e: return self._replace(sent,status=TaskStatus.BLOCKED,blockers=("adapter_error:"+type(e).__name__,))
            if not isinstance(result,ExecutionResult): return self._replace(sent,status=TaskStatus.BLOCKED,blockers=("invalid_execution_result",))
            done=self._replace(sent,status=TaskStatus.EXECUTED,execution=result,reason=result.summary)
            if not result.completed: return self._replace(done,status=TaskStatus.BLOCKED,blockers=("execution_incomplete",))
            if self._verifier is None: return self._replace(done,status=TaskStatus.PARTIAL,blockers=("independent_verifier_unavailable",))
            try: verification=self._verifier(rec.task,result)
            except Exception as e: return self._replace(done,status=TaskStatus.PARTIAL,blockers=("verification_error:"+type(e).__name__,))
            if not isinstance(verification,VerificationResult) or not verification.passed:
                findings=verification.findings if isinstance(verification,VerificationResult) else ("invalid_verification_result",)
                return self._replace(done,status=TaskStatus.PARTIAL,blockers=findings or ("verification_failed",),verification=verification if isinstance(verification,VerificationResult) else None)
            if rec.task.evidence_required and not any(x.strip() for x in verification.evidence):
                return self._replace(done,status=TaskStatus.PARTIAL,blockers=("verification_evidence_missing",),verification=verification)
            handed=rec.assigned_to!="triage_agent"
            return self._replace(done,status=TaskStatus.HANDED_OFF if handed else TaskStatus.PASS,blockers=(),verification=verification,
                reason=("Handoff to "+str(rec.assigned_to)+" independently verified; task remains unresolved") if handed else "GitHub-native action independently verified")
    def get(self, task_id: str):
        with self._lock: return self._records.get(task_id)
    def snapshot(self):
        with self._lock: return tuple(self._records.values())
    def _replace(self, record: TriageRecord, **changes):
        updated=TriageRecord(**{**record.__dict__,**changes}); self._records[record.task.task_id]=updated; return updated
