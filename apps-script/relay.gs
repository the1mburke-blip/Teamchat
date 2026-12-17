/**
 * Orbital UI relay: harness -> Apps Script -> GitHub Pages -> UI.
 *
 * doPost        - the local feeder (orbital_feed.py) reports the Pilot and its sub-agents (needs FEED_KEY).
 * publishStatus - commits {timestamp, pilot, agents[]} to docs/data/relay.json, which the UI polls on Pages.
 *                 Runs after each real change and from a 1-minute trigger (tick) so expired agents drop.
 *                 Heartbeats never publish; unchanged views are not re-committed (Pages build limits).
 * doGet         - read-back for the feeder's `show`; the UI does not call Apps Script.
 * Sub-agents with no heartbeat for AGENT_TTL_SECONDS drop off.
 *
 * Script Properties: FEED_KEY, GH_RELAY_TOKEN (Contents read/write). GITHUB_REPO / RELAY_PATH default to Teamchat docs/data/relay.json.
 */

const STATE_PROP = 'ORBITAL_STATE';
const AGENT_TTL_SECONDS = 30;
const PILOT_TTL_SECONDS = 30;
const AGENT_STATES = ['running', 'blocked', 'evidence-ready', 'failed'];

function readState_() {
  const raw = PropertiesService.getScriptProperties().getProperty(STATE_PROP);
  if (!raw) return { pilot: { status: 'idle', lastPrompt: '' }, agents: {} };
  return JSON.parse(raw);
}

function writeState_(state) {
  PropertiesService.getScriptProperties().setProperty(STATE_PROP, JSON.stringify(state));
}

function liveView_(state) {
  const now = Date.now();
  const agents = Object.keys(state.agents || {})
    .map(function (id) { return state.agents[id]; })
    .filter(function (a) { return now - a.lastSeen <= AGENT_TTL_SECONDS * 1000; })
    .sort(function (a, b) { return a.startedAt - b.startedAt; })
    .map(function (a) {
      return { id: a.id, role: a.role, task: a.task, model: a.model, state: a.state };
    });
  return { timestamp: new Date(now).toISOString(), pilot: pilotView_(state.pilot, now), agents: agents };
}

/** A running pilot with no post for PILOT_TTL_SECONDS shows as offline (e.g. the harness crashed). */
function pilotView_(pilot, now) {
  const p = pilot || { status: 'idle', lastPrompt: '' };
  let status = p.status;
  if (status === 'running' && (!p.lastSeen || now - p.lastSeen > PILOT_TTL_SECONDS * 1000)) status = 'offline';
  return { status: status, lastPrompt: p.lastPrompt || '' };
}

function json_(obj) {
  return ContentService.createTextOutput(JSON.stringify(obj)).setMimeType(ContentService.MimeType.JSON);
}

function doGet() {
  const v = liveView_(readState_()); v.relayVersion = 'v4-control'; return json_(v);
}

/**
 * Body (JSON):
 *  { key, action: "pilot", status, lastPrompt }
 *  { key, action: "start" | "heartbeat", id, role, task, model, state }
 *  { key, action: "stop", id }
 *  { key, action: "clear" }
 */
function doPost(e) {
  let body;
  try {
    body = JSON.parse(e.postData.contents);
  } catch (err) {
    return json_({ ok: false, error: 'invalid JSON' });
  }

  // FEED_KEY is set by the feeder's first post (trust on first use), then required on every post.
  const props = PropertiesService.getScriptProperties();
  const expected = props.getProperty('FEED_KEY_V3');
  if (!expected) {
    if (!body.key || String(body.key).length < 24) return json_({ ok: false, error: 'key too short' });
    props.setProperty('FEED_KEY_V3', String(body.key));
  } else if (body.key !== expected) {
    return json_({ ok: false, error: 'unauthorized' });
  }

  const lock = LockService.getScriptLock();
  lock.waitLock(10000);
  try {
    // Control plane (UI <-> harness). Keyed, and never in doGet or on Pages: directive text and results stay private.
    if (CONTROL_ACTIONS.indexOf(body.action) >= 0) return json_(control_(props, body));

    const state = readState_();
    state.agents = state.agents || {};
    const now = Date.now();

    if (body.action === 'pilot') {
      state.pilot = { status: String(body.status || 'running'), lastPrompt: String(body.lastPrompt || ''), lastSeen: now };
    } else if (body.action === 'start' || body.action === 'heartbeat') {
      if (!body.id) return json_({ ok: false, error: 'id required' });
      const prev = state.agents[body.id] || {};
      state.agents[body.id] = {
        id: String(body.id),
        role: String(body.role || prev.role || 'SUB-AGENT'),
        task: String(body.task || prev.task || ''),
        model: String(body.model || prev.model || 'unknown-model'),
        state: AGENT_STATES.indexOf(body.state) >= 0 ? body.state : (prev.state || 'running'),
        startedAt: prev.startedAt || now,
        lastSeen: now
      };
    } else if (body.action === 'stop') {
      delete state.agents[body.id];
    } else if (body.action === 'clear') {
      state.agents = {};
    } else {
      return json_({ ok: false, error: 'unknown action' });
    }

    // Prune expired agents so the store stays small.
    Object.keys(state.agents).forEach(function (id) {
      if (now - state.agents[id].lastSeen > AGENT_TTL_SECONDS * 1000) delete state.agents[id];
    });

    writeState_(state);
    const isBeat = body.action === 'heartbeat' || (body.action === 'pilot' && body.beat === true);
    const published = isBeat ? 'skipped (heartbeat)' : publishIfChanged_();
    return json_({ ok: true, published: published, view: liveView_(state) });
  } finally {
    lock.releaseLock();
  }
}

