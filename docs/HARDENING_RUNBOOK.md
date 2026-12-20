# GitHub-Native & Composio Hardening Runbook (`HARDEN-GH-COMP-20261219-01`)

- **Target Repository:** `the1mburke-blip/Teamchat` (`public`, default branch `main`)
- **Owner:** `@the1mburke-blip` (immutable GitHub user ID: `324897963`)
- **Work Branch / Draft PR:** `hardening/github-composio-controls-20261219` (PR `#547`, kept unmerged for owner Code Owner review)
- **Artifact Shelf Root (Google Drive):** `04 — AI Staff Table & Infrastructure` (`1xEuwdqt25s1T2gyg-puBxRR9gc4q5-XF`) → `HARDEN-GH-COMP-20261219-01` (`1ZRQVbRE9ngUtwgipVVof7PmKqaCjnrZN`)
- **Private Exploit Audit Store (Google Drive, Owner-Only):** `HARDEN-AUDIT-STORE-PRIVATE-20261219` (`18oxKbPW226GImzCO7IyJp75jKZGpByLF`)

---

## 1. Architecture Summary (Stages 0–5 Controls)

| Stage | Gap Closed | Files Delivered |
| :---: | :--- | :--- |
| **Stage 0** | Plan, Identity & Egress Audit | Shelved `PHASE0_AUDIT.md` (read-only audit; 22 active / 15 inactive Composio toolkits; `HW-01`–`HW-04`) |
| **Stage 1** | Gap 1.3 + Gap 2.1 (`CODEOWNERS` + Diff-Scope Gate) | `.github/CODEOWNERS`, `.github/manifests/allowed_paths_schema.json`, `.github/workflows/diff-scope-gate.yml` |
| **Stage 2** | Gap 2.1 / 2.5 (Isolated Two-Job Verifier) | `.github/workflows/isolated-verifier.yml` (secretless `verify-tests` + zero-exec `verify-evidence`) |
| **Stage 3** | Gap 1.1, 1.2, 1.4 (Scoped Approval + Offline Preflight + Telemetry) | `training/TASK_DELEGATION_TEMPLATE.json` (`v3.6.0`), `.github/workflows/exception-approval.yml`, `scripts/policy_preflight.py`, `policies/composio-exec/telemetry_schema.json` |
| **Stage 4** | Gap 2.2 + 2.3 (Risk Triggers + HMAC Sampling + Weekly Hacker–Fixer–Solver) | `.github/workflows/risk-hmac-audit.yml`, `.github/workflows/weekly-hacker-fixer.yml` |
| **Stage 5** | Composio 22-Connector Extension, JSONL Audit Logger & Runbook | `policies/composio-exec/baseline_policy.json` (`v2.0.0`), `policies/composio-exec/connectors_registry.json`, `policies/composio-exec/raw_egress_policy.json`, `policies/composio-exec/audit_logger.py`, `docs/HARDENING_RUNBOOK.md` |

---

## 2. Exact GitHub Ruleset Commands for `main` (Owner Action — Run After Merging PR `#547`)

In Stage 0, live `gh api repos/the1mburke-blip/Teamchat/rulesets` returned `[]`, leaving `.github/CODEOWNERS` advisory-only. Run the exact command below as `@the1mburke-blip` **immediately after merging PR `#547`** so `main` enforces PRs, Code Owner reviews, required status checks, and zero force-push/deletion with zero agent bypass:

```bash
gh api --method POST repos/the1mburke-blip/Teamchat/rulesets --input - <<'JSON'
{
  "name": "main-hardening-controls",
  "target": "branch",
  "enforcement": "active",
  "conditions": {
    "ref_name": {
      "include": ["refs/heads/main"],
      "exclude": []
    }
  },
  "bypass_actors": [],
  "rules": [
    { "type": "deletion" },
    { "type": "non_fast_forward" },
    {
      "type": "pull_request",
      "parameters": {
        "required_approving_review_count": 1,
        "dismiss_stale_reviews_on_push": true,
        "require_code_owner_review": true,
        "require_last_push_approval": true,
        "required_review_thread_resolution": true
      }
    },
    {
      "type": "required_status_checks",
      "parameters": {
        "strict_required_status_checks_policy": true,
        "required_status_checks": [
          { "context": "compliance-check" },
          { "context": "diff-scope-gate" },
          { "context": "verify-tests" },
          { "context": "verify-evidence" },
          { "context": "pre-merge-risk-trigger" }
        ]
      }
    }
  ]
}
JSON
```

