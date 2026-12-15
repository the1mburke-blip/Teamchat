// No-secret test for relay.gs. Run: node apps-script/test-relay.js
// Stubs the Apps Script globals and loads relay.gs in a vm. Never touches the network.
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const assert = require('assert');

const SRC = fs.readFileSync(path.join(__dirname, 'relay.gs'), 'utf8');
const TOKEN = 'ghp_' + 'A'.repeat(36);          // fake, test-only
const SECRET = 'shared-secret-for-tests-0123456789';

function res(code, body, headers) {
  return {
    getResponseCode: () => code,
    getContentText: () => (typeof body === 'string' ? body : JSON.stringify(body)),
    getAllHeaders: () => headers || {},
  };
}

function makeEnv(props, script) {
  const env = { calls: [], sleeps: [], logs: [], errors: [], triggers: [], lockOk: true, released: 0 };
  const steps = script.slice();
  const sandbox = {
    console: { log: (m) => env.logs.push(String(m)), error: (m) => env.errors.push(String(m)) },
    PropertiesService: { getScriptProperties: () => ({ getProperty: (k) => (k in props ? props[k] : null) }) },
    UrlFetchApp: {
      fetch: (url, options) => {
        env.calls.push({ url, options });
        const next = steps.shift();
        if (!next) throw new Error('unexpected fetch #' + env.calls.length);
        if (next instanceof Error) throw next;
        return next;
      },
    },
    Utilities: {
      Charset: { UTF_8: 'UTF_8' },
      sleep: (ms) => env.sleeps.push(ms),
      base64Encode: (s, cs) => { assert.strictEqual(cs, 'UTF_8', 'base64Encode must pass UTF_8'); return Buffer.from(s, 'utf8').toString('base64'); },
      base64Decode: (s) => Array.from(Buffer.from(s, 'base64')),
      newBlob: (bytes) => ({ getDataAsString: () => Buffer.from(bytes).toString('utf8') }),
    },
    LockService: { getScriptLock: () => ({ tryLock: () => env.lockOk, releaseLock: () => { env.released++; } }) },
    ContentService: {
      MimeType: { JSON: 'json' },
      createTextOutput: (s) => ({ text: s, setMimeType() { return this; } }),
    },
    ScriptApp: {
      getProjectTriggers: () => env.triggers,
      deleteTrigger: (t) => { env.triggers = env.triggers.filter((x) => x !== t); },
      newTrigger: (fn) => ({
        timeBased: () => ({ everyMinutes: (n) => ({ create: () => { env.triggers.push({ getHandlerFunction: () => fn, minutes: n }); } }) }),
      }),
    },
  };
  const ctx = vm.createContext(sandbox);
  env.api = vm.runInContext(SRC + '\n;({ publishStatus, buildStatus, scheduledPublish, doPost, installTrigger, removeTriggers, validatePayload_, sanitize_, constantTimeEquals_ })', ctx);
  return env;
}

const BASE = { GH_RELAY_TOKEN: TOKEN, GITHUB_REPO: 'owner/repo', RELAY_SHARED_SECRET: SECRET };
const GOOD = { timestamp: '2026-12-15T23:10:00Z', status: 'ready', tasks: [{ id: 't1', description: 'Caf\u00e9 \u20ac sync', progress: 50 }] };
const b64 = (o) => Buffer.from(typeof o === 'string' ? o : JSON.stringify(o, null, 2) + '\n', 'utf8').toString('base64');
const putBody = (env, i) => JSON.parse(env.calls[i].options.payload);

let passed = 0, failed = 0;
function t(name, fn) {
  try { fn(); passed++; console.log('ok   - ' + name); }
  catch (e) { failed++; console.log('FAIL - ' + name + '\n       ' + (e && e.message)); }
}
function allText(env) { return env.logs.concat(env.errors).join('\n'); }
function assertNoSecrets(env, extra) {
  const text = allText(env) + (extra || '');
  assert(!text.includes(TOKEN), 'token leaked');
  assert(!text.includes(SECRET), 'shared secret leaked');
  assert(!/ghp_[A-Za-z0-9]{10}/.test(text), 'token-like string leaked');
}

t('create on 404 omits sha, sends branch, UTF-8 base64, auth header', () => {
  const env = makeEnv(BASE, [res(404, { message: 'Not Found' }), res(201, {})]);
  assert.strictEqual(env.api.publishStatus(GOOD), 'created');
  assert.strictEqual(env.calls.length, 2);
  assert(env.calls[0].url.endsWith('/contents/docs/data/relay.json?ref=main'), env.calls[0].url);
  const body = putBody(env, 1);
  assert(!('sha' in body), 'sha must be omitted on create');
  assert.strictEqual(body.branch, 'main');
  assert.strictEqual(JSON.parse(Buffer.from(body.content, 'base64').toString('utf8')).tasks[0].description, 'Caf\u00e9 \u20ac sync');
  assert.strictEqual(env.calls[1].options.method, 'put');
  assert.strictEqual(env.calls[1].options.headers.Authorization, 'Bearer ' + TOKEN);
  assert.strictEqual(env.released, 1);
  assertNoSecrets(env);
});

