// Plan variants: bare-array plan, numeric id, capital Image tier, prompt under description; image worker still runs, no plan_fallback.
const { chromium } = require('playwright');
const PNG = 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==';
const MODELS = [['gemma-4-26b-it','Gemma 4 26B'],['gemma-4-31b-it','Gemma 4 31B'],['gemini-3.1-flash-lite','Gemini 3.1 Flash Lite'],['gemini-3.5-flash-lite','Gemini 3.5 Flash Lite'],['gemini-2.5-flash-image','Gemini 2.5 Flash Image']];
const cors = { 'access-control-allow-origin': '*', 'access-control-allow-headers': '*' };
let bad = 0; const check = (c, m) => { console.log((c ? 'ok   ' : 'FAIL ') + m); if (!c) bad++; };
(async () => {
  const b = await chromium.launch(); const p = await b.newPage();
  await p.route('https://generativelanguage.googleapis.com/**', async route => {
    const r = route.request(), url = r.url();
    if (r.method() === 'OPTIONS') return route.fulfill({ status: 204, headers: cors });
    if (url.includes('/models?')) return route.fulfill({ headers: cors, contentType: 'application/json', body: JSON.stringify({ models: MODELS.map(([n,d]) => ({ name: 'models/'+n, displayName: d, supportedGenerationMethods: ['generateContent'] })) }) });
    const id = url.split('/models/')[1].split(':')[0];
    const j = JSON.parse(r.postData()); const body = j.contents[0].parts[0].text;
    let parts = [{ text: 'OK' }];
    if (id.includes('image')) parts = [{ text: 'here' }, { inlineData: { mimeType: 'image/png', data: PNG } }];
    else if (/Split the goal/.test(body)) parts = [{ text: JSON.stringify([{ id: 1, tier: "Image", description: "A golden retriever on a lawn" }]) }];
    else if (/UNVERIFIED|Some tasks stalled/.test(body)) parts = [{ text: JSON.stringify({ done: true, summary: 'ok', followups: [] }) }];
    else if (/Write the code/.test(body)) parts = [{ text: 'ANSWER:\n```python\ndef add(a, b):\n    return a + b\n```\nPython; run with python file.py\nEVIDENCE:\n- read for int and float inputs' }];
    return route.fulfill({ headers: cors, contentType: 'application/json', body: JSON.stringify({ candidates: [{ content: { parts }, finishReason: 'STOP' }], usageMetadata: { totalTokenCount: 40 } }) });
  });
  await p.goto('file://' + process.argv[2]); await p.fill('#key', 'K'); await p.click('#savekey'); await p.click('#loadmodels');
  await p.waitForFunction(() => document.getElementById('status').textContent.includes('matched'));
  await p.evaluate(() => document.getElementById('probe').click());
  await p.waitForFunction(() => /probed/.test(document.getElementById('probestatus').textContent), null, { timeout: 40000 });
  check(/Image/.test(await p.textContent('#proberesult')) && /WORKS/.test(await p.textContent('#proberesult')), 'probe tests the image model');
  await p.fill('#goal', 'A picture of a dog'); await p.click('#run');
  await p.waitForFunction(() => /PARTIAL|BLOCKED/.test(document.getElementById('final').textContent), null, { timeout: 40000 });
  check(await p.evaluate(() => { const i = document.querySelector('#results img'); return !!i && i.src.startsWith('data:image/png;base64,'); }), 'picture shown on the page');
  check(!(await p.textContent('#log')).includes('plan_fallback'), 'no plan_fallback for bare-array Image plan');
  await b.close(); process.exit(bad ? 1 : 0);
})();
