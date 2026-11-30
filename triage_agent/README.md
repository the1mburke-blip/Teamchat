# Isolated Triage Agent Runtime

This package is a standalone triage coordinator. It does not import, invoke, or
modify the operational Icarus runtime, the GAS project, existing Icarus triggers,
or existing Icarus workflows.

## Current behaviour

- Validates incoming task records and rejects malformed or protected targets.
- Assigns a deterministic priority and risk classification.
- Executes GitHub-native issue intake and triage through its built-in executor.
- Uses external handoff only when a task explicitly requires a capability outside GitHub.
- Selects an external adapter only when it supports every requested external capability.
- Requires explicit owner approval and dispatch before task execution.
- Requires an independent verifier and evidence before returning PASS.
- Records PARTIAL/BLOCKED outcomes instead of upgrading unverified work to PASS.

## Extension points

The built-in triage agent handles GitHub-native issue reading and classification.
External adapters are only for actions that require services or capabilities
outside GitHub. Those tasks are handed off rather than silently treated as
unavailable GitHub work.

An external executor is a callable accepting a Task and returning
ExecutionResult. A verifier is a separate callable accepting the task and
execution result and returning VerificationResult.

## Hard boundary

The policy rejects write targets under icarus/, .github/, dsh/cordis/, .git/,
and local environment-secret files. This is intentionally conservative until
the isolated runtime has been reviewed and the exact GAS integration contract
has been approved.

## Run tests

    python -m pytest -q tests/test_triage_agent.py
