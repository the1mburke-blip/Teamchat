// Offline test of the Athena git-ledger bridge (ICARUS_QUEUE enqueue + outcome relay).
// Apps Script services are stubbed and gh_ is replaced by an in-memory contents API. No network.
// Usage: node test-ledger.js <repo_dir> [<out_dir>]  (out_dir receives the queued file for the Python cross-check)
const fs = require('fs'), path = require('path'), vm = require('vm'), assert = require('assert');
const REPO_DIR = process.argv[2], OUT_DIR = process.argv[3];
const SRC = fs.readFileSync(path.join(REPO_DIR, 'icarus/athena-gas/Athena.gs'), 'utf8');

function makeEnv() {
  const props = { GITHUB_PAT: 'ghp_TESTSECRET123456' };
  const files = {}, posts = [], refs = [];
  let failNextPost = false, commentReadCode = 200;
  const blob = (x) => {
    const buf = Buffer.isBuffer(x) ? x : Array.isArray(x) ? Buffer.from(x.map((b) => b & 255)) : Buffer.from(String(x), 'utf8');
    return { getDataAsString: () => buf.toString('utf8'), getBytes: () => [...buf] };
  };
  const ctx = {
    console: { log: () => {} },
    Utilities: {
      Charset: { UTF_8: 'utf8' },
      base64Encode: (s) => Buffer.from(String(s), 'utf8').toString('base64'),
      base64Decode: (s) => [...Buffer.from(String(s), 'base64')],
      newBlob: blob, getUuid: () => 'uuid-1', formatDate: () => 'x',
    },
    PropertiesService: { getScriptProperties: () => ({
      getProperty: (k) => (k in props ? props[k] : null), setProperty: (k, v) => { props[k] = String(v); } }) },
    LockService: { getScriptLock: () => ({ tryLock: () => true, releaseLock: () => {} }) },
    UrlFetchApp: { fetch: () => { throw new Error('network disabled in test'); } },
    ScriptApp: {},
  };
  vm.createContext(ctx);
  vm.runInContext(SRC, ctx);
  ctx.gh_ = (R, method, p, body) => {
    const m = /^contents\/([^?]+)(?:\?.*)?$/.exec(p);
    if (m) {
      const fp = m[1].split('/').map(decodeURIComponent).join('/');
      const q = /[?&]ref=([^&]+)/.exec(p);
      refs.push({ method, fp, ref: q ? decodeURIComponent(q[1]) : (body && body.branch) || null });
      if (method === 'GET') {
        if (fp in files) return { code: 200, text: JSON.stringify({ type: 'file', sha: 's', content: Buffer.from(files[fp]).toString('base64') }) };
        const kids = Object.keys(files).filter((k) => k.startsWith(fp + '/')).map((k) => ({ name: k.slice(fp.length + 1), type: 'file' }));
        return kids.length ? { code: 200, text: JSON.stringify(kids) } : { code: 404, text: '{}' };
      }
      if (method === 'PUT') {
        const existed = fp in files;
        files[fp] = Buffer.from(body.content, 'base64').toString('utf8');
        return { code: existed ? 200 : 201, text: JSON.stringify({ commit: { sha: 'c0ffee' } }) };
      }
    }
    const c = /^issues\/(\d+)\/comments(?:\?.*)?$/.exec(p);
    if (c && method === 'GET') {
      if (commentReadCode !== 200) return { code: commentReadCode, text: '{}' };
      const rows = posts.filter((x) => x.issue === Number(c[1])).map((x, i) => ({ id: 901 + i, body: x.body,
        user: { id: 324897963 }, issue_url: 'https://github.com/x/y/issues/' + c[1] }));
      return { code: 200, text: JSON.stringify(rows), link: '' };
    }
    if (c && method === 'POST') {
      posts.push({ issue: Number(c[1]), body: body.body });
      if (failNextPost) { failNextPost = false; return { code: 500, text: 'response lost after server accepted post' }; }
      return { code: 201, text: JSON.stringify({ id: 900 + posts.length }) };
    }
    return { code: 500, text: 'unexpected ' + method + ' ' + p };
  };
  return { ctx, props, files, posts, refs, loseNextPostResponse: () => { failNextPost = true; }, setCommentReadCode: (code) => { commentReadCode = code; } };
}