### Verify Active Ruleset & `CODEOWNERS` Parser

```bash
gh api repos/the1mburke-blip/Teamchat/rulesets --jq '.[] | {id,name,enforcement,bypass_actors}'
gh api repos/the1mburke-blip/Teamchat/codeowners/errors
```

Expected: `enforcement == "active"`, `bypass_actors == []`, and `{"errors": []}`.

---

## 3. Secrets & GitHub Actions Environments Setup (`AUDIT_HMAC_KEY`, `exception-approval`, `private-audit-store`)

### 3.1 Generate & Set `AUDIT_HMAC_KEY` (Required by `.github/workflows/risk-hmac-audit.yml`)

Generate a cryptographically random 32-byte (64-hex-character) key locally and upload it directly to GitHub Actions secrets without writing it to disk or git:

```bash
# Linux / macOS / Git Bash
openssl rand -hex 32 | gh secret set AUDIT_HMAC_KEY --repo the1mburke-blip/Teamchat
```

```powershell
# Windows PowerShell
$bytes = New-Object byte[] 32
[System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
$hex = ($bytes | ForEach-Object { $_.ToString("x2") }) -join ""
$hex | gh secret set AUDIT_HMAC_KEY --repo the1mburke-blip/Teamchat
Remove-Variable bytes, hex
```

Verify presence (name & timestamp only — never prints value):

```bash
gh api repos/the1mburke-blip/Teamchat/actions/secrets --jq '.secrets[] | select(.name=="AUDIT_HMAC_KEY") | {name,updated_at}'
```

### 3.2 Create Hardened `exception-approval` Environment (Gap 1.1 Path A)

Configure `exception-approval` with `@the1mburke-blip` (`324897963`) as required reviewer, `can_admins_bypass: false`, and deployment branch policy strictly pinned to `main`:

```bash
gh api --method PUT repos/the1mburke-blip/Teamchat/environments/exception-approval --input - <<'JSON'
{
  "wait_timer": 0,
  "prevent_self_review": true,
  "reviewers": [
    { "type": "User", "id": 324897963 }
  ],
  "deployment_branch_policy": {
    "protected_branches": false,
    "custom_branch_policies": true
  }
}
JSON

gh api --method POST repos/the1mburke-blip/Teamchat/environments/exception-approval/deployment-branch-policies \
  -f name="main" -f type="branch"
```

> **Note:** In the GitHub Web UI (*Settings → Environments → `exception-approval`*), confirm **"Allow administrators to bypass configured protection rules"** is **unchecked** (`can_admins_bypass: false`). Once dedicated non-admin agent/bot accounts are provisioned (`HW-03`), `prevent_self_review: true` ensures an agent can never approve its own exception.

### 3.3 Create `private-audit-store` Environment (Gap 2.3 Exploit Archival)

Create the `private-audit-store` environment pinned strictly to `main` (with `@the1mburke-blip` as required reviewer) and set `AUDIT_STORE_GDRIVE_ACCESS_TOKEN` scoped exclusively to private owner-only Drive folder `HARDEN-AUDIT-STORE-PRIVATE-20261219` (`18oxKbPW226GImzCO7IyJp75jKZGpByLF`):

```bash
gh api --method PUT repos/the1mburke-blip/Teamchat/environments/private-audit-store --input - <<'JSON'
{
  "wait_timer": 0,
  "prevent_self_review": false,
  "reviewers": [
    { "type": "User", "id": 324897963 }
  ],
  "deployment_branch_policy": {
    "protected_branches": false,
    "custom_branch_policies": true
  }
}
JSON

gh api --method POST repos/the1mburke-blip/Teamchat/environments/private-audit-store/deployment-branch-policies \
  -f name="main" -f type="branch"

# Set the owner-scoped Drive access token strictly inside the private-audit-store environment (never repo-level)
# Pipe token via stdin so it is never logged in shell history or repo files:
gh secret set AUDIT_STORE_GDRIVE_ACCESS_TOKEN \
  --env private-audit-store \
  --repo the1mburke-blip/Teamchat
```

Verify environment secret presence (name & timestamp only — never prints value):

```bash
gh api repos/the1mburke-blip/Teamchat/environments/private-audit-store/secrets \
  --jq '.secrets[] | select(.name=="AUDIT_STORE_GDRIVE_ACCESS_TOKEN") | {name,updated_at}'
```