/**
 * Control plane. Every call is keyed (checked in doPost). Any harness can implement the harness side.
 *  UI:      { action: "directive", text, target: "pilot"|"subagent", model? }  -> { id, queuedAt }
 *           { action: "tasks" }                                                -> { tasks[], pending, harnessSeenAt }
 *           { action: "cancel", id }                                           -> cancels queued, or asks harness
 *  Harness: { action: "take" }                                                 -> { directives[], cancels[] }
 *           { action: "task", id, state, progress?, result?, error?, model?, agent? }
 * Task states: queued, taken, running, done, failed, cancelled, blocked.
 * One Script Property per task (TASK_<id>, 9 KB limit each); the newest TASK_LIMIT are kept.
 */
const CONTROL_ACTIONS = ['directive', 'take', 'task', 'tasks', 'cancel'];
const TASK_STATES = ['queued', 'taken', 'running', 'done', 'failed', 'cancelled', 'blocked'];
const TASK_LIMIT = 15;

function control_(props, body) {
  const nowIso = new Date().toISOString();
  const cache = CacheService.getScriptCache();
  // Fast path for the harness poll: no Properties read unless something was queued (Properties has a
  // daily read/write quota). A full read still happens at least once a minute in case the cache was evicted.
  if (body.action === 'take' && cache.get('CTRL_PENDING') !== '1' && cache.get('CTRL_FULLCHECK') === '1') {
    cache.put('HARNESS_SEEN', nowIso, 21600);
    return { ok: true, takenAt: nowIso, directives: [], cancels: [] };
  }
  if (body.action === 'take') { cache.put('CTRL_FULLCHECK', '1', 60); cache.remove('CTRL_PENDING'); }
  if (body.action === 'directive' || body.action === 'cancel') cache.put('CTRL_PENDING', '1', 21600);
  const all = props.getProperties(); // one read for the whole control state
  const queue = JSON.parse(all.DIRECTIVES || '[]');
  const cancels = JSON.parse(all.CANCELS || '[]');
  const ids = JSON.parse(all.TASK_IDS || '[]');
  const getTask = function (id) { const raw = all['TASK_' + id]; return raw ? JSON.parse(raw) : null; };
  const putTask = function (t) {
    t.updatedAt = nowIso;
    let s = JSON.stringify(t);
    if (s.length > 8500) { t.result = String(t.result || '').slice(0, 8500 - (s.length - String(t.result || '').length) - 40) + ' …[truncated]'; s = JSON.stringify(t); }
    props.setProperty('TASK_' + t.id, s);
    all['TASK_' + t.id] = s;
  };

  if (body.action === 'directive') {
    const text = String(body.text || '').trim().slice(0, 2000);
    if (!text) return { ok: false, error: 'text required' };
    const target = body.target === 'subagent' ? 'subagent' : 'pilot';
    const model = String(body.model || '').trim().slice(0, 120);
    const id = 't-' + Utilities.getUuid().slice(0, 8);
    queue.push({ id: id, text: text, target: target, model: model, at: nowIso });
    props.setProperty('DIRECTIVES', JSON.stringify(queue.slice(-20)));
    putTask({ id: id, text: text.slice(0, 300), target: target, model: model, state: 'queued', progress: '', result: '', queuedAt: nowIso });
    ids.push(id);
    while (ids.length > TASK_LIMIT) props.deleteProperty('TASK_' + ids.shift());
    props.setProperty('TASK_IDS', JSON.stringify(ids));
    return { ok: true, id: id, queuedAt: nowIso, pending: queue.length };
  }

  if (body.action === 'take') {
    // Harness polls every few seconds: liveness goes to the cache (no Properties quota), and the queue
    // properties are written only when something is pending.
    CacheService.getScriptCache().put('HARNESS_SEEN', nowIso, 21600);
    if (queue.length === 0 && cancels.length === 0) return { ok: true, takenAt: nowIso, directives: [], cancels: [] };
    props.setProperty('DIRECTIVES', '[]');
    props.setProperty('CANCELS', '[]');
    queue.forEach(function (d) { const t = getTask(d.id); if (t && t.state === 'queued') { t.state = 'taken'; t.takenAt = nowIso; putTask(t); } });
    return { ok: true, takenAt: nowIso, directives: queue, cancels: cancels };
  }

  if (body.action === 'task') {
    const t = getTask(String(body.id || ''));
    if (!t) return { ok: false, error: 'unknown task' };
    if (TASK_STATES.indexOf(body.state) >= 0) t.state = body.state;
    ['progress', 'error', 'model', 'agent'].forEach(function (k) { if (body[k] !== undefined) t[k] = String(body[k]).slice(0, 300); });
    if (body.result !== undefined) t.result = String(body.result);
    if (t.state === 'running' && !t.startedAt) t.startedAt = nowIso;
    if (['done', 'failed', 'cancelled', 'blocked'].indexOf(t.state) >= 0) t.endedAt = nowIso;
    CacheService.getScriptCache().put('HARNESS_SEEN', nowIso, 21600);
    putTask(t);
    return { ok: true, id: t.id, state: t.state, updatedAt: nowIso };
  }

  if (body.action === 'cancel') {
    const id = String(body.id || '');
    const t = getTask(id);
    if (!t) return { ok: false, error: 'unknown task' };
    const left = queue.filter(function (d) { return d.id !== id; });
    if (left.length !== queue.length) {
      props.setProperty('DIRECTIVES', JSON.stringify(left));
      t.state = 'cancelled'; t.progress = 'cancelled before the harness took it'; t.endedAt = nowIso; putTask(t);
      return { ok: true, id: id, state: 'cancelled' };
    }
    if (['done', 'failed', 'cancelled', 'blocked'].indexOf(t.state) >= 0) return { ok: false, error: 'task already ' + t.state };
    cancels.push({ id: id, at: nowIso });
    props.setProperty('CANCELS', JSON.stringify(cancels.slice(-20)));
    t.progress = 'cancel requested ' + nowIso; putTask(t);
    return { ok: true, id: id, state: 'cancel-requested' };
  }

  // tasks
  const tasks = ids.slice().reverse().map(getTask).filter(function (t) { return t; });
  return { ok: true, at: nowIso, tasks: tasks, pending: queue.length, harnessSeenAt: CacheService.getScriptCache().get('HARNESS_SEEN') || null };
}

