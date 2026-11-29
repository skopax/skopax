const pageHtml = require('./skopax-page');
const assert = require('assert');
const {JSDOM, VirtualConsole} = require('jsdom');

const TEMPLATE = process.argv[2];
const wait = (ms) => new Promise((r) => setTimeout(r, ms));

async function boot(packs) {
  const vc = new VirtualConsole();
  const state = {rev: 1, updatedAt: new Date().toISOString(), sweptIso: new Date().toISOString(), nextIso: new Date().toISOString(), sources: {}, summary: {level: 'ok', headline: 'x', points: [], at: new Date().toISOString()}, anomalies: [], services: [], history: [], logTop: [], routes: [], cloudflare: {checks: [], edge: [], certs: []}, pmm: [], deploys: []};
  const html = pageHtml(TEMPLATE).replace('/*__SKOPAX_DATA__*/', JSON.stringify(state));
  const dom = new JSDOM(html, {url: 'https://skopax.example.com/', runScripts: 'dangerously', pretendToBeVisual: true, virtualConsole: vc, beforeParse(w) {
    w.SKOPAX_I18N = packs;
    w.scrollTo = () => {};
    w.fetch = async () => ({ok: false, status: 404, json: async () => ({})});
  }});
  await wait(300);
  return dom;
}

const row = (doc) => doc.querySelector('#pf-ap [data-ap="lang"]');
const mark = (b) => b.querySelector('.ap-flag');

async function everyBuiltInPackAndEnglishGetTheirFlagAndAutoGetsTheGlobe() {
  //given
  const dom = await boot({de: {}, es: {}, fr: {}, tr: {}});
  const buttons = [...row(dom.window.document).querySelectorAll('button')];
  const by = (v) => buttons.find((b) => b.dataset.v === v);

  //then
  assert.deepStrictEqual(buttons.map((b) => b.dataset.v), ['auto', 'en', 'de', 'es', 'fr', 'tr']);
  assert.ok(mark(by('auto')).classList.contains('ap-globe') && mark(by('auto')).tagName.toLowerCase() === 'svg', 'Auto shows the globe');
  ['en', 'de', 'es', 'fr', 'tr'].forEach((v) => {
    const f = mark(by(v));
    assert.ok(f && f.tagName.toLowerCase() === 'svg' && !f.classList.contains('ap-code'), v + ' shows an inline flag');
    assert.ok(f.querySelector('rect, path, circle'), v + ' flag has shapes');
  });
  assert.notStrictEqual(mark(by('de')).innerHTML, mark(by('fr')).innerHTML);
  assert.ok(mark(by('tr')).innerHTML.includes('#E30A17'));
  const en = mark(by('en')).innerHTML;
  assert.strictEqual((en.match(/<clipPath/g) || []).length, 2, 'English is split in two clipped halves');
  assert.ok(en.includes('#012169') && en.includes('#B22234') && en.includes('#3C3B6E'), 'one half is the Union Jack, the other the stars and stripes');
  dom.window.close();
  console.log('PASS every built-in pack and English get their own flag and Auto gets the globe');
}

async function anUnknownPlugInPackGetsACodeBadgeNeverAGap() {
  //given
  const dom = await boot({de: {}, pt: {}});
  const pt = [...row(dom.window.document).querySelectorAll('button')].find((b) => b.dataset.v === 'pt');

  //then
  const badge = mark(pt);
  assert.ok(badge && badge.classList.contains('ap-code') && badge.textContent === 'PT', 'a neutral code badge');
  assert.strictEqual(pt.querySelector('img'), null);
  assert.ok(pt.textContent.includes('Portugu'), 'the name stays');
  dom.window.close();
  console.log('PASS a plug-in pack without a known flag shows a small code badge');
}

async function aThreeLetterLanguageTagShowsThreeLetters() {
  //given
  const dom = await boot({de: {}, fil: {}, 'pt-BR': {}});
  const by = (v) => [...row(dom.window.document).querySelectorAll('button')].find((b) => b.dataset.v === v);

  //then
  assert.strictEqual(mark(by('fil')).textContent, 'FIL');
  assert.strictEqual(mark(by('pt-BR')).textContent, 'PT');
  dom.window.close();
  console.log('PASS a three-letter language tag shows three letters in its badge');
}

async function theFlagsAreDecorativeAndTheNameStaysTheAccessibleName() {
  //given
  const dom = await boot({de: {}, pt: {}});
  const buttons = [...row(dom.window.document).querySelectorAll('button')];

  //then
  buttons.forEach((b) => {
    assert.strictEqual(mark(b).getAttribute('aria-hidden'), 'true', b.dataset.v + ' mark is aria-hidden');
    assert.ok(b.textContent.replace(/PT/, '').trim().length > 1, b.dataset.v + ' keeps a name');
  });
  assert.strictEqual(buttons.find((b) => b.dataset.v === 'de').textContent.trim(), 'Deutsch');
  dom.window.close();
  console.log('PASS the flags are aria-hidden and the button text stays the language name');
}

(async () => {
  await everyBuiltInPackAndEnglishGetTheirFlagAndAutoGetsTheGlobe();
  await anUnknownPlugInPackGetsACodeBadgeNeverAGap();
  await aThreeLetterLanguageTagShowsThreeLetters();
  await theFlagsAreDecorativeAndTheNameStaysTheAccessibleName();
  process.exit(0);
})().catch((e) => { console.log('FAIL ' + e.stack); process.exit(1); });
