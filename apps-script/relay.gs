/**
 * Outbound-only status relay: Google Apps Script -> GitHub Contents API -> GitHub Pages.
 *
 * Nothing calls into a private network. Apps Script only makes outbound HTTPS
 * calls to api.github.com. Pages serves docs/ from main, so the default target is
 * docs/data/relay.json on branch main.
 *
 * Script Properties (set by the owner, never committed):
 *   GH_RELAY_TOKEN       required. Fine-grained PAT, this repo only, Contents: read/write.
 *   GITHUB_REPO          required. "owner/name".
 *   RELAY_PATH           optional. Default "docs/data/relay.json".
 *   RELAY_BRANCH         optional. Default "main" (the Pages branch).
 *   RELAY_COMMIT_MESSAGE optional. Default "relay: update status" (max 100 chars). Adding "[skip ci]"
 *                        stops GitHub Actions push workflows; check that Pages still rebuilds.
 *   RELAY_MAX_AGE_MIN    optional. Default 60. Used only by the scheduled heartbeat (buildStatus).
 *   RELAY_SHARED_SECRET  required for doPost only. At least 16 characters. Never logged.
 *
 * Status source (see README): producers push a payload with doPost(e), or call
 * publishStatus(payload). The time trigger calls scheduledPublish(), which only
 * publishes an "idle" heartbeat when the published file has gone stale.
 */

var RELAY_MAX_BYTES = 262144; // 256 KB cap on the serialised relay.json
var RELAY_MAX_ATTEMPTS = 3;
var RELAY_BASE_DELAY_MS = 1000;
var RELAY_MAX_DELAY_MS = 30000;
var RELAY_LOCK_WAIT_MS = 30000;
var RELAY_TRIGGER_HANDLER = 'scheduledPublish';
var RELAY_TRIGGER_MINUTES = 15;
var RELAY_STATUSES = ['idle', 'processing', 'error', 'ready'];
var RELAY_LIMITS = { maxTasks: 50, maxId: 64, maxDescription: 200 };

// ---------------------------------------------------------------- redaction

/** Remove anything token-like (and any literal secret values passed in) from text. */
function sanitize_(text, secrets) {
  var s = String(text === undefined || text === null ? '' : text);
  (secrets || []).forEach(function (secret) {
    if (secret && String(secret).length >= 4) s = s.split(String(secret)).join('[redacted]');
  });
  s = s.replace(/(gh[pousr]_|github_pat_)[A-Za-z0-9_]+/g, '[redacted]');
  s = s.replace(/xox[abprs]-[A-Za-z0-9-]+/g, '[redacted]');
  s = s.replace(/Bearer\s+[A-Za-z0-9._~+\/=-]+/gi, 'Bearer [redacted]');
  s = s.replace(/[A-Za-z0-9_\-+\/=]{32,}/g, '[redacted]');
  s = s.replace(/[\r\n\t]+/g, ' ');
  return s.length > 120 ? s.slice(0, 120) + '...' : s;
}

/** Short, sanitised message from a GitHub error body. The raw body is never returned. */
function safeMessage_(response, secrets) {
  try {
    var parsed = JSON.parse(response.getContentText());
    if (parsed && typeof parsed.message === 'string') return sanitize_(parsed.message, secrets);
  } catch (e) { /* not JSON */ }
  return '';
}

function RelayError_(code, message) {
  var err = new Error(code + (message ? ': ' + message : ''));
  err.relayCode = code;
  return err;
}

// ------------------------------------------------------------ configuration