t('update on 200 sends the current sha and configured branch/path', () => {
  const env = makeEnv(Object.assign({}, BASE, { RELAY_BRANCH: 'gh-pages', RELAY_PATH: 'site/relay.json' }),
    [res(200, { sha: 'sha-1', content: b64({ old: true }) }), res(200, {})]);
  assert.strictEqual(env.api.publishStatus(GOOD), 'updated');
  assert(env.calls[0].url.endsWith('/contents/site/relay.json?ref=gh-pages'));
  assert.strictEqual(putBody(env, 1).sha, 'sha-1');
  assert.strictEqual(putBody(env, 1).branch, 'gh-pages');
});

t('commit message is configurable and single-line', () => {
  const env = makeEnv(Object.assign({}, BASE, { RELAY_COMMIT_MESSAGE: 'relay: update [skip ci]\nsecond line' }), [res(404, {}), res(201, {})]);
  env.api.publishStatus(GOOD);
  assert.strictEqual(putBody(env, 1).message, 'relay: update [skip ci] second line');
  const env2 = makeEnv(BASE, [res(404, {}), res(201, {})]);
  env2.api.publishStatus(GOOD);
  assert.strictEqual(putBody(env2, 1).message, 'relay: update status');
});

t('unchanged content skips the PUT', () => {
  const env = makeEnv(BASE, [res(200, { sha: 's', content: b64(GOOD) })]);
  assert.strictEqual(env.api.publishStatus(GOOD), 'unchanged');
  assert.strictEqual(env.calls.length, 1);
});

t('409 conflict re-GETs the sha and retries', () => {
  const env = makeEnv(BASE, [
    res(200, { sha: 'sha-1', content: b64({}) }), res(409, { message: 'conflict' }),
    res(200, { sha: 'sha-2', content: b64({}) }), res(200, {}),
  ]);
  assert.strictEqual(env.api.publishStatus(GOOD), 'updated');
  assert.strictEqual(env.calls.length, 4);
  assert.strictEqual(putBody(env, 1).sha, 'sha-1');
  assert.strictEqual(putBody(env, 3).sha, 'sha-2');
});

t('5xx backs off exponentially then succeeds', () => {
  const env = makeEnv(BASE, [
    res(200, { sha: 's', content: b64({}) }), res(503, { message: 'down' }),
    res(200, { sha: 's', content: b64({}) }), res(502, { message: 'bad gateway' }),
    res(200, { sha: 's', content: b64({}) }), res(200, {}),
  ]);
  assert.strictEqual(env.api.publishStatus(GOOD), 'updated');
  assert.deepStrictEqual(env.sleeps, [1000, 2000]);
});

t('429 honours Retry-After', () => {
  const env = makeEnv(BASE, [
    res(200, { sha: 's', content: b64({}) }), res(429, { message: 'rate limited' }, { 'Retry-After': '7' }),
    res(200, { sha: 's', content: b64({}) }), res(200, {}),
  ]);
  assert.strictEqual(env.api.publishStatus(GOOD), 'updated');
  assert.deepStrictEqual(env.sleeps, [7000]);
});

t('gives up after 3 attempts with a sanitised error', () => {
  const leak = 'Bad credentials ' + TOKEN + ' ' + SECRET;
  const env = makeEnv(BASE, [
    res(200, { sha: 's', content: b64({}) }), res(500, { message: leak }),
    res(200, { sha: 's', content: b64({}) }), res(500, { message: leak }),
    res(200, { sha: 's', content: b64({}) }), res(500, { message: leak }),
  ]);
  let err;
  try { env.api.publishStatus(GOOD); } catch (e) { err = e; }
  assert(err && err.relayCode === 'github_put_failed', 'expected github_put_failed');
  assert.strictEqual(env.calls.length, 6);
  assertNoSecrets(env, err.message);
});

t('GET errors other than 404 throw and never PUT', () => {
  const env = makeEnv(BASE, [res(403, { message: 'Resource not accessible' })]);
  let err;
  try { env.api.publishStatus(GOOD); } catch (e) { err = e; }
  assert(err && err.relayCode === 'github_get_failed');
  assert.strictEqual(env.calls.length, 1);
  assert(env.calls.every((c) => c.options.method === 'get'));
});

