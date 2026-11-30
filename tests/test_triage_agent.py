from triage_agent import (
    AgentProfile, ExecutionResult, Priority, RiskLevel, Task, TaskStatus,
    TriageAgent, VerificationResult,
)


def make_task(**overrides):
    values = {
        "task_id": "TASK-1",
        "title": "Add a small report",
        "description": "Create a report and return evidence.",
        "capabilities": ("python",),
        "target_paths": ("reports/summary.md",),
        "proposed_by": "Michael",
        "owner_approved": False,
    }
    values.update(overrides)
    return Task(**values)


def test_intake_never_executes_even_when_adapter_is_available():
    calls = []
    agent = TriageAgent(
        profiles=(AgentProfile("codex", ("python",)),),
        adapters={"codex": lambda task: calls.append(task) or ExecutionResult(True, "done")},
    )
    record = agent.intake(make_task(owner_approved=True))
    assert record.status is TaskStatus.READY
    assert calls == []


def test_no_adapter_queues_task_instead_of_claiming_execution():
    record = TriageAgent().intake(make_task())
    assert record.status is TaskStatus.QUEUED
    assert record.blockers == ("external_handoff_required",)
    assert record.execution is None


def test_capability_match_requires_every_requested_capability():
    agent = TriageAgent(
        profiles=(AgentProfile("codex", ("python",)),),
        adapters={"codex": lambda task: ExecutionResult(True, "done")},
    )
    record = agent.intake(make_task(capabilities=("python", "browser")))
    assert record.status is TaskStatus.QUEUED
    assert record.assigned_to is None


def test_authorization_is_required_before_dispatch():
    calls = []
    agent = TriageAgent(
        profiles=(AgentProfile("codex", ("python",)),),
        adapters={"codex": lambda task: calls.append(task) or ExecutionResult(True, "done")},
    )
    record = agent.intake(make_task(owner_approved=False))
    assert record.status is TaskStatus.AWAITING_AUTHORIZATION
    result = agent.dispatch("TASK-1")
    assert result.status is TaskStatus.AWAITING_AUTHORIZATION
    assert calls == []


def test_pass_requires_independent_verification_and_evidence():
    agent = TriageAgent(
        profiles=(AgentProfile("codex", ("python",)),),
        adapters={"codex": lambda task: ExecutionResult(True, "file written", ("commit:abc",))},
        verifier=lambda task, result: VerificationResult(True, ("readback:sha256:123",)),
    )
    assert agent.intake(make_task(owner_approved=True)).status is TaskStatus.READY
    result = agent.dispatch("TASK-1")
    assert result.status is TaskStatus.PASS
    assert result.verification.evidence == ("readback:sha256:123",)


def test_missing_verifier_is_partial_not_pass():
    agent = TriageAgent(
        profiles=(AgentProfile("codex", ("python",)),),
        adapters={"codex": lambda task: ExecutionResult(True, "done")},
    )
    agent.intake(make_task(owner_approved=True))
    result = agent.dispatch("TASK-1")
    assert result.status is TaskStatus.PARTIAL
    assert result.blockers == ("independent_verifier_unavailable",)


def test_verification_without_evidence_is_partial():
    agent = TriageAgent(
        profiles=(AgentProfile("codex", ("python",)),),
        adapters={"codex": lambda task: ExecutionResult(True, "done")},
        verifier=lambda task, result: VerificationResult(True, ()),
    )
    agent.intake(make_task(owner_approved=True))
    result = agent.dispatch("TASK-1")
    assert result.status is TaskStatus.PARTIAL
    assert result.blockers == ("verification_evidence_missing",)


def test_failed_verification_is_partial():
    agent = TriageAgent(
        profiles=(AgentProfile("codex", ("python",)),),
        adapters={"codex": lambda task: ExecutionResult(True, "done")},
        verifier=lambda task, result: VerificationResult(False, (), ("readback_mismatch",)),
    )
    agent.intake(make_task(owner_approved=True))
    result = agent.dispatch("TASK-1")
    assert result.status is TaskStatus.PARTIAL
    assert result.blockers == ("readback_mismatch",)