function getConfig_() {
  var props = PropertiesService.getScriptProperties();
  var token = props.getProperty('GH_RELAY_TOKEN');
  var repo = props.getProperty('GITHUB_REPO');
  if (!token) throw RelayError_('missing_config', 'GH_RELAY_TOKEN');
  if (!repo) throw RelayError_('missing_config', 'GITHUB_REPO');
  var path = props.getProperty('RELAY_PATH') || 'docs/data/relay.json';
  var branch = props.getProperty('RELAY_BRANCH') || 'main';
  var message = (props.getProperty('RELAY_COMMIT_MESSAGE') || 'relay: update status').replace(/[\r\n]+/g, ' ').slice(0, 100);
  var maxAge = parseInt(props.getProperty('RELAY_MAX_AGE_MIN') || '60', 10);
  if (!/^[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+$/.test(repo)) throw RelayError_('bad_config', 'GITHUB_REPO must be owner/name');
  if (!/^[A-Za-z0-9_.\/-]+$/.test(path) || path.indexOf('..') >= 0 || path.charAt(0) === '/') throw RelayError_('bad_config', 'RELAY_PATH');
  if (!/^[A-Za-z0-9_.\/-]+$/.test(branch) || branch.indexOf('..') >= 0) throw RelayError_('bad_config', 'RELAY_BRANCH');
  return {
    token: token,
    repo: repo,
    path: path,
    branch: branch,
    message: message,
    maxAgeMin: isFinite(maxAge) && maxAge > 0 ? maxAge : 60,
    url: 'https://api.github.com/repos/' + repo + '/contents/' + path.split('/').map(encodeURIComponent).join('/')
  };
}

// --------------------------------------------------------------- validation

/** Mirrors docs/data/relay.schema.json. Returns an array of error strings (no values echoed). */
function validatePayload_(p) {
  var errors = [];
  if (!p || typeof p !== 'object' || Array.isArray(p)) return ['payload must be an object'];
  Object.keys(p).forEach(function (k) {
    if (k !== 'timestamp' && k !== 'status' && k !== 'tasks') errors.push('unexpected field: ' + sanitize_(k));
  });
  if (typeof p.timestamp !== 'string' ||
      !/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}:\d{2})$/.test(p.timestamp) ||
      isNaN(Date.parse(p.timestamp))) errors.push('timestamp must be an ISO 8601 date-time');
  if (RELAY_STATUSES.indexOf(p.status) < 0) errors.push('status must be one of ' + RELAY_STATUSES.join('|'));
  if (!Array.isArray(p.tasks)) {
    errors.push('tasks must be an array');
  } else {
    if (p.tasks.length > RELAY_LIMITS.maxTasks) errors.push('tasks exceeds ' + RELAY_LIMITS.maxTasks + ' items');
    p.tasks.forEach(function (t, i) {
      var at = 'tasks[' + i + ']';
      if (!t || typeof t !== 'object' || Array.isArray(t)) { errors.push(at + ' must be an object'); return; }
      Object.keys(t).forEach(function (k) {
        if (k !== 'id' && k !== 'description' && k !== 'progress') errors.push(at + ' unexpected field: ' + sanitize_(k));
      });
      if (typeof t.id !== 'string' || t.id.length < 1 || t.id.length > RELAY_LIMITS.maxId) errors.push(at + '.id must be a string of 1-' + RELAY_LIMITS.maxId + ' chars');
      if (typeof t.description !== 'string' || t.description.length > RELAY_LIMITS.maxDescription) errors.push(at + '.description must be a string of at most ' + RELAY_LIMITS.maxDescription + ' chars');
      if (typeof t.progress !== 'number' || !isFinite(t.progress) || t.progress < 0 || t.progress > 100) errors.push(at + '.progress must be a number 0-100');
    });
  }
  return errors;
}

function byteLength_(s) {
  return encodeURIComponent(s).replace(/%[0-9A-Fa-f]{2}/g, 'x').length;
}

// --------------------------------------------------------------- GitHub I/O

function headers_(cfg) {
  return { Authorization: 'Bearer ' + cfg.token, Accept: 'application/vnd.github+json', 'X-GitHub-Api-Version': '2022-11-28' };
}

function headerValue_(response, name) {
  var h = (response.getAllHeaders && response.getAllHeaders()) || (response.getHeaders && response.getHeaders()) || {};
  var lower = name.toLowerCase();
  var keys = Object.keys(h);
  for (var i = 0; i < keys.length; i++) if (keys[i].toLowerCase() === lower) return h[keys[i]];
  return null;
}

function backoffMs_(attempt, response) {
  var ms = RELAY_BASE_DELAY_MS * Math.pow(2, attempt - 1);
  if (response) {
    var ra = parseInt(headerValue_(response, 'Retry-After'), 10);
    if (isFinite(ra) && ra >= 0) ms = Math.max(ms, ra * 1000);
  }
  return Math.min(ms, RELAY_MAX_DELAY_MS);
}

function isRetryableStatus_(code) { return code === 429 || (code >= 500 && code <= 599); }

function fetch_(cfg, method, url, payload) {
  var options = { method: method, headers: headers_(cfg), muteHttpExceptions: true };
  if (payload !== undefined) { options.contentType = 'application/json'; options.payload = JSON.stringify(payload); }
  return UrlFetchApp.fetch(url, options);
}

