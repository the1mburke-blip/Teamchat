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
    const raw = JSON.parse(r.postData()); const body = raw.contents[0].parts[0].text; (global.reqs=global.reqs||[]).push({id, tools: raw.tools, body}); const kind = body.includes('Some tasks stalled') ? 'rethink' : body.includes('Split the goal') ? 'plan' : body.includes('UNVERIFIED') ? 'review' : 'work';
    if (kind === 'work') wc[id] = (wc[id] || 0) + 1;
    const w = handler(id, kind, body, wc[id], raw);
    if (w.status) return route.fulfill({ status: w.status, headers: { ...cors, 'retry-after': '30' }, contentType: 'application/json', body: JSON.stringify({ error: { message: w.msg || 'x' } }) });
    return route.fulfill({ headers: cors, contentType: 'application/json', body: JSON.stringify({ candidates: [{ content: { parts: [{ text: w.text }] }, finishReason: 'STOP' }], usageMetadata: { totalTokenCount: 40 } }) });
  });
  await p.goto('file://' + file); await p.fill('#key', 'K'); await p.click('#savekey'); await p.click('#loadmodels');
  await p.waitForFunction(() => document.getElementById('status').textContent.includes('matched'));
  await p.fill('#goal', 'summarise this note'); await p.click('#run');
  await p.waitForFunction(() => /PARTIAL|BLOCKED/.test(document.getElementById('final').textContent), null, { timeout: 25000 });
  return { ctx, hits, final: await p.textContent('#final'), res: await p.$$eval('#results .res', n => n.map(x => x.textContent)), log: await p.$eval('#log', e => e.textContent), now: await p.textContent('#now') };
}

const webplan = JSON.stringify({ tasks: [{ id: 't1', tier: 'small', prompt: 'what time is it', web: true }] });
const done = JSON.stringify({ done: true, summary: 'ok', followups: [] });
(async () => {
  const b = await chromium.launch(); const file = process.argv[2]; let fail = 0;
  const check = (c, m) => { console.log((c ? 'ok   ' : 'FAIL ') + m); if (!c) fail++; };
  global.reqs = [];
  let s = await scenario(b, file, (id, kind) => kind === 'plan' ? { text: webplan } : kind === 'review' ? { text: done } : { text: FMT('12:00', 'clock') });
  const work = global.reqs.filter(r => !r.body.includes('Split the goal') && !r.body.includes('UNVERIFIED'));
  check(work.length >= 1 && work.every(r => !r.id.startsWith('gemma')) && work.every(r => r.tools && r.tools[0].google_search), 'G: web task went to a Gemini worker with google_search tool ' + JSON.stringify(work.map(r => r.id)));
  check(work.every(r => /^Current date and time/.test(r.body)), 'G: clock header sent');
  check(work.every(r => r.body.includes('Research task') && !r.body.includes('using the text given') && r.body.includes('Never ask the user')), 'G: web worker gets research prompt, no using-the-text, no-ask rule');
  check(s.log.includes('available, model did not use it'), 'G: log says search was available but not used');
  await s.ctx.close();
  global.reqs = [];
  const plain = JSON.stringify({ tasks: [{ id: 't1', tier: 'small', prompt: 'summarise this note' }] });
  s = await scenario(b, file, (id, kind) => kind === 'plan' ? { text: plain } : kind === 'review' ? { text: done } : { text: FMT('ok', 'e') });
  check(global.reqs.length >= 3 && global.reqs.every(r => !r.tools), 'J: plain task: no request (lead or worker) carries the search tool (' + global.reqs.length + ' requests)');
  await s.ctx.close();
  global.reqs = [];
  s = await scenario(b, file, (id, kind, body, n, raw) => kind === 'plan' ? { text: webplan } : kind === 'review' ? { text: done } : raw.tools ? { status: 400, msg: 'google_search tool is not supported for this model' } : { text: FMT('no search', 'e') });
  check(s.log.includes('search_off') && s.res.length === 1 && !s.res[0].includes('STALLED') && s.res[0].includes('no search'), 'H: search refused -> retried without tool, answered');
  await s.ctx.close(); await b.close(); process.exit(fail ? 1 : 0);
})();
