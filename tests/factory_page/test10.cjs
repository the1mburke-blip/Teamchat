const { chromium } = require('playwright');
const FMT = (a, e) => `ANSWER:\n${a}\nEVIDENCE:\n- ${e}`;
const cors = { 'access-control-allow-origin': '*', 'access-control-allow-headers': '*' };
const LIST = [['gemini-4-hydrogen','Gemini 4 Hydrogen'],['gemma-4-26b-it','Gemma 4 26B'],['gemma-4-31b-it','Gemma 4 31B'],['gemini-3.1-flash-lite','Gemini 3.1 Flash Lite'],['gemini-3.5-flash-lite','Gemini 3.5 Flash Lite'],['gemini-2.5-flash','Gemini 2.5 Flash'],['gemini-2.5-pro','Gemini 2.5 Pro'],['gemini-3.6-flash','Gemini 3.6 Flash'],['gemini-2.0-flash','Gemini 2.0 Flash'],['gemini-embedding-001','Embedding']];
(async () => {
  const b = await chromium.launch(); const file = process.argv[2]; let fail = 0; const calls = [];
  const check = (c, m) => { console.log((c ? 'ok   ' : 'FAIL ') + m); if (!c) fail++; };
  const ctx = await b.newContext({ viewport: { width: 412, height: 900 } }); const p = await ctx.newPage();
  await p.route('https://generativelanguage.googleapis.com/**', async route => {
    const r = route.request(), url = r.url();
    if (r.method() === 'OPTIONS') return route.fulfill({ status: 204, headers: cors });
    if (url.includes('/models?')) return route.fulfill({ headers: cors, contentType: 'application/json', body: JSON.stringify({ models: LIST.map(([n, d]) => ({ name: 'models/' + n, displayName: d, supportedGenerationMethods: n.includes('embedding') ? ['embedContent'] : ['generateContent'] })) }) });
    const id = url.split('/models/')[1].split(':')[0]; const raw = JSON.parse(r.postData()); const body = raw.contents[0].parts[0].text; const search = !!raw.tools; calls.push({ id, search, body });
    const err = (status, message, extra) => route.fulfill({ status, headers: cors, contentType: 'application/json', body: JSON.stringify({ error: { message, ...(extra || {}) } }) });
    const ok = (text) => route.fulfill({ headers: cors, contentType: 'application/json', body: JSON.stringify({ candidates: [{ content: { parts: [{ text }] }, finishReason: 'STOP' }] }) });
    if (id === 'gemini-3.6-flash') return err(429, 'quota', { details: [{ violations: [{ quotaId: 'GenerateRequestsPerDayPerProjectPerModel-FreeTier' }] }] });
    if (id === 'gemini-2.0-flash') return err(404, 'no longer available to new users');
    if (id === 'gemini-2.5-pro' && search) return err(400, 'google_search tool is not supported');
    if (/Split the goal/.test(body)) return ok(JSON.stringify({ tasks: [{ id: 't1', tier: 'small', prompt: 'a' }] }));
    if (/UNVERIFIED/.test(body)) return ok(JSON.stringify({ done: true, summary: 'ok', followups: [] }));
    if (/TASK:/.test(body)) return ok(FMT('worked', 'quote'));
    return ok('OK');
  });
  await p.goto('file://' + file); await p.fill('#key', 'K'); await p.click('#savekey'); await p.click('#loadmodels');
  await p.waitForFunction(() => document.getElementById('status').textContent.includes('matched'));
  await p.evaluate(() => { const o = { 'Gemma 4 26B': true }; localStorage.setItem('hub.off', JSON.stringify(o)); });
  await p.evaluate(() => document.getElementById('probe').click());
  await p.waitForFunction(() => /models probed/.test(document.getElementById('probestatus').textContent), null, { timeout: 40000 });
  const st = await p.textContent('#probestatus');
  const names = await p.$$eval('#workers .node h3', n => n.map(x => x.textContent));
  check(names.includes('Gemini 2.5 Flash') && names.includes('Gemini 2.5 Pro') && !names.includes('Gemini 3.6 Flash') && !names.includes('Gemini 2.0 Flash'), 'pool: working models added as cards, refused/429/404 ones not (' + names.join(', ') + ')');
  check((await p.textContent('#chip-pool')).includes(String(names.length)), 'chip shows worker count ' + names.length);
  const mapText = await p.textContent('#map');
  check(mapText.includes('use Gemini 2.5 Flash') && mapText.includes('use Gemini 2.5 Pro'), 'selector lists the discovered models with a use tick');
  check(st.includes('Added to the factory pool') && st.includes('Gemini 2.5 Flash'), 'summary names what was added');
  check(JSON.parse(await p.evaluate(() => localStorage.getItem('hub.off'))).hasOwnProperty('Gemma 4 26B'), 'probe kept the model you had ticked off');
  const ns = await p.evaluate(() => JSON.parse(localStorage.getItem('hub.nosearch') || '{}'));
  check(ns['Gemini 2.5 Pro'] && !ns['Gemini 2.5 Flash'], 'search off only for the discovered model that refused it');
  // persistence across refresh
  await p.reload(); await p.waitForFunction(() => document.querySelectorAll('#workers .node').length > 0);
  const names2 = await p.$$eval('#workers .node h3', n => n.map(x => x.textContent));
  check(names2.includes('Gemini 2.5 Flash') && names2.length === names.length, 'discovered models survive a page refresh');
  // Load models must not wipe them
  await p.evaluate(() => { document.getElementById('status').textContent = ''; }); await p.click('#loadmodels'); await p.waitForFunction(() => document.getElementById('status').textContent.includes('matched'));
  const names3 = await p.$$eval('#workers .node h3', n => n.map(x => x.textContent));
  const map3 = await p.evaluate(() => JSON.parse(localStorage.getItem('hub.map')));
  check(names3.includes('Gemini 2.5 Flash') && map3['Gemini 2.5 Flash'] === 'models/gemini-2.5-flash', 'Load models keeps discovered models and their mapping');
  // a job runs on a discovered model when the originals are off
  await p.evaluate(() => localStorage.setItem('hub.off', JSON.stringify({ 'Gemini 4 Hydrogen': true, 'Gemma 4 26B': true, 'Gemma 4 31B': true, 'Gemini 3.1 Flash Lite': true, 'Gemini 3.5 Flash Lite': true })));
  calls.length = 0;
  await p.fill('#goal', 'do a thing'); await p.click('#run');
  await p.waitForFunction(() => /PARTIAL|BLOCKED/.test(document.getElementById('final').textContent), null, { timeout: 30000 });
  const res = await p.$$eval('#results .res', n => n.map(x => x.textContent)), fin = await p.textContent('#final');
  check(fin.includes('PARTIAL') && res.some(r => /Gemini 2\.[05] (Flash|Pro)|Gemini 2.5/.test(r) && r.includes('worked')), 'job finished on discovered models with originals off: ' + JSON.stringify(res.map(r => r.slice(0, 40))));
  await ctx.close(); await b.close(); process.exit(fail ? 1 : 0);
})();
