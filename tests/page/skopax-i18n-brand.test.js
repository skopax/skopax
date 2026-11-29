const pageHtml = require('./skopax-page');
const assert = require('assert');
const {JSDOM, VirtualConsole} = require('jsdom');

const TEMPLATE = process.argv[2];
const wait = (ms) => new Promise((r) => setTimeout(r, ms));

async function boot(name) {
  const brand = {name, slug: name.toLowerCase(), version: '0.1.0', attribution: {text: name + ' 0.1.0', href: 'https://example.com'}};
  const state = {rev: 1, updatedAt: new Date().toISOString(), sweptIso: new Date().toISOString(), nextIso: new Date().toISOString(), sources: {}, summary: {level: 'ok', headline: 'x', points: [], at: new Date().toISOString()}, anomalies: [], services: [], history: [], logTop: [], routes: [], cloudflare: {checks: [], edge: [], certs: []}, pmm: [], deploys: []};
  const dom = new JSDOM(pageHtml(TEMPLATE, {brand}).replace('/*__SKOPAX_DATA__*/', JSON.stringify(state)), {url: 'https://skopax.example.com/', runScripts: 'dangerously', pretendToBeVisual: true, virtualConsole: new VirtualConsole(), beforeParse(w) {
    w.SKOPAX_I18N = {xx: {'Open': 'Ouvrir', 'Open card': 'Ouvrir la carte', 'Chat with Skopax about prod': 'Parler de la prod avec Skopax', 'Skopax page': 'page Skopax', '@rules': [['^Ask Skopax about (.+)$', 'Demander \u00e0 Skopax: $1']]}};
    w.document.cookie = 'skopax_lang=xx; path=/';
    w.scrollTo = () => {};
    w.fetch = async () => ({ok: false, status: 404, json: async () => ({})});
  }});
  await wait(300);
  return dom.window;
}

async function aCustomProductNameStillFindsTheTemplateAndComesBackInTheTranslation() {
  //given
  const acme = await boot('Acme');
  const plain = await boot('Skopax');

  //then
  assert.strictEqual(acme.tx('Chat with Acme about prod'), 'Parler de la prod avec Acme');
  assert.strictEqual(acme.tx('Acme page'), 'page Acme');
  assert.strictEqual(acme.tx('Ask Acme about the deploy'), 'Demander \u00e0 Acme: the deploy');
  assert.strictEqual(acme.tx('Something else about Acme'), 'Something else about Acme');
  assert.strictEqual(plain.tx('Chat with Skopax about prod'), 'Parler de la prod avec Skopax');
  acme.close(); plain.close();
  console.log('PASS a custom product name is mapped to the packed template and filled back into the translation');
}

async function aBrandThatIsPartOfTheProductNameNeverRecurses() {
  //given
  const pages = [await boot('pax'), await boot('o'), await boot('x'), await boot('ax')];

  //then
  pages.forEach((w) => {
    assert.strictEqual(w.tx('Chat with Skopax about prod'), 'Parler de la prod avec Skopax');
    assert.strictEqual(w.tx('Unknown text with pax and o and x'), 'Unknown text with pax and o and x');
    w.close();
  });
  console.log('PASS a brand named pax, o, x or ax does not recurse and leaves the packed texts alone');
}

async function aBrandNamedLikeAPackedWordKeepsThatWordTranslated() {
  //given
  const open = await boot('Open');

  //then
  assert.strictEqual(open.tx('Open'), 'Ouvrir');
  assert.strictEqual(open.tx('Open card'), 'Ouvrir la carte');
  assert.strictEqual(open.tx('Chat with Open about prod'), 'Parler de la prod avec Open');
  open.close();
  console.log('PASS a brand named Open leaves the Open texts translated and still fills into templates');
}

(async () => {
  await aBrandThatIsPartOfTheProductNameNeverRecurses();
  await aBrandNamedLikeAPackedWordKeepsThatWordTranslated();
  await aCustomProductNameStillFindsTheTemplateAndComesBackInTheTranslation();
  process.exit(0);
})().catch((e) => { console.log('FAIL ' + (e && e.stack || e)); process.exit(1); });
