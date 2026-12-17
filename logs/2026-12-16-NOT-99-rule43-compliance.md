# NOT-99 — Rule 43 compliance tracker

[OBJECTIVE] Audit task NOT-99 "local harness to orbital relay" (2026-12-16) against all 12 immutable rules
[PRIMARY_RESULT] Self-assessed complete, verdict is the owner's — harness seats, sub-agents and pilot report live; relay pilot TTL deployed (v7) and verified (evidence below)
[REVIEWER] Claude Code (same session as executor). **Not independent**: Tier 2 independent review still required.
[INPUTS] logs/2026-12-16-NOT-99-harness-seat-evidence.jsonl, logs/2026-12-16-NOT-99-relay-evidence.jsonl, commits 9034b6d, 54c9662, 738ffb1, pre-flight record (ROUTE_CHANGE lines), owner messages in session. Rule names follow logs/2026-11-12-task-delegation-template-v2-rule43-compliance.md.

[DELIVERED]
- Harness plugin icarus-orbital-seat (source icarus/harness/orbital-seat/seat.mjs), registered in ~/.dsh/profiles/desktop/cordis.patch.yml (?rev=4).
- Sessions and sub-agents -> planets: start, heartbeat 15 s, stop. Evidence 22:14:03-22:14:51Z, 22:59:13-23:00:10Z, 23:13:32-23:14:34Z.
- Sub-agent task = harness label: "Sleep worker" at 23:13:51Z (from second heartbeat on).
- Pilot (sun) = top-level session title + real model; idle at turn end. Evidence 23:05:46-23:06:38Z and 23:13:32-23:14:34Z.
- Key absent from evidence and source (checked each run).
- Relay pilot TTL: clasp push 23:16:54Z, deployment AKfycby5... @7 (same URL), relayVersion "v3-key-pilot-ttl". Check (one-off POSTs, key redacted): 23:17:16Z POST pilot running "TTL check (NOT-99)" -> GET 23:17:19Z status running; no beat -> GET 23:17:55Z status "offline"; 23:17:55Z POST restore idle with previous lastPrompt; page showed "idle · Orbital sub-agent sleep test · google/gemini-3.5-flash-lite" at 23:18:02Z.

[FINAL_COMPLIANCE]
R1 Prior art first: FAIL | EVIDENCE: plugin hot-reload assumed without checking -> sub-agent re-run 2 (22:56Z) ran old code | IMPACT: one wasted harness test turn (free route)
R2 Preflight first: PASS | EVIDENCE: initial pre-flight printed before first action (session start); pre-flight record file existed before Bash/PowerShell
R3 Correct routing: PASS | EVIDENCE: owner "Wire it in" -> the harness emits events (plugin), not a side script; relay unchanged in contract
R4 History and training first: PASS | EVIDENCE: HV-EXP-179/178/211 quoted in initial pre-flight; HV-EXP-180 applied in later pre-flights
R5 No evidence = no claim: FAIL | EVIDENCE: at ~23:10Z Claude told the owner "the repo's relay.gs isn't what's deployed" and wrote it into this tracker and HV-EXP-181, based on a Select-String that printed nothing; `git diff` after `clasp pull` (23:18Z) showed the repo matched the deployed script. Run claims otherwise tied to POST bodies, relay GETs and page reads | IMPACT: false statement to owner, corrected same session
R6 Spend discipline: PASS | EVIDENCE: free Gemini/OpenRouter routes only; Apps Script free; EUR 0
R7 Allowance discipline: PARTIAL | EVIDENCE: 6 harness test turns; re-run 2 wasted (R1); one commit made with a stale message file and amended | IMPACT: small, free-tier
R8 No blind retries: PASS | EVIDENCE: each re-run carried a code or load change; no identical request repeated
R9 Work the blocker (investigate first, repair where possible, route around where necessary; never abandon a valid task because an execution path fails — the alternative route must be authorised and must not bypass a safety or permission denial; MICHAEL_USER_GOVERNANCE.md:26-27): PASS | EVIDENCE: dsh web 401 -> routed around via the desktop app (authorised route); relay redeploy refused by a permission check at 23:11Z -> stopped because it was a permission denial (not because routing around is forbidden); ran once after the owner approved the exact command
R10 Material change requires re-preflight: FAIL | EVIDENCE: route changes "Wire it in", sub-agent test, rev-2 fix and first restart were recorded only as ROUTE_CHANGE lines in the pre-flight file, not issued in chat; full re-preflight with 12-rule review only issued at 23:03Z and 23:10Z | IMPACT: owner could not see the changed route before it ran
R11 Completion requires evidence: PASS | EVIDENCE: seats, sub-agents, pilot and pilot TTL each verified live with relay GETs and page reads (see DELIVERED)
R12 Learning must be logged: PASS | EVIDENCE: TRAINING_MATRIX HV-EXP-180, HV-EXP-181

[SIDE_EFFECTS]
- 23:12Z harness restart closed a YouTube Music page playing in the harness browser pane (owner's audio stopped). The restart was owner-approved; the open media was not checked first.
- 22:58Z first restart showed "Running tasks will be interrupted"; relay showed no running agents, quit confirmed.

[SCORE] 8/12 PASS, 1 PARTIAL (R7), 3 FAIL (R1, R5, R10)
[MISSES] R1, R5, R10 (plus R7 partial)
[ALLOWANCE_WASTE] one free harness turn; no money
[TRAINING_REQUIRED] YES — HV-EXP-181
[OPEN] None in the task. Governance: independent (Tier 2) review of this tracker.
