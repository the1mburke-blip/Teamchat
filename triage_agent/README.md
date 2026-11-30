# Isolated Triage Agent Runtime

This package is a standalone triage coordinator. It does not import, invoke, or
modify the operational Icarus runtime, the GAS project, existing Icarus triggers,
or existing Icarus workflows.

## Current behaviour

- Validates incoming task records and rejects malformed or protected targets.
- Assigns a deterministic priority and risk classification.
- Selects a registered adapter only when it supports every requested capability.
- Queues work when no compatible adapter is connected.
- Requires explicit owner approval and a separate dispatch call before execution.
- Requires an independent verifier and evidence before returning PASS.
- Records PARTIAL/BLOCKED outcomes instead of upgrading unverified work to PASS.

## Extension points

An executor is a callable accepting a Task and returning ExecutionResult.
A verifier is a separate callable accepting the task and execution result and
returning VerificationResult.

A future Codex, Claude Agent SDK, or other harness integration belongs in a
separate adapter module. A future GAS integration should call the existing GAS
entry points through a separately reviewed bridge; this package does not call
Google APIs and contains no credentials.

## Hard boundary

The policy rejects write targets under icarus/, .github/, dsh/cordis/, .git/,
and local environment-secret files. This is intentionally conservative until
the isolated runtime has been reviewed and the exact GAS integration contract
has been approved.

## Run tests

    python -m pytest -q tests/test_triage_agent.py
