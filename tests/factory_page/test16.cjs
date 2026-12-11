// Gatherer rebuild (Michael, 11 Dec 15:04): no lock-out layers. Pure helpers extracted from the page
// and unit-tested with mocked calls — grouping, Imagen kept, raw request body, image modalities,
// conveyor order/failover. No live key here; Michael's run is the live proof.
const fs = require('fs');
const html = fs.readFileSync(process.argv[2] || 'docs/factory/index.html', 'utf8');
const pure = html.split('/*PURE')[1].split('/*ENDPURE*/')[0].split('\n').slice(1).join('\n');
const { isImageModel, isImagen, groupOf, usableModels, defaultTicks, requestBody, parseResponse, runConveyor } =
  new Function(pure + '; return { isImageModel, isImagen, groupOf, usableModels, defaultTicks, requestBody, parseResponse, runConveyor };')();
let bad = 0; const check = (c, m) => { console.log((c ? 'ok   ' : 'FAIL ') + m); if (!c) bad++; };

check(isImageModel('gemini-2.5-flash-image') && !isImageModel('gemini-3.5-flash') && !isImageModel('imagen-4.0-generate-001'), 'image model detection');
check(isImagen('imagen-4.0-generate-001') && groupOf('imagen-4.0-generate-001') === 'Imagen', 'imagen grouped, not excluded');
const models = usableModels([
  { name: 'models/gemini-3.5-flash', displayName: 'Flash', supportedGenerationMethods: ['generateContent'] },
  { name: 'models/gemini-2.5-flash-image', supportedGenerationMethods: ['generateContent'] },
  { name: 'models/imagen-4.0-generate-001', supportedGenerationMethods: ['predict'] },
  { name: 'models/text-embedding-004', supportedGenerationMethods: ['embedContent'] },
]);
check(models.length === 3 && models[2].id === 'imagen-4.0-generate-001', 'usable = generateContent + Imagen, embedding dropped');
const ticks = defaultTicks(models);
check(ticks.includes('gemini-3.5-flash') && ticks.includes('gemini-2.5-flash-image') && !ticks.includes('imagen-4.0-generate-001'), 'defaults: flash text + first image model');
const raw = requestBody('Draw a dog. Exactly this.', false);
check(raw.contents[0].parts[0].text === 'Draw a dog. Exactly this.' && !raw.generationConfig, 'text body: prompt verbatim, no temperature/format');
check(JSON.stringify(requestBody('x', true).generationConfig) === '{"responseModalities":["TEXT","IMAGE"]}', 'image body: TEXT+IMAGE modalities');
const parsed = parseResponse({ candidates: [{ content: { parts: [{ text: 'here' }, { inlineData: { mimeType: 'image/png', data: 'AA==' } }] }, finishReason: 'STOP' }], usageMetadata: { totalTokenCount: 42 } });
check(parsed.text === 'here' && parsed.images.length === 1 && parsed.tokens === 42, 'parse keeps text + image + tokens raw');
check(!/hub\.map|hub\.dead|hub\.off|ANSWER:|temperature\s*:|probeCall/i.test(html), 'no mapping/dead/off/ANSWER-format/temperature/probe layers in page');

(async () => {
  const tried = [];
  const winner = await runConveyor(['a', 'b', 'c'], async (id) => { tried.push(id); return { ok: id === 'b' }; });
  check(winner === 'b' && tried.join() === 'a,b', 'conveyor: order kept, error falls through, stops at first answer');
  const none = await runConveyor(['a'], async () => ({ ok: false }));
  check(none === null, 'conveyor: all fail -> null, no invented answer');
  console.log(bad ? bad + ' FAILURES' : 'all checks passed');
  process.exit(bad ? 1 : 0);
})();
