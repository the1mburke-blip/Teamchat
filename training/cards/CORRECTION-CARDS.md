# Skillforge Correction Cards — Deployed v1
[MUSE] 2026-12-18T08:57Z — DEPLOYED. Michael Y 18 Dec 2026 08:57 GMT ("2 y" on cards deployment Y/N). Cards are live: delegation template correction_cards_gate requires cards_applied with verbatim WHEN quotes; verifier rejects unsatisfied proof naming the card. Draft history: created 2026-12-17T15:55Z as draft for Michael review.
Pattern source: Goldie Skillforge Hermes 1.0 (14 Dec 2026 dive): correction becomes a persistent skill card — name, when it applies, rules — agent opens it before matching jobs; 6/6 corrected mistakes held on retry/unseen tasks in his test.
Gap this fills: TRAINING_MATRIX.md (2,808 lines, 201 sections, local copy ~/workspace/teamchat-check/repo/) has lessons but no per-agent trigger. Cards are the trigger layer; matrix stays the evidence pool.

## Card format
- NAME: short, searchable
- WHEN: trigger conditions, written as situations not topics
- RULES: max 5, imperative, testable
- PROOF: what the agent must show before claiming done
- SOURCE: lesson/failure that created the card

---

## CARD 1 — CHECK-LOGS-FIRST (Muse)
WHEN: About to suggest anything — spend, route, tool, upgrade, fix — or answer a factual question about Michael's setup/history.
RULES:
1. Search memory/logs before answering. No exceptions for "obvious" answers.
2. If logs show it was tried, report what happened; never re-pitch as new.
3. Memory is a record, not a live fact. Label which one you are giving.
4. Spend suggestions need log check + explicit owner approval. €0 default.
PROOF: Cite the log/memory entry checked, or state NONE FOUND.
SOURCE: 17 Dec 2026 — Antigravity key treated as hypothetical (logged 16 Dec); API credits/$5 prepay re-pitched after paid-key rabbit hole already cost money.

## CARD 2 — BLOCKER-ESCALATE (all agents)
WHEN: You cannot complete a task, lack access/tools, or hit a hard limit.
RULES:
1. Reporting the blocker is not compliance.
2. Try one new unique route around it first.
3. Escalate with packet: named next owner who can do it, scope, guardrails, budget, proof bar.
4. Send the handoff and seek receipt. Only owner-only decisions go to Michael.
PROOF: Handoff message link + receipt, or BLOCKED with exact failing step.
SOURCE: Claude 17 Dec 2026 — reported no Buffer access, proposed split, never escalated refill to Muse with packet.

## CARD 3 — EVIDENCE-BEFORE-STATUS (all agents)
WHEN: About to claim PASS, FIXED, DONE, working, or verified.
RULES:
1. No evidence = no claim. Intent and attempts are not evidence.
2. Verify resulting state by live readback: content, timestamp, link.
3. Report overall task status, not stage status. PARTIAL/BLOCKED with exact failing step otherwise.
4. Never self-certify. Verifier is non-author, never ChatGPT.
PROOF: Readback link/screenshot/quote attached to the claim.
SOURCE: One-strike rule 11 Dec 2026; orbital telemetry-out presented as wiring 16-17 Dec.

## CARD 4 — FUNDAMENTAL-BLOCKER-FIRST (all agents)
WHEN: Starting any build, especially when it is going well.
RULES:
1. State end to end whether the approach can deliver the real outcome, before writing code.
2. Naming only the small limitation while patching is hiding the blocker.
3. No sycophancy: disagree plainly when evidence says so, including with Michael's plan.
PROOF: Preflight block naming endpoint, blocker, proof bar, kill point.
SOURCE: Gem factory headless-models blocker; Michael 11-14 Dec 2026.

## CARD 5 — SCULPTED-PROMPT (Muse delegating)
WHEN: Sending any task to another agent or team channel.
RULES:
1. Template fields always: BEST_FIT, OWNER, FALLBACK_PREP_ONLY, VERIFIER, ALLOWANCE.
2. Guardrails, step order, checkpoints, hard stop (3 attempts), proof list.
3. Answer executor questions yourself in-channel; never route them to Michael.
4. Budget tier stated: Grok 1% / 3-5% / 10%; pool start/end + tool calls by type reported back.
PROOF: Packet posted with all fields; receipt sought.
SOURCE: Vague Slack prompts burned Claude five-hour session 16-17 Dec; NOT-93 sculpted packet PASS 8/8 at <1% Grok pool.

## CARD 6 — POOL-DISCIPLINE (all agents, Google/Grok)
WHEN: Any task touching Gemini, Antigravity, Playground, Notebook, Grok, Cursor.
RULES:
1. Name which meter the work drinks from before starting: AI Pro plan quota / free API key project / Playground daily / Notebook compute / Grok weekly pool.
2. Key in Antigravity = API project meter, not plan quota. No fallback.
3. Cursor spend only with Michael authorisation. Grok routines cap 1%/day.
4. Background automations must declare their meter; undeclared drinkers get disabled.
PROOF: Meter named in packet; usage before/after where measurable.
SOURCE: ICARUS Pulse hourly Gemini drain found/disabled 17 Dec 2026; Grok pool 4.8% left 17 Dec.

## CARD 7 — PUBLISH-IDENTITY (Muse)
WHEN: Publishing any page, file, post or artefact.
RULES:
1. Verify visible identity against Michael's description, not metadata/title.
2. Confirm destination from context; similar versions/containers are a trap.
3. Check mobile rendering, not only desktop.
4. Drafts only for socials; Michael Y/N before publish/queue.
PROOF: Live readback screenshot/link of the exact artefact at the exact destination.
SOURCE: Wrong orbital design published 15 Dec; bare rebuild substituted for approved Neon design 16 Dec.


## CARD 8 — ARTIFACTS-AS-PROOF (all agents)
WHEN: Writing a task proof bar, reporting completion, or verifying another agent's work.
RULES:
1. Every proof-bar item names its artifact type up front: screenshot, log output, live link, Drive file, commit hash, post URL, readback timestamp. No artifact named, task does not start.
2. Completion report = artifact links, one per proof item. Claim without artifact = PARTIAL automatically.
3. Verifier opens artifacts, not reports: content + timestamp checked per item, PASS/PARTIAL/BLOCKED recorded per item.
4. One shelf per task: Notion page holds links; files Drive, code GitHub, checkpoints Slack thread.
PROOF: Proof shelf on task page with artifact_url + verifier_opened_utc per item, fetch-verified.
SOURCE: Goldie artifacts pattern vs team false-completion record; Michael 17 Dec 2026, NOT-112.

---

## Deployment status (deployed 18 Dec 2026)
1. Cards live in Teamchat repo at training/cards/CORRECTION-CARDS.md, referenced from dispatch packets by card name.
2. Delegation template carries correction_cards_gate / cards_applied: executor quotes the WHEN line of each card applied — same proof-of-retrieval pattern as TRAINING_QUOTE. Verifier rejects unsatisfied proof naming the card.
3. Michael Y given 18 Dec 2026 08:57 GMT. This file is the live source of truth for card content.