t('GET 500 retries with backoff, then gives up without a blind PUT', () => {
  const env = makeEnv(BASE, [res(500, {}), res(500, {}), res(500, {})]);
  let err;
  try { env.api.publishStatus(GOOD); } catch (e) { err = e; }
  assert(err && err.relayCode === 'github_get_failed');
  assert.strictEqual(env.calls.length, 3);
  assert.deepStrictEqual(env.sleeps, [1000, 2000]);
  assert(env.calls.every((c) => c.options.method === 'get'));
});

t('network exception is retried and redacted', () => {
  const env = makeEnv(BASE, [new Error('connect failed ' + TOKEN), res(404, {}), res(201, {})]);
  assert.strictEqual(env.api.publishStatus(GOOD), 'created');
  assert.deepStrictEqual(env.sleeps, [1000]);
  assertNoSecrets(env);
});

t('size cap refuses oversize payloads before any fetch', () => {
  const env = makeEnv(BASE, []);
  const big = { timestamp: GOOD.timestamp, status: 'ready', tasks: [{ id: 'x', description: 'y'.repeat(300 * 1024), progress: 1 }] };
  let err;
  try { env.api.publishStatus(big); } catch (e) { err = e; }
  assert(err && err.relayCode === 'payload_too_large');
  assert.strictEqual(env.calls.length, 0);
  assert(env.errors.some((m) => m.includes('refused')));
});

t('size cap counts UTF-8 bytes, not characters', () => {
  const env = makeEnv(BASE, []);
  const big = { timestamp: GOOD.timestamp, status: 'ready', tasks: [{ id: 'x', description: '\u20ac'.repeat(100 * 1024), progress: 1 }] };
  let err;
  try { env.api.publishStatus(big); } catch (e) { err = e; }
  assert(err && err.relayCode === 'payload_too_large');
});

t('schema rules are enforced before the PUT', () => {
  const bad = [
    { timestamp: 'nope', status: 'ready', tasks: [] },
    { timestamp: GOOD.timestamp, status: 'bogus', tasks: [] },
    { timestamp: GOOD.timestamp, status: 'ready', tasks: [{ id: 'a', description: 'd', progress: 101 }] },
    { timestamp: GOOD.timestamp, status: 'ready', tasks: [{ id: 'a', description: 'd', progress: -1 }] },
    { timestamp: GOOD.timestamp, status: 'ready', tasks: [{ id: '', description: 'd', progress: 1 }] },
    { timestamp: GOOD.timestamp, status: 'ready', tasks: [{ id: 'a', description: 'd', progress: 1, extra: 1 }] },
    { timestamp: GOOD.timestamp, status: 'ready', tasks: [], extra: 1 },
    { status: 'ready', tasks: [] },
    { timestamp: GOOD.timestamp, status: 'ready', tasks: 'x' },
    null,
  ];
  bad.forEach((p) => {
    const env = makeEnv(BASE, []);
    let err;
    try { env.api.publishStatus(p); } catch (e) { err = e; }
    assert(err && err.relayCode === 'invalid_payload', 'should reject ' + JSON.stringify(p));
    assert.strictEqual(env.calls.length, 0);
  });
  assert.strictEqual(JSON.stringify(makeEnv(BASE, []).api.validatePayload_(GOOD)), '[]');
});

t('redaction strips token-like strings and literal secrets', () => {
  const env = makeEnv(BASE, []);
  const s = env.api.sanitize_('x ' + TOKEN + ' github_pat_ABCDEF123456 xoxb-123-abc Bearer abc.def-ghi ' + 'Z'.repeat(40) + ' literal-secret-9', ['literal-secret-9']);
  assert(!/ghp_|github_pat_|xoxb|abc\.def|ZZZZ|literal-secret/.test(s), s);
  assert(env.api.sanitize_('a'.repeat(5) + ' ' + 'b '.repeat(200)).length <= 123);
});

t('missing config throws by property name only, no fetch', () => {
  const env = makeEnv({ GITHUB_REPO: 'owner/repo' }, []);
  let err;
  try { env.api.publishStatus(GOOD); } catch (e) { err = e; }
  assert(err && err.relayCode === 'missing_config' && err.message.includes('GH_RELAY_TOKEN'));
  assert.strictEqual(env.calls.length, 0);
  ['../etc', '/abs', 'a b'].forEach((p) => {
    const e2 = makeEnv(Object.assign({}, BASE, { RELAY_PATH: p }), []);
    assert.throws(() => e2.api.publishStatus(GOOD), /bad_config/);
  });
});

t('lock is required and always released', () => {
  const env = makeEnv(BASE, []);
  env.lockOk = false;
  assert.throws(() => env.api.publishStatus(GOOD), /lock_timeout/);
  assert.strictEqual(env.calls.length, 0);
  const env2 = makeEnv(BASE, [res(403, {})]);
  assert.throws(() => env2.api.publishStatus(GOOD));
  assert.strictEqual(env2.released, 1);
});