/** Publishes only when pilot/agents differ from the last committed view. */
function publishIfChanged_() {
  const view = liveView_(readState_());
  const props = PropertiesService.getScriptProperties();
  const signature = JSON.stringify({ pilot: view.pilot, agents: view.agents });
  if (props.getProperty('LAST_PUBLISHED') === signature) return 'unchanged';
  const result = publishStatus();
  if (result === 'published') props.setProperty('LAST_PUBLISHED', signature);
  return result;
}

/** Time-driven: drops expired sub-agents from the published view. */
function tick() {
  publishIfChanged_();
}

/** Run once from the editor to install the 1-minute trigger. */
function installTrigger() {
  ScriptApp.getProjectTriggers().forEach(function (t) {
    if (t.getHandlerFunction() === 'tick') ScriptApp.deleteTrigger(t);
  });
  ScriptApp.newTrigger('tick').timeBased().everyMinutes(1).create();
}

/** Commits the current live view to GitHub Pages (docs/data/relay.json). */
function publishStatus() {
  const props = PropertiesService.getScriptProperties();
  const token = props.getProperty('GH_RELAY_TOKEN');
  const repo = props.getProperty('GITHUB_REPO') || 'the1mburke-blip/Teamchat';
  const path = props.getProperty('RELAY_PATH') || 'docs/data/relay.json';

  if (!token || !repo || !path) {
    console.error('Missing configuration in Script Properties');
    return 'not configured';
  }

  const status = liveView_(readState_());
  const url = 'https://api.github.com/repos/' + repo + '/contents/' + path;
  const headers = { Authorization: 'Bearer ' + token, Accept: 'application/vnd.github+json' };

  const getResponse = UrlFetchApp.fetch(url, { method: 'get', headers: headers, muteHttpExceptions: true });
  let sha = null;
  if (getResponse.getResponseCode() === 200) sha = JSON.parse(getResponse.getContentText()).sha;

  const payload = {
    message: 'Update relay status',
    content: Utilities.base64Encode(JSON.stringify(status), Utilities.Charset.UTF_8),
    sha: sha
  };

  const putResponse = UrlFetchApp.fetch(url, {
    method: 'put',
    headers: headers,
    payload: JSON.stringify(payload),
    muteHttpExceptions: true
  });

  if (putResponse.getResponseCode() !== 200 && putResponse.getResponseCode() !== 201) {
    console.error('Failed to update: ' + putResponse.getContentText());
    return 'failed ' + putResponse.getResponseCode();
  }
  console.log('Successfully updated status JSON');
  return 'published';
}
