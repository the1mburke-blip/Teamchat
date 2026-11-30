# Isolated Triage Agent Runtime

This package is a standalone triage coordinator. It does not import, invoke, or
modify the operational Icarus runtime, the GAS project, existing Icarus triggers,
or existing Icarus workflows.

## Current behaviour

- Validates incoming task records and rejects malformed or protected targets.
- Assigns a deterministic priority and risk classification.
- Executes GitHub-native issue triage through GitHub API label/comment mutations with independent readback.
- Uses external handoff only when a task explicitly requires a capability outside GitHub.
- Selects an external adapter only when it supports every requested external capability.
- Requires explicit owner approval and dispatch before task execution.
- Requires an injected GitHub executor and independent verifier before runtime dispatch can return PASS.
- Records PARTIAL/BLOCKED outcomes instead of upgrading unverified work to PASS.

## Extension points

The live GitHub Actions runner reads eligible open issues, classifies priority/risk,
applies triage labels, posts one idempotent assessment comment, and verifies both
mutations by fresh GitHub API readback. Explicitly assigned tasks, protected
Icarus/owner-only tasks, and external-service tasks are skipped or handed off.
This is triage execution, not a claim that arbitrary code issues have been fixed.
Code-resolution work requires a task-specific implementation and reviewed PR.

An external executor is a callable accepting a Task and returning
ExecutionResult. A verifier is a separate callable accepting the task and
execution result and returning VerificationResult.

## Hard boundary

The policy rejects write targets under icarus/, .github/, dsh/cordis/, .git/,
and local environment-secret files. The live workflow has issues:write only;
contents remain read-only. It cannot change source code, workflows, Icarus, or GAS.

## Run tests

    python -m pytest -q tests/test_triage_agent.py
