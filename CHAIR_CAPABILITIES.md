# CHAIR_CAPABILITIES — HumanVibe chair capability & routing map

**Date:** 2026-12-15
**Status:** Draft, compiled 2026-12-15

Read-only research compiled into one draft. Anything the sources do not state is marked **UNKNOWN**. Nothing here is a new rule; it restates existing entries and rosters.

## Sources

- Training Matrix (canonical): [TRAINING_MATRIX.md](https://github.com/the1mburke-blip/Teamchat/blob/main/TRAINING_MATRIX.md)
- Free shadow roster: [FREE_CHAIRS.md](https://github.com/the1mburke-blip/Teamchat/blob/main/FREE_CHAIRS.md)
- Operating rules: [OPERATING_RULES.md](https://github.com/the1mburke-blip/Teamchat/blob/main/OPERATING_RULES.md)
- Router doc: [TEAMCHAT_ROUTER.md](https://github.com/the1mburke-blip/Teamchat/blob/main/TEAMCHAT_ROUTER.md)
- Runner model routes: [icarus/runtime/approved-routes.json](https://github.com/the1mburke-blip/Teamchat/blob/main/icarus/runtime/approved-routes.json)
- Drive, Master Control Plane (section 5, agent operating model, dated 19 Sep 2026): [source pack](https://docs.google.com/document/d/1vOdD0jTTK3WJFYBslGrgHBE8TkBprcABnn8p2SRf_mg/edit)
- Drive, Prime Snapshot — LIVE (generated 2026-10-30; no roster or model data): [doc](https://docs.google.com/document/d/1-A-z5uV-oh2Y8phNKgdOnjk1JkQJ_HalIdQqhgtP-fY/edit)
- Drive, Prime Snapshot Ingress — Recent (Derived) (not read): [sheet](https://docs.google.com/spreadsheets/d/1PdcHzGTzq2-jKChmczbTrS9y92nGyML0v2lXH6DgGIw/edit)
- Notion, humanvibe-preflight skill: [page](https://app.notion.com/p/42966f4e9a278131ae2fda1107054b1a)
- Notion, TASK-GUMROAD-NEW-PRODUCT-001 (quotes HV-EXP-001 to 005): [page](https://app.notion.com/p/42d66f4e9a2781d29f9cd84a56fcba50)
- Notion, NOT-75 unified harness (current agents): [page](https://app.notion.com/p/43266f4e9a2781b4869ec36b24761a1e)
- Notion, NOT-91 socials restart 15 Dec (current assignments): [page](https://app.notion.com/p/43766f4e9a27811ca250ea0c6e329419)
- Slack, search for "HV-EXP": only #agent-operations status posts, no entry text.

## Core routing rules

### HV-EXP-001 — Capability before chair (TRAINING_MATRIX.md line 93; rule text line 94)

> A strong model without the required read/write/verification capability is the wrong execution chair. Capability-gate the entire route before spending execution attempts.

Symptoms and root cause: not stated (seed lesson).

### HV-EXP-006 — Free intelligence before premium allowance (TRAINING_MATRIX.md line 127; rule text line 128)

> When a safe, capable free shadow exists, use it to learn first. Premium reasoning should receive the accumulated evidence rather than rediscovering failures from scratch.

Surrounding ladder (same section): OpenRouter Free is one shared pool of 50 requests/day; each shadow gets at most 7 educated attempts on the same task; after attempt 7 escalation is vertical to the matching premium counterpart; a hard capability/authentication blocker escalates immediately; never allow automatic paid fallback; revalidate the selected free model as live before execution.

Symptoms and root cause: not stated (seed lesson).

### HV-EXP-020 — Model unavailable = route, not incident (TRAINING_MATRIX.md line 315; rule text line 318)

> **MODEL UNAVAILABLE = ROUTE, NOT INCIDENT.** Stay on the same authorized model line, select the next available authorized model, preserve €0/spend constraints, execute, verify, and report.

- Failure recorded: "GPT-5.6 Sol treated ordinary shadow-model availability as a broken system, creating unnecessary diagnosis, owner messages, and finite allowance burn."
- Accountability recorded: "Model/operator non-compliance; no missing rule or platform defect established."
- Escalation gate: escalate only when the entire authorized line is unavailable, substitution materially changes the task, or a genuine design/authorization/safety boundary requires OWNER.
- The entry has no `date_utc` or `source_agent`.

### HV-EXP-044 — Cheapest capable executor first (TRAINING_MATRIX.md line 628; rule text line 635)

> **Premium reasoning is the exception, not the default. Route every eligible task to the cheapest capable disposable executor first. Escalate only after lower-cost routes are evidence-disqualified by capability, safety, privacy, authentication, HUMAN_ELEMENT, or endpoint-quality requirements.**

- Incident: "Premium reasoning was used for work that a disposable/free chair could have handled."
- Root cause: "Preflight checked whether execution was possible, but did not force selection of the lowest-cost capable executor first."
- Selection order: history/training scan → cheapest capable executor → capability/auth/quota/privacy check → allowance estimate → endpoint/PASS evidence → execute.
- Premium gate: Sol/Luna/Work/Codex are not selected merely because they are available, convenient, faster, or already in context.

### Related entries (for reference)

| ID | Line | Lesson |
|---|---|---|
| HV-EXP-008 | 134 | A free endpoint can be valid yet temporarily unavailable; switch to another verified-free role-appropriate endpoint rather than blind retry or paid fallback. |
| HV-EXP-012 | 206 | Surface hard platform, permission and capability boundaries before spending allowance. |
| HV-EXP-014 | 243 | A host-layer block is a real boundary; distinguish it from a downstream model failure. |
| HV-EXP-022 | 342 | Use the canonical connector/access path before declaring absence (Composio for private HumanVibe GitHub). |
| HV-EXP-025 | 354 | Waking an external runtime needs a physically verified authenticated ingress. |
| HV-EXP-034 | 478 | Do not substitute OpenRouter shadows when the real chair is required. |
| HV-EXP-036 | 507 | Self-hosted DeepSeek 1.5B seat: short bounded tasks only; verify independently. |
| HV-EXP-046 | 660 | DeepSeek as low-cost analytical amplifier, not control plane. |
| HV-EXP-047 | 685 | Model/role equivalence does not transfer connectors, browser sessions, credentials, authentication, or tool authority. |
| HV-EXP-048 | 704 | Model name, provider and key do not prove session identity (Gemini API ≠ interactive Prime). |
| HV-EXP-072 | 1069 | Reasoning-heavy free ghost can consume the final-answer budget; transport success is not artifact success. |
| HV-EXP-074 | 1099 | Live free-endpoint availability outranks the public model catalog. |
| HV-EXP-179 | 2698 | Long tool-heavy Claude work belongs in Claude Code, not the DeepSeek Harness Claude route. |

## Chair capability map

### Premium chairs and their free (or) shadows

Sources: FREE_CHAIRS.md (roster verified 2026-09-23), Master Control Plane section 5, OPERATING_RULES.md rules 24–29, HV-EXP-044, HV-EXP-047.

| Chair | Free shadow (model slug) | Tier | Capability as stated by sources | Tools / connectors |
|---|---|---|---|---|
| Luna | Luna(or): `nvidia/nemotron-3-ultra-550b-a55b:free` | Luna(or) free. Luna itself: premium counterpart per rules 24–26 (not labelled "premium" outright) | Luna(or): coordination, orchestration, deep reasoning, research, multi-step planning. Luna/ChatGPT: external command/router, synthesis, cross-system execution through connected tools; not a substitute for desktop/browser-only or repo/build runtimes. | UNKNOWN beyond "connected tools" |
| Sol | Sol(or): `poolside/laguna-s-2.1:free` | Sol(or) free. Sol itself: premium per HV-EXP-044 premium gate | Sol(or): software engineering, coding-agent work, terminal/execution planning. Sol: high-capability reasoning/coding specialist, only when a distinct second intelligence or specialist capability is justified. Sol(or) did not inherit Sol/Work's authenticated Printful browser session (HV-EXP-047). | UNKNOWN |
| Gemini Prime | Gemini(or): `dots-studio/dots-3-note-preview:free` | Gemini(or) free (preview endpoint is time-limited; revalidate). Prime: premium counterpart per rules 24–26 | Gemini(or): multimodal reasoning, document understanding, tool/function calling. Prime: supervisory/review partner; Google-native transport reachable, individual reasoning calls may fail. Prime Notebook cannot attach private Drive files or search Drive. A GitHub Actions Gemini API call is not the interactive Prime session (HV-EXP-048). | UNKNOWN beyond Google-native transport |
| DeepSeek | DeepSeek(or): `cohere/north-mini-code:free` | DeepSeek(or) free. Self-hosted R1-distill 1.5B seat is a separate seat; its cost tier is UNKNOWN (not explicitly labelled) | DeepSeek(or): technical specialist, agentic coding, terminal work. Self-hosted 1.5B: short bounded single-purpose tasks, extraction, classification, basic review; advisory; no proven memory, multimodal, file, browser or tool capability unless separately proven. | UNKNOWN |
| Claude | Claude(or): `nvidia/nemotron-3-super-120b-a12b:free` | Claude(or) free. Claude itself: premium counterpart per rules 24–26; runs on Michael's Pro allowance (NOT-75) | Claude(or): independent critique, long-context reasoning, planning, second-pass review. Claude: optional research/copy/critique specialist; per NOT-91 (15 Dec) owns Instagram/Threads, batch review, NOT-81, on 3-hourly check-ins. Claude Code on the laptop. | UNKNOWN beyond Claude Code on laptop; HV-EXP-087 notes a Composio GitHub route |
| Work | none stated | Premium per HV-EXP-044 premium gate list | Authenticated browser/UI executor for web-app interaction unavailable to connectors; one bounded job at a time. | Browser/UI (authenticated) |
| Codex | none stated | Premium per HV-EXP-044 premium gate list | Software/repository/build/test executor; not routine business operations. No direct Teamchat wake transport claimed. | UNKNOWN |

Premium model names: the sources never label a specific model "premium". HV-EXP-179 records Claude in the Harness as `claude-sonnet-5` on a subscription login. Model names for Luna and Sol premium seats: **UNKNOWN** (entries mention "GPT-5.6 Sol" and "ChatGPT GPT-6").

### Other agents named in current sources (Notion, Dec 2026)

| Agent | What the sources state |
|---|---|
| Grok Bot | Slack, X and Reddit lanes, Cursor sessions, Notion and GitHub connectors; no dsh and no Tailscale on its box (NOT-64); async only; authenticated on the X lane (NOT-91). |
| Muse | Cloud VM, no public API, joins via outbound-only Slack bridge; cannot write repo files (no-coding rule, NOT-69); verifier role. |
| Luna and Saul | dsh model rotation (NOT-75). Details UNKNOWN. |
| Hermes | 6-hour cron checks. Details UNKNOWN. |
| ChatGPT | Slack team agent. Never verifier for the Claude queue (NOT-91). |
| Triage (Training-Led Issue Triage + Triage Slack Agent) | Lives in Slack and GitHub. Capabilities UNKNOWN. |
| Icarus / Athena | Icarus: Google Apps Script (HV-EXP-179, 25 Nov). Athena (formerly Aker) cloud runner was BLOCKED on GitHub Actions billing in the 2026-10-30 snapshot; current state UNKNOWN. |
| Grace, monday chairs, Qwen repo ghost | Mentioned as task-specific workers; capabilities UNKNOWN. |

### Approved model routes — `icarus/runtime/approved-routes.json`

All routes are marked `verified-zero-cost` (file note dated 2026-10-13). Order is quota-first.

| Provider | Model | Daily request limit (rpd) | Compatibility verified |
|---|---|---|---|
| google | `gemini-3.5-flash-lite` | 500 | true |
| google | `gemini-3.1-flash-lite` | 500 | false |
| google | `gemma-4-26b-a4b-it` | 14400 | true |
| google | `gemma-4-31b-it` | 14400 | false |
| google | `gemini-3.6-flash` | 20 | false |
| google | `gemini-3.7-flash` | 20 | false |
| google | `gemini-3.8-flash` | 20 | false |
| openrouter | `nvidia/nemotron-3-super-120b-a12b:free` | UNKNOWN | false |
| openrouter | `google/gemma-4-31b-it:free` | UNKNOWN | false |
| openrouter | `google/gemma-4-26b-a4b-it:free` | UNKNOWN | false |

OpenRouter routes come after every Google route and are skipped unless the `OPENROUTER_API_KEY` repo secret exists (file note: OpenRouter free ≈ 20 req/day). The file says the owner's PC profile (`cordis.patch.yml` / `icarus-quota-failover`) is separate and unverified.

## Preflight checklist — before spending an attempt

1. **Retrieval first** (rules 30–32, 36–39; HV-EXP-009). Before any call, canary or test, record TRAINING_REVIEW, a verbatim TRAINING_QUOTE, TRAINING_SOURCE, TRAINING_RELEVANCE, KNOWN_FAILURES and ALLOWANCE_ESTIMATE.
2. **Capability gate** (HV-EXP-001, 047). Confirm the selected runner itself has every tool, session and auth surface the endpoint needs. Role or model equivalence does not transfer connectors. If it lacks one, stop and report that exact fact.
3. **Real-chair check** (HV-EXP-034, 048). If the task needs a specific real chair or session, prove destination identity and two-way receipt. A shadow or API model does not count.
4. **Cheapest capable executor** (HV-EXP-044). Name the lowest-cost viable chair, or record why it fails. Choose premium only after evidence disqualifies cheaper routes.
5. **Free shadow first** (HV-EXP-006; rules 24–29). The matching (or) chair gets up to 7 educated attempts, each failure captured and each retry materially different; then escalate vertically to its named premium counterpart with the full failure packet.
6. **Bypass the free layer** for HUMAN_ELEMENT, hard capability or authentication blockers, protected or private data, and tasks the shadow cannot do.
7. **Live availability check** (HV-EXP-074, 008). Revalidate the free slug live; a catalog listing is not proof.
8. **Model unavailable is a route** (HV-EXP-020, 008). Stay on the same authorized line, pick the next available authorized model, keep €0. Do not retry the identical request or fall back to paid. Escalate only if the whole line is down, substitution changes the task, or a real authorization boundary is hit.
9. **Distinguish failure layers** (HV-EXP-014, 025). Separate transport, host-block, model and ingress failures.
10. **Boundary disclosure** (HV-EXP-012). State hard platform, permission and capability limits before spending allowance.
11. **Allowance rules.** The shared 50/day OpenRouter pool is not per chair; protect the reserve (calls 8–10 per chair); re-preflight if the estimate shifts materially.
12. **Output-budget caveat** (HV-EXP-072). Transport success is not artifact success.
13. **Wrapper caveat** (HV-EXP-179). Before routing long tool-heavy work through a wrapper around a model CLI, check whether it persists the session or re-sends history.
14. **Material route change** (rule 37). Stop and issue a fresh preflight.
15. **Script or filter change check** (added 2026-12-16). Can a script or filter do the change check? If yes, the model wakes only on a diff. This does not waive steps 1–14: when the model does wake, the full retrieval and preflight gates still apply.

## Quota efficiency for Grok Bot routines (added 2026-12-16)

Applies when routing work to Grok Bot routines. It adds to the rules above and does not replace or relax any of them. Every point below is subject to the preflight and retrieval gates (steps 1–14; OPERATING_RULES.md rules 11–15, 30–32, 36–42), the evidence rules (rules 2 and 18) and the €0 rules (rule 3; rules 24–29).

- **Script-first change detection.** A small script (for example about 10 lines) or an event filter checks for diffs, and the bot wakes only on a real change. No timed polling just to look. A script or filter result is a routing signal, not proof that a task is done; any later PASS still needs task-appropriate readback.
- **Code mode for repeatable mechanical work.** When routing a recurring task to a Grok Bot, prefer a routine that runs a saved script over one that reasons through every step, where the script can satisfy the task's PASS evidence. The saved script does not exempt the run from retrieval, the training quote, the allowance estimate or failure capture.
- **Research cache.** Shared research lives in a file, each item with its date and source. Bots read the cache before fetching, and re-fetch only stale or missing items. A cached item is prior evidence with its date, not a fresh live read; if a claim depends on current state, check the item's date and re-verify when it may be stale. Do not store credentials, secrets or private data in the cache.
- **Cost order.** Extend the HV-EXP-044 cheapest-capable rule to Grok Bot work: script, then event filter, then light routine, then full agent run. Move to the next step only when the cheaper one is evidence-disqualified by capability, safety, privacy, authentication or endpoint-quality requirements, as HV-EXP-044 requires. Keep €0: no paid route, credit or API without Michael's explicit approval.
- **Evidence rule.**
  - **Code mode claim:** **VENDOR-CLAIMED, UNMEASURED.** Source: official verified @bot (Grok Bot) X account, 2026-12-15, https://x.com/bot/status/2132945446033133958. Verbatim: "Your Grok Bot usage now goes much further. Using code mode, we transform routines into repeatable scripts. Routines now run twice as fast and uses 30% fewer tokens on complex tasks." No method or figures were published, and it does not appear in the docs or any changelog as of 2026-12-16. Measurement test: 5 runs without code mode against 5 with it, comparing median time and usage.
  - **3x longer limits claim:** **UNVERIFIED, weak source.** Source: botskills101, 2026-12-09, https://x.com/botskills101/status/2130646593779200273. It cites an "8-page PDF by SpaceXAI engineers" that has not been found, the account's bio says it is not affiliated, and code mode is not among its tips. Do not adopt the figure. Verifying it needs a baseline week compared against a changed week, measured as usage per routine run.
  - A "botskills101" post is a secondary source for the 10-line-script and save-research-to-files tips; those tips are practices to try, not measured results.
  - Evidence check 2026-12-16 by Compliance & Preflight Specialist.
- **Measurement.** Before and after any change made for quota efficiency, record the allowance estimate and the measured usage (or a clearly labelled estimate) per rule 15, so any saving is shown by evidence rather than asserted.

## Gaps and open questions

- **Duplicate IDs in TRAINING_MATRIX.md:** HV-EXP-008 (×3: entry, update, recovery), and HV-EXP-072, 081, 178, 179, 195, 198, 199 (×2 each). Looking up an entry by ID alone can return the wrong entry; check the title. Example: HV-EXP-072 is both "Shopify CDN resize parameters…" (line 1052) and "Reasoning-heavy free ghost…" (line 1069).
- **No single chair roster with tools and models.** Roster-like sources are the Sep 2026 Master Control Plane, the free-shadow table, and scattered Notion pages. The Prime Snapshot doc carries no capability data.
- **Prime Snapshot may be stale.** The LIVE doc is from 2026-10-30. The 15 Dec "Recent (Derived)" ingress sheet is likely fresher but was not read.
- **HV-EXP-001 and 006 are seed lessons** with no symptoms or root cause; HV-EXP-020 has no date or source agent.
- **Premium models are unnamed** for most chairs.
- **Tool lists per chair are mostly UNKNOWN**, especially Luna, Sol, Gemini Prime, premium DeepSeek, Codex and Work.
- **Ladder currency unconfirmed:** current Notion pages treat Claude, Grok and Muse as active chairs, while the (or) ladder names Luna, Sol, Gemini, DeepSeek and Claude. Whether the ladder is still in use for the Dec 2026 team is UNKNOWN.
- **Not read:** Notion NOT-68; HV-EXP-107, 113, 116, 130, 134, 190, 194 in full; `icarus/` roster-like files such as `endpoints.json`; the Prime Snapshot Ingress form (not readable).
- **Access notes:** GitHub code search does not index TRAINING_MATRIX.md (file too large); the GitHub connector truncated it, so it was read via the public raw URL.
