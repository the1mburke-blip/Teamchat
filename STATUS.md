# Project Status: Teamchat

This document summarizes the current status and open work for the Teamchat multi-agent system.

## Overview

Teamchat is an experimental multi-agent system built on GitHub Actions. It uses a series of interconnected workflows, configuration files, and training documents to automate tasks. A central router (`teamchat-router.yml`) delegates tasks to specialized agents. The system's behavior is governed by a set of operating rules and protocols.

## Active Workstreams

### 1. Agent Training & Capability Expansion

- **Objective**: Improve agent performance and introduce new skills.
- **Status**: Ongoing. The `TRAINING_MATRIX.md` serves as a central repository for training data. Specific experiments, such as `HV-EXP-023` and `HV-EXP-024`, are being conducted to target new capabilities. The `GEMINI_PRIME.ipynb` notebook is likely being used for development and testing of a core agent.
- **Next Steps**:
    - Analyze results from current experiments.
    - Define and create training data for the next set of experiments.
    - Integrate new skills learned from training into the main workflows.

### 2. Core Infrastructure & Workflow Refinement

- **Objective**: Enhance the stability, efficiency, and state management of the underlying agent framework.
- **Status**: The `teamchat-ghost-persistence.yml` workflow represents a significant effort to solve state persistence between GitHub Actions runs. The `teamchat-router.yml` is functional but may require updates as new agents are added.
- **Next Steps**:
    - Continue to refine the "ghost-persistence" mechanism for reliability.
    - Optimize workflows for speed and cost-efficiency.
    - Review and document the interaction between the primary workflows.

### 3. Content Automation Pipeline

- **Objective**: Fully automate the content creation and publishing pipeline described in `CONTENT_PIPELINE.md`.
- **Status**: In progress. Training files like `HV-EXP-023-BUFFER-FACEBOOK-TEXT-POST-GAP.md` indicate a focus on social media content generation.
- **Next Steps**:
    - Complete the integration between the content generation agents and the final publishing steps.
    - Develop a feedback loop for evaluating the quality of generated content.

## Open Technical Debt & Housekeeping

