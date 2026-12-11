// Factory rebuild (Michael, 11 Dec 15:04 + 15:08): orchestrator/executor-clone split, no lock-out
// layers. Pure helpers extracted from the page and unit-tested — grouping, Imagen kept, raw request
// body, image modalities, plan parsing + fallback, clone assignment (same-model clones, image
// preference). No live key here; Michael's run is the live proof.
const fs = require('fs');
const html = fs.readFileSync(process.argv[2] || 'docs/factory/index.html', 'utf8');
const pure = html.split('/*PURE')[1].split('/*ENDPURE*/')[0].split('\n').slice(1).join('\n');
const H = new Function(pure + '; return { isImageModel, isImagen, groupOf, usableModels, badDefault, defaultTicks, defaultOrchestrator, orchestratorCandidates, migrateSelection, errorSummary, sortImageIds, requestBody, parseResponse, parsePlan, assignTasks, clip };')();
let bad = 0; const check = (c, m) => { console.log((c ? 'ok   ' : 'FAIL ') + m); if (!c) bad++; };

check(H.isImageModel('gemini-2.5-flash-image') && !H.isImageModel('gemini-3.5-flash') && !H.isImageModel('imagen-4.0-generate-001'), 'image model detection');
check(H.isImagen('imagen-4.0-generate-001') && H.groupOf('imagen-4.0-generate-001') === 'Imagen', 'imagen grouped, not excluded');
const models = H.usableModels([
  { name: 'models/gemini-3.5-flash', displayName: 'Flash', supportedGenerationMethods: ['generateContent'] },
  { name: 'models/gemini-2.5-flash-image', supportedGenerationMethods: ['generateContent'] },
  { name: 'models/imagen-4.0-generate-001', supportedGenerationMethods: ['predict'] },
  { name: 'models/text-embedding-004', supportedGenerationMethods: ['embedContent'] },
]);
check(models.length === 3 && models[2].id === 'imagen-4.0-generate-001', 'usable = generateContent + Imagen, embedding dropped');
const ticks = H.defaultTicks(models);
check(ticks.includes('gemini-3.5-flash') && !ticks.includes('gemini-2.5-flash-image'), 'executor defaults: flash fallback, no image model by default');
check(H.defaultOrchestrator([{ id: 'gemini-3.5-flash' }, { id: 'gemini-4-hydrogen' }]) === 'gemini-4-hydrogen', 'orchestrator default: Hydrogen when present');
check(H.defaultOrchestrator(models) === 'gemini-3.5-flash', 'orchestrator default falls back to flash');
// limit:0 defaults fix (Michael live run 11 Dec: deep-research-pro-preview 429 limit 0)
const pool = ['deep-research-pro-preview','gemini-3-pro-preview','gemini-2.5-flash-image','imagen-4.0-generate-001','gemini-3.1-flash-lite','gemini-3.5-flash-lite','gemma-4-31b','gemma-4-26b','gemini-3.5-flash'].map(id => ({ id }));
check(H.badDefault('deep-research-pro-preview') && H.badDefault('gemini-3-pro-preview') && H.badDefault('gemini-2.5-flash-image') && !H.badDefault('gemini-3.5-flash-lite') && !H.badDefault('gemma-4-31b'), 'badDefault flags pro/preview/image, not flash-lite/gemma');
check(H.defaultOrchestrator(pool) === 'gemini-3.5-flash-lite', 'orchestrator default: flash-lite 3.5, never pro/preview');
check(JSON.stringify(H.defaultTicks(pool)) === JSON.stringify(['gemini-3.5-flash-lite','gemini-3.1-flash-lite','gemma-4-31b','gemma-4-26b']), 'executor defaults: flash-lite + gemma only, no image/pro');
check(JSON.stringify(H.orchestratorCandidates(pool, 'deep-research-pro-preview')) === JSON.stringify(['deep-research-pro-preview','gemini-3.5-flash-lite','gemini-3.1-flash-lite','gemini-3.5-flash','gemma-4-31b','gemma-4-26b']), 'orchestrator candidates: selected, flash-lite, flash, gemma');
const mig = H.migrateSelection(pool, 'deep-research-pro-preview', ['deep-research-pro-preview','gemini-3-pro-preview']);
check(mig.orchestrator === 'gemini-3.5-flash-lite' && mig.ticks.includes('gemini-3.5-flash-lite'), 'migration clears saved pro/preview orchestrator + all-bad ticks');
const keep = H.migrateSelection(pool, 'gemini-3.5-flash', ['gemini-2.5-flash-image','gemini-3.5-flash-lite']);
check(keep.orchestrator === 'gemini-3.5-flash' && keep.ticks.length === 2, 'migration keeps sane manual selection');
const errBody = JSON.stringify({ error: { code: 429, message: 'You exceeded your current quota. Quota exceeded for metric: generativelanguage.googleapis.com/generate_content_free_tier_requests, limit: 0, model: deep-research-pro-preview, description: per day limit exceeded on Free Tier.', status: 'RESOURCE_EXHAUSTED' } });
check(H.errorSummary(429, errBody, 'x') === 'HTTP 429 \u00b7 deep-research-pro-preview \u00b7 free-tier limit 0 (no free quota for this model)', 'error summary: 429 limit 0 parsed to one line');
const raw = H.requestBody('Draw a dog. Exactly this.', false);
check(raw.contents[0].parts[0].text === 'Draw a dog. Exactly this.' && !raw.generationConfig, 'text body: prompt verbatim, no temperature/format');
check(JSON.stringify(H.requestBody('x', true).generationConfig) === '{"responseModalities":["TEXT","IMAGE"]}', 'image body: TEXT+IMAGE modalities');
const parsed = H.parseResponse({ candidates: [{ content: { parts: [{ text: 'here' }, { inlineData: { mimeType: 'image/png', data: 'AA==' } }] }, finishReason: 'STOP' }], usageMetadata: { totalTokenCount: 42 } });
check(parsed.text === 'here' && parsed.images.length === 1 && parsed.tokens === 42, 'parse keeps text + image + tokens raw');

