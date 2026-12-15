# Hermes Agent feasibility for Icarus: issues #65 to #70

- Date: 2026-12-03 (UTC)
- Status: **PARTIAL / VERIFYING.** This is not PASS. It needs adjudication by a non-Claude chair.
- Proposed by: Michael (issues #65 to #70, 2026-10-07), re-queued by Teamchat triage as #382 to #387.
- Executed by: Claude (claude-sonnet-5-5), claude.ai cloud session. Claim: #387 comment 7386135803.
- Cost: EUR 0. Read-only. Nothing was installed or run from Hermes, and nothing in Icarus or production changed.

## Sources

| Source | Version |
|---|---|
| Teamchat `main` | `9fd633cc0270ba7f111a3bb6bf8dd73dfd2f6b4f` |
| NousResearch/hermes-agent `main` (shallow public clone, read as text only) | `6bbc299e52dc418fdf1b8387546a9b6a693bc078` (2026-12-02) |

Prior team work read:
- `TRAINING_MATRIX.md`: HV-EXP-083, HV-EXP-097, the 2026-10-17 Android runtime FAIL entry, and the 2026-11-04 Hermes ACP pilot entries.
- `icarus/memory/current-state.md`.
- `CHAT_LOG.md`, entry `ICARUS_PLUGIN_CATALOG_RESEARCH_HANDOFF`.
- Branch `research/icarus-dsh-hermes-forensics-20261104`, file `research/icarus-dsh-hermes/2026-11-04-forensics-and-donor-index.md`.

Everything below is marked **VERIFIED** (read in the source named), **RECORDED** (stated in Teamchat records, not re-tested here) or **UNKNOWN**.

---

## 1. Outcome of the parent question (#65, #70)

The question was: adopt Hermes as the runtime (A), borrow patterns (B), or reject it (C).

**This question has been overtaken by owner decisions made after 7 October.** The current position is a split by platform, not one A/B/C answer:

| Surface | Current position | Evidence |
|---|---|---|
| Architecture rule | Icarus Core owns policy, identity, permits, credentials, egress and PASS/FAIL. Hermes is a worker or tool executor only. | RECORDED: HV-EXP-083 `architecture_rule`. |
| Android | The standalone Icarus Android app **excludes Hermes**. The earlier Hermes-donor builds (icarus-15 / icarus-18) are historical only. | RECORDED: `icarus/memory/current-state.md`, "Android architecture" bullet. |
| Desktop / server | An isolated Icarus–Hermes ACP pilot ran on 2026-11-04. It is not authorised for production. | RECORDED: TRAINING_MATRIX entry on the Hermes pilot; `current-state.md` "Production boundary". |

Recommendation for the adjudicator:
- Record #65 and #70 as **SUPERSEDED by owner decision**: Hermes is a subordinate worker on desktop/server only, and is excluded from Android.
- Re-open the question only if Michael reverses the Android directive.
- Do **not** run the "smallest reversible canary for tonight" from #70. Production activation is explicitly not authorised.

## 2. Hermes mobile / runtime anatomy (#66)

All VERIFIED at upstream `6bbc299`:

| Item | Finding | Location |
|---|---|---|
| Licence | MIT, Copyright (c) 2025 Nous Research. Permissive, so a fork or patch is allowed with the notice kept. | `LICENSE` |
| Android | An official signed Termux APT repository exists for aarch64 (arm64-v8a), with wheels for Android API 24. **Only the `canary` channel works.** The docs say no stable Termux release exists yet and the `stable` URLs return 404. The guide requires checking the repository key fingerprint and stopping if it differs. | `README.md` line 59; `website/docs/getting-started/termux.md` |
| Desktop app | `apps/desktop` exists alongside the CLI/TUI (`hermes_cli`, `ui-tui`, `tui_gateway`). | Repository layout |
| Gateway, ACP, cron, plugins, terminal backends | Present as `gateway/`, `acp_adapter/`, `cron/`, `plugins/` with a plugin catalogue, and `terminal_backends/`. | Repository layout |

Correction to team history:
- The 2026-10-17 lesson says "Termux had already failed behind Hermes's fingerprint gate."
- Upstream now documents an official fingerprint-checked Termux route, but on canary only.
- The old failure should not be read as "Termux is impossible", and the new route should not be read as "stable". Both are true at once.

UNKNOWN (not done here):
- An exact module-by-module map of the Desktop shell/backend split.
- The gateway API surface.

## 3. Current Icarus Mobile anatomy (#67)

Not re-derived here. Per `current-state.md`, the standalone Android app is a separate codebase from Hermes, with owner-reported open defects (Google auth window, tool output, model selector and others).

Mapping it against Hermes is not useful now that Android excludes Hermes. Any fresh anatomy should target the standalone app's own repository state, under a new task.

## 4. Transplant matrix (#68)

Not produced as a new 14-row matrix, because:
- the Android target is out of scope (see section 1);
- the desktop/server direction is already recorded: Icarus Core keeps authority, and Hermes is the executor.

The one part still needed for desktop/server is the governance seam, which section 5 covers. The 50-item candidate catalogue (CHAT_LOG, 2026-10-08) remains candidate research only (HV-EXP-083).

## 5. Governance and security fit (#69): threat / bypass matrix

**Question:** can Hermes run beneath Icarus governance without bypassing execution permits, capability gating, evidence capture and independent adjudication?

### The seam (VERIFIED)

Hermes plugins can register a `pre_tool_call` hook.
- **What it can return:**
  - `{"action": "block", "message": ...}` is a veto. Its message becomes the tool result.
  - `{"action": "approve"}` escalates the call to the human-approval gate.
  - `{"action": "modify", "args": ...}` rewrites the arguments.
- **Precedence:** block beats approve, which beats nothing, whatever the registration order. Source: `hermes_cli/plugins.py`, `_get_pre_tool_call_directive_details`, around line 1290.
- **Failure handling:** if a `pre_tool_call` callback raises, times out or is still running, the call is **blocked**. The timeout is `plugins.hook_callback_timeout`, default 30 s. Sources: `hermes_cli/plugins.py` `invoke_hook` docstring, around line 1141; `hermes_cli/plugins_dispatch.py` lines 59, 303–322 and 630–647.
- **Thread allowlist:** a per-thread tool allowlist blocks any tool outside it before any plugin hook runs (`plugins.py`, around line 1301).
- **Normal path:** the model's tool calls go through `tools/calls.py` `_pre_dispatch_guards` (around line 181), then `registry.dispatch`.

An Icarus permit check is therefore technically possible as a Hermes plugin that returns `block` unless a valid permit exists for that exact tool and those exact arguments.

### Bypass and weakness matrix

| # | Path | Effect on Icarus governance | Severity | Status |
|---|---|---|---|---|
| B1 | `modify` is applied after all hooks have judged the **original** arguments. In `_get_pre_tool_call_directive_details`, every hook receives the same original `args`. `modify` results are merged afterwards, and `_pre_dispatch_guards` runs the tool with the merged arguments (`tools/calls.py` around lines 195–200). | An Icarus permit approved for arguments X can be executed with arguments Y if any other installed plugin returns `modify`. The permit is not bound to what actually runs. | HIGH | VERIFIED (code read, not executed) |
| B2 | `PluginContext.dispatch_tool` calls `registry.dispatch` directly (`hermes_cli/plugins_context.py` around line 550). `registry.dispatch` itself has no `pre_tool_call` check (`tools/registry.py` line 1014 onward). | Any installed plugin can run any registered tool with no Icarus veto. Plugins run in-process, so they are inside the trust boundary anyway. Icarus must control **which plugins load**, not only which tool calls run. | HIGH | VERIFIED |
| B3 | The outer `try/except` around `_dispatch_pre_tool_call_hooks` logs at debug level and **proceeds** (`tools/calls.py` around lines 192–201). `_pre_tool_block_message` says "failures never block" (`agent/agent_runtime_helpers.py` around line 1977). This differs from callback failures, which fail closed. | An error in the hook machinery, such as an import or delivery-manager fault, lets the tool run unchecked. | MEDIUM | VERIFIED |
| B4 | `approve` hands the decision to Hermes's human-approval gate, which has an "[a]lways" allowlist grain (`rule_key`; `approval/gate.py` `request_tool_approval`, line 1393). | If Icarus uses `approve` instead of `block`, one human "always" can permanently bypass later Icarus checks for that rule key. Icarus should use `block` only. | MEDIUM | VERIFIED (semantics); persistence scope UNKNOWN |
| B5 | `skip_pre_tool_call_hook=True` / `pre_tool_block_checked=True` call sites (`agent/tool_executor.py` lines 1388 and 1764; `agent/agent_runtime_helpers.py` line 2057). | These appear to be cases where the caller already ran the hook (`tool_executor.py` around line 676; `agent_runtime_helpers.py` around line 1978). Not fully traced. | LOW to UNKNOWN | UNKNOWN |
| B6 | The inline `browser_vault` executor calls `registry.dispatch` directly (`agent/inline_tool_executors.py` line 225). | Whether `pre_tool_call` runs before this inline path was not traced. | UNKNOWN | UNKNOWN |
| B7 | `tool_request` middleware runs before `pre_tool_call` and fails open (`tools/calls.py` around lines 170–178). | The middleware can transform arguments, but `pre_tool_call` then sees the transformed arguments. No bypass found, only an ordering note. | LOW | VERIFIED |
| B8 | The `terminal` tool takes a free-form `command`. | A permit on the tool name `terminal` gates a whole shell. Capability gating must deny `terminal` or bind permits to exact command text, together with a sandboxed terminal backend. | HIGH (design) | VERIFIED (tool exists; `evals/approval_deny_dispatch.py`) |

### What Hermes does not provide natively

Icarus must supply all of these:
- signed execution permits and replay protection (nonce or single-use);
- evidence capture tied to a permit;
- executor-cannot-self-PASS;
- independent adjudication.

Hermes offers the interception point and fail-closed callbacks, not these controls.

### Hard requirements before any production use

1. **Bind permits to the executed arguments (B1).** Either refuse to run when any `modify` hook is present, or patch Hermes to re-run the veto on the final merged arguments. A one-line upstream change in `_pre_dispatch_guards` would close this. That means a fork or patch, which the MIT licence allows.
2. **Plugin allowlist (B2).** Only the Icarus plugin plus an approved, pinned set may load. Treat every loaded plugin as fully trusted code.
3. **Fail closed on machinery errors (B3).** Patch both outer `except` blocks to block, matching the callback behaviour.
4. **Use `block`, never `approve` (B4)**, so no human "always" grain can outlive an Icarus decision.
5. **Deny or tightly bind `terminal` (B8)** and the other generic executors (browser, code execution).
6. **Trace B5 and B6** before claiming full coverage.

**Verdict for #69:** feasible only with a patched or forked Hermes and a pinned plugin set. On unmodified upstream `6bbc299`, governance can be bypassed through B1 and B2 by any extra installed plugin. That fits the recorded rule that Hermes is a subordinate worker (HV-EXP-083), and it argues against unattended production use until requirements 1–6 are met and independently verified.

---

## 6. What this report is not

- It is not a test. Hermes code was read as text only and never installed or executed.
- Line numbers are approximate to within a few lines at `6bbc299`.
- It does not authorise any canary, install or production activation.
- Claude authored this report and cannot PASS it. Adjudication must come from a non-Claude chair.