const job = { job_id: 'T-001', task: { objective: 'write hello' }, verify_spec: { expected_files: ['out.txt'] } };
const owner = { author_association: 'OWNER', html_url: 'https://github.com/x/y/issues/7#c', body: '' };

// 1. Queue intake defaults off because agents share the repository owner's GitHub identity.
{
  const { ctx, props } = makeEnv();
  assert.strictEqual(ctx.classifyComment_({ ...owner, body: 'ICARUS_QUEUE\n{}' }), null);
  assert.strictEqual(ctx.runAthena_({ kind: 'queue', body: 'ICARUS_QUEUE\n{}', id: '1', actor: 'michael', issue: 7 }, 'f').verdict, 'BLOCKED');
  assert.deepStrictEqual(Object.keys(props).sort(), ['GITHUB_PAT']);
  props.ATHENA_QUEUE_INTAKE_V1 = 'on';
  assert.strictEqual(ctx.classifyComment_({ ...owner, body: 'ICARUS_QUEUE\n{}' }), 'queue');
  assert.strictEqual(ctx.classifyComment_({ ...owner, author_association: 'COLLABORATOR', body: 'ICARUS_QUEUE\n{}' }), null);
  assert.strictEqual(ctx.classifyComment_({ ...owner, body: 'ICARUS_RUN x' }), 'run');
}

// 2. validation: pass criteria must be set at enqueue; bad ids and JSON refused; nothing written
{
  const { ctx, files, props } = makeEnv();
  props.ATHENA_QUEUE_INTAKE_V1 = 'on';
  const run = (b) => ctx.runAthena_({ kind: 'queue', body: b, id: '1', actor: 'michael', issue: 7 }, 'f');
  for (const bad of ['ICARUS_QUEUE not json',
    'ICARUS_QUEUE ' + JSON.stringify({ ...job, verify_spec: {} }),
    'ICARUS_QUEUE ' + JSON.stringify({ ...job, job_id: '../x' }),
    'ICARUS_QUEUE ' + JSON.stringify({ ...job, max_attempts: 0 })]) {
    assert.strictEqual(run(bad).verdict, 'BLOCKED', bad);
  }
  assert.deepStrictEqual(Object.keys(files), []);
}

// 3. enqueue: fenced JSON accepted, immutable queue file written and read back, never claims PASS
{
  const { ctx, files, props } = makeEnv();
  props.ATHENA_QUEUE_INTAKE_V1 = 'on';
  const body = 'ICARUS_QUEUE\n```json\n' + JSON.stringify(job) + '\n```';
  const r = ctx.runAthena_({ kind: 'queue', body, id: '1', actor: 'michael', issue: 7 }, 'f');
  assert.strictEqual(r.verdict, 'PARTIAL');
  assert.ok(/QUEUED \(not executed\)/.test(r.payload) && !/\bPASS\b/.test(r.payload), r.payload);
  const q = JSON.parse(files['icarus/ledger/queue/T-001.json']);
  assert.deepStrictEqual(Object.keys(q).sort(), ['author', 'max_attempts', 'task', 'verify_spec']);
  assert.strictEqual(q.task.source_issue, 7);
  assert.strictEqual(q.author, 'owner:michael');
  const again = ctx.runAthena_({ kind: 'queue', body, id: '2', actor: 'michael', issue: 7 }, 'f');
  assert.strictEqual(again.verdict, 'BLOCKED');
  if (OUT_DIR) fs.writeFileSync(path.join(OUT_DIR, 'T-001.json'), files['icarus/ledger/queue/T-001.json']);
}

