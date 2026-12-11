// Lead picks specific models: plan prompt carries the live eligible pool; a text+code+image goal splits by
// modality with a named model per task; an unknown pick fails over within its category and logs the swap.
const { chromium } = require('playwright');
const PNG = 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==';
const MODELS = [['gemma-4-26b-it','Gemma 4 26B'],['gemma-4-31b-it','Gemma 4 31B'],['gemini-3.1-flash-lite','Gemini 3.1 Flash Lite'],['gemini-3.5-flash-lite','Gemini 3.5 Flash Lite'],['gemini-2.5-flash-image','Gemini 2.5 Flash Image']];
const cors = { 'access-control-allow-origin': '*', 'access-control-allow-headers': '*' };
let bad = 0, planBody = ''; const check = (c, m) => { console.log((c ? 'ok   ' : 'FAIL ') + m); if (!c) bad++; };
(async () => {
  const b = await chromium.launch(); const p = await b.newPage();
  await p.route('https://generativelanguage.googleapis.com/**', async route => {
    const r = route.request(), url = r.url();
    if (r.method() === 'OPTIONS') return route.fulfill({ status: 204, headers: cors });
    if (url.includes('/models?')) return route.fulfill({ headers: cors, contentType: 'application/json', body: JSON.stringify({ models: MODELS.map(([n,d]) => ({ name: 'models/'+n, displayName: d, supportedGenerationMethods: ['generateContent'] })) }) });
    const id = url.split('/models/')[1].split(':')[0];
    const j = JSON.parse(r.postData()); const body = j.contents[0].parts[0].text;
    let parts = [{ text: 'ANSWER:\nA short summary.\nEVIDENCE:\n- from the task text' }];
    if (id.includes('image')) parts = [{ text: 'here' }, { inlineData: { mimeType: 'image/png', data: PNG } }];
    else if (/UNVERIFIED|Some tasks stalled/.test(body)) parts = [{ text: JSON.stringify({ done: true, summary: 'ok', followups: [] }) }];
    else if (/Split the goal/.test(body)) { planBody = body; parts = [{ text: JSON.stringify({ tasks: [
      { id: 't1', tier: 'code', model: 'Gemini 3.5 Flash Lite', prompt: 'Write a Python function that adds two numbers' },
      { id: 't2', tier: 'image', assignee: 'Gemini 2.5 Flash Image', prompt: 'A golden retriever on a lawn' },
      { id: 't3', tier: 'small', worker: 'Gemini 9 Nonexistent', prompt: 'Summarise: the conveyor routes around failures' },
    ] }) }]; }
    else if (/Write the code/.test(body)) parts = [{ text: 'ANSWER:\n```python\ndef add(a, b):\n    return a + b\n```\nPython; run with python file.py\nEVIDENCE:\n- read for int and float inputs' }];
    return route.fulfill({ headers: cors, contentType: 'application/json', body: JSON.stringify({ candidates: [{ content: { parts }, finishReason: 'STOP' }], usageMetadata: { totalTokenCount: 40 } }) });
  });
  await p.goto('file://' + process.argv[2]); await p.fill('#key', 'K'); await p.click('#savekey'); await p.click('#loadmodels');
  await p.waitForFunction(() => document.getElementById('status').textContent.includes('matched'));
  await p.evaluate(() => document.getElementById('probe').click());
  await p.waitForFunction(() => /probed/.test(document.getElementById('probestatus').textContent), null, { timeout: 40000 });
  await p.fill('#goal', 'Write code that adds two numbers, draw a dog, and summarise the conveyor'); await p.click('#run');
  await p.waitForFunction(() => /PARTIAL|BLOCKED/.test(document.getElementById('final').textContent), null, { timeout: 40000 });
  const log = await p.textContent('#log');
  check(/AVAILABLE MODELS/.test(planBody) && /Gemini 3\.5 Flash Lite \| small,mid,code,lead,search \| rpd_left \d+ \| ready/.test(planBody), 'plan prompt carries live eligible pool with categories/quota/state');
  check(/Gemini 2\.5 Flash Image \| image/.test(planBody), 'image model listed in pool snapshot');
  check(log.includes('plan · 3 tasks: t1 (code) -> Gemini 3.5 Flash Lite; t2 (image) -> Gemini 2.5 Flash Image; t3 (small) -> Gemini 9 Nonexistent'), 'plan log shows picked model per task');
  check(log.includes('dispatch · t1 (code) -> Gemini 3.5 Flash Lite (lead pick)'), 'code task dispatched to picked model');
  check(log.includes('dispatch · t2 (image) -> Gemini 2.5 Flash Image (lead pick)'), 'image task dispatched to picked image model');
  check(/pick_failover · t3 picked Gemini 9 Nonexistent \(unknown model\) -> Gemma 4 26B \(small\)/.test(log), 'unknown pick fails over within category, logged');
  check(await p.evaluate(() => { const i = document.querySelector('#results img'); return !!i && i.src.startsWith('data:image/png;base64,'); }), 'picture shown on the page');
  check((await p.textContent('#results')).includes('def add(a, b):'), 'code shown on the page');
  check(!log.includes('plan_fallback'), 'no plan_fallback for named-model plan');
  await b.close(); process.exit(bad ? 1 : 0);
})();