const plan = H.parsePlan('Sure! [{"prompt":"research A"},{"prompt":"draw B","image":true}]', 'goal', 2);
check(!plan.fallback && plan.tasks.length === 2 && plan.tasks[1].image === true, 'plan JSON parsed, image flag kept');
const fb = H.parsePlan('no json here', 'the goal', 3);
check(fb.fallback && fb.tasks.length === 3 && fb.tasks.every((t) => t.prompt === 'the goal'), 'plan failure falls back to whole goal per clone, never blocks');
const clones = H.assignTasks([{ prompt: 'a' }, { prompt: 'b' }, { prompt: 'c', image: true }], ['gemini-3.5-flash'], false);
check(clones.every((c) => c.model === 'gemini-3.5-flash') && clones.map((c) => c.clone).join() === '1,2,3', 'same-model clones: one ticked model cloned in parallel');
const spread = H.assignTasks([{ prompt: 'a' }, { prompt: 'b', image: true }], ['gemini-3.5-flash', 'gemini-2.5-flash-image'], false);
check(spread[0].model === 'gemini-3.5-flash' && spread[1].model === 'gemini-2.5-flash-image' && spread[1].image, 'image task goes to ticked image model');
check(JSON.stringify(H.sortImageIds(['gemini-2.0-flash-preview-image-generation','gemini-2.5-flash-image','gemini-3.5-flash-lite'])) === JSON.stringify(['gemini-2.5-flash-image','gemini-2.0-flash-preview-image-generation']), 'image order: non-preview flash-image (Nano Banana) before preview (EEA country block)');
const imgJob = H.assignTasks([{ prompt: 'draw', image: true }], ['gemini-2.0-flash-preview-image-generation','gemini-2.5-flash-image'], false);
check(imgJob[0].model === 'gemini-2.5-flash-image', 'image task assigned to non-preview flash-image first');
check(H.errorSummary(400, JSON.stringify({ error: { message: 'Image generation is not available in your country.' } }), 'gemini-2.0-flash-preview-image-generation') === 'HTTP 400 \u00b7 gemini-2.0-flash-preview-image-generation \u00b7 image generation not available in your country (try Nano Banana / non-preview flash-image)', 'error summary: country-block 400 translated to one line');
check(H.clip('x'.repeat(50), 10).includes('[truncated]'), 'review digest truncation');
check(!/hub\.map|hub\.dead|hub\.off|ANSWER:|temperature\s*:|probeCall/i.test(html), 'no mapping/dead/off/ANSWER-format/temperature/probe layers in page');
console.log(bad ? bad + ' FAILURES' : 'all checks passed');
process.exit(bad ? 1 : 0);
