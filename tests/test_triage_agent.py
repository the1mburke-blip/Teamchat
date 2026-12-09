import base64
import importlib
import json
import re
from pathlib import Path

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
        "issue_gets": {},
        "comment_gets": {},
        "writes": [],
    }

    def fake_gh(method, endpoint, payload=None):
        if method == "GET" and endpoint.endswith("/contents/TRAINING_MATRIX.md"):
            return {"encoding": "base64", "content": base64.b64encode(b"# training\n").decode()}
        if method == "GET" and endpoint.endswith("/contents/icarus/memory/learned.md"):
            return {"encoding": "base64", "content": base64.b64encode(b"(no learned entries)\n").decode()}
        match = re.search(r"/issues/(\d+)/comments$", endpoint)
        if method == "POST" and match:
            number = int(match.group(1))
            state["writes"].append(("POST", endpoint))
            comment = {
                "id": len(state["comments"].setdefault(number, [])) + 1,
                "body": payload["body"],
                "user": {"login": "github-actions[bot]"},
            }
            state["comments"][number].append(comment)
            return comment
        match = re.search(r"/issues/(\d+)/labels$", endpoint)
        if method == "POST" and match:
            number = int(match.group(1))
            state["writes"].append(("POST", endpoint))
            current = state["issues"][number].setdefault("labels", [])
            names = {str(item.get("name")) for item in current}
            for name in payload["labels"]:
                if name not in names:
                    current.append({"name": name})
                    names.add(name)
            return list(current)
        match = re.search(r"/issues/(\d+)$", endpoint)
        if method == "GET" and match:
            number = int(match.group(1))
            state["issue_gets"][number] = state["issue_gets"].get(number, 0) + 1
            issue = dict(state["issues"][number])
            if break_readback:
                issue["state"] = "closed"
            return issue
        if method == "PATCH" and match and payload and payload.get("state") == "closed":
            number = int(match.group(1))
            state["writes"].append(("PATCH", endpoint))
            state["issues"][number]["state"] = "closed"
            state["issues"][number]["state_reason"] = payload.get("state_reason")
            return dict(state["issues"][number])
        if method == "POST" and endpoint.endswith("/issues"):
            number = state["next_number"]
            state["next_number"] += 1
            state["writes"].append(("POST", endpoint))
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
            number = int(match.group(1))
            state["comment_gets"][number] = state["comment_gets"].get(number, 0) + 1
            return list(state["comments"].get(number, []))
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


def test_main_creates_named_agent_handoff_for_new_eligible_issue(monkeypatch, tmp_path):
    """main() end-to-end, against current entry points gh()/pages(): one new,
    unskipped, unrecipe'd issue gets a CLAUDE or GROK handoff. With no Gemini
    key the deterministic fallback is recorded, and the handoff is read back
    twice before success is reported."""
    from triage_agent import github_intake

    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("TRIAGE_DRY_RUN", raising=False)
    monkeypatch.setattr(github_intake, "OWNER", "owner")
    monkeypatch.setattr(github_intake, "REPO", "repo")
    fake_gh, fake_pages, state = _fake_github(issues={
        501: {"number": 501, "state": "open", "title": "Investigate a documentation gap",
              "body": "Read-only investigation requested.", "labels": [], "user": {"login": "owner"}},
    })
    monkeypatch.setattr(github_intake, "gh", fake_gh)
    monkeypatch.setattr(github_intake, "pages", fake_pages)

    github_intake.main()

    report = json.loads((tmp_path / "triage-report.json").read_text())
    assert report["new_handoffs_created"] == 1
    assert report["errors"] == 0
    assert report["inference_skipped"] == 1
    record = report["records"][0]
    assert record["source_issue"] == 501
    assert record["status"] == "AWAITING_AGENT_CLAIM"
    assert record["assigned_to"] is None
    assert record["delegated_to"] == "GROK"
    assert record["inference"] == "skipped"
    assert "GEMINI_API_KEY missing" in record["inference_error"]
    assert record["resolution_claimed"] is False
    assert record["readbacks"] == 2
    assert record["readback_pass"] is True
    assert record["task_issue"] == 502
    task = state["issues"][502]
    assert task["title"].startswith("[GROK][REQUESTED] Resolve Teamchat issue #501:")
    assert "<!-- triage-agent-task:v2 source=501 -->" in task["body"]
    assert "[TO] [GROK]" in task["body"]
    assert "[SCOPE]" in task["body"]
    assert "\nEVIDENCE:\n" in task["body"]
    assert "\nLINKS:\n" in task["body"]
    assert "https://github.com/owner/repo/issues/501" in task["body"]
    labels = {item["name"] for item in task["labels"]}
    assert {"agent-grok", "triage-agent-task", "task"} <= labels
    assert "agent-any" not in labels
    assert state["issue_gets"][502] >= 2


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


# --- Recorded fix: stale-compliance-tracker (TRAINING_MATRIX.md HV-EXP-197) ---