// 4. relay: only final states, once each, to the source issue, loop-safe prefix
{
  const { ctx, files, posts, props } = makeEnv();
  files['icarus/ledger/queue/T-001.json'] = JSON.stringify({ task: { source_issue: 7 } });
  files['icarus/ledger/state/T-001.json'] = JSON.stringify({ status: 'claimed', attempts: 0 });
  const R = ctx.newRun_({ id: 'poll', actor: 'poll' });
  ctx.relayLedgerResult_(R, ctx.PropertiesService.getScriptProperties());
  assert.strictEqual(posts.length, 0);
  files['icarus/ledger/state/T-001.json'] = JSON.stringify({ status: 'done', attempts: 1 });
  ctx.relayLedgerResult_(ctx.newRun_({ id: 'poll', actor: 'poll' }), ctx.PropertiesService.getScriptProperties());
  ctx.relayLedgerResult_(ctx.newRun_({ id: 'poll', actor: 'poll' }), ctx.PropertiesService.getScriptProperties());
  assert.strictEqual(posts.length, 1);
  assert.strictEqual(posts[0].issue, 7);
  assert.ok(posts[0].body.startsWith('[ICARUS via runtime]'));
  assert.ok(posts[0].body.includes('<!-- ICARUS_LEDGER_RELAY_V1:T-001 -->'));
  assert.ok(ctx.OWN_OUTPUT.test(posts[0].body), 'relay should carry the self-output marker');
  assert.strictEqual(ctx.classifyComment_({ ...owner, body: posts[0].body }), null, 'relay must not retrigger');
  assert.ok(Object.keys(props).some((k) => k.startsWith('ATHENA_LEDGER_RELAYED_V1|')));
}

// 4b. uncertain POST: GitHub accepted the comment but the response was lost; marker readback prevents duplicates
{
  const { ctx, files, posts, props, loseNextPostResponse } = makeEnv();
  files['icarus/ledger/queue/T-001.json'] = JSON.stringify({ task: { source_issue: 7 } });
  files['icarus/ledger/state/T-001.json'] = JSON.stringify({ status: 'done', attempts: 1 });
  loseNextPostResponse();
  const R = ctx.newRun_({ id: 'poll', actor: 'poll' });
  ctx.relayLedgerResult_(R, ctx.PropertiesService.getScriptProperties());
  assert.strictEqual(posts.length, 1, 'first relay should be accepted once');
  assert(Object.keys(props).some((k) => k.startsWith('ATHENA_LEDGER_RELAYED_V1|')), 'accepted post must be recorded after marker readback');
  ctx.relayLedgerResult_(R, ctx.PropertiesService.getScriptProperties());
  assert.strictEqual(posts.length, 1, 'uncertain POST must not be duplicated');
}

// 4c. if comment history cannot be read completely, do not POST a relay
{
  const { ctx, files, posts, setCommentReadCode } = makeEnv();
  files['icarus/ledger/queue/T-001.json'] = JSON.stringify({ task: { source_issue: 7 } });
  files['icarus/ledger/state/T-001.json'] = JSON.stringify({ status: 'done', attempts: 1 });
  setCommentReadCode(503);
  ctx.relayLedgerResult_(ctx.newRun_({ id: 'poll', actor: 'poll' }), ctx.PropertiesService.getScriptProperties());
  assert.strictEqual(posts.length, 0, 'relay must fail closed when absence cannot be verified');
}

// 5. branch: every ledger contents call (reads and the PUT) targets icarus-ledger, never main,
//    and the run's own branch is restored afterwards for everything else Athena does.
{
  const { ctx, refs, files } = makeEnv();
  const R = ctx.newRun_({ kind: 'queue', body: 'ICARUS_QUEUE ' + JSON.stringify(job), id: '1', actor: 'michael', issue: 7 });
  assert.strictEqual(R.branch, 'main');
  const r = ctx.enqueueLedgerJob_(R, { kind: 'queue', body: 'ICARUS_QUEUE ' + JSON.stringify(job), id: '1', actor: 'michael', issue: 7 });
  assert.strictEqual(r.verdict, 'PARTIAL', r.payload);
  assert.ok('icarus/ledger/queue/T-001.json' in files);
  assert.ok(refs.length >= 3 && refs.some((x) => x.method === 'PUT'), JSON.stringify(refs));
  for (const x of refs) assert.strictEqual(x.ref, 'icarus-ledger', JSON.stringify(x));
  assert.strictEqual(R.branch, 'main', 'run branch must be restored');
  refs.length = 0;
  ctx.relayLedgerResult_(R, ctx.PropertiesService.getScriptProperties());
  assert.ok(refs.length >= 1);
  for (const x of refs) assert.strictEqual(x.ref, 'icarus-ledger', JSON.stringify(x));
  assert.strictEqual(R.branch, 'main');
  assert.ok(/cloud-4\.[56]/.test(ctx.ATHENA_VERSION));
}

console.log('test-ledger: all assertions passed');