def test_failed_execution_is_blocked():
    agent = TriageAgent(
        profiles=(AgentProfile("codex", ("python",)),),
        adapters={"codex": lambda task: ExecutionResult(False, "runner failed")},
        verifier=lambda task, result: VerificationResult(True, ("unused",)),
    )
    agent.intake(make_task(owner_approved=True))
    result = agent.dispatch("TASK-1")
    assert result.status is TaskStatus.BLOCKED
    assert result.blockers == ("execution_incomplete",)


def test_adapter_exception_is_contained():
    def broken(task):
        raise RuntimeError("sensitive details must not be copied into receipts")

    agent = TriageAgent(
        profiles=(AgentProfile("codex", ("python",)),),
        adapters={"codex": broken},
    )
    agent.intake(make_task(owner_approved=True))
    result = agent.dispatch("TASK-1")
    assert result.status is TaskStatus.BLOCKED
    assert result.blockers == ("adapter_error:RuntimeError",)
    assert "sensitive details" not in result.reason


def test_protected_icarus_and_workflow_targets_are_rejected():
    agent = TriageAgent()
    for path in (
        "icarus/runtime/icarus_run.py",
        "icarus/athena-gas/Athena.gs",
        ".github/workflows/icarus_cloud.yml",
        "dsh/cordis/kernel.py",
        ".env",
    ):
        record = agent.intake(make_task(task_id=path, target_paths=(path,)))
        assert record.status is TaskStatus.REJECTED
        assert record.execution is None


def test_path_traversal_and_absolute_targets_are_rejected():
    agent = TriageAgent()
    for path in ("../icarus/runtime/file.py", "/tmp/file.py", "src/../../secret"):
        record = agent.intake(make_task(task_id=path, target_paths=(path,)))
        assert record.status is TaskStatus.REJECTED


def test_critical_incident_classification():
    priority, risk = TriageAgent.classify(
        make_task(title="Production outage", description="Data loss risk")
    )
    assert priority is Priority.P0
    assert risk is RiskLevel.CRITICAL


def test_task_id_is_idempotent_but_collision_is_rejected():
    agent = TriageAgent()
    task = make_task()
    first = agent.intake(task)
    second = agent.intake(task)
    assert first is second
    try:
        agent.intake(make_task(title="Different task"))
    except ValueError as error:
        assert "task_id collision" in str(error)
    else:
        raise AssertionError("task ID collision was not rejected")


def test_unknown_task_cannot_be_dispatched():
    agent = TriageAgent()
    try:
        agent.dispatch("MISSING")
    except KeyError:
        pass
    else:
        raise AssertionError("unknown task dispatch should fail")


def test_pass_without_required_evidence_is_never_returned():
    agent = TriageAgent(
        profiles=(AgentProfile("codex", ("python",)),),
        adapters={"codex": lambda task: ExecutionResult(True, "done")},
        verifier=lambda task, result: VerificationResult(True, ()),
    )
    agent.intake(make_task(owner_approved=True, evidence_required=True))
    assert agent.dispatch("TASK-1").status is TaskStatus.PARTIAL


def test_github_issue_triage_runs_through_agent_and_independently_verifies(monkeypatch):
    from triage_agent import github_intake

    issue = {
        "number": 987,
        "title": "Investigate a documentation gap",
        "body": "Read-only investigation requested.",
        "user": {"login": "owner"},
        "labels": [],
    }
    marker = "<!-- triage-agent:v1 issue=987 -->"
    calls = []
    comment = {"id": 44, "body": marker + "\\nTriage Agent assessment"}

    def fake_api(method, endpoint, payload=None):
        calls.append((method, endpoint, payload))
        if method == "GET" and endpoint.endswith("/labels?per_page=100"):
            return []
        if method == "POST" and endpoint.endswith("/labels"):
            return {"id": 1}
        if method == "POST" and endpoint.endswith("/issues/987/labels"):
            return [{"name": "triage-agent"}, {"name": "priority-p3"}]
        if method == "GET" and endpoint.endswith("/issues/987/comments?per_page=100"):
            return [comment] if any(
                call[0] == "POST" and call[1].endswith("/issues/987/comments")
                for call in calls
            ) else []
        if method == "POST" and endpoint.endswith("/issues/987/comments"):
            return {"id": 44}
        if method == "GET" and endpoint.endswith("/issues/987"):
            return {"labels": [{"name": "triage-agent"}, {"name": "priority-p3"}]}
        raise AssertionError((method, endpoint, payload))

    monkeypatch.setattr(github_intake, "gh_api", fake_api)
    records = github_intake.triage_issues("owner/repo", [issue])
    assert records[0]["status"] == "pass"
    assert records[0]["assigned_to"] == "triage_agent"
    assert records[0]["execution"]["completed"] is True
    assert records[0]["verification"]["passed"] is True
    assert records[0]["resolution_claimed"] is False
    assert any(method == "POST" and endpoint.endswith("/issues/987/labels")
               for method, endpoint, _ in calls)
    assert any(method == "POST" and endpoint.endswith("/issues/987/comments")
               for method, endpoint, _ in calls)