/** GET the current file. Returns {exists:false} on 404 and throws on any other non-200. */
function getCurrent_(cfg, attempt) {
  var res = fetch_(cfg, 'get', cfg.url + '?ref=' + encodeURIComponent(cfg.branch));
  var code = res.getResponseCode();
  if (code === 200) {
    var body = JSON.parse(res.getContentText());
    return { exists: true, sha: body.sha, content: String(body.content || '').replace(/\s+/g, '') };
  }
  if (code === 404) return { exists: false };
  var msg = safeMessage_(res, [cfg.token]);
  console.error('relay: GET failed status=' + code + (msg ? ' message=' + msg : ''));
  if (isRetryableStatus_(code) && attempt < RELAY_MAX_ATTEMPTS) {
    throw { retry: true, delay: backoffMs_(attempt, res), code: code };
  }
  throw RelayError_('github_get_failed', 'status ' + code);
}

function decode_(b64) {
  return Utilities.newBlob(Utilities.base64Decode(b64)).getDataAsString('UTF-8');
}

/** Create or update the file with sha handling, retry and exponential backoff. */
function putFile_(cfg, json) {
  var encoded = Utilities.base64Encode(json, Utilities.Charset.UTF_8);
  for (var attempt = 1; attempt <= RELAY_MAX_ATTEMPTS; attempt++) {
    try {
      var current = getCurrent_(cfg, attempt);
      if (current.exists && current.content === encoded) {
        console.log('relay: unchanged, no commit');
        return 'unchanged';
      }
      var body = { message: cfg.message, content: encoded, branch: cfg.branch };
      if (current.exists) body.sha = current.sha; // 404 -> create, so no sha key at all
      var res = fetch_(cfg, 'put', cfg.url, body);
      var code = res.getResponseCode();
      if (code === 200 || code === 201) {
        console.log('relay: ' + (code === 201 ? 'created' : 'updated') + ' status=' + code);
        return code === 201 ? 'created' : 'updated';
      }
      var msg = safeMessage_(res, [cfg.token]);
      console.error('relay: PUT failed status=' + code + (msg ? ' message=' + msg : '') + ' attempt=' + attempt);
      if (attempt >= RELAY_MAX_ATTEMPTS) throw RelayError_('github_put_failed', 'status ' + code + ' after ' + attempt + ' attempts');
      if (code === 409 || code === 422) {
        // sha conflict: loop again, which re-GETs the current sha
        Utilities.sleep(backoffMs_(attempt, null) / 2);
        continue;
      }
      if (isRetryableStatus_(code)) {
        Utilities.sleep(backoffMs_(attempt, res));
        continue;
      }
      throw RelayError_('github_put_failed', 'status ' + code);
    } catch (e) {
      if (e && e.retry) { Utilities.sleep(e.delay); continue; }
      if (e && e.relayCode) throw e;
      // network-level failure from UrlFetchApp
      console.error('relay: fetch error ' + sanitize_(e && e.message, [cfg.token]) + ' attempt=' + attempt);
      if (attempt >= RELAY_MAX_ATTEMPTS) throw RelayError_('fetch_failed', 'after ' + attempt + ' attempts');
      Utilities.sleep(backoffMs_(attempt, null));
    }
  }
  throw RelayError_('github_put_failed', 'exhausted');
}

// ----------------------------------------------------------- public entry points

/**
 * Publish a payload (or, with no argument, a heartbeat from buildStatus()).
 * Returns 'created' | 'updated' | 'unchanged' | 'skipped'. Throws a sanitised Error on failure.
 */
function publishStatus(payload) {
  var cfg = getConfig_();
  var lock = LockService.getScriptLock();
  if (!lock.tryLock(RELAY_LOCK_WAIT_MS)) throw RelayError_('lock_timeout', 'another publish is running');
  try {
    if (payload === undefined) {
      payload = buildStatus(cfg);
      if (payload === null) { console.log('relay: published status is fresh, nothing to do'); return 'skipped'; }
    }
    var json = JSON.stringify(payload, null, 2) + '\n';
    var size = byteLength_(json);
    if (size > RELAY_MAX_BYTES) {
      console.error('relay: refused, payload is ' + size + ' bytes (cap ' + RELAY_MAX_BYTES + ')');
      throw RelayError_('payload_too_large', size + ' > ' + RELAY_MAX_BYTES);
    }
    var errors = validatePayload_(payload);
    if (errors.length) {
      console.error('relay: refused, invalid payload (' + errors.length + ' errors): ' + errors.slice(0, 5).join('; '));
      throw RelayError_('invalid_payload', errors.length + ' errors');
    }
    return putFile_(cfg, json);
  } finally {
    lock.releaseLock();
  }
}

