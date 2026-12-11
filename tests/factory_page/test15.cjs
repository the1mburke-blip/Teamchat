// Conveyor fence (live failure 11 Dec 14:43): no eligible image model + lead picks a text model for an
// image task, review repeats it. Expect: category_unavailable upfront, pick_rejected, followup_blocked,
// and the text model never dispatched for the image task. Then, with an image model eligible, a
// wrong-category pick fails over to the real image model.
const { chromium } = require('playwright');
const PNG = 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==';
const cors = { 'access-control-allow-origin': '*', 'access-control-allow-headers': '*' };
let bad = 0; const check = (c, m) => { console.log((c ? 'ok   ' : 'FAIL ') + m); if (!c) bad++; };
async function run(models, goal) {
  const b = await chromium.launch(); const p = await b.newPage(); let planBody = '';
  await p.route('https://generativelanguage.googleapis.com/**', async route => {
    const r = route.request(), url = r.url();
    if (r.method() === 'OPTIONS') return route.fulfill({ status: 204, headers: cors });
    if (url.includes('/models?')) return route.fulfill({ headers: cors, contentType: 'application/json', body: JSON.stringify({ models: models.map(([n, d]) => ({ name: 'models/' + n, displayName: d, supportedGenerationMethods: ['generateContent'] })) }) });
    const id = url.split('/models/')[1].split(':')[0];
    const body = JSON.parse(r.postData()).contents[0].parts[0].text;
    let parts = [{ text: 'ANSWER:\nA short summary.\nEVIDENCE:\n- from the task text' }];
    if (id.includes('image')) parts = [{ text: 'here' }, { inlineData: { mimeType: 'image/png', data: PNG } }];
    else if (/UNVERIFIED/.test(body)) parts = [{ text: JSON.stringify({ done: false, summary: 'retry', followups: [{ id: 't2', tier: 'image', model: 'Gemini 3.5 Flash Lite', prompt: 'A dog' }] }) }];
    else if (/Split the goal/.test(body)) { planBody = body; parts = [{ text: JSON.stringify({ tasks: [{ id: 't1', tier: 'image', model: 'Gemini 3.5 Flash Lite', prompt: 'A dog' }] }) }]; }
    return route.fulfill({ headers: cors, contentType: 'application/json', body: JSON.stringify({ candidates: [{ content: { parts }, finishReason: 'STOP' }], usageMetadata: { totalTokenCount: 40 } }) });
  });
  await p.goto('file://' + process.argv[2]); await p.fill('#key', 'K'); await p.click('#savekey'); await p.click('#loadmodels');
  await p.waitForFunction(() => document.getElementById('status').textContent.includes('matched'));
  await p.evaluate(() => document.getElementById('probe').click());
  await p.waitForFunction(() => /probed/.test(document.getElementById('probestatus').textContent), null, { timeout: 40000 });
  await p.fill('#goal', goal); await p.click('#run');
  await p.waitForFunction(() => /PARTIAL|BLOCKED/.test(document.getElementById('final').textContent), null, { timeout: 40000 });
  const log = await p.textContent('#log'); const results = await p.textContent('#results');
  await b.close(); return { log, results, planBody };
}
(async () => {
  const textOnly = [['gemma-4-26b-it', 'Gemma 4 26B'], ['gemma-4-31b-it', 'Gemma 4 31B'], ['gemini-3.1-flash-lite', 'Gemini 3.1 Flash Lite'], ['gemini-3.5-flash-lite', 'Gemini 3.5 Flash Lite']];
  const a = await run(textOnly, 'Draw a picture of a dog');
  check(/ELIGIBLE COUNTS image:0/.test(a.planBody) && /WARNING: no eligible image model/.test(a.planBody), 'plan prompt states image:0 upfront');
  check(a.log.includes('category_unavailable'), 'category_unavailable logged upfront');
  check(!/dispatch · t1 \(image\) -> Gemini 3\.5 Flash Lite/.test(a.log), 'text model never dispatched for image task');
  check(a.log.includes('followup_blocked'), 'review followup in unavailable category blocked, not repeated');
  check(/no eligible image model/.test(a.results), 'result states no eligible image model');
  const withImage = [...textOnly, ['gemini-2.5-flash-image', 'Gemini 2.5 Flash Image']];
  const c = await run(withImage, 'Draw a picture of a dog');
  check(/pick_rejected · plan t1 picked Gemini 3\.5 Flash Lite \(wrong_category\)/.test(c.log), 'wrong-category pick rejected before dispatch');
  check(c.log.includes('dispatch · t1 (image) -> Gemini 2.5 Flash Image'), 'conveyor dispatched to real image model');
  process.exit(bad ? 1 : 0);
})();
