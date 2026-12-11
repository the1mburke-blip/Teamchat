const { chromium } = require('playwright');
const FMT = (a, e) => `ANSWER:\n${a}\nEVIDENCE:\n- ${e}`;
const MODELS = [['gemini-4-hydrogen','Gemini 4 Hydrogen'],['gemma-4-26b-it','Gemma 4 26B'],['gemma-4-31b-it','Gemma 4 31B'],['gemini-3.1-flash-lite','Gemini 3.1 Flash Lite'],['gemini-3.5-flash-lite','Gemini 3.5 Flash Lite']];
const cors = { 'access-control-allow-origin': '*', 'access-control-allow-headers': '*' };
async function scenario(b, file, handler) {
  const ctx = await b.newContext({ viewport: { width: 412, height: 900 } }); const p = await ctx.newPage(); const hits = {}, wc = {};
  await p.route('https://generativelanguage.googleapis.com/**', async route => {
    const r = route.request(), url = r.url();
    if (r.method() === 'OPTIONS') return route.fulfill({ status: 204, headers: cors });
    if (url.includes('/models?')) return route.fulfill({ headers: cors, contentType: 'application/json', body: JSON.stringify({ models: MODELS.map(([n,d]) => ({ name: 'models/'+n, displayName: d, supportedGenerationMethods: ['generateContent'] })) }) });
    const id = url.split('/models/')[1].split(':')[0]; hits[id] = (hits[id] || 0) + 1;
    const body = JSON.parse(r.postData()).contents[0].parts[0].text; const kind = body.includes('Some tasks stalled') ? 'rethink' : body.includes('Split the goal') ? 'plan' : body.includes('UNVERIFIED') ? 'review' : 'work';
    if (kind === 'work') wc[id] = (wc[id] || 0) + 1;
    const w = handler(id, kind, body, wc[id]);
    if (w.status) return route.fulfill({ status: w.status, headers: { ...cors, 'retry-after': '30' }, contentType: 'application/json', body: JSON.stringify({ error: { message: 'x' } }) });
    return route.fulfill({ headers: cors, contentType: 'application/json', body: JSON.stringify({ candidates: [{ content: { parts: [{ text: w.text }] }, finishReason: 'STOP' }], usageMetadata: { totalTokenCount: 40 } }) });
  });
  await p.goto('file://' + file); await p.fill('#key', 'K'); await p.click('#savekey'); await p.click('#loadmodels');
  await p.waitForFunction(() => document.getElementById('status').textContent.includes('matched'));
  if (global.pre) await p.evaluate(global.pre); await p.fill('#goal', 'summarise this note'); await p.click('#run');
  await p.waitForFunction(() => /PARTIAL|BLOCKED/.test(document.getElementById('final').textContent), null, { timeout: 60000 });
  return { ctx, hits, final: await p.textContent('#final'), res: await p.$$eval('#results .res', n => n.map(x => x.textContent)), log: await p.$eval('#log', e => e.textContent), now: await p.textContent('#now') };
}

const one = JSON.stringify({ tasks: [{ id: 't1', tier: 'small', prompt: 'a' }] });
const done = JSON.stringify({ done: true, summary: 'ok', followups: [] });
(async () => {
  const b = await chromium.launch(); const file = process.argv[2]; let fail = 0;
  const check = (c, m) => { console.log((c ? 'ok   ' : 'FAIL ') + m); if (!c) fail++; };
  // I: every usable model is already cooling down (as in the live screenshot) -> factory waits, then finishes; no rethink burned
  global.pre = "for (const n of ['Gemini 4 Hydrogen','Gemini 3.5 Flash Lite','Gemini 3.1 Flash Lite','Gemma 4 26B','Gemma 4 31B']) cool[n] = Date.now() + 3000;";
  const t0 = Date.now();
  let s = await scenario(b, file, (id, kind) => kind === 'plan' ? { text: one } : kind === 'review' ? { text: done } : { text: FMT('ok', 'e') });
  check(s.log.includes('waiting') && s.res.length === 1 && !s.res[0].includes('STALLED') && !s.log.includes('rethink'), 'I: waited for cooldown, task done, no rethink burned');
  check(!s.log.includes('No lead could'), 'I: lead did not give up');
  check(Date.now() - t0 < 30000, 'I: wait was bounded (' + (Date.now() - t0) + 'ms)');
  await s.ctx.close();
  // K: healthy pool, one normal job -> Hydrogen is called exactly once (plan); review went to a Flash Lite model
  global.pre = '';
  s = await scenario(b, file, (id, kind) => kind === 'plan' ? { text: one } : kind === 'review' ? { text: done } : { text: FMT('ok', 'e') });
  check(s.hits['gemini-4-hydrogen'] === 1 && !s.log.includes('lead_failover') && s.log.includes('review'), 'K: Hydrogen called once per job (' + s.hits['gemini-4-hydrogen'] + '), review by a cheaper lead, no failover noise');
  await s.ctx.close(); await b.close(); process.exit(fail ? 1 : 0);
})();