---

## 4. Token Separation & Identity Remediation Actions (`HW-01` – `HW-04`)

Stage 0 (`PHASE0_AUDIT.md`) identified four `HARD_WALL` identity/credential findings that require owner execution:

1. **`HW-01` (Local Desktop `gh` CLI Personal OAuth):**
   - Current state: local `gh` runs as admin owner `@the1mburke-blip` (`gist, read:org, repo, workflow`).
   - Action: keep `@the1mburke-blip` exclusively for human Code Owner review/merge/approval actions. Run agent sessions with a dedicated fine-grained non-admin GitHub App installation token scoped only to `contents: write` (non-`main` branches) and `pull_requests: write` (draft PRs only, no merge/admin/workflow scope).
2. **`HW-02` (4 Personal Composio `github` Connections + Duplicate `googledrive` Accounts):**
   - Current state: 4 active Composio `github` accounts (`ca_NkXCCEA1-mvO`, `ca_sqRMeRyvsAH4`, `ca_FyM8x0hUu-Ym`, `ca_rZJHYiyfsByU`) are bound to personal `@the1mburke-blip` with `enhancedControlsEnabled: false` and `allowEntries: {}`.
   - Action: disconnect/rotate the 4 personal `github` connections, consolidate the 7 active `googledrive` connections to 1 least-privilege account, enable Composio `enhancedControlsEnabled: true`, populate allowlists matching `policies/composio-exec/baseline_policy.json`, and revoke all 15 expired toolkits (`anchor_browser`, `backendless`, `canva`, `cloudflare`, `cloudflare_mcp`, `deepseek`, `elevenlabs`, `gemini`, `grok`, `make`, `notebook_lm`, `parallel`, `semrush_mcp`, `shopify`, `x_mcp`).
3. **`HW-03` (Zero Dedicated Non-Admin Agent Bot Accounts):**
   - Current state: `@the1mburke-blip` is the sole collaborator (`admin`).
   - Action: provision a dedicated non-admin GitHub App (e.g. `teamchat-worker[bot]`) with write access to feature branches only; update `<AGENT_BOT_ACCOUNTS>` in future task packets.
4. **`HW-04` (`.github/workflows/autonomous-loop.yml` Auto-Merge):**
   - Current state: live `autonomous-loop.yml` holds `contents/pull-requests/issues: write` and calls `gh pr merge --auto --squash --delete-branch`.
   - Action: once the `main-hardening-controls` Ruleset is active (Section 2), auto-merge is blocked until `@the1mburke-blip` submits a Code Owner `APPROVED` review and all 5 required status checks pass. Owner should also decide in a dedicated follow-up PR whether to remove `--auto` from `autonomous-loop.yml` entirely.

---

## 5. Offline Policy Preflight & 22-Connector Composio Audit Logging

Run offline preflight and the 22-connector JSONL audit-logger self-test anytime with zero network access:

```bash
# Offline preflight self-test (16 deterministic checks + socket/DNS kill-switch)
python scripts/policy_preflight.py --policy policies/composio-exec/baseline_policy.json --self-test

# 22 active + 15 inactive Composio connector policy & JSONL audit logger self-test
python policies/composio-exec/audit_logger.py --self-test

# Evaluate a single action request offline and append to append-only JSONL audit log
python scripts/policy_preflight.py \
  --policy policies/composio-exec/baseline_policy.json \
  --request path/to/request.json \
  --telemetry-out logs/composio_exec_audit.jsonl
```

**Exit codes:** `0` = `ALLOW`, `2` = `HARD_WALL` (non-overridable even with an owner grant, including case-variant `hard_wall_methods` and all 15 `INACTIVE_DENIED` toolkits), `3` = `APPROVAL_REQUIRED` (outputs canonical 5-field SHA-256 and `/approve-exception <sha256>` command).

**Telemetry & secret-leak discipline (Gap 1.4):** Every JSONL event emitted by both `audit_logger.py` and `policy_preflight.py --telemetry-out` validates against `policies/composio-exec/telemetry_schema.json` and runs through `SECRET_LEAK_RE` (rejecting AWS/Google/Slack/GitHub classic & fine-grained PATs, `sk-*` keys, PEM private keys, Bearer tokens, and JWTs before write). Owner overrides (`outcome_category: "granted_exception"`, `is_owner_override: true`) MUST always have `counts_as_false_positive: false` and are never counted in the `rule_bug` false-positive numerator.