def test_github_triage_hands_off_only_protected_and_external_work():
    from triage_agent.github_intake import _skip_reason

    assert _skip_reason({
        "number": 1, "title": "External task", "body": "",
        "labels": [{"name": "external-handoff"}],
    }) == "external_handoff_required"
    assert _skip_reason({
        "number": 2, "title": "Icarus runtime update", "body": "",
        "labels": [],
    }) == "protected_or_owner_only"
    assert _skip_reason({
        "number": 3, "title": "[T1] Assigned task", "body": "[TO] [CLAUDE]",
        "labels": [],
    }) is None


def test_github_triage_never_marks_failed_readback_pass(monkeypatch):
    from triage_agent import github_intake

    issue = {
        "number": 990, "title": "A documentation gap", "body": "",
        "user": {"login": "owner"}, "labels": [],
    }

    def fake_api(method, endpoint, payload=None):
        if method == "GET" and endpoint.endswith("/labels?per_page=100"):
            return []
        if method == "POST" and endpoint.endswith("/labels"):
            return {"id": 1}
        if method == "POST" and endpoint.endswith("/issues/990/labels"):
            return [{"name": "triage-agent"}, {"name": "priority-p3"}]
        if method == "GET" and endpoint.endswith("/issues/990/comments?per_page=100"):
            return []
        if method == "POST" and endpoint.endswith("/issues/990/comments"):
            return {"id": 99}
        if method == "GET" and endpoint.endswith("/issues/990"):
            return {"labels": []}
        raise AssertionError((method, endpoint, payload))

    monkeypatch.setattr(github_intake, "gh_api", fake_api)
    records = github_intake.triage_issues("owner/repo", [issue])
    assert records[0]["status"] == "partial"
    assert records[0]["blockers"] == ["labels_readback_failed", "comment_readback_failed"]


def test_github_native_executor_requires_real_executor_and_independent_verifier():
    task = make_task(
        task_id="github-issue-999",
        capabilities=("github.issue.read", "github.issue.triage"),
        owner_approved=True,
        metadata={"url": "https://github.com/example/repo/issues/999"},
    )
    unconfigured = TriageAgent()
    queued = unconfigured.intake(task)
    assert queued.status is TaskStatus.QUEUED
    assert queued.assigned_to is None
    assert queued.blockers == ("github_native_executor_unavailable",)

    agent = TriageAgent(
        github_executor=lambda task: ExecutionResult(
            True, "GitHub API mutation completed",
            ("label_readback:triage-agent", "comment_readback:44"),
        ),
        verifier=lambda task, result: VerificationResult(
            True, ("independent_api_readback:labels+comment",)
        ),
    )
    record = agent.intake(task)
    assert record.status is TaskStatus.READY
    assert record.assigned_to == "triage_agent"
    result = agent.dispatch(task.task_id)
    assert result.status is TaskStatus.PASS
    assert result.verification.evidence == ("independent_api_readback:labels+comment",)


def test_github_native_executor_without_verifier_cannot_self_pass():
    task = make_task(
        task_id="github-issue-1000",
        capabilities=("github.issue.read", "github.issue.triage"),
        owner_approved=True,
    )
    agent = TriageAgent(
        github_executor=lambda task: ExecutionResult(
            True, "GitHub API mutation completed", ("comment:44",)
        ),
    )
    agent.intake(task)
    result = agent.dispatch(task.task_id)
    assert result.status is TaskStatus.PARTIAL
    assert result.blockers == ("independent_verifier_unavailable",)
