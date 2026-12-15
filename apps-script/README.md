# Status Relay (Google Apps Script -> GitHub Pages)

Outbound-only. Apps Script calls the GitHub Contents API and commits `docs/data/relay.json`.
GitHub Pages serves `main` / `/docs` (confirmed from the repo's Pages settings), so the file appears at
`https://the1mburke-blip.github.io/Teamchat/data/relay.json`. Nothing calls into a private network or tailnet.

| File | Purpose |
| --- | --- |
| `apps-script/relay.gs` | The relay: `publishStatus`, `doPost`, `scheduledPublish`, `installTrigger`, `removeTriggers` |
| `apps-script/appsscript.json` | Manifest: V8, scopes `script.external_request` and `script.scriptapp`, web app settings |
| `apps-script/test-relay.js` | No-secret Node test with stubbed Apps Script services |
| `docs/data/relay.schema.json` | The JSON contract (strict, independent of the UI) |
| `docs/data/relay.json` | Sample / current published document |
| `scripts/validate_relay.py` | Schema check, no credentials needed |

## Status source (design choice)

Nothing in the repo is a reliable structured status feed that Apps Script can read:
`STATUS.md` is free-form prose, and `scripts/grace_drive_relay.gs` / `icarus/athena-gas/Athena.gs` relay in the
other direction (Drive/Chat into GitHub issues) and use their own projects and properties. So this relay uses the **push model**:

1. **Producers push** a payload with `doPost(e)` (web app) or call `publishStatus(payload)` from other Apps Script code.
   `doPost` is gated by the `RELAY_SHARED_SECRET` Script Property, compared in constant time and never logged.
2. **A time trigger** (`installTrigger()`, every 15 minutes) runs `scheduledPublish()`. It reads the published file and does
   nothing while it is newer than `RELAY_MAX_AGE_MIN` minutes. If it is stale or missing it publishes an honest
   `{"status":"idle","tasks":[]}` heartbeat, so the UI can tell "nothing is reporting" from "everything is fine".
   Unchanged content is never re-committed.

POST body (JSON; Apps Script web apps cannot read headers, so the secret is in the body):

```json
{ "secret": "<RELAY_SHARED_SECRET>", "payload": { "timestamp": "2026-12-15T23:10:00Z", "status": "ready",
  "tasks": [ { "id": "task-001", "description": "Orbital UI sync", "progress": 100 } ] } }
```

Responses are `{"ok":true,"result":"created|updated|unchanged"}` or `{"ok":false,"error":"<code>"}`
(`unauthorized`, `bad_request`, `disabled`, `invalid_payload`, `payload_too_large`, `github_*_failed`, ...). They never echo input.

## Behaviour

- Validates the payload against the schema rules in-script, and refuses anything over 256 KB (UTF-8 bytes) before any network call.
- GET the current sha: 200 sends it; 404 creates the file (no `sha` key); any other GET error is retried if 429/5xx, then thrown. There is never a blind PUT.
- PUT with `branch`, UTF-8 base64. Up to 3 attempts: 409/422 re-GETs the sha; 429/5xx back off 1 s, 2 s (honours `Retry-After`, capped at 30 s).
- `LockService.getScriptLock()` prevents concurrent writes.
- Logs hold only status codes and a short sanitised GitHub `message`. Response bodies are never logged, and token-like strings and the configured secrets are stripped.

## Script Properties

Set these in Project Settings -> Script Properties. Never put them in source.

| Property | Required | Default | Notes |
| --- | --- | --- | --- |
| `GH_RELAY_TOKEN` | yes | | Fine-grained token (below) |
| `GITHUB_REPO` | yes | | `the1mburke-blip/Teamchat` |
| `RELAY_PATH` | no | `docs/data/relay.json` | Must be inside the Pages folder |
| `RELAY_BRANCH` | no | `main` | The Pages branch |
| `RELAY_SHARED_SECRET` | for `doPost` | | 16+ random characters. `doPost` refuses to run without it |
| `RELAY_MAX_AGE_MIN` | no | `60` | Heartbeat staleness threshold |
| `RELAY_COMMIT_MESSAGE` | no | `relay: update status` | See the Actions note below |

## Owner steps

1. **Token (least privilege):** GitHub -> Settings -> Developer settings -> Fine-grained tokens. Resource owner: you. Repository access: **Only select repositories -> the1mburke-blip/Teamchat**. Permissions: **Contents: Read and write** only (Metadata read is added automatically). Set a short expiry and note the renewal date.
2. Create an Apps Script project, copy in `relay.gs` and `appsscript.json` (or `clasp push`), and set the Script Properties above.
3. **Smoke test:** run `publishStatus` manually from the editor with no argument once (authorise the scopes). It should log `skipped`, `unchanged` or `updated`.
4. **Trigger:** run `installTrigger()` once. It is idempotent and leaves a single 15-minute trigger for `scheduledPublish`.
5. **Web app (only if producers push):** Deploy -> New deployment -> Web app, Execute as: me, Who has access: Anyone (the shared secret is the gate). Share the `/exec` URL and `RELAY_SHARED_SECRET` only with producers. Skip this to keep the relay trigger-only. Then leave `RELAY_SHARED_SECRET` unset and `doPost` stays disabled.

### Things to know before enabling

- **Each change is a commit on `main`.** Several workflows (`autonomous-loop.yml`, `compliance-check.yml`, `icarus-pulse.yml`) run on pushes to `main`, so every status change spends Actions minutes. Setting `RELAY_COMMIT_MESSAGE` to include `[skip ci]` stops those, but test that Pages still rebuilds. Alternatively point `RELAY_BRANCH`/Pages at a dedicated branch. Changing the Pages source is a repo settings change for you to make.
- If `main` is branch-protected, the PUT will fail with 403/422; use a dedicated Pages branch.
- GitHub Pages is public. Never publish anything private in `relay.json`.
- Pages and its CDN can take a minute or more to update after a commit.

## Rollback

- Run `removeTriggers()` (or delete the trigger in the Apps Script UI) and undeploy the web app.
- Delete the `GH_RELAY_TOKEN` and `RELAY_SHARED_SECRET` properties and revoke the token on GitHub.
- Revert or edit `docs/data/relay.json` with a normal commit if a bad payload was published.

## Reading it from the Orbital UI

Fetch it from the same origin with a cache-buster, and treat a stale `timestamp` as "offline":

```js
async function loadRelay() {
  const res = await fetch('data/relay.json?t=' + Date.now(), { cache: 'no-store' });
  if (!res.ok) throw new Error('relay unavailable: ' + res.status);
  const data = await res.json(); // { timestamp, status, tasks: [{ id, description, progress }] }
  const ageMin = (Date.now() - Date.parse(data.timestamp)) / 60000;
  return { ...data, stale: !(ageMin < 60) };
}
```

Render `description` with `textContent`, not `innerHTML`.

## Tests

```bash
node apps-script/test-relay.js        # stubbed Apps Script services, no network, no secrets
python3 scripts/validate_relay.py     # uses jsonschema if installed, else a stdlib fallback
```