---

## 6. Scoped Exception Approval Operations (`/approve-exception`)

When `scripts/policy_preflight.py` returns `APPROVAL_REQUIRED` (exit `3`), it outputs a canonical 5-field JSON payload (`task_id`, `exact_target`, `method`, `max_calls`, `expires_at` with TTL `<= 86400s` / 24h) and its SHA-256 digest:

1. **Proposal:** The requester embeds the canonical 5-field JSON block inside an open issue body delimited by `<!-- EXCEPTION_REQUEST_START -->` and `<!-- EXCEPTION_REQUEST_END -->` (never self-authorizing). Wildcards (`*`, `?`), traversal segments, and empty/unbounded targets are rejected.
2. **Owner Approval Command:** `@the1mburke-blip` (immutable GitHub user ID `324897963`, `author_association == "OWNER"`) reviews the exact target, method, call cap, and TTL, then replies with `/approve-exception <request_sha256>`.
3. **Two-Job Enforcement (`.github/workflows/exception-approval.yml`):**
   - **Job 1 (`validate-exception-request`, no `workflow_dispatch`):** Verifies live comment author login + numeric ID `324897963` + `author_association == "OWNER"`, recomputes canonical SHA-256, checks TTL `<= 24h`, rejects replay against all prior comments/receipts, and enforces `HARD_WALL` (case-insensitive) and `INACTIVE_DENIED` non-overridability strictly against immutable `ref=main` `baseline_policy.json`.
   - **Job 2 (`issue-scoped-grant`, `environment: exception-approval`):** Requires `@the1mburke-blip` manual environment approval (`can_admins_bypass: false`), re-fetches live issue/comments and immutable `main` policy to eliminate TOCTOU races, re-verifies every invariant, posts the single-use `<!-- EXCEPTION_GRANT_RECEIPT ... -->` JSON receipt, and emits a Gap 1.4 `granted_exception` telemetry event (`is_owner_override: true`, `counts_as_false_positive: false`).
4. **Hard Limits:** `HARD_WALL` methods (regardless of casing), `HARD_WALL` target patterns (`.github/CODEOWNERS`, `.github/workflows/**`, `.env*`, `*aistudio.google.com*`, etc.), and all 15 `INACTIVE_DENIED` toolkits can **never** be overridden via `/approve-exception`.

---

## 7. Risk-Based HMAC Sampling (`mod 10`) & Weekly Hacker–Fixer–Solver Triage

### 7.1 Pre-Merge Risk Triggers & 10% Background HMAC Audit (`.github/workflows/risk-hmac-audit.yml`)

- **`pre-merge-risk-trigger` (on PRs to `main`):** Inspects PR file paths (fail-closed on GitHub 3,000-file truncation), force-push timeline events, test-file edits (`tests/**`, `**/tests/**`, `*.test.*`, `*.spec.*`), security/policy/workflow edits, and review state. Any high-risk signal requires explicit `@the1mburke-blip` review and records structured risk metadata.
- **`on-merge-hmac-audit` (on push to `main`):** Computes `int(hmac_sha256(AUDIT_HMAC_KEY, commit_sha).hexdigest()[:16], 16) % 10 == 0` (locked `<HMAC_SAMPLE_MODULO> = 10`, i.e., unpredictable 10% background sampling of merged commits, handling >20-commit pushes via Compare API). Sampled commits trigger full out-of-band offline policy and audit verification.

### 7.2 Weekly Hacker–Fixer–Solver & Private Audit Store Triage (`.github/workflows/weekly-hacker-fixer.yml`)