def _load_fix(name: str):
    import importlib.util
    import sys
    from pathlib import Path

    fixes = Path(__file__).resolve().parents[1] / "triage_agent" / "fixes"
    if str(fixes) not in sys.path:
        sys.path.insert(0, str(fixes))
    spec = importlib.util.spec_from_file_location(name, fixes / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _FakeRepo:
    def __init__(self, issues):
        self.issues = issues
        self.comments: dict[int, list[dict]] = {}
        self.posts: list[tuple[str, dict]] = []

    def get(self, endpoint):
        return dict(self.issues[int(endpoint.rsplit("/", 1)[1])])

    def get_pages(self, endpoint):
        number = int(endpoint.split("/issues/")[1].split("/")[0])
        return list(self.comments.get(number, []))

    def post(self, endpoint, payload):
        assert endpoint.endswith("/comments")
        number = int(endpoint.split("/issues/")[1].split("/")[0])
        self.posts.append((endpoint, payload))
        self.comments.setdefault(number, []).append({"body": payload["body"]})
        return {}


_ENV = {"GITHUB_REPOSITORY": "o/r", "TRIAGE_ISSUE_NUMBER": "307"}


def _tracker_repo(tracked_state="closed", reason="completed", tracked_pr=False, title=None):
    tracked = {"number": 146, "state": tracked_state, "state_reason": reason,
               "closed_at": "2026-12-01T00:00:00Z"}
    if tracked_pr:
        tracked["pull_request"] = {"url": "x"}
    return _FakeRepo({
        307: {"number": 307, "state": "open",
              "title": title or "[T1] [REQUESTED] ChatGPT 6: Compliance tracker for task #146 (12-rule audit)"},
        146: tracked,
    })


def _run(module, repo):
    if hasattr(module, "TITLE"):
        return module.main(get=repo.get, get_pages=repo.get_pages, post=repo.post, env=_ENV)
    return module.main(get=repo.get, get_pages=repo.get_pages, env=_ENV)


def test_stale_tracker_action_and_check_pass_when_tracked_task_closed_completed():
    action, check = _load_fix("stale_tracker_close"), _load_fix("stale_tracker_close_check")
    repo = _tracker_repo()
    assert _run(check, repo) == 1  # no evidence comment yet
    assert _run(action, repo) == 0
    assert len(repo.posts) == 1 and "tracked task #146 is closed" in repo.posts[0][1]["body"]
    assert _run(action, repo) == 0 and len(repo.posts) == 1  # idempotent
    assert _run(check, repo) == 0


def test_stale_tracker_changes_nothing_unless_provably_stale():
    action, check = _load_fix("stale_tracker_close"), _load_fix("stale_tracker_close_check")
    for repo in (_tracker_repo(tracked_state="open", reason=None),
                 _tracker_repo(reason="not_planned"),
                 _tracker_repo(tracked_pr=True),
                 _tracker_repo(title="[T1] [PARTIAL] Compliance tracker: Claude scheduled run 28 Nov (#308, PR #310)")):
        assert _run(action, repo) == 1
        assert repo.posts == []
        assert _run(check, repo) == 1


def test_stale_tracker_recipe_block_in_training_matrix_is_runnable_and_narrow():
    from pathlib import Path
    from triage_agent import github_intake

    root = Path(__file__).resolve().parents[1]
    training = {"TRAINING_MATRIX.md": (root / "TRAINING_MATRIX.md").read_text(encoding="utf-8")}
    block = github_intake.documented_recipe_for(
        {"title": "ChatGPT 6: Compliance tracker for task #146 (12-rule audit)", "body": ""}, training)
    assert block is not None
    recipe = github_intake.parse_recipe(block, root=root)
    assert recipe["ID"] == "stale-compliance-tracker"
    assert recipe["PRECONDITION"] == "triage_agent/fixes/stale_tracker_close_precondition.py"
    assert recipe["ACTION"] == "triage_agent/fixes/stale_tracker_close.py"
    assert recipe["CHECK"] == "triage_agent/fixes/stale_tracker_close_check.py"
    # Run 48115726040 recorded this digest. The block and script bytes are in
    # the hash, so that version no longer matches.
    assert recipe["digest"] != "4c0a6804ebef459d"
    for title in ("[T1] [PARTIAL] Compliance tracker: Claude scheduled run 28 Nov",
                  "[T1] [PASS] Compliance tracker — Icarus technical build architecture",
                  "Repo worker Hermes governance/security fit"):
        assert github_intake.documented_recipe_for({"title": title, "body": ""}, training) is None


def _run_intake(monkeypatch, tmp_path, issues, env=None):
    from triage_agent import github_intake

    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("TRIAGE_DRY_RUN", raising=False)
    monkeypatch.delenv("TRIAGE_CANDIDATE_BATCH", raising=False)
    monkeypatch.delenv("TRIAGE_BACKLOG_BATCH", raising=False)
    monkeypatch.delenv("TRIAGE_AGENTS", raising=False)
    for key, value in (env or {}).items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(github_intake, "OWNER", "owner")
    monkeypatch.setattr(github_intake, "REPO", "repo")
    fake_gh, fake_pages, state = _fake_github(issues=issues)
    monkeypatch.setattr(github_intake, "gh", fake_gh)
    monkeypatch.setattr(github_intake, "pages", fake_pages)
    github_intake.main()
    report = json.loads((tmp_path / "triage-report.json").read_text())
    return report, state


def test_skip_reason_rejects_existing_handoffs_without_reading_comments(monkeypatch):
    from triage_agent import github_intake

    def fail_pages(endpoint):
        raise AssertionError(endpoint)

    monkeypatch.setattr(github_intake, "pages", fail_pages)
    base = {"number": 50, "body": "", "labels": []}
    assert github_intake.skip_reason({**base, "title": "[ANY AGENT] wrap me"}) == "already a handoff wrapper"
    assert github_intake.skip_reason({
        **base, "title": "task", "labels": [{"name": "agent-any"}],
    }) == "already a handoff wrapper"
    assert github_intake.skip_reason({
        **base, "title": "task", "labels": [{"name": "triage-agent-task"}],
    }) == "already a handoff wrapper"
    assert github_intake.skip_reason({
        **base, "title": "task", "body": "<!-- triage-agent-task:v2 source=4 -->\n",
    }) == "already a handoff wrapper"
    assert github_intake.skip_reason({
        **base, "number": 6, "title": "[ANY AGENT] protected",
    }) == "protected operational/governance issue"


def test_certain_duplicate_is_only_a_wrapper_of_a_wrapper():
    from triage_agent import github_intake

    inner = {"number": 431, "title": "[ANY AGENT] Investigate", "body": "do it",
             "labels": [{"name": "agent-any"}]}
    outer = {
        "number": 432,
        "title": "[ANY AGENT][REQUESTED] Resolve Teamchat issue #431: Investigate",
        "body": "<!-- triage-agent-task:v2 source=431 -->\n[TO] [ANY AVAILABLE EXECUTOR]\n",
        "labels": [{"name": "agent-any"}, {"name": "triage-agent-task"}],
    }
    normal = {"number": 400, "title": "Fix docs", "body": "please", "labels": []}
    legitimate = {
        "number": 401,
        "title": "[ANY AGENT][REQUESTED] Resolve Teamchat issue #400: Fix docs",
        "body": "<!-- triage-agent-task:v2 source=400 -->\n[TO] [ANY AVAILABLE EXECUTOR]\n",
        "labels": [{"name": "agent-any"}],
    }
    mismatched = {
        "number": 433,
        "title": "[ANY AGENT][REQUESTED] Resolve Teamchat issue #400: Fix docs",
        "body": "<!-- triage-agent-task:v2 source=431 -->\n",
        "labels": [{"name": "agent-any"}],
    }
    by_number = {431: inner, 400: normal, 432: outer, 401: legitimate, 433: mismatched}
    assert github_intake.certain_duplicate_source(outer, by_number) == 431
    assert github_intake.certain_duplicate_source(legitimate, by_number) is None
    assert github_intake.certain_duplicate_source(mismatched, by_number) is None
    assert github_intake.certain_duplicate_source(inner, by_number) is None


def test_render_handoff_carries_scope_evidence_and_links(monkeypatch):
    from triage_agent import github_intake

    monkeypatch.setattr(github_intake, "OWNER", "owner")
    monkeypatch.setattr(github_intake, "REPO", "repo")
    title, body = github_intake.render_handoff(
        {"number": 7, "title": "Fix the gate", "body": "details", "labels": []},
        {"to": "CLAUDE", "priority": "P2", "scope": "Fix the gate.", "reason": "Code defect.",
         "inference": "gemini", "inference_error": None, "model": "gemini-3.5-flash-lite"},
    )
    assert title.startswith("[CLAUDE][REQUESTED] Resolve Teamchat issue #7:")
    assert body.startswith("<!-- triage-agent-task:v2 source=7 -->")
    assert "[TO] [CLAUDE]" in body
    assert "[SCOPE] Fix the gate." in body
    assert "\nEVIDENCE:\n" in body
    assert "\nLINKS:\n" in body
    assert "https://github.com/owner/repo/issues/7" in body
    assert "[INFERENCE] gemini" in body
    assert body.count("[TO] ") == 1


def test_validate_route_rejects_anything_except_claude_or_grok():
    from triage_agent.gemini_route import validate_route

    agents = ("CLAUDE", "GROK")
    good = {"to": "CLAUDE", "priority": "P2", "scope": "Fix intake.", "reason": "The skip is wrong."}
    assert validate_route(good, agents)["to"] == "CLAUDE"
    assert validate_route({**good, "to": "SOL"}, agents) is None
    assert validate_route({**good, "to": "ANY"}, agents) is None
    assert validate_route({**good, "to": "claude"}, agents) is None
    assert validate_route({**good, "priority": "P9"}, agents) is None
    assert validate_route({**good, "priority": 2}, agents) is None
    assert validate_route({**good, "scope": "   "}, agents) is None
    assert validate_route({**good, "reason": ["because"]}, agents) is None
    assert validate_route(["CLAUDE"], agents) is None


def test_fallback_rotates_and_honours_a_single_named_chair():
    from triage_agent.gemini_route import fallback_route

    agents = ("CLAUDE", "GROK")
    assert fallback_route({"number": 10, "title": "Work", "body": ""}, agents)["to"] == "CLAUDE"
    assert fallback_route({"number": 11, "title": "Work", "body": ""}, agents)["to"] == "GROK"
    named = fallback_route({"number": 11, "title": "Work", "body": "[TO] [CLAUDE]"}, agents)
    assert named["to"] == "CLAUDE"
    assert named["priority"] == "P3"


def test_gemini_candidates_are_the_verified_pulse_routes():
    from triage_agent import gemini_route

    gemini_route._CANDIDATES = None
    models, err = gemini_route.gemini_candidates()
    assert err == ""
    assert models[0] == "gemini-3.5-flash-lite"
    assert "gemma-4-26b-a4b-it" in models
    assert all(not str(model).endswith(":free") for model in models)


def test_gemini_pool_json_is_accepted(monkeypatch):
    from icarus.core import runtime
    from triage_agent import gemini_route

    gemini_route._CANDIDATES = None
    runtime.STATE["calls"] = 0
    monkeypatch.setenv("GEMINI_API_KEY", "test-gemini-key")
    calls = []

    def fake_http(method, url, body=None, timeout=60):
        calls.append((method, url, body))
        payload = {"to": "CLAUDE", "priority": "P1", "scope": "Repair the skip rule.",
                   "reason": "Wrappers are looping."}
        response = {"candidates": [{"content": {"parts": [{"text": json.dumps(payload)}]}}]}
        return 200, json.dumps(response)

    monkeypatch.setattr(runtime, "http", fake_http)
    route = gemini_route.decide({
        "number": 12, "title": "Skip wrappers", "body": "agent-any wraps again", "labels": [],
    })
    assert route["inference"] == "gemini"
    assert route["inference_error"] is None
    assert route["to"] == "CLAUDE"
    assert route["priority"] == "P1"
    assert route["model"] == "gemini-3.5-flash-lite"
    assert calls[0][0] == "POST"
    assert calls[0][1].endswith("/models/gemini-3.5-flash-lite:generateContent")
    assert calls[0][2]["generationConfig"]["responseMimeType"] == "application/json"
    assert "test-gemini-key" not in json.dumps(calls[0][2])


def test_missing_gemini_key_is_skipped_and_still_routes(monkeypatch):
    from triage_agent.gemini_route import decide

    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    route = decide({"number": 8, "title": "Quiet task", "body": "", "labels": []})
    assert route["inference"] == "skipped"
    assert route["inference_error"] == "GEMINI_API_KEY missing"
    assert route["to"] in {"CLAUDE", "GROK"}
    assert route["scope"]
    assert route["reason"]


def test_an_issue_that_bars_its_author_from_grading_never_routes_to_that_author(monkeypatch):
    # #325, #326 and #328 say "Author (Claude) cannot grade it" but were routed to CLAUDE.
    from triage_agent import gemini_route

    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    body = "[EVIDENCE_REQUIRED] Per-rule verdicts. Author (Claude) cannot grade it; Michael may verify instead."
    for number in (325, 326, 327, 328):  # rotation alone would give CLAUDE for even numbers
        route = gemini_route.decide({"number": number, "title": "Audit", "body": body, "labels": []})
        assert route["to"] == "GROK", number
    assert gemini_route.independent_agents({"title": "x", "body": "author (GROK) cannot grade"}, ("CLAUDE", "GROK")) == ("CLAUDE",)
    # no marker: unchanged; every agent barred: the list is kept rather than emptied
    assert gemini_route.independent_agents({"title": "x", "body": ""}, ("CLAUDE", "GROK")) == ("CLAUDE", "GROK")
    both = {"title": "x", "body": "Author (Claude) cannot grade. Author (Grok) cannot grade."}
    assert gemini_route.independent_agents(both, ("CLAUDE", "GROK")) == ("CLAUDE", "GROK")


def test_quoted_independence_phrase_does_not_bar_and_full_bar_is_recorded(monkeypatch):
    from triage_agent import gemini_route

    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    quoted = {"title": "x", "body": 'The rule text is "Author (Claude) cannot grade it" and `Author (Grok) cannot grade`.'}
    assert gemini_route.independent_agents(quoted, ("CLAUDE", "GROK")) == ("CLAUDE", "GROK")
    assert gemini_route.decide({"number": 7, **quoted})["independence_note"] is None
    both = {"number": 8, "title": "x", "body": "Author (Claude) cannot grade. Author (Grok) cannot grade."}
    assert "barred" in gemini_route.decide(both)["independence_note"]
    assert "independence" in gemini_route.decide(both)["reason"]  # visible in the route comment, not just the dict
    long_route = {"to": "GROK", "reason": "x" * 600}
    gemini_route._note_reason(long_route, "every agent is barred")
    assert len(long_route["reason"]) <= 400 and long_route["reason"].endswith("[independence: every agent is barred]")
    assert "independence" not in gemini_route.decide({"number": 9, "title": "x", "body": ""})["reason"]


def test_gemini_http_error_and_invalid_json_fall_back(monkeypatch):
    from icarus.core import runtime
    from triage_agent import gemini_route

    gemini_route._CANDIDATES = None
    runtime.STATE["calls"] = 0
    monkeypatch.setenv("GEMINI_API_KEY", "test-gemini-key")

    def deny(method, url, body=None, timeout=60):
        return 401, "denied"

    monkeypatch.setattr(runtime, "http", deny)
    failed = gemini_route.decide({"number": 4, "title": "Broken call", "body": "", "labels": []})
    assert failed["inference"] == "failed"
    assert "401" in failed["inference_error"]
    assert failed["to"] == "CLAUDE"

    def garbage(method, url, body=None, timeout=60):
        response = {"candidates": [{"content": {"parts": [{"text": "not json"}]}}]}
        return 200, json.dumps(response)

    monkeypatch.setattr(runtime, "http", garbage)
    invalid = gemini_route.decide({"number": 4, "title": "Broken json", "body": "", "labels": []})
    assert invalid["inference"] == "failed"
    assert invalid["inference_error"] == "invalid route JSON"
    assert invalid["to"] == "CLAUDE"

    def wrong_chair(method, url, body=None, timeout=60):
        payload = {"to": "SOL", "priority": "P2", "scope": "No.", "reason": "No."}
        response = {"candidates": [{"content": {"parts": [{"text": json.dumps(payload)}]}}]}
        return 200, json.dumps(response)

    monkeypatch.setattr(runtime, "http", wrong_chair)
    rejected = gemini_route.decide({"number": 5, "title": "Wrong chair", "body": "", "labels": []})
    assert rejected["inference"] == "failed"
    assert rejected["to"] == "GROK"


def test_live_delegation_is_not_repicked(monkeypatch, tmp_path):
    from triage_agent import github_intake

    calls = []
    monkeypatch.setattr(github_intake.gemini_route, "decide",
                        lambda *args, **kwargs: calls.append(args) or (_ for _ in ()).throw(AssertionError("decide")))
    report, state = _run_intake(monkeypatch, tmp_path, {
        501: {"number": 501, "state": "open", "title": "Real work", "body": "please fix", "labels": []},
        600: {"number": 600, "state": "open",
              "title": "[CLAUDE][REQUESTED] Resolve Teamchat issue #501: Real work",
              "body": "<!-- triage-agent-task:v2 source=501 -->\n[TO] [CLAUDE]\n[STATUS] REQUESTED\n",
              "labels": [{"name": "agent-claude"}, {"name": "triage-agent-task"}]},
    })
    assert calls == []
    assert 601 not in state["issues"]
    record = next(item for item in report["records"] if item["source_issue"] == 501)
    assert record["task_issue"] == 600
    assert record["status"] == "AWAITING_AGENT_CLAIM"
    assert any("re-pick" in action for action in record["actions"])
    assert report["new_handoffs_created"] == 0


def test_backlog_batch_readdresses_wrappers_without_new_issues(monkeypatch, tmp_path):
    issues = {}
    for number in range(10, 17):
        issues[number] = {
            "number": number, "state": "open",
            "title": f"[ANY AGENT] waiting {number}",
            "body": "stuck awaiting a chair",
            "labels": [{"name": "agent-any"}],
        }
    report, state = _run_intake(monkeypatch, tmp_path, issues, env={"TRIAGE_BACKLOG_BATCH": "2"})
    routed = [item for item in report["records"] if item["status"] == "ROUTED"]
    deferred = [item for item in report["records"] if item["status"] == "DEFERRED"]
    assert report["new_handoffs_created"] == 0
    assert report["errors"] == 0
    assert [item["task_issue"] for item in routed] == [10, 11]
    assert len(deferred) == 5
    assert all(item["readback_pass"] is True and item["readbacks"] == 2 for item in routed)
    assert state["issue_gets"][10] >= 2
    assert state["comment_gets"][10] >= 2
    note = state["comments"][10][0]["body"]
    assert "<!-- triage-agent-route:v1 issue=10 to=CLAUDE -->" in note
    assert "[SCOPE]" in note and "\nEVIDENCE:\n" in note and "\nLINKS:\n" in note
    labels = {item["name"] for item in state["issues"][10]["labels"]}
    assert {"agent-any", "agent-claude", "agent-routed"} <= labels
    grok_note = state["comments"][11][0]["body"]
    assert "to=GROK" in grok_note
    creates = [item for item in state["writes"] if item[0] == "POST" and item[1].endswith("/issues")]
    assert creates == []


def test_duplicate_wrapper_is_closed_and_inner_wrapper_is_routed(monkeypatch, tmp_path):
    report, state = _run_intake(monkeypatch, tmp_path, {
        400: {"number": 400, "state": "open", "title": "Write a changelog", "body": "please", "labels": []},
        401: {"number": 401, "state": "open",
              "title": "[ANY AGENT][REQUESTED] Resolve Teamchat issue #400: Write a changelog",
              "body": "<!-- triage-agent-task:v2 source=400 -->\n[TO] [ANY AVAILABLE EXECUTOR]\n",
              "labels": [{"name": "agent-any"}, {"name": "triage-agent-task"}]},
        431: {"number": 431, "state": "open", "title": "[ANY AGENT] Investigate docs",
              "body": "please do the thing", "labels": [{"name": "agent-any"}]},
        432: {"number": 432, "state": "open",
              "title": "[ANY AGENT][REQUESTED] Resolve Teamchat issue #431: Investigate docs",
              "body": "<!-- triage-agent-task:v2 source=431 -->\n[TO] [ANY AVAILABLE EXECUTOR]\n",
              "labels": [{"name": "agent-any"}, {"name": "triage-agent-task"}]},
    })
    assert report["errors"] == 0
    assert report["duplicates_closed"] == 1
    assert report["new_handoffs_created"] == 0
    assert state["issues"][432]["state"] == "closed"
    assert state["issues"][432]["state_reason"] == "not_planned"
    assert state["issues"][431]["state"] == "open"
    assert state["issues"][401]["state"] == "open"
    assert state["issues"][400]["state"] == "open"
    assert any("triage-agent-duplicate:v1 wrapper=432 source=431" in item["body"]
               for item in state["comments"][432])
    assert any("triage-agent-route:v1" in item["body"] for item in state["comments"][431])
    assert any("triage-agent-route:v1" in item["body"] for item in state["comments"][401])
    assert not any(item[0] == "POST" and item[1].endswith("/issues") for item in state["writes"])
    closed = next(item for item in report["records"] if item.get("task_issue") == 432
                  and item["status"] == "DUPLICATE_CLOSED")
    assert closed["readback_pass"] is True
    assert closed["readbacks"] == 2
    source = next(item for item in report["records"] if item["source_issue"] == 400 and item.get("task_issue") == 401
                  and item["status"] == "AWAITING_AGENT_CLAIM")
    assert any("re-pick" in action for action in source["actions"])


def test_claimed_wrapper_is_not_rerouted(monkeypatch, tmp_path):
    from triage_agent import github_intake

    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setattr(github_intake, "OWNER", "owner")
    monkeypatch.setattr(github_intake, "REPO", "repo")
    fake_gh, fake_pages, seeded = _fake_github(issues={
        450: {"number": 450, "state": "open", "title": "[ANY AGENT] already claimed",
              "body": "work", "labels": [{"name": "agent-any"}]},
    })
    seeded["comments"][450].append({
        "id": 1, "user": {"login": "claude-user"},
        "body": "[STATUS] CLAIMED\n[ACTIVE_OWNER] CLAUDE\nACTOR_PRINCIPAL: claude-user\n",
    })
    monkeypatch.setattr(github_intake, "gh", fake_gh)
    monkeypatch.setattr(github_intake, "pages", fake_pages)
    github_intake.main()
    report = json.loads((tmp_path / "triage-report.json").read_text())
    assert report["backlog_routed"] == 0
    assert report["errors"] == 0
    record = next(item for item in report["records"] if item["source_issue"] == 450)
    assert record["status"] == "AGENT_CLAIMED"
    assert record["assigned_to"] == "claude-user"
    assert len(seeded["comments"][450]) == 1


def test_candidate_batch_defers_the_rest(monkeypatch, tmp_path):
    report, state = _run_intake(
        monkeypatch, tmp_path,
        {number: {"number": number, "state": "open", "title": f"Doc gap {number}",
                  "body": "read only", "labels": []}
         for number in (201, 202, 203)},
        env={"TRIAGE_CANDIDATE_BATCH": "1"},
    )
    assert report["new_handoffs_created"] == 1
    assert report["eligible_issues_without_existing_handoff"] == 3
    assert report["per_run_handoff_cap"] == 1
    created = next(item for item in report["records"] if item["status"] == "AWAITING_AGENT_CLAIM")
    assert created["source_issue"] == 201
    assert created["readback_pass"] is True
    deferred = [item["source_issue"] for item in report["records"] if item["status"] == "DEFERRED"]
    assert deferred == [202, 203]
    assert set(state["issues"]) == {201, 202, 203, created["task_issue"]}


def test_dry_run_plans_a_handoff_without_writes(monkeypatch, tmp_path):
    report, state = _run_intake(
        monkeypatch, tmp_path,
        {501: {"number": 501, "state": "open", "title": "Investigate a documentation gap",
               "body": "Read-only.", "labels": []}},
        env={"TRIAGE_DRY_RUN": "1"},
    )
    assert report["dry_run"] is True
    assert report["new_handoffs_created"] == 0
    assert report["errors"] == 0
    assert state["writes"] == []
    assert 502 not in state["issues"]
    record = report["records"][0]
    assert record["status"] == "DRY_RUN_PLANNED"
    assert record["delegated_to"] == "GROK"
    assert record["inference"] == "skipped"
    assert record["readback_pass"] is False
    assert record["planned_title"].startswith("[GROK][REQUESTED]")


def test_invalid_gemini_json_still_writes_a_handoff(monkeypatch, tmp_path):
    from icarus.core import runtime
    from triage_agent import gemini_route

    def garbage(method, url, body=None, timeout=60):
        response = {"candidates": [{"content": {"parts": [{"text": "nope"}]}}]}
        return 200, json.dumps(response)

    monkeypatch.setattr(gemini_route, "gemini_candidates", lambda: (["gemini-3.5-flash-lite"], ""))
    monkeypatch.setattr(runtime, "http", garbage)
    runtime.STATE["calls"] = 0
    report, state = _run_intake(
        monkeypatch, tmp_path,
        {15: {"number": 15, "state": "open", "title": "Needs a chair", "body": "work", "labels": []}},
        env={"GEMINI_API_KEY": "test-gemini-key"},
    )
    assert report["new_handoffs_created"] == 1
    assert report["inference_failed"] == 1
    record = next(item for item in report["records"] if item["status"] == "AWAITING_AGENT_CLAIM")
    assert record["inference"] == "failed"
    assert record["inference_error"] == "invalid route JSON"
    assert record["delegated_to"] in {"CLAUDE", "GROK"}
    assert record["readback_pass"] is True
    assert "<!-- triage-agent-task:v2 source=15 -->" in state["issues"][record["task_issue"]]["body"]


def test_stale_tracker_precondition_defers_only_while_the_task_is_open(capsys):
    from triage_agent import github_intake

    pre = _load_fix("stale_tracker_close_precondition")
    assert pre.NOT_APPLICABLE_EXIT == github_intake.NOT_APPLICABLE_EXIT
    open_repo = _tracker_repo(tracked_state="open", reason=None)
    assert _run(pre, open_repo) == github_intake.NOT_APPLICABLE_EXIT
    assert open_repo.posts == []
    printed = capsys.readouterr().out
    assert "still open" in printed and "Nothing changed" in printed
    assert _run(pre, _tracker_repo()) == 0
    for repo in (_tracker_repo(reason="not_planned"),
                 _tracker_repo(tracked_pr=True),
                 _tracker_repo(title="[T1] [PARTIAL] Compliance tracker: Claude scheduled run 28 Nov (#308, PR #310)")):
        assert _run(pre, repo) == 1
        assert repo.posts == []


def _sample_recipe_block() -> str:
    return (
        "ID: sample-fix\n"
        "MATCH_TERMS: compliance tracker for task #\n"
        "PRECONDITION: triage_agent/fixes/pre.py\n"
        "ACTION: triage_agent/fixes/act.py\n"
        "CHECK: triage_agent/fixes/chk.py\n"
    )


def _write_sample_scripts(tmp_path, action="print('act')\n"):
    fixes = tmp_path / "triage_agent" / "fixes"
    fixes.mkdir(parents=True)
    (fixes / "pre.py").write_text("print('pre')\n", encoding="utf-8")
    (fixes / "act.py").write_text(action, encoding="utf-8")
    (fixes / "chk.py").write_text("print('chk')\n", encoding="utf-8")


def _bind_github(monkeypatch, issues):
    from triage_agent import github_intake

    monkeypatch.setattr(github_intake, "OWNER", "owner")
    monkeypatch.setattr(github_intake, "REPO", "repo")
    fake_gh, fake_pages, state = _fake_github(issues=issues)
    monkeypatch.setattr(github_intake, "gh", fake_gh)
    monkeypatch.setattr(github_intake, "pages", fake_pages)
    return state


def test_not_applicable_precondition_writes_no_marker_and_retries(monkeypatch, tmp_path):
    from triage_agent import github_intake

    monkeypatch.chdir(tmp_path)
    _write_sample_scripts(tmp_path)
    state = _bind_github(monkeypatch, {
        301: {"number": 301, "state": "open", "title": "Compliance tracker for task #298",
              "body": "", "labels": []},
    })
    calls = []

    def fake_run(path, number):
        calls.append(path)
        assert state["comments"][number] == []
        assert path.endswith("pre.py")
        return github_intake.NOT_APPLICABLE_EXIT, "tracked task #298 is still open. Nothing changed."

    monkeypatch.setattr(github_intake, "run_fix_script", fake_run)
    block = _sample_recipe_block()
    first = github_intake.attempt_fix(301, block)
    assert first["outcome"] == "NOT_APPLICABLE"
    assert "will retry" in first["reason"]
    assert state["comments"][301] == []
    assert state["issues"][301]["state"] == "open"
    second = github_intake.attempt_fix(301, block)
    assert second["outcome"] == "NOT_APPLICABLE"
    assert calls == ["triage_agent/fixes/pre.py", "triage_agent/fixes/pre.py"]
    assert state["writes"] == []


def test_precondition_and_action_failures_are_checkpointed_once(monkeypatch, tmp_path):
    from triage_agent import github_intake

    monkeypatch.chdir(tmp_path)
    _write_sample_scripts(tmp_path)
    state = _bind_github(monkeypatch, {
        301: {"number": 301, "state": "open", "title": "Compliance tracker for task #298",
              "body": "", "labels": []},
    })
    seen = []

    def fail_pre(path, number):
        seen.append(path)
        bodies = [item["body"] for item in state["comments"][number]]
        assert bodies == []
        return 1, "tracked task was closed as not_planned"

    monkeypatch.setattr(github_intake, "run_fix_script", fail_pre)
    failed = github_intake.attempt_fix(301, _sample_recipe_block())
    assert failed["outcome"] == "FAILED"
    assert failed["reason"] == "precondition exited 1"
    bodies = [item["body"] for item in state["comments"][301]]
    assert any("attempt started" in body and "recipe=" + failed["recipe_digest"] in body for body in bodies)
    assert any("FAILED at precondition" in body and "exit code 1" in body for body in bodies)
    assert not any("FAILED at action" in body for body in bodies)
    seen.clear()
    again = github_intake.attempt_fix(301, _sample_recipe_block())
    assert again["outcome"] == "ALREADY_ATTEMPTED"
    assert seen == []

    state["comments"][301].clear()
    order = []

    def fail_action(path, number):
        order.append(path)
        bodies = [item["body"] for item in state["comments"][number]]
        if path.endswith("pre.py"):
            assert bodies == []
            return 0, "applicable"
        assert path.endswith("act.py")
        assert any("attempt started" in body for body in bodies)
        assert not any("FAILED" in body for body in bodies)
        return 1, "boom"

    monkeypatch.setattr(github_intake, "run_fix_script", fail_action)
    action_failed = github_intake.attempt_fix(301, _sample_recipe_block())
    assert action_failed["outcome"] == "FAILED"
    assert action_failed["reason"] == "action exited 1"
    assert order == ["triage_agent/fixes/pre.py", "triage_agent/fixes/act.py"]
    bodies = [item["body"] for item in state["comments"][301]]
    assert any("FAILED at action" in body and "exit code 1" in body for body in bodies)
    order.clear()
    assert github_intake.attempt_fix(301, _sample_recipe_block())["outcome"] == "ALREADY_ATTEMPTED"
    assert order == []


def test_recipe_without_precondition_still_checkpoints_before_the_action(monkeypatch, tmp_path):
    from triage_agent import github_intake

    monkeypatch.chdir(tmp_path)
    fixes = tmp_path / "triage_agent" / "fixes"
    fixes.mkdir(parents=True)
    (fixes / "act.py").write_text("print('act')\n", encoding="utf-8")
    (fixes / "chk.py").write_text("print('chk')\n", encoding="utf-8")
    block = (
        "ID: sample-fix\n"
        "MATCH_TERMS: compliance tracker for task #\n"
        "ACTION: triage_agent/fixes/act.py\n"
        "CHECK: triage_agent/fixes/chk.py\n"
    )
    state = _bind_github(monkeypatch, {
        12: {"number": 12, "state": "open", "title": "Compliance tracker for task #9",
            "body": "", "labels": []},
    })

    def fake_run(path, number):
        bodies = [item["body"] for item in state["comments"][number]]
        assert any("attempt started" in body for body in bodies)
        assert path.endswith("act.py")
        return 1, "boom"

    monkeypatch.setattr(github_intake, "run_fix_script", fake_run)
    result = github_intake.attempt_fix(12, block)
    assert result["outcome"] == "FAILED"
    assert result["reason"] == "action exited 1"
    assert "PRECONDITION" not in github_intake.parse_recipe(block)


def test_editing_a_recipe_script_changes_the_version_hash(monkeypatch, tmp_path):
    from triage_agent import github_intake

    monkeypatch.chdir(tmp_path)
    _write_sample_scripts(tmp_path, action="print('v1')\n")
    block = _sample_recipe_block()
    first = github_intake.parse_recipe(block)
    (tmp_path / "triage_agent" / "fixes" / "act.py").write_text("print('v2')\n", encoding="utf-8")
    second = github_intake.parse_recipe(block)
    assert first["digest"] != second["digest"]
    state = _bind_github(monkeypatch, {
        301: {"number": 301, "state": "open", "title": "Compliance tracker for task #298",
              "body": "", "labels": []},
    })
    state["comments"][301].append({
        "user": {"login": "github-actions[bot]"},
        "body": github_intake.ATTEMPT_MARKER.format(number=301, digest=first["digest"])
        + "\n**Recorded fix sample-fix: FAILED at action** (exit code 1).",
    })
    calls = []

    def fake_run(path, number):
        calls.append((number, path))
        return github_intake.NOT_APPLICABLE_EXIT, "tracked task #298 is still open"

    monkeypatch.setattr(github_intake, "run_fix_script", fake_run)
    result = github_intake.attempt_fix(301, block)
    assert result["outcome"] == "NOT_APPLICABLE"
    assert result["recipe_digest"] == second["digest"]
    assert calls == [(301, "triage_agent/fixes/pre.py")]
    assert len(state["comments"][301]) == 1
    state["comments"][301].append({
        "user": {"login": "github-actions[bot]"},
        "body": github_intake.ATTEMPT_MARKER.format(number=301, digest=second["digest"])
        + "\n**Recorded fix sample-fix: attempt started.**",
    })
    blocked = github_intake.attempt_fix(301, block)
    assert blocked["outcome"] == "ALREADY_ATTEMPTED"
    assert calls == [(301, "triage_agent/fixes/pre.py")]


def test_live_failed_markers_do_not_block_the_current_stale_tracker_recipe(monkeypatch):
    """Run 48115726040 left FAILED markers for digest 4c0a6804ebef459d on #301, #305 and #307."""
    from triage_agent import github_intake

    root = Path(__file__).resolve().parents[1]
    monkeypatch.chdir(root)
    training = {"TRAINING_MATRIX.md": (root / "TRAINING_MATRIX.md").read_text(encoding="utf-8")}
    block = github_intake.documented_recipe_for(
        {"title": "Compliance tracker for task #298", "body": ""}, training)
    recipe = github_intake.parse_recipe(block, root=root)
    assert recipe["digest"] != "4c0a6804ebef459d"
    state = _bind_github(monkeypatch, {
        number: {"number": number, "state": "open",
                 "title": f"Compliance tracker for task #{number}", "body": "", "labels": []}
        for number in (301, 305, 307)
    })
    for number, tracked in ((301, 298), (305, 302), (307, 146)):
        marker = github_intake.ATTEMPT_MARKER.format(number=number, digest="4c0a6804ebef459d")
        state["comments"][number].extend([
            {"user": {"login": "github-actions[bot]"},
             "body": f"{marker}\n**Recorded fix stale-compliance-tracker: attempt started.**"},
            {"user": {"login": "github-actions[bot]"},
             "body": ("**Recorded fix stale-compliance-tracker: FAILED at action** (exit code 1).\n"
                      f"NOT APPLICABLE to #{number}: tracked task #{tracked} is still open. Nothing changed.")},
        ])
    calls = []

    def fake_run(path, number):
        calls.append((number, path))
        return github_intake.NOT_APPLICABLE_EXIT, f"tracked task is still open on #{number}"

    monkeypatch.setattr(github_intake, "run_fix_script", fake_run)
    for number in (301, 305, 307):
        result = github_intake.attempt_fix(number, block)
        assert result["outcome"] == "NOT_APPLICABLE"
        assert result["recipe_digest"] == recipe["digest"]
        assert len(state["comments"][number]) == 2
        assert not any("FAILED" in item["body"] and "recipe=" + recipe["digest"] in item["body"]
                       for item in state["comments"][number])
    assert [path for _, path in calls] == ["triage_agent/fixes/stale_tracker_close_precondition.py"] * 3
    state["comments"][301].append({
        "user": {"login": "github-actions[bot]"},
        "body": github_intake.ATTEMPT_MARKER.format(number=301, digest=recipe["digest"])
        + "\n**Recorded fix stale-compliance-tracker: attempt started.**",
    })
    blocked = github_intake.attempt_fix(301, block)
    assert blocked["outcome"] == "ALREADY_ATTEMPTED"
    assert len(calls) == 3


def _tracker_with_task(source, task, tracked):
    return {
        source: {"number": source, "state": "open",
                 "title": f"Compliance tracker for task #{tracked}", "body": "", "labels": []},
        task: {"number": task, "state": "open",
               "title": f"[GROK][REQUESTED] Resolve Teamchat issue #{source}",
               "body": f"<!-- triage-agent-task:v2 source={source} -->\n[TO] [GROK]\n",
               "labels": [{"name": "agent-grok"}, {"name": "triage-agent-task"}]},
    }


def test_recipe_failures_count_failed_attempts_and_ignore_not_applicable(monkeypatch, tmp_path):
    from triage_agent import github_intake

    _write_sample_scripts(tmp_path)
    training = (
        "# training\n"
        "TRIAGE_RECIPE_BEGIN\n"
        + _sample_recipe_block()
        + "TRIAGE_RECIPE_END\n"
    )
    monkeypatch.setattr(github_intake, "read_training_sources",
                        lambda: {"TRAINING_MATRIX.md": training, "icarus/memory/learned.md": ""})
    calls = []

    def fake_run(path, number):
        calls.append((number, path))
        if path.endswith("pre.py"):
            if number in (305, 320):
                return github_intake.NOT_APPLICABLE_EXIT, f"tracked task for #{number} is still open"
            return 0, "applicable"
        if path.endswith("act.py"):
            if number == 301:
                return 1, "boom"
            return 0, "posted evidence"
        return 0, "check passed"

    monkeypatch.setattr(github_intake, "run_fix_script", fake_run)
    summary = tmp_path / "summary.md"
    issues = {}
    issues.update(_tracker_with_task(301, 401, 298))
    issues.update(_tracker_with_task(305, 405, 302))
    issues.update(_tracker_with_task(307, 407, 146))
    issues[320] = {"number": 320, "state": "open", "title": "Compliance tracker for task #9",
                   "body": "", "labels": []}
    report, state = _run_intake(
        monkeypatch, tmp_path, issues, env={"GITHUB_STEP_SUMMARY": str(summary)},
    )
    assert report["errors"] == 0
    assert report["recipe_failures"] == 1
    by_source = {item["source_issue"]: item for item in report["records"] if item["source_issue"] in (301, 305, 307, 320)}
    assert by_source[301]["attempt"]["outcome"] == "FAILED"
    assert by_source[301]["status"] == "AWAITING_AGENT_CLAIM"
    assert by_source[305]["attempt"]["outcome"] == "NOT_APPLICABLE"
    assert by_source[307]["status"] == "CLEARED_BY_RECORDED_FIX"
    assert by_source[307]["attempt"]["outcome"] == "CLEARED"
    assert by_source[320]["attempt"]["outcome"] == "NOT_APPLICABLE"
    assert state["issues"][307]["state"] == "closed"
    assert state["issues"][301]["state"] == "open"
    assert state["issues"][305]["state"] == "open"
    failed_bodies = [item["body"] for item in state["comments"][301]]
    assert any("attempt started" in body for body in failed_bodies)
    assert any("FAILED at action" in body for body in failed_bodies)
    assert state["comments"][305] == []
    task_note = " ".join(item["body"] for item in state["comments"][401])
    assert "FAILED" in task_note
    assert not any("Recorded fix" in item["body"] for item in state["comments"][405])
    handoff = next(item for item in report["records"] if item["source_issue"] == 320 and item.get("task_issue"))
    handoff_body = state["issues"][handoff["task_issue"]]["body"]
    assert "later triage run may retry" in handoff_body
    assert "Do not repeat it unchanged" not in handoff_body
    assert "Recorded-fix failures: **1**" in summary.read_text(encoding="utf-8")
    assert [number for number, path in calls if path.endswith("act.py")] == [301, 307]
    assert 305 not in {number for number, path in calls if path.endswith("act.py")}
    assert 320 not in {number for number, path in calls if path.endswith("act.py")}


def test_active_executor_publishes_recipe_failures_without_counting_them_as_errors(monkeypatch, tmp_path, capsys):
    from triage_agent import active_executor

    monkeypatch.chdir(tmp_path)
    payload = {
        "repository": "owner/repo",
        "dry_run": False,
        "new_handoffs_created": 1,
        "errors": 0,
        "recipe_failures": 2,
        "records": [
            {"source_issue": 301, "status": "AWAITING_AGENT_CLAIM", "readback_pass": True,
             "attempt": {"outcome": "FAILED", "reason": "action exited 1"}},
        ],
    }
    (tmp_path / "triage-report.json").write_text(json.dumps(payload), encoding="utf-8")
    active_executor.main()
    published = json.loads((tmp_path / "active-resolution-report.json").read_text(encoding="utf-8"))
    assert published["recipe_failures"] == 2
    assert published["errors"] == 0
    assert published["status"] == "HANDOFFS_RECORDED"
    assert "recorded-fix attempt(s) failed" in capsys.readouterr().out


def test_active_executor_publishes_named_routes(monkeypatch, tmp_path):
    from triage_agent import active_executor

    monkeypatch.chdir(tmp_path)
    payload = {
        "repository": "owner/repo",
        "dry_run": False,
        "open_issues_found": 1,
        "eligible_issues_without_existing_handoff": 1,
        "new_handoffs_created": 1,
        "backlog_routed": 1,
        "duplicates_closed": 1,
        "deferred_to_next_run": 4,
        "source_issues_closed": 0,
        "errors": 0,
        "inference_gemini": 1,
        "inference_skipped": 1,
        "inference_failed": 0,
        "gemini_primary_model": "gemini-3.5-flash-lite",
        "records": [
            {"source_issue": 1, "task_issue": 2, "status": "AWAITING_AGENT_CLAIM",
             "readback_pass": True, "delegated_to": "CLAUDE"},
            {"source_issue": 9, "task_issue": 9, "status": "ROUTED", "readback_pass": True},
        ],
    }
    (tmp_path / "triage-report.json").write_text(json.dumps(payload), encoding="utf-8")
    active_executor.main()
    published = json.loads((tmp_path / "active-resolution-report.json").read_text(encoding="utf-8"))
    assert published["status"] == "HANDOFFS_RECORDED"
    assert published["readbacks_passed"] == 2
    assert published["backlog_routed"] == 1
    assert published["duplicates_closed"] == 1
    assert published["agent_route"] == "CLAUDE or GROK (Gemini JSON, deterministic fallback)"
    assert published["resolution_claimed"] is False
    assert published["recipe_failures"] == 0
    assert published["errors"] == 0


def test_live_workflow_injects_gemini_key_and_keeps_live_writes():
    text = Path(".github/workflows/triage-agent-live.yml").read_text(encoding="utf-8")
    assert 'cron: "7 */4 * * *"' in text
    assert "GEMINI_API_KEY: ${{ secrets.GEMINI_API_KEY }}" in text
    # Scheduled runs stay live; only a manual dispatch can turn on dry-run.
    assert "TRIAGE_DRY_RUN: ${{ github.event_name == 'workflow_dispatch' && inputs.dry_run && '1' || '' }}" in text
    assert "default: true" in text.split("workflow_dispatch:", 1)[1].split("permissions:", 1)[0]
    assert "python3 -m triage_agent.github_intake" in text


# --- one-chair routing backstop (NOT-65) -------------------------------------

def _routed(number, chair, **extra):
    issue = {"number": number, "title": f"Task {number}", "body": "plain work", "labels": []}
    issue.update(extra)
    route = {"to": chair, "priority": "P2", "scope": f"scope {number}", "reason": "gemini said so",
             "inference": "gemini", "inference_error": None, "model": "m"}
    return issue, route


def _chairs(batch):
    return {int(issue["number"]): route["to"] for issue, route in batch}


def test_one_chair_batch_is_resplit_by_issue_number_parity():
    from triage_agent.gemini_route import rebalance_batch

    batch = [_routed(number, "CLAUDE") for number in (10, 11, 12, 13)]
    rebalance_batch(batch, ("CLAUDE", "GROK"))
    assert _chairs(batch) == {10: "CLAUDE", 11: "GROK", 12: "CLAUDE", 13: "GROK"}
    moved = [route for issue, route in batch if route["to"] == "GROK"]
    assert all(route["rebalanced_from"] == "CLAUDE" for route in moved)
    assert all("rebalanced: batch routed 100% to CLAUDE" in route["reason"] for route in moved)
    kept = [route for issue, route in batch if route["to"] == "CLAUDE"]
    assert all("rebalanced_from" not in route and "rebalanced" not in route["reason"] for route in kept)


def test_all_grok_batch_is_resplit_too():
    from triage_agent.gemini_route import rebalance_batch

    batch = [_routed(number, "GROK") for number in (20, 21)]
    rebalance_batch(batch, ("CLAUDE", "GROK"))
    assert _chairs(batch) == {20: "CLAUDE", 21: "GROK"}


def test_a_batch_that_is_already_split_is_untouched():
    from triage_agent.gemini_route import rebalance_batch

    batch = [_routed(10, "CLAUDE"), _routed(12, "GROK"), _routed(14, "CLAUDE")]
    before = [dict(route) for _issue, route in batch]
    rebalance_batch(batch, ("CLAUDE", "GROK"))
    assert [route for _issue, route in batch] == before


def test_backstop_needs_two_issues_and_both_chairs():
    from triage_agent.gemini_route import rebalance_batch

    one = [_routed(11, "CLAUDE")]
    rebalance_batch(one, ("CLAUDE", "GROK"))
    assert one[0][1]["to"] == "CLAUDE"
    only = [_routed(10, "CLAUDE"), _routed(11, "CLAUDE")]
    rebalance_batch(only, ("CLAUDE",))
    assert _chairs(only) == {10: "CLAUDE", 11: "CLAUDE"}
    assert rebalance_batch([], ("CLAUDE", "GROK")) == []


def test_explicit_to_chairs_and_route_markers_are_left_untouched():
    from triage_agent.gemini_route import pinned_chairs, rebalance_batch

    batch = [
        _routed(11, "CLAUDE", body="[TO] [CLAUDE]\nplease review"),
        _routed(13, "CLAUDE", body="<!-- triage-agent-route:v1 issue=13 to=CLAUDE -->\nold route"),
        _routed(15, "CLAUDE"),
        _routed(17, "CLAUDE"),
    ]
    rebalance_batch(batch, ("CLAUDE", "GROK"))
    assert _chairs(batch) == {11: "CLAUDE", 13: "CLAUDE", 15: "GROK", 17: "GROK"}
    assert "rebalanced_from" not in batch[0][1] and "rebalanced_from" not in batch[1][1]
    assert pinned_chairs({"title": "x", "body": "[to] [grok]"}) == {"GROK"}
    # A quoted or code-formatted mention is not an explicit chair.
    assert pinned_chairs({"title": "x", "body": 'say `[TO] [CLAUDE]` or "[TO] [GROK]"'}) == set()


def test_all_pinned_batch_stays_as_the_issues_asked():
    from triage_agent.gemini_route import rebalance_batch

    batch = [_routed(number, "CLAUDE", body="[TO] [CLAUDE]") for number in (30, 31)]
    rebalance_batch(batch, ("CLAUDE", "GROK"))
    assert _chairs(batch) == {30: "CLAUDE", 31: "CLAUDE"}


def test_same_parity_batch_still_gives_the_other_chair_a_share():
    from triage_agent.gemini_route import rebalance_batch

    batch = [_routed(number, "CLAUDE") for number in (2, 4, 6, 8)]
    rebalance_batch(batch, ("CLAUDE", "GROK"))
    assert _chairs(batch) == {2: "GROK", 4: "CLAUDE", 6: "GROK", 8: "CLAUDE"}
    assert all("alternating issue order" in route["reason"]
               for _issue, route in batch if route["to"] == "GROK")
    flipped = [_routed(number, "GROK") for number in (2, 4)]
    rebalance_batch(flipped, ("CLAUDE", "GROK"))
    assert set(_chairs(flipped).values()) == {"CLAUDE", "GROK"}


def test_resplit_never_moves_an_issue_to_the_chair_it_bars_from_grading():
    from triage_agent.gemini_route import rebalance_batch

    barred = _routed(11, "CLAUDE", body="Author (Grok) cannot grade this review.")
    free = _routed(13, "CLAUDE")
    batch = [barred, free, _routed(12, "CLAUDE")]
    rebalance_batch(batch, ("CLAUDE", "GROK"))
    assert _chairs(batch)[11] == "CLAUDE"
    assert _chairs(batch)[13] == "GROK"


def test_live_backlog_batch_sent_all_to_one_chair_is_resplit_with_matching_markers(monkeypatch, tmp_path):
    from triage_agent import github_intake

    def all_claude(issue, agents=None):
        return _routed(int(issue["number"]), "CLAUDE")[1]

    monkeypatch.setattr(github_intake.gemini_route, "decide", all_claude)
    issues = {number: {"number": number, "state": "open", "title": f"[ANY AGENT] waiting {number}",
                       "body": "stuck", "labels": [{"name": "agent-any"}]}
              for number in (10, 11, 12, 13)}
    report, state = _run_intake(monkeypatch, tmp_path, issues)
    routed = {item["task_issue"]: item for item in report["records"] if item["status"] == "ROUTED"}
    assert {number: item["delegated_to"] for number, item in routed.items()} == {
        10: "CLAUDE", 11: "GROK", 12: "CLAUDE", 13: "GROK"}
    assert report["errors"] == 0 and report["routes_rebalanced"] == 2
    assert routed[11]["rebalanced_from"] == "CLAUDE" and "rebalanced_from" not in routed[10]
    note = state["comments"][11][0]["body"]
    assert "<!-- triage-agent-route:v1 issue=11 to=GROK -->" in note
    assert "[TO] [GROK]" in note and "rebalanced" in note
    assert "<!-- triage-agent-route:v1 issue=10 to=CLAUDE -->" in state["comments"][10][0]["body"]
    assert {"agent-grok", "agent-routed"} <= {item["name"] for item in state["issues"][11]["labels"]}
    assert all(item["readback_pass"] is True for item in routed.values())


def test_live_handoff_batch_sent_all_to_one_chair_opens_handoffs_for_both(monkeypatch, tmp_path):
    from triage_agent import github_intake

    monkeypatch.setattr(github_intake.gemini_route, "decide",
                        lambda issue, agents=None: _routed(int(issue["number"]), "CLAUDE")[1])
    report, state = _run_intake(monkeypatch, tmp_path, {
        number: {"number": number, "state": "open", "title": f"Doc gap {number}",
                 "body": "read only", "labels": []}
        for number in (201, 202, 203)})
    created = [item for item in report["records"] if item["status"] == "AWAITING_AGENT_CLAIM"]
    assert {item["source_issue"]: item["delegated_to"] for item in created} == {
        201: "GROK", 202: "CLAUDE", 203: "GROK"}
    assert report["new_handoffs_created"] == 3 and report["routes_rebalanced"] == 2
    for item in created:
        task = state["issues"][item["task_issue"]]
        assert f"[TO] [{item['delegated_to']}]" in task["body"]
        assert task["title"].startswith(f"[{item['delegated_to']}]")


def test_split_batch_from_the_router_reports_no_rebalance(monkeypatch, tmp_path):
    issues = {number: {"number": number, "state": "open", "title": f"[ANY AGENT] waiting {number}",
                       "body": "stuck", "labels": [{"name": "agent-any"}]}
              for number in (10, 11)}
    report, _state = _run_intake(monkeypatch, tmp_path, issues)
    assert report["routes_rebalanced"] == 0
    assert {item["delegated_to"] for item in report["records"] if item["status"] == "ROUTED"} == {"CLAUDE", "GROK"}