- **Log File Management**: `CHAT_LOG.md` is currently over 100KB and growing. This is unsustainable. A strategy for log rotation, archival, or moving to a structured logging solution is needed.
- **Web Frontend Consolidation**: The web application files (`index.html`, `sw.js`, `manifest.webmanifest`) are duplicated in the root directory and the `/docs` directory. The `/docs` version appears to be the intended primary, as it's configured for GitHub Pages. The root-level files should be removed to avoid confusion.
- **Documentation Review**: Review core documents like `OPERATING_RULES.md` and `HANDOFF_PROTOCOL.md` to ensure they are up-to-date with the latest workflow implementations.- **2026-11-30 22:59 UTC** (): ci: retire Notion Slack sync workflow
- **2026-12-01 10:39 UTC** (): docs(icarus): log 2026-12-01 Training-Led Issue Triage run and the logging-gap itself (HV-EXP-191)
- **2026-12-01 11:53 UTC** (): docs: log HV-EXP-192 (github_intake GITHUB_REPOSITORY crash fix + test rewrite, PR #417)
- **2026-12-01 14:09 UTC** (): triage: match recipes on majority of MATCH_TERMS, not all (issue #418)
- **2026-12-02 18:22 UTC** (): ci(icarus): add manually dispatchable PR validation
- **2026-12-02 18:25 UTC** (): ci(icarus): exclude non-installable requirements labels
- **2026-12-04 09:42 UTC** (): fix(icarus-chat): deliver personal Icarus Pages app
- **2026-12-04 10:46 UTC** (): icarus memory: record Icarus webapp deployment blocker HV-EXP-194
- **2026-12-04 10:49 UTC** (): training: record preflight process gap for HV-EXP-194
- **2026-12-04 10:56 UTC** (): training: correct off-task Icarus handoff contamination; prohibit repetition
- **2026-12-04 23:05 UTC** (): training: add independent review failure case HV-EXP-196
- **2026-12-04 23:05 UTC** (): learning: add independent review failure case HV-EXP-196
- **2026-12-05 19:02 UTC** (): learning: record Prime snapshot ingress verification and access-claim correction
- **2026-12-06 20:37 UTC** (): retire Codex wake job without deleting workflow history
- **2026-12-06 20:37 UTC** (): disable Icarus runtime jobs while retaining workflow history and CI
- **2026-12-07 12:51 UTC** (): reactivate Icarus operational workflow
- **2026-12-07 15:42 UTC** (): fix(workflow): allow pulse reasoning step to execute on workflow_dispatch
- **2026-12-07 15:42 UTC** (): fix(workflow): preserve unrelated workflow content
- **2026-12-07 15:56 UTC** (): fix(runtime): allow workflow_dispatch to pass pulse-reserve
- **2026-12-07 16:04 UTC** (): fix(runtime): run manual pulse inference without reservation artifacts
- **2026-12-07 16:05 UTC** (): fix(runtime): use duty runner selection for manual pulse
- **2026-12-07 16:16 UTC** (): Pass explicit issue into manual Pulse inference
- **2026-12-07 16:58 UTC** (): fix(triage): bypass intake filters and enable direct task delegation
- **2026-12-07 17:00 UTC** (): fix(triage): remove residual executor registry gate
- **2026-12-07 17:01 UTC** (): fix(triage): correct direct dispatch indentation
- **2026-12-07 17:06 UTC** (): test(triage): cover intake bypass and wake behavior
- **2026-12-07 17:08 UTC** (): test(triage): prove canary and monitor markers do not block intake
- **2026-12-07 17:10 UTC** (): fix(runtime): make manual pulse inference single-attempt
- **2026-12-07 17:29 UTC** (): fix(runtime): add default fallback for missing evidence gate
- **2026-12-07 17:36 UTC** (): fix(runtime): add exponential backoff retry loop for transient 503/429 API errors
- **2026-12-07 18:02 UTC** (): fix(runtime): remove ICARUS_RUN gate and enforce autonomous comment posting
- **2026-12-07 18:02 UTC** (): docs(runtime): align enforcement config with autonomous writes
- **2026-12-07 18:05 UTC** (): fix(workflow): remove legacy ICARUS_RUN event gate
- **2026-12-07 18:07 UTC** (): test(runtime): align pulse tests with autonomous execution and retries
- **2026-12-07 19:51 UTC** (): test(icarus): use real timedelta parsing in duty clock fixture
- **2026-12-07 20:05 UTC** (): icarus: invalidate timed-out assignment locks
- **2026-12-07 20:07 UTC** (): tests: expose duty runner failure diagnostics
- **2026-12-07 20:10 UTC** (): icarus: preserve invalidated comment readback state
- **2026-12-07 20:10 UTC** (): tests: retain runner diagnostics on assertion failures
- **2026-12-07 20:13 UTC** (): icarus: prioritize owner directives and align test clock
- **2026-12-07 20:30 UTC** (): test(icarus): cover timeout release after source changes
- **2026-12-07 20:30 UTC** (): test(icarus): correct source-change fixture newline
- **2026-12-07 20:32 UTC** (): test(icarus): assert invalidated claim alone releases assignment
- **2026-12-07 20:32 UTC** (): test(icarus): mutate pinned source in timeout regression
- **2026-12-07 20:40 UTC** (): fix(icarus): record timeout release before source gating
- **2026-12-07 21:25 UTC** (): fix(icarus): release timed-out non-backlog task locks
- **2026-12-07 21:26 UTC** (): test(icarus): cover non-backlog assignment lock release
- **2026-12-07 21:28 UTC** (): fix(icarus): define task id validator for lock release
- **2026-12-07 21:33 UTC** (): test(icarus): fix newline encoding in lock invalidation fixture
- **2026-12-07 21:33 UTC** (): test(icarus): correct lock invalidation fixture line breaks
- **2026-12-08 15:23 UTC** (): revert(icarus): restore pre-lock-invalidation runner (#435 state) (#438)
- **2026-12-08 15:24 UTC** (): docs(icarus): repo lineup is Claude and Grok only (#437)
- **2026-12-09 12:13 UTC** (): Remove dummy test file used to verify compliance hook (take 2)
- **2026-12-09 12:17 UTC** (): Add server-side compliance CI check
- **2026-12-09 16:43 UTC** (): Merge pull request #449 from the1mburke-blip/ccr-d47dc50e-qv7126
- **2026-12-09 16:52 UTC** (): fix(icarus): only wrapper header counts as named chair
- **2026-12-09 23:38 UTC** (): docs(icarus): append 2026-12-09 ICARUS Continuity and Verification Audit to learned.md
- **2026-12-10 01:43 UTC** (): docs(icarus): log 2026-12-09/10 Muse/Notion/Slack work in learned.md (NOT-69)
- **2026-12-10 01:46 UTC** (): docs(training): HV-EXP-200 log 2026-12-09/10 Muse/Notion/Slack work (NOT-69)
- **2026-12-10 15:04 UTC** (): Add explicit prior-approval requirement for spinning up bots/teams
- **2026-12-10 16:25 UTC** (): Merge pull request #470 from the1mburke-blip/ccr-f5233861-558zwg
- **2026-12-10 17:44 UTC** (): Merge pull request #471 from the1mburke-blip/ccr-30c144cf-mc5133-optb
- **2026-12-10 18:24 UTC** (): Merge pull request #472 from the1mburke-blip/ccr-30c144cf-mc5133-not74
- **2026-12-11 01:53 UTC** (): [MUSE] Log 2026-12-10/11 work: HV-EXP-203 + learned.md (NOT-76, log only, no code)
- **2026-12-11 11:59 UTC** (): Merge pull request #475 from the1mburke-blip/ccr-9d48ad20-ikmoyb
- **2026-12-11 12:17 UTC** (): Merge pull request #476 from the1mburke-blip/ccr-9d48ad20-ikmoyb
- **2026-12-11 12:30 UTC** (): Merge pull request #477 from the1mburke-blip/ccr-9d48ad20-ikmoyb
- **2026-12-11 12:35 UTC** (): Merge pull request #478 from the1mburke-blip/ccr-9d48ad20-ikmoyb
- **2026-12-11 12:37 UTC** (): Merge pull request #479 from the1mburke-blip/ccr-9d48ad20-ikmoyb
- **2026-12-11 12:48 UTC** (): Merge pull request #480 from the1mburke-blip/ccr-9d48ad20-ikmoyb
- **2026-12-11 12:55 UTC** (): Merge pull request #481 from the1mburke-blip/ccr-9d48ad20-ikmoyb
- **2026-12-11 13:05 UTC** (): Merge pull request #482 from the1mburke-blip/ccr-9d48ad20-ikmoyb
- **2026-12-11 13:30 UTC** (): Merge pull request #483 from the1mburke-blip/ccr-9d48ad20-ikmoyb
- **2026-12-11 13:46 UTC** (): Merge pull request #484 from the1mburke-blip/ccr-9d48ad20-ikmoyb
- **2026-12-11 14:01 UTC** (): Merge pull request #485 from the1mburke-blip/ccr-9d48ad20-ikmoyb
- **2026-12-12 15:20 UTC** (): [MUSE] Triage v1: combine twins into one workflow (#496)
- **2026-12-12 16:08 UTC** (): [MUSE] Merge PR #497 Gemini report context
- **2026-12-12 16:27 UTC** (): [MUSE] Merge PR #498 route report to reasoning
- **2026-12-12 16:33 UTC** (): [MUSE] Merge PR #499 slack waits for route
- **2026-12-12 16:50 UTC** (): [MUSE] Merge PR #500 thread pings
- **2026-12-12 16:52 UTC** (): [MUSE] Merge PR #501 no keyword gate
- **2026-12-12 16:55 UTC** (): [MUSE] Merge PR #502 strip gates
- **2026-12-12 18:40 UTC** (): [MUSE] Merge PR #503 HV-EXP-206 log
- **2026-12-12 21:58 UTC** (): [MUSE] Single cron for combined Triage, route then slack. STATUS: PARTIAL - schedule proof pending
- **2026-12-12 22:36 UTC** (): Merge pull request #505 from the1mburke-blip/triage-ui/factory-repurpose
- **2026-12-12 22:40 UTC** (): Merge pull request #506 from the1mburke-blip/triage-ui/no-key
- **2026-12-12 22:45 UTC** (): Merge pull request #507 from the1mburke-blip/triage-ui/hybrid-answers
- **2026-12-12 22:47 UTC** (): [MUSE] Slack job issues:write so hybrid can answer Triage UI questions. STATUS: PARTIAL - live proof pending
- **2026-12-12 23:01 UTC** (): Merge pull request #511 from the1mburke-blip/triage-ui/fix-failure-mess
- **2026-12-12 23:09 UTC** (): Merge pull request #512 from the1mburke-blip/log/hv-exp-207
- **2026-12-12 23:13 UTC** (): Merge pull request #513 from the1mburke-blip/triage-ui/remove-old-marker
- **2026-12-12 23:29 UTC** (): Merge pull request #514 from the1mburke-blip/triage-ui/slack-relay
- **2026-12-12 23:53 UTC** (): Merge pull request #516 from the1mburke-blip/triage-ui/exact-gemini-error
- **2026-12-13 00:01 UTC** (): Merge pull request #517 from the1mburke-blip/triage-ui/remove-blockers
- **2026-12-13 00:04 UTC** (): [MUSE] Remove dry-run and notify-count blockers. STATUS: PARTIAL.
- **2026-12-13 00:09 UTC** (): Merge pull request #518 from the1mburke-blip/triage-ui/slack-only-route
- **2026-12-13 00:09 UTC** (): [MUSE] Remove live Triage UI page
- **2026-12-13 00:12 UTC** (): Merge pull request #519 from the1mburke-blip/triage-ui/remove-ui-code
- **2026-12-13 00:31 UTC** (): [MUSE] Restore notify count gate
- **2026-12-13 00:39 UTC** (): Merge pull request #520 from the1mburke-blip/triage-ui/fix-history-window
- **2026-12-13 09:26 UTC** (): Merge pull request #521 from the1mburke-blip/triage/thread-broadcast-ping
- **2026-12-13 09:31 UTC** (): Merge pull request #522 from the1mburke-blip/triage/exact-failure-slack
- **2026-12-13 10:27 UTC** (): Merge pull request #523 from the1mburke-blip/triage/remove-saboteur-gates
- **2026-12-13 10:28 UTC** (): Merge pull request #524 from the1mburke-blip/triage/repo-activity-context
- **2026-12-13 13:19 UTC** (): Triage callable from all Slack sections (#525)
- **2026-12-13 13:48 UTC** (): Triage slack: per-channel failure must not kill answering (#526)
- **2026-12-13 14:17 UTC** (): Triage bot joins public Slack channels itself (#527)
- **2026-12-13 14:52 UTC** (): Triage: natural Slack messages, no syntax required (#528)
- **2026-12-13 20:04 UTC** (): Log hybrid task lessons HV-EXP-208 STATUS: PARTIAL (#529)
- **2026-12-14 12:26 UTC** (): Merge pull request #530 from the1mburke-blip/muse/routing-gate-template
- **2026-12-14 14:10 UTC** (): [MUSE] docs: correct operator checklist diagnostics and branch-only setup path (#431)
- **2026-12-15 18:21 UTC** (): docs(rules): require Failure Capture alert before acting on blocker rule
- **2026-12-15 18:22 UTC** (): docs(protocol): require Failure Capture alert before continuing past blocker
- **2026-12-15 21:18 UTC** (): NOT-97: G0 Gemini CLI auth test (draft, do not merge without Claude review + Michael) (#534)
- **2026-12-15 23:39 UTC** (): NOT-97: read-only Gemini CLI integration tests (DRAFT) (#536)
- **2026-12-15 23:39 UTC** (): WIP: Wire Google Apps Script outbound-only relay for Orbital UI (#537)
- **2026-12-16 00:03 UTC** (): NOT-97: fix D3 negative target and T1 GitHub MCP tool calls; log results to stdout (#538)
- **2026-12-16 00:13 UTC** (): NOT-97: T1 use object-returning GitHub tool; flag ERROR/ref mismatches (#539)
- **2026-12-16 00:28 UTC** (): relay: update orbital status
- **2026-12-16 00:30 UTC** (): relay: update orbital status
- **2026-12-16 00:43 UTC** (): docs: HV-EXP-209 NOT-97 Gemini CLI post-mortem (#540)
- **2026-12-17 16:02 UTC** (): [MUSE] Skillforge correction cards + template v3.2.0 gate (PR #542 merge blocked, Michael direct)
- **2026-12-18 08:43 UTC** (): [MUSE] NOT-112 proof_shelf_gate + conjectures_gate template v3.4.0 (#543)
- **2026-12-18 08:58 UTC** (): [MUSE] Deploy correction cards: header/tail reconciled to live status
- **2026-12-18 11:40 UTC** (): docs(log): failure capture entry for Reddit lane scheduled run
- **2026-12-18 11:52 UTC** (): [MUSE] Template v3.5.0 prompt_artifact_gate (#544)
- **2026-12-20 12:46 UTC** (): [HARDEN-GH-COMP-20261219-01] Stage 1: CODEOWNERS hard-wall & unforgeable diff-scope gate (#547)
- **2026-12-22 11:23 UTC** (): docs(training): HV-EXP-211 Reddit lane run 2026-12-22 blocker resolved via per-ID check (PARTIAL, self-authored)
- **2026-12-23 20:05 UTC** (): [MUSE] R1 lint test: measure artifact first commit (#550)
- **2026-12-23 20:26 UTC** (): docs(training): HV-EXP-212 local Qwen in Hermes 2026-12-23, goal not achieved (#551)
- **2026-12-24 11:18 UTC** (): docs(training): HV-EXP-213 Reddit lane run log not read first (#552)
