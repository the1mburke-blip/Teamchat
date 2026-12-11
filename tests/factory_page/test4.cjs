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
  await p.fill('#goal', 'summarise this note'); await p.click('#run');
  await p.waitForFunction(() => /PARTIAL|BLOCKED/.test(document.getElementById('final').textContent), null, { timeout: 25000 });
  return { ctx, hits, final: await p.textContent('#final'), res: await p.$$eval('#results .res', n => n.map(x => x.textContent)), log: await p.$eval('#log', e => e.textContent), now: await p.textContent('#now') };
}
const two = JSON.stringify({ tasks: [{ id: 't1', tier: 'small', prompt: 'a' }, { id: 't2', tier: 'small', prompt: 'b' }] });
const done = JSON.stringify({ done: true, summary: 'ok', followups: [] });
(async () => {
  const b = await chromium.launch(); const file = process.argv[2]; let fail = 0;
  const check = (c, m) => { console.log((c ? 'ok   ' : 'FAIL ') + m); if (!c) fail++; };
  // D: Hydrogen is rate limited -> next model leads plan AND review; Hydrogen not hammered
  let s = await scenario(b, file, (id, kind) => id === 'gemini-4-hydrogen' ? { status: 429 } : kind === 'plan' ? { text: two } : kind === 'review' ? { text: done } : { text: FMT('a', 'e') });
  check(s.log.includes('lead_failover') && s.res.length === 2 && s.res.every(r => !r.includes('STALLED')) && s.final.includes('PARTIAL'), 'D: failover lead planned; 2 tasks done; PARTIAL');
  check(s.hits['gemini-4-hydrogen'] === 1, 'D: downed lead called once then skipped (' + s.hits['gemini-4-hydrogen'] + ')');
  await s.ctx.close();
  // E: no model in the chain can produce a plan -> goal runs as one task
  s = await scenario(b, file, (id, kind) => kind === 'work' ? { text: FMT('done', 'quote') } : { text: 'sorry, no JSON from me' });
  check(s.log.includes('plan_fallback') && s.res.length === 1 && s.res[0].includes('t1') && !s.res[0].includes('STALLED'), 'E: plan_fallback ran the goal as one task');
  await s.ctx.close();
  // F: every worker fails first attempt (unreadable) and every lead fails the rethink -> auto-rethink swaps tier and succeeds
  s = await scenario(b, file, (id, kind, body, n) => kind === 'plan' && id === 'gemini-4-hydrogen' ? { text: JSON.stringify({ tasks: [{ id: 't1', tier: 'small', prompt: 'BIGTASK' }] }) }
      : kind === 'review' ? { text: done } : kind === 'rethink' ? { text: 'no json here' } : n === 1 ? { text: 'no idea' } : { text: FMT('fixed', 'quote') });
  check(s.log.includes('rethink_failed') && s.res.some(r => r.includes('STALLED') && r.includes('rethought')) && s.res.some(r => r.includes('r1-t1') && !r.includes('STALLED')), 'F: auto-rethink recovered the task ' + JSON.stringify(s.res.map(r => r.slice(0, 38))));
  await s.ctx.close(); await b.close(); process.exit(fail ? 1 : 0);
})();
