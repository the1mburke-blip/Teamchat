import base64
import importlib
import json
import re

from triage_agent import (
    AgentProfile, ExecutionResult, Priority, RiskLevel, Task, TaskStatus,
    TriageAgent, VerificationResult,
)


def _fake_github(issues=None, break_readback=False):
    """A minimal in-memory GitHub backing github_intake.gh()/pages() call
    shapes, so tests exercise the module's real entry points instead of an
    API it doesn't have. break_readback forces the single-issue GET used for
    create_handoff's post-write readback to report state="closed", simulating
    a readback that fails to confirm the write actually happened."""
    state = {
        "labels": set(),
        "issues": {int(n): dict(i) for n, i in (issues or {}).items()},
        "comments": {int(n): [] for n in (issues or {})},
        "next_number": max([*(int(n) for n in (issues or {})), 100]) + 1,
    }

    def fake_gh(method, endpoint, payload=None):
        if method == "GET" and endpoint.endswith("/contents/TRAINING_MATRIX.md"):
            return {"encoding": "base64", "content": base64.b64encode(b"# training\n").decode()}
        if method == "GET" and endpoint.endswith("/contents/icarus/memory/learned.md"):
            return {"encoding": "base64", "content": base64.b64encode(b"(no learned entries)\n").decode()}
        match = re.search(r"/issues/(\d+)/comments$", endpoint)
        if method == "POST" and match:
            number = int(match.group(1))
            comment = {"id": len(state["comments"].setdefault(number, [])) + 1, "body": payload["body"]}
            state["comments"][number].append(comment)
            return comment
        match = re.search(r"/issues/(\d+)/labels$", endpoint)
        if method == "POST" and match:
            number = int(match.group(1))
            state["issues"][number]["labels"] = [{"name": name} for name in payload["labels"]]
            return state["issues"][number]["labels"]
        match = re.search(r"/issues/(\d+)$", endpoint)
        if method == "GET" and match:
            number = int(match.group(1))
            issue = dict(state["issues"][number])
            if break_readback:
                issue["state"] = "closed"
            return issue
        if method == "POST" and endpoint.endswith("/issues"):
            number = state["next_number"]
            state["next_number"] += 1
            state["issues"][number] = {"number": number, "state": "open",
                                        "title": payload["title"], "body": payload["body"], "labels": []}
            state["comments"][number] = []
            return {"number": number}
        if method == "GET" and endpoint.endswith("/labels?per_page=100"):
            return [{"name": name} for name in sorted(state["labels"])]
        if method == "POST" and endpoint.endswith("/labels"):
            state["labels"].add(payload["name"])
            return {}
        raise AssertionError((method, endpoint, payload))

    def fake_pages(endpoint):
        if endpoint.endswith("/issues?state=all&per_page=100"):
            return list(state["issues"].values())
        match = re.search(r"/issues/(\d+)/comments\?per_page=100$", endpoint)
        if match:
            return list(state["comments"].get(int(match.group(1)), []))
        raise AssertionError(endpoint)

    return fake_gh, fake_pages, state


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


def test_main_creates_any_agent_handoff_for_new_eligible_issue(monkeypatch, tmp_path):
    """main() end-to-end, against current entry points gh()/pages(): one new,
    unskipped, unrecipe'd issue must get a generic ANY AGENT handoff, with the
    handoff's own write-then-read checks all actually passing."""
    from triage_agent import github_intake

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(github_intake, "OWNER", "owner")
    monkeypatch.setattr(github_intake, "REPO", "repo")
    fake_gh, fake_pages, _ = _fake_github(issues={
        501: {"number": 501, "state": "open", "title": "Investigate a documentation gap",
              "body": "Read-only investigation requested.", "labels": [], "user": {"login": "owner"}},
    })
    monkeypatch.setattr(github_intake, "gh", fake_gh)
    monkeypatch.setattr(github_intake, "pages", fake_pages)

    github_intake.main()

    report = json.loads((tmp_path / "triage-report.json").read_text())
    assert report["new_handoffs_created"] == 1
    assert report["errors"] == 0
    record = report["records"][0]
    assert record["source_issue"] == 501
    assert record["status"] == "AWAITING_AGENT_CLAIM"
    assert record["assigned_to"] is None
    assert record["resolution_claimed"] is False
    assert record["task_issue"] == 502


def test_skip_reason_hands_off_only_protected_and_external_work(monkeypatch):
    """skip_reason() is the current entry point (not the old _skip_reason);
    it returns descriptive strings, not short codes, and for an issue that
    clears every protection it still reads that issue's comments, so that
    call is mocked too."""
    from triage_agent import github_intake

    _, fake_pages, _ = _fake_github(issues={3: {"number": 3, "body": "[TO] [CLAUDE]"}})
    monkeypatch.setattr(github_intake, "pages", fake_pages)

    assert github_intake.skip_reason({
        "number": 1, "title": "External task", "body": "",
        "labels": [{"name": "external-handoff"}],
    }) == "explicit external handoff already exists"
    assert github_intake.skip_reason({
        "number": 2, "title": "Icarus runtime update", "body": "",
        "labels": [],
    }) == "protected operational or owner-only scope"
    assert github_intake.skip_reason({
        "number": 3, "title": "[T1] Assigned task", "body": "[TO] [CLAUDE]",
        "labels": [],
    }) is None