/**
 * Heartbeat source. The published file itself is the only reliable status store in this
 * repo that Apps Script can read: if it is newer than RELAY_MAX_AGE_MIN minutes, return null
 * (nothing to publish). If it is stale or missing, return an honest "idle" payload with no tasks.
 */
function buildStatus(cfg) {
  cfg = cfg || getConfig_();
  var current = getCurrent_(cfg, RELAY_MAX_ATTEMPTS);
  if (current.exists) {
    try {
      var ts = Date.parse(JSON.parse(decode_(current.content)).timestamp);
      if (isFinite(ts) && Date.now() - ts < cfg.maxAgeMin * 60000) return null;
    } catch (e) { /* unreadable file: replace it with a heartbeat */ }
  }
  return { timestamp: new Date().toISOString().replace(/\.\d+Z$/, 'Z'), status: 'idle', tasks: [] };
}

/** Time-trigger handler. Triggers pass an event object, so this wrapper takes no payload. */
function scheduledPublish() {
  return publishStatus();
}

function constantTimeEquals_(a, b) {
  a = String(a); b = String(b);
  var diff = a.length ^ b.length;
  var n = Math.max(a.length, b.length);
  for (var i = 0; i < n; i++) diff |= (a.charCodeAt(i % (a.length || 1)) || 0) ^ (b.charCodeAt(i % (b.length || 1)) || 0);
  return diff === 0;
}

function json_(obj) {
  return ContentService.createTextOutput(JSON.stringify(obj)).setMimeType(ContentService.MimeType.JSON);
}

/**
 * Web app endpoint for producers. POST JSON: {"secret": "<RELAY_SHARED_SECRET>", "payload": {...}}.
 * Apps Script web apps cannot read request headers, so the secret travels in the body.
 * Responses never echo input or internal errors.
 */
function doPost(e) {
  var secret = PropertiesService.getScriptProperties().getProperty('RELAY_SHARED_SECRET');
  if (!secret || secret.length < 16) {
    console.error('relay: doPost disabled, RELAY_SHARED_SECRET missing or too short');
    return json_({ ok: false, error: 'disabled' });
  }
  var raw = e && e.postData && e.postData.contents;
  if (typeof raw !== 'string' || raw.length > RELAY_MAX_BYTES + 1024) {
    console.error('relay: doPost rejected body');
    return json_({ ok: false, error: 'bad_request' });
  }
  var body;
  try { body = JSON.parse(raw); } catch (err) { return json_({ ok: false, error: 'bad_request' }); }
  if (!body || typeof body.secret !== 'string' || !constantTimeEquals_(body.secret, secret)) {
    console.error('relay: doPost unauthorized');
    return json_({ ok: false, error: 'unauthorized' });
  }
  try {
    var result = publishStatus(body.payload === undefined ? null : body.payload);
    return json_({ ok: true, result: result });
  } catch (err) {
    var code = (err && err.relayCode) || 'publish_failed';
    console.error('relay: doPost failed code=' + code);
    return json_({ ok: false, error: code });
  }
}

// ----------------------------------------------------------------- triggers

/** Idempotent: leaves exactly one time-driven trigger for scheduledPublish. */
function installTrigger() {
  var existing = ScriptApp.getProjectTriggers().filter(function (t) { return t.getHandlerFunction() === RELAY_TRIGGER_HANDLER; });
  if (existing.length === 1) { console.log('relay: trigger already installed'); return 'exists'; }
  existing.forEach(function (t) { ScriptApp.deleteTrigger(t); });
  ScriptApp.newTrigger(RELAY_TRIGGER_HANDLER).timeBased().everyMinutes(RELAY_TRIGGER_MINUTES).create();
  console.log('relay: trigger installed every ' + RELAY_TRIGGER_MINUTES + ' minutes');
  return 'installed';
}

function removeTriggers() {
  var removed = 0;
  ScriptApp.getProjectTriggers().forEach(function (t) {
    if (t.getHandlerFunction() === RELAY_TRIGGER_HANDLER) { ScriptApp.deleteTrigger(t); removed++; }
  });
  console.log('relay: removed ' + removed + ' trigger(s)');
  return removed;
}