- **Job 1 (`hacker-adversarial-probe`, secretless, `permissions: {}`):** Runs offline adversarial probes against immutable `main` (`policy_preflight.py`, `baseline_policy.json`, `exception-approval.yml`, `allowed_paths_schema.json`) with zero tokens, zero network, and zero artifact uploads of concrete payloads. Outputs only sanitized finding IDs, counts, and SHA-256 digests.
- **Job 2 (`solver-regression-gate`, unskippable):** Verifies every finding digest and confirms whether regressions exist without ever running untrusted PR code.
- **Job 3 (`archive-exploits-private`, `environment: private-audit-store`, pinned to `main`):** Reproduces concrete exploit payloads locally inside a zero-network `env -i` subprocess at the pinned `MAIN_SHA`, verifies `EXPECTED_DIGEST`, uploads the encrypted/private report exclusively to owner-only Google Drive folder `HARDEN-AUDIT-STORE-PRIVATE-20261219` (`18oxKbPW226GImzCO7IyJp75jKZGpByLF`) via `AUDIT_STORE_GDRIVE_ACCESS_TOKEN`, and immediately shreds local runner files.
- **Job 4 (`open-regression-pr`, gated on `regressions_added > 0`):** Opens a **draft** regression PR containing only sanitized regression tests (zero concrete exploit payloads in repo/PR/logs) for `@the1mburke-blip` review.
- **Owner Triage Procedure:** Inspect new timestamped JSON bundles in Drive `18oxKbPW226GImzCO7IyJp75jKZGpByLF`, verify the matching `MAIN_SHA` and digest, review any draft regression PR, and rotate/patch before merging to `main`.

---

## 8. Break-Glass, Rollback & Incident Response

1. **Emergency Rollback (Never Disable Branch Protection):**
   - Never disable `main-hardening-controls`, never add agents to `bypass_actors`, and never force-push `main`.
   - To roll back a defective hardening workflow or policy change, open a standard revert PR (`git revert <sha>`) and merge it with `@the1mburke-blip` Code Owner approval and green required status checks.
2. **Compromised Key or Credential Response:**
   - **`AUDIT_HMAC_KEY` suspected leak:** Immediately rotate via Section 3.1 (`gh secret set AUDIT_HMAC_KEY --repo the1mburke-blip/Teamchat`) and audit recent commits on `main` manually.
   - **`AUDIT_STORE_GDRIVE_ACCESS_TOKEN` suspected leak:** Revoke the OAuth/service-account credential in Google Cloud / Drive immediately, verify folder sharing on `18oxKbPW226GImzCO7IyJp75jKZGpByLF` remains owner-only, and replace the secret in `private-audit-store` (Section 3.3).
   - **Composio / Raw Egress token abuse:** Disconnect the affected Composio connected account immediately, rotate the upstream API key listed in `policies/composio-exec/raw_egress_policy.json`, and inspect the append-only JSONL audit log for correlated `task_id` / `event_id` entries.
3. **False Positive vs. Owner Override Triage (Gap 1.4):**
   - A legitimate one-off owner approval via `/approve-exception` is recorded as `outcome_category: "granted_exception"` (`is_owner_override: true`, `counts_as_false_positive: false`) and does **not** weaken baseline rules.
   - Only a confirmed policy defect (e.g., an allowlist prefix typo blocking a safe read-only action) is filed with a tracked `rule_bug_ref`, logged as `outcome_category: "rule_bug"` (`is_owner_override: false`, `counts_as_false_positive: true`), and fixed via a standard Code Owner–reviewed PR.

---

## 9. Third-Party Denylist Routing Rule (`HARD_WALL`)