def test_main_never_marks_a_failed_handoff_readback_as_success(monkeypatch, tmp_path):
    """If the GitHub readback after creating a handoff doesn't actually
    confirm the write (here: the task issue reads back closed instead of
    open), create_handoff must raise rather than report success, and main()
    must record that per-issue failure as ERROR, never as a passing status."""
    from triage_agent import github_intake

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(github_intake, "OWNER", "owner")
    monkeypatch.setattr(github_intake, "REPO", "repo")
    fake_gh, fake_pages, _ = _fake_github(
        issues={990: {"number": 990, "state": "open", "title": "A documentation gap",
                      "body": "", "labels": [], "user": {"login": "owner"}}},
        break_readback=True,
    )
    monkeypatch.setattr(github_intake, "gh", fake_gh)
    monkeypatch.setattr(github_intake, "pages", fake_pages)

    github_intake.main()

    report = json.loads((tmp_path / "triage-report.json").read_text())
    assert report["errors"] == 1
    record = report["records"][0]
    assert record["source_issue"] == 990
    assert record["status"] == "ERROR"
    assert "failed creation readback" in record["blocker"]


def test_github_intake_imports_without_github_repository_env(monkeypatch):
    """Regression for the module-level crash: importing github_intake must
    succeed even when GITHUB_REPOSITORY is unset or has no '/', since
    main() -- not module import -- is what enforces it being configured."""
    from triage_agent import github_intake

    monkeypatch.delenv("GITHUB_REPOSITORY", raising=False)
    try:
        importlib.reload(github_intake)
        assert github_intake.OWNER == ""
        assert github_intake.REPO == ""
    finally:
        monkeypatch.setenv("GITHUB_REPOSITORY", "owner/repo")
        importlib.reload(github_intake)


def test_main_raises_its_intended_configuration_error_without_github_repository(monkeypatch):
    """main()'s own guard -- not an import-time crash -- is what must reject
    a missing/malformed GITHUB_REPOSITORY, with a clear message."""
    from triage_agent import github_intake

    monkeypatch.delenv("GITHUB_REPOSITORY", raising=False)
    try:
        importlib.reload(github_intake)
        try:
            github_intake.main()
        except RuntimeError as error:
            assert "GITHUB_REPOSITORY must be owner/repository" in str(error)
        else:
            raise AssertionError("main() should have rejected a missing GITHUB_REPOSITORY")
    finally:
        monkeypatch.setenv("GITHUB_REPOSITORY", "owner/repo")
        importlib.reload(github_intake)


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


def _recipe_block(match_terms: str) -> str:
    return (
        "TRIAGE_RECIPE_BEGIN\n"
        "ID: sample-fix\n"
        f"MATCH_TERMS: {match_terms}\n"
        "ACTION: triage_agent/fixes/sample.py\n"
        "CHECK: triage_agent/fixes/sample_check.py\n"
        "TRIAGE_RECIPE_END\n"
    )


def test_documented_recipe_for_matches_on_majority_not_every_term():
    """The owner explicitly did not authorize an all-terms-must-match rule;
    a recipe matches once at least half (rounded up) of its MATCH_TERMS are
    present, and the match stays pure deterministic substring checking (no
    model call)."""
    from triage_agent import github_intake

    training = {"TRAINING_MATRIX.md": _recipe_block("alpha, bravo, charlie, delta")}

    def issue_with_terms(*present: str) -> dict:
        return {"title": " ".join(present), "body": ""}

    # n=4 terms, even -> required = ceil(4/2) = 2
    assert github_intake.documented_recipe_for(issue_with_terms(), training) is None
    assert github_intake.documented_recipe_for(issue_with_terms("alpha"), training) is None
    assert github_intake.documented_recipe_for(issue_with_terms("alpha", "bravo"), training) is not None
    assert github_intake.documented_recipe_for(
        issue_with_terms("alpha", "bravo", "charlie"), training) is not None
    assert github_intake.documented_recipe_for(
        issue_with_terms("alpha", "bravo", "charlie", "delta"), training) is not None


def test_documented_recipe_for_majority_rounds_up_for_odd_term_counts():
    from triage_agent import github_intake

    training = {"TRAINING_MATRIX.md": _recipe_block("alpha, bravo, charlie")}

    def issue_with_terms(*present: str) -> dict:
        return {"title": " ".join(present), "body": ""}

    # n=3 terms, odd -> required = ceil(3/2) = 2
    assert github_intake.documented_recipe_for(issue_with_terms("alpha"), training) is None
    assert github_intake.documented_recipe_for(issue_with_terms("alpha", "bravo"), training) is not None
    assert github_intake.documented_recipe_for(
        issue_with_terms("alpha", "bravo", "charlie"), training) is not None


def test_documented_recipe_for_single_term_recipe_needs_that_one_term():
    from triage_agent import github_intake

    training = {"TRAINING_MATRIX.md": _recipe_block("onlyterm")}
    assert github_intake.documented_recipe_for({"title": "nothing relevant", "body": ""}, training) is None
    assert github_intake.documented_recipe_for({"title": "onlyterm present", "body": ""}, training) is not None
