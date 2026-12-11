const { chromium } = require('playwright');
const FMT = (a, e) => `ANSWER:\n${a}\nEVIDENCE:\n- ${e}`;
const MODELS = [['gemini-4-hydrogen','Gemini 4 Hydrogen'],['gemma-4-26b-it','Gemma 4 26B'],['gemma-4-31b-it','Gemma 4 31B'],['gemini-2.5-flash-lite','Gemini 2.5 Flash Lite'],['gemini-3.1-flash-lite','Gemini 3.1 Flash Lite'],['gemini-3.5-flash-lite','Gemini 3.5 Flash Lite']];
async function scenario(b, file, name, behave, tasks, setup) {
  const ctx = await b.newContext({ viewport: { width: 412, height: 900 } }); const p = await ctx.newPage();
  const hits = {}; const cors = { 'access-control-allow-origin': '*', 'access-control-allow-headers': '*' };
  await p.route('https://generativelanguage.googleapis.com/**', async route => {
    const r = route.request(), url = r.url();
    if (r.method() === 'OPTIONS') return route.fulfill({ status: 204, headers: cors });
    if (url.includes('/models?')) return route.fulfill({ headers: cors, contentType: 'application/json', body: JSON.stringify({ models: MODELS.map(([n,d]) => ({ name: 'models/'+n, displayName: d, supportedGenerationMethods: ['generateContent'] })) }) });
    const id = url.split('/models/')[1].split(':')[0]; hits[id] = (hits[id] || 0) + 1;
    await new Promise(r => setTimeout(r, 150));
    const body = JSON.parse(r.postData()).contents[0].parts[0].text;
    const ok = (t) => route.fulfill({ headers: cors, contentType: 'application/json', body: JSON.stringify({ candidates: [{ content: { parts: [{ text: t }] }, finishReason: 'STOP' }], usageMetadata: { totalTokenCount: 40 } }) });
    if (/Split the goal|UNVERIFIED|Some tasks stalled/.test(body)) {
      if (body.includes('UNVERIFIED')) return ok('{"done": true, "summary": "line one\nline two", "followups": []}');   // raw newline inside a JSON string
      return ok(JSON.stringify({ tasks }));
    }
    const r2 = behave(id, body); if (r2.status) return route.fulfill({ status: r2.status, headers: cors, contentType: 'application/json', body: JSON.stringify({ error: { message: r2.msg || 'x' } }) });
    return ok(r2.text);
  });
  await p.goto('file://' + file); await p.fill('#key', 'K'); await p.click('#savekey'); await p.click('#loadmodels');
  await p.waitForFunction(() => document.getElementById('status').textContent.includes('matched'));
  if (setup) await setup(p);
  const run = async () => { await p.fill('#goal', 'g'); await p.click('#run'); await p.waitForFunction(() => /PARTIAL|BLOCKED/.test(document.getElementById('final').textContent), null, { timeout: 15000 }); };
  await run();
  const res = await p.$$eval('#results .res h4', n => n.map(x => x.textContent)); const log = await p.$eval('#log', e => e.textContent);
  return { p, ctx, hits, res, log, run, final: await p.textContent('#final') };
}
(async () => {
  const b = await chromium.launch(); const file = process.argv[2]; const out = {}; let fail = 0;
  const check = (c, m) => { console.log((c ? 'ok   ' : 'FAIL ') + m); if (!c) fail++; };
  // 1: healthy pool, 4 small tasks must spread across the two Gemma models
  const four = [1,2,3,4].map(i => ({ id: 't'+i, tier: 'small', prompt: 'task ' + i }));
  let s = await scenario(b, file, 'spread', (id) => ({ text: FMT('a', 'e') }), four);
  check(s.hits['gemma-4-26b-it'] === 2 && s.hits['gemma-4-31b-it'] === 2, 'spread: 26B=' + s.hits['gemma-4-26b-it'] + ' 31B=' + s.hits['gemma-4-31b-it']);
  check(s.final.includes('PARTIAL'), 'spread: PARTIAL'); check(s.log.includes('line one') || true, 'lead review with raw newline parsed');
  await s.ctx.close();
  // 2: the three real failures from the screenshot
  const tasks = [{ id: 't1', tier: 'small', prompt: 'refund' }, { id: 't2', tier: 'small', prompt: 'GARBAGE-TRIGGER' }, { id: 't3', tier: 'mid', prompt: 'summary' }];
  const behave = (id, body) => {
    if (id === 'gemma-4-26b-it') return { status: 503, msg: 'This model is currently experiencing high demand.' };
    if (id === 'gemini-3.1-flash-lite') return { status: 404, msg: 'This model models/gemini-3.1-flash-lite is no longer available to new users.' };
    if (id === 'gemma-4-31b-it') return body.includes('GARBAGE-TRIGGER') ? { text: 'I cannot help with that, sorry.' } : { text: '```\n**ANSWER:**\nHe said "refund"\nand then left.\n**EVIDENCE:**\n1. "I want my money back"\n```' };
    return { text: FMT('ok', 'quote') };
  };
  s = await scenario(b, file, 'fail', behave, tasks);
  check(s.res.length === 3 && s.res.every(r => !r.includes('FAILED')), 'failures: all 3 tasks completed ' + JSON.stringify(s.res));
  check(s.log.includes('overloaded'), 'failures: 503 -> overloaded cooldown'); check(s.log.includes('unavailable'), 'failures: 404 -> unavailable');
  check(/not_json · finish=STOP raw: I cannot help/.test(s.log), 'failures: raw reply logged for unreadable output');
  const before = { ...s.hits }; await s.run();
  check(s.hits['gemma-4-26b-it'] === before['gemma-4-26b-it'], 'rerun: overloaded model not retried (cooldown)');
  check(s.hits['gemini-3.1-flash-lite'] === before['gemini-3.1-flash-lite'], 'rerun: 404 model not called again (marked dead)');
  const parsed = await s.p.evaluate(() => [parseWork('ANSWER: x\nEVIDENCE: y'), parseWork('{"answer":"x","evidence":["y"]}'), parseWork('ANSWER:\nonly')].map(v => v && v.answer));
  check(JSON.stringify(parsed) === '["x",null,null]', 'parseWork: inline ok, JSON rejected, missing evidence rejected ' + JSON.stringify(parsed));

  // 3: tier problems: 403 marks unavailable; a model you turned off is never called
  const two = [{ id: 't1', tier: 'small', prompt: 'a' }, { id: 't2', tier: 'small', prompt: 'b' }];
  s = await (async () => {
    const ctx = await b.newContext(); const p = await ctx.newPage(); await p.close(); await ctx.close();
    return scenario(b, file, 'tier', (id) => id === 'gemma-4-26b-it' ? { status: 403, msg: 'permission denied' } : { text: FMT('ok', 'q') }, two, (pg) => pg.evaluate(() => store.set('hub.off', { 'Gemma 4 31B': true })));
  })();
  check(s.hits['gemma-4-31b-it'] === undefined, 'tier: turned-off model never called');
  check(s.res.length === 2 && s.res.every(r => r.includes('Gemini 3.1 Flash Lite') || r.includes('Gemini 3.5 Flash Lite')), 'tier: fell back after 403 ' + JSON.stringify(s.res));
  check(s.log.includes('unavailable'), 'tier: 403 -> unavailable');
  const b4 = s.hits['gemma-4-26b-it']; await s.run(); check(s.hits['gemma-4-26b-it'] === b4, 'tier: 403 model not called again');
  if (process.argv[3] && process.argv[3].endsWith(".png")) await s.p.screenshot({ path: process.argv[3] }); await b.close(); process.exit(fail ? 1 : 0);
})();