t('buildStatus: fresh file is skipped, stale file gets an idle heartbeat', () => {
  const fresh = Object.assign({}, GOOD, { timestamp: new Date(Date.now() - 5 * 60000).toISOString() });
  const env = makeEnv(BASE, [res(200, { sha: 's', content: b64(fresh) })]);
  assert.strictEqual(env.api.scheduledPublish(), 'skipped');
  assert.strictEqual(env.calls.length, 1);
  const stale = Object.assign({}, GOOD, { timestamp: '2020-01-01T00:00:00Z' });
  const env2 = makeEnv(BASE, [res(200, { sha: 's', content: b64(stale) }), res(200, { sha: 's', content: b64(stale) }), res(200, {})]);
  assert.strictEqual(env2.api.scheduledPublish(), 'updated');
  const body = JSON.parse(Buffer.from(putBody(env2, 2).content, 'base64').toString('utf8'));
  assert.strictEqual(body.status, 'idle');
  assert.strictEqual(body.tasks.length, 0);
  assert.strictEqual(env2.api.validatePayload_(body).length, 0);
});

t('doPost: wrong or missing secret is rejected without any fetch', () => {
  const env = makeEnv(BASE, []);
  const send = (o) => JSON.parse(env.api.doPost({ postData: { contents: typeof o === 'string' ? o : JSON.stringify(o) } }).text);
  assert.deepStrictEqual(send({ secret: 'wrong', payload: GOOD }), { ok: false, error: 'unauthorized' });
  assert.deepStrictEqual(send({ payload: GOOD }), { ok: false, error: 'unauthorized' });
  assert.deepStrictEqual(send('not json'), { ok: false, error: 'bad_request' });
  assert.deepStrictEqual(JSON.parse(env.api.doPost({}).text), { ok: false, error: 'bad_request' });
  assert.strictEqual(env.calls.length, 0);
  assertNoSecrets(env);
});

t('doPost: disabled when the shared secret is unset or short', () => {
  const env = makeEnv({ GH_RELAY_TOKEN: TOKEN, GITHUB_REPO: 'owner/repo', RELAY_SHARED_SECRET: 'short' }, []);
  assert.strictEqual(JSON.parse(env.api.doPost({ postData: { contents: '{}' } }).text).error, 'disabled');
});

t('doPost: valid secret publishes, errors are generic', () => {
  const env = makeEnv(BASE, [res(404, {}), res(201, {})]);
  const out = JSON.parse(env.api.doPost({ postData: { contents: JSON.stringify({ secret: SECRET, payload: GOOD }) } }).text);
  assert.deepStrictEqual(out, { ok: true, result: 'created' });
  const env2 = makeEnv(BASE, []);
  const bad = JSON.parse(env2.api.doPost({ postData: { contents: JSON.stringify({ secret: SECRET, payload: { nope: 1 } }) } }).text);
  assert.deepStrictEqual(bad, { ok: false, error: 'invalid_payload' });
  const env3 = makeEnv(BASE, []);
  assert.strictEqual(JSON.parse(env3.api.doPost({ postData: { contents: JSON.stringify({ secret: SECRET }) } }).text).error, 'invalid_payload');
  assertNoSecrets(env); assertNoSecrets(env2); assertNoSecrets(env3);
});

t('constantTimeEquals_ is correct', () => {
  const { constantTimeEquals_: eq } = makeEnv(BASE, []).api;
  assert(eq('abc', 'abc')); assert(!eq('abc', 'abd')); assert(!eq('abc', 'abcd')); assert(!eq('', 'a')); assert(eq('', ''));
});

t('installTrigger is idempotent and removeTriggers cleans up', () => {
  const env = makeEnv(BASE, []);
  assert.strictEqual(env.api.installTrigger(), 'installed');
  assert.strictEqual(env.api.installTrigger(), 'exists');
  assert.strictEqual(env.triggers.length, 1);
  assert.strictEqual(env.triggers[0].minutes, 15);
  assert.strictEqual(env.triggers[0].getHandlerFunction(), 'scheduledPublish');
  env.triggers.push({ getHandlerFunction: () => 'scheduledPublish' }); // duplicate
  assert.strictEqual(env.api.installTrigger(), 'installed');
  assert.strictEqual(env.triggers.length, 1);
  env.triggers.push({ getHandlerFunction: () => 'other' });
  assert.strictEqual(env.api.removeTriggers(), 1);
  assert.strictEqual(env.triggers.length, 1); // unrelated trigger untouched
});

console.log('\n' + passed + ' passed, ' + failed + ' failed');
process.exit(failed ? 1 : 0);
