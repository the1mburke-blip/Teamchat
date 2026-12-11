// Self-test button: runs the fixed job and prints a stage checklist.
const { chromium } = require('playwright');
const MODELS = [['gemini-4-hydrogen','Gemini 4 Hydrogen'],['gemma-4-26b-it','Gemma 4 26B'],['gemma-4-31b-it','Gemma 4 31B'],['gemini-3.1-flash-lite','Gemini 3.1 Flash Lite'],['gemini-3.5-flash-lite','Gemini 3.5 Flash Lite']];
const cors = { 'access-control-allow-origin': '*', 'access-control-allow-headers': '*' };
(async () => {
  const b = await chromium.launch(); const p = await b.newPage();
  await p.route('https://generativelanguage.googleapis.com/**', async route => {
    const r = route.request(), url = r.url();
    if (r.method() === 'OPTIONS') return route.fulfill({ status: 204, headers: cors });
    if (url.includes('/models?')) return route.fulfill({ headers: cors, contentType: 'application/json', body: JSON.stringify({ models: MODELS.map(([n,d]) => ({ name: 'models/'+n, displayName: d, supportedGenerationMethods: ['generateContent'] })) }) });
    const body = JSON.parse(r.postData()).contents[0].parts[0].text;
    let t = 'ANSWER:\nOpens 9am, closes 5pm.\nEVIDENCE:\n- "opens at 9am and closes at 5pm"';
    if (/Split the goal/.test(body)) t = JSON.stringify({ tasks: [{ id: 't1', tier: 'small', prompt: 'Summarise: The shop opens at 9am and closes at 5pm.' }] });
    else if (/UNVERIFIED|Some tasks stalled/.test(body)) t = JSON.stringify({ done: true, summary: 'ok', followups: [] });
    return route.fulfill({ headers: cors, contentType: 'application/json', body: JSON.stringify({ candidates: [{ content: { parts: [{ text: t }] }, finishReason: 'STOP' }], usageMetadata: { totalTokenCount: 40 } }) });
  });
  await p.goto('file://' + process.argv[2]); await p.fill('#key', 'K'); await p.click('#savekey'); await p.click('#loadmodels');
  await p.waitForFunction(() => document.getElementById('status').textContent.includes('matched'));
  await p.click('#selftest');
  await p.waitForFunction(() => /Self-test/.test(document.getElementById('status').textContent), null, { timeout: 40000 }).catch(async () => { console.log('FAIL timeout', await p.textContent('#log')); process.exit(1); });
  const st = await p.textContent('#status');
  console.log((/✔ plan/.test(st) && /✔ task dispatched/.test(st) && /✔ worker answered/.test(st) && /✔ lead reviewed/.test(st) && /✔ result shown/.test(st) ? 'ok   ' : 'FAIL ') + 'self-test reports stages: ' + st);
  await b.close();
})();
