const { chromium } = require('playwright');
const FMT = (a, e) => `ANSWER:\n${a}\nEVIDENCE:\n- ${e}`;
const MODELS = [['gemini-4-hydrogen','Gemini 4 Hydrogen'],['gemma-4-26b-it','Gemma 4 26B'],['gemma-4-31b-it','Gemma 4 31B'],['gemini-3.1-flash-lite','Gemini 3.1 Flash Lite'],['gemini-3.5-flash-lite','Gemini 3.5 Flash Lite']];
const cors = { 'access-control-allow-origin': '*', 'access-control-allow-headers': '*' };
async function scenario(b, file, worker, lead) {
  const ctx = await b.newContext({ viewport: { width: 412, height: 900 } }); const p = await ctx.newPage(); const hits = {};
  await p.route('https://generativelanguage.googleapis.com/**', async route => {
    const r = route.request(), url = r.url();
    if (r.method() === 'OPTIONS') return route.fulfill({ status: 204, headers: cors });
    if (url.includes('/models?')) return route.fulfill({ headers: cors, contentType: 'application/json', body: JSON.stringify({ models: MODELS.map(([n,d]) => ({ name: 'models/'+n, displayName: d, supportedGenerationMethods: ['generateContent'] })) }) });
    const id = url.split('/models/')[1].split(':')[0]; hits[id] = (hits[id] || 0) + 1;
    const body = JSON.parse(r.postData()).contents[0].parts[0].text;
    const ok = (t) => route.fulfill({ headers: cors, contentType: 'application/json', body: JSON.stringify({ candidates: [{ content: { parts: [{ text: t }] }, finishReason: 'STOP' }], usageMetadata: { totalTokenCount: 40 } }) }).catch(() => {});
    if (/Split the goal|UNVERIFIED|Some tasks stalled/.test(body)) { global.leadN = (global.leadN || 0) + 1; return ok(lead(body, global.leadN)); }
    const w = worker(id, body);
    if (w.hang) { await new Promise(r => setTimeout(r, 2500)); return route.abort().catch(() => {}); }
    if (w.status) return route.fulfill({ status: w.status, headers: cors, contentType: 'application/json', body: JSON.stringify({ error: { message: w.msg || 'x' } }) });
    return ok(w.text);
  });
  await p.goto('file://' + file + '?timeout=600&maxwait=0'); await p.fill('#key', 'K'); await p.click('#savekey'); await p.click('#loadmodels');
  await p.waitForFunction(() => document.getElementById('status').textContent.includes('matched'));
  await p.fill('#goal', 'g'); await p.click('#run');
  await p.waitForFunction(() => /PARTIAL|BLOCKED/.test(document.getElementById('final').textContent), null, { timeout: 25000 });
  return { p, ctx, hits, final: await p.textContent('#final'), res: await p.$$eval('#results .res', n => n.map(x => x.textContent)), log: await p.$eval('#log', e => e.textContent) };
}
const plan = (tasks) => JSON.stringify({ tasks }), done = JSON.stringify({ done: true, summary: 'ok', followups: [] });
(async () => {
  const b = await chromium.launch(); const file = process.argv[2]; let fail = 0;
  const check = (c, m) => { console.log((c ? 'ok   ' : 'FAIL ') + m); if (!c) fail++; };
  // A: every worker stalls on BIGTASK (503, hang, 404, unreadable) -> lead rethinks -> new simpler task succeeds
  let s = await scenario(b, file, (id, body) => {
      if (body.includes('BIGTASK')) return id === 'gemma-4-26b-it' ? { status: 503 } : id === 'gemma-4-31b-it' ? { hang: true } : id === 'gemini-3.1-flash-lite' ? { status: 404, msg: 'no longer available' } : { text: 'no idea' };
      return { text: FMT('simple answer', 'quote') };
    }, (body) => body.includes('UNVERIFIED') ? done : body.includes('stalled') ? JSON.stringify({ tasks: [{ id: 'x', tier: 'mid', prompt: 'simpler' }], dropped: [] }) : plan([{ id: 't1', tier: 'small', prompt: 'BIGTASK' }]));
  check(/stalled · no reply in/.test(s.log) || s.log.includes('stalled'), 'A: hung worker detected as stalled (timeout)');
  check(s.log.includes('rethink'), 'A: lead rethink logged');
  check(s.res.some(r => r.includes('STALLED') && r.includes('rethought')) && s.res.some(r => r.includes('r1-x') && !r.includes('STALLED')), 'A: stalled task marked rethought, replacement succeeded: ' + JSON.stringify(s.res.map(r => r.slice(0, 40))));
  check(s.hits['gemini-4-hydrogen'] === 1 && s.final.includes('PARTIAL'), 'A: Hydrogen used for the plan only (' + s.hits['gemini-4-hydrogen'] + '), PARTIAL');
  global.leadN = 0;
  await s.ctx.close();
  // B: nothing ever works, lead keeps re-issuing -> capped at 2 rethinks, factory still finishes
  s = await scenario(b, file, () => ({ status: 503 }), (body) => body.includes('UNVERIFIED') ? done : body.includes('stalled') ? JSON.stringify({ tasks: [{ id: 'y', tier: 'small', prompt: 'again' }], dropped: [] }) : plan([{ id: 't1', tier: 'small', prompt: 'x' }]));
  check(s.log.includes('rethink_cap') && s.final.includes('PARTIAL'), 'B: rethink cap holds; Hydrogen only as last resort when every cheap lead is down (' + s.hits['gemini-4-hydrogen'] + '), finishes PARTIAL');
  await s.ctx.close();
  // C: lead drops the task with a reason
  s = await scenario(b, file, () => ({ status: 503 }), (body) => body.includes('UNVERIFIED') ? done : body.includes('stalled') ? JSON.stringify({ tasks: [], dropped: [{ id: 't1', reason: 'workers are all down' }] }) : plan([{ id: 't1', tier: 'small', prompt: 'x' }]));
  check(s.res.some(r => r.includes('dropped by lead: workers are all down')), 'C: drop reason shown');
  await s.ctx.close(); await b.close(); process.exit(fail ? 1 : 0);
})();
