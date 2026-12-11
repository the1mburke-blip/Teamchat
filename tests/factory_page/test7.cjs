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
    const body = JSON.parse(r.postData()).contents[0].parts[0].text; if (/TASK: BIGTASK$/.test(body)) { global.big = global.big || {}; global.big[id] = (global.big[id] || 0) + 1; }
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
  // M: every worker stalls on BIGTASK; an adversarial lead would re-issue the same prompt. No worker may be sent it twice,
  //    and the factory must not burn lead calls on a rethink nobody can act on.
  global.big = {};
  let s = await scenario(b, file, (id, body) => body.includes('BIGTASK') ? { hang: true } : { text: FMT('x', 'q') },
    (body) => body.includes('UNVERIFIED') ? done : body.includes('stalled') ? plan([{ id: 'x', tier: 'small', prompt: 'BIGTASK' }]) : plan([{ id: 't1', tier: 'small', prompt: 'BIGTASK' }]));
  const counts = Object.values(global.big);
  check(counts.length >= 1 && counts.every(n => n === 1), 'M: each worker saw the stalled prompt exactly once ' + JSON.stringify(global.big));
  check(s.log.includes('rethink_skipped') && !s.log.includes('· rethink ·'), 'M: rethink skipped when no worker can retake the task');
  check(s.hits['gemini-4-hydrogen'] <= 2 && s.final.includes('PARTIAL'), 'M: lead calls stay minimal (plan + at most one last-resort review, no rethink) and job ends PARTIAL (' + s.hits['gemini-4-hydrogen'] + ')');
  check(s.res.some(r => r.includes('STALLED') && r.includes('not retried')), 'M: result says it was not retried');
  await s.ctx.close(); await b.close(); process.exit(fail ? 1 : 0);
})();