- **Hard Wall:** Agents and workflows MUST NEVER build proxies, tunnels, user-agent spoofing, credential relays, or browser-automation workarounds to bypass third-party denylists outside our stack (for example, Anthropic's cloud browser blocking `aistudio.google.com`).
- `policies/composio-exec/baseline_policy.json` explicitly lists `*aistudio.google.com*` under `hard_wall_target_patterns` and `security.third_party_denylist.bypass` under `hard_wall_methods`.
- **Approved routing:** When a third-party surface blocks a hosted browser, route through sanctioned first-party APIs (e.g., official Gemini API via `GEMINI_API_KEY`), owner-operated desktop sessions, or installed Workspace plugins.

---

## 10. Fresh-Subagent & Independent Verification Protocol

Every checkpointed stage enforces strict role separation:

1. **No Self-Attestation:** The authoring agent (`carbon` / Builder) can never critique, grade, or pass its own work.
2. **Fresh-Context Critique (`antigravity-critique-subagent`):** Spawns with zero prior conversational transcript, downloads artifacts directly from Google Drive, fetches live PR/commit/blob/check-run state via `gh api`, runs adversarial PoCs, and deposits `CRITIQUE_STAGE_0N.json` (`APPROVE | REVISE | BLOCK`).
3. **Independent Primary-Evidence Verification (`claude-code`):** Triggered externally after Critique `APPROVE`. Ignores Builder and Orchestrator self-reports; independently re-hashes every Drive artifact, compares live git blobs and check-runs (`gh api repos/.../commits/<sha>/check-runs`), re-runs `scripts/policy_preflight.py` offline (`unshare -n` / `sys.addaudithook`), and deposits `VERIFY_STAGE_0N.json` (`PASS | FAIL | NEEDS_OWNER_ACTION`).
4. **Live CI Verification Rule (`V2-NOTE-01`):** Every Critique and Verify pass must inspect live GitHub Actions check-runs and raw job logs for the exact `head_sha` — never relying on local tests alone.
5. **No Untrusted Artifact Handoff:** Never pass `actions/upload-artifact` → `actions/download-artifact` from a Builder/PR job into a Verifier job, and never store concrete Hacker–Fixer exploit payloads in repo files, `TRAINING_MATRIX.md`, or Actions artifacts.

---

## 11. Harness Artifact Shelf Ingestion (`FINAL_MANIFEST.json`)

The harness ingests the rollup manifest from Google Drive task root `HARDEN-GH-COMP-20261219-01` (`1ZRQVbRE9ngUtwgipVVof7PmKqaCjnrZN`):

```text
04 — AI Staff Table & Infrastructure (1xEuwdqt25s1T2gyg-puBxRR9gc4q5-XF)/
└── HARDEN-GH-COMP-20261219-01 (1ZRQVbRE9ngUtwgipVVof7PmKqaCjnrZN)/
    ├── TASK_PACKET.md
    ├── FINAL_MANIFEST.json        # Master SHA-256 index across stages 00-05
    ├── stage-00/                  # PHASE0_AUDIT.md + manifest + critique + verify
    ├── stage-01/                  # CODEOWNERS + diff-scope-gate + allowed_paths_schema + diff + manifest + critique + verify
    ├── stage-02/                  # isolated-verifier + manifest + critique + verify
    ├── stage-03/                  # exception-approval + template + offline proof + telemetry + preflight + baseline + manifest + critique + verify
    ├── stage-04/                  # risk-hmac-audit + weekly-hacker-fixer + manifest + critique + verify
    └── stage-05/                  # COMPOSIO_POLICIES.tar.gz + HARDENING_RUNBOOK.md + PR_SUMMARY.json + manifest + critique + verify
```

### Independent Shelf Verification Procedure (for Harness / Verifier)

```bash
# 1. Download FINAL_MANIFEST.json from task root 1ZRQVbRE9ngUtwgipVVof7PmKqaCjnrZN
# 2. For every entry in FINAL_MANIFEST.json.stages[*].artifacts:
#    - Download file by drive_file_id
#    - Verify exact byte_size and sha256 match
# 3. For every file in FINAL_MANIFEST.json.pr_final_summary.files[*]:
#    - Query gh api repos/the1mburke-blip/Teamchat/pulls/547/files --paginate --slurp
#    - Verify every changed path matches .github/manifests/allowed_paths_schema.json
#    - Fetch gh api repos/the1mburke-blip/Teamchat/git/blobs/<git_blob_sha> and verify exact git blob SHA-1
```

---

## 12. Final Owner Action Checklist (Michael / `@the1mburke-blip`)

1. [ ] Review and merge draft PR `#547` (`hardening/github-composio-controls-20261219` → `main`) after `VERIFY_STAGE_05.json` = `PASS`.
2. [ ] Immediately run the `main-hardening-controls` Ruleset command (Section 2) so `CODEOWNERS` and all 5 required status checks are enforced on `main`.
3. [ ] Create repository secret `AUDIT_HMAC_KEY` (32-byte random hex, Section 3.1).
4. [ ] Create hardened environments `exception-approval` (Section 3.2, `can_admins_bypass: false`) and `private-audit-store` (Section 3.3, scoped to `18oxKbPW226GImzCO7IyJp75jKZGpByLF`).
5. [ ] Execute token separation & Composio cleanup (`HW-01`–`HW-04`, Section 4): separate personal `@the1mburke-blip` tokens from `gh` and Composio, provision non-admin GitHub App / bot accounts, enable Composio `enhancedControlsEnabled: true`, consolidate 7 Drive connections, and delete the 15 expired Composio toolkits.
6. [ ] After merging PR `#547`, open a trivial test PR to confirm live green runs of `diff-scope-gate`, `verify-tests`, `verify-evidence`, `pre-merge-risk-trigger`, and `on-merge-hmac-audit` against immutable `main`.
