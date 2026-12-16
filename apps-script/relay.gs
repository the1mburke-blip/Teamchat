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
  const v = liveView_(readState_()); v.relayVersion = 'v3-key-pilot-ttl'; return json_(v);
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
    // Pilot directives (UI -> harness). Kept in their own property: never in doGet or on Pages.
    if (body.action === 'directive' || body.action === 'take') {
      const queue = JSON.parse(props.getProperty('DIRECTIVES') || '[]');
      if (body.action === 'directive') {
        const text = String(body.text || '').trim().slice(0, 2000);
        if (!text) return json_({ ok: false, error: 'text required' });
        queue.push({ text: text, at: new Date().toISOString() });
        props.setProperty('DIRECTIVES', JSON.stringify(queue.slice(-20)));
        return json_({ ok: true, queued: queue.length });
      }
      props.setProperty('DIRECTIVES', '[]');
      return json_({ ok: true, directives: queue });
    }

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
