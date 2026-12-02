const pageHtml = require('./skopax-page');
const assert = require('assert');
const fs = require('fs');
const path = require('path');
const {JSDOM, VirtualConsole} = require('jsdom');

const TEMPLATE = process.argv[2];
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const iso = (min) => new Date(Date.now() - min * 60000).toISOString();
const HEAD = 'prom|orders-service|5xx responses', PLAIN = 'prom|media-service|ERROR pattern';
const START = new Date(Date.now() - 25 * 60000).toISOString();
const BURST = {id: 'prod-a@x', cluster: 'prod-a', services: ['listing-service', 'orders-service', 'payments-service'], count: 5, start: START, end: START};
const LOOSE = {id: '-@x', cluster: null, services: ['listing-service', 'orders-service', 'payments-service', 'media-service'], count: 6, start: START, end: START};
const clock = () => new Date(START).toLocaleTimeString([], {hour: '2-digit', minute: '2-digit', hour12: false});

function card(key, num, extra) {
  return Object.assign({key, num, sev: 'high', status: 'open', svc: key.split('|')[1], label: key.split('|')[2], src: 'prom', sig: 'prom', now: 1, firstSeen: iso(30), lastSeen: iso(1), what: 'Problem.'}, extra || {});
}

function state() {
  return {rev: 1, updatedAt: iso(0), sweptIso: iso(1), nextIso: iso(-59), sources: {prom: 'ok'}, summary: {level: 'warn', headline: 'x', points: [], at: iso(1)},
    anomalies: [card(HEAD, 71, {burst: BURST}), card(PLAIN, 72), card('prom|users-service|5xx responses', 73, {burst: {id: 'bad', services: [], start: 'not a time'}}), card('prom|search-service|5xx responses', 74, {burst: LOOSE})],
    services: [], history: [], logTop: [], routes: [], cloudflare: {checks: [], edge: [], certs: []}, pmm: [], deploys: []};
}

function pack(w, lang) {
  if (!lang || lang === 'en') return;
  const raw = JSON.parse(fs.readFileSync(path.join(path.dirname(TEMPLATE), '..', 'locale', lang, 'page.json'), 'utf8'));
  w.SKOPAX_I18N = {[lang]: Object.assign({}, raw.page, {'@rules': raw.rules, '@months': raw.months, '@days': raw.days, '@tails': raw.tails, '@th': raw.headers})};
  w.document.cookie = 'skopax_lang=' + lang + '; path=/';
}

async function boot(lang) {
  const errors = [];
  const vc = new VirtualConsole();
  vc.on('jsdomError', (e) => errors.push(String(e.message || e)));
  const dom = new JSDOM(pageHtml(TEMPLATE, {view: 'list'}).replace('/*__SKOPAX_DATA__*/', JSON.stringify(state())), {
    url: 'https://skopax.example.com/#t=anoms/all', runScripts: 'dangerously', pretendToBeVisual: true, virtualConsole: vc,
    beforeParse(w) {
      pack(w, lang);
      w.scrollTo = () => {}; w.Element.prototype.scrollIntoView = function () {};
      w.fetch = async (p) => {
        p = String(p);
        const ok = (b) => ({ok: true, status: 200, json: async () => JSON.parse(JSON.stringify(b)), text: async () => JSON.stringify(b)});
        if (p.startsWith('/api/me')) return ok({loginEnabled: true, user: 'op@example.com', operator: true, teams: [], tags: []});
        if (p.startsWith('/api/actions') || p.startsWith('/api/deploy-reports') || p.startsWith('/api/requests')) return ok([]);
        if (p.startsWith('/api/rev')) return ok({rev: 1});
        if (p.startsWith('/api/state')) return ok(state());
        return {ok: false, status: 404, json: async () => ({})};
      };
    }});
  await wait(450);
  return {w: dom.window, doc: dom.window.document, errors};
}

const lineOf = (doc, key) => {
  const row = [...doc.querySelectorAll('#anoms article.inc')].find((x) => x.dataset.key === key);
  const p = row ? row.querySelector('.inc-more .burst-line') : null;
  return p ? p.textContent : null;
};

async function theParentCardSaysHowManyServicesFailedTogetherAndSince() {
  //given
  const {w, doc, errors} = await boot('en');

  //then
  assert.strictEqual(lineOf(doc, HEAD), '3 services failing together since ' + clock() + ' (cluster prod-a)');
  assert.strictEqual(lineOf(doc, 'prom|search-service|5xx responses'), '4 services failing together since ' + clock());
  assert.strictEqual(lineOf(doc, PLAIN), null);
  assert.strictEqual(lineOf(doc, 'prom|users-service|5xx responses'), null, 'a mark without services or a readable time shows nothing');
  assert.deepStrictEqual(errors, []);
  w.close();
  console.log('PASS the parent card shows the burst line, only on a marked card');
}

async function theLineIsTranslatedInEveryPack() {
  //given
  const want = {
    de: '3 Dienste fallen seit ' + clock() + ' gemeinsam aus (Cluster prod-a)',
    es: '3 servicios fallan juntos desde las ' + clock() + ' (cl\u00faster prod-a)',
    fr: '3 services en panne ensemble depuis ' + clock() + ' (cluster prod-a)',
    tr: '3 servis ' + clock() + ' saatinden beri birlikte hata veriyor (k\u00fcme prod-a)',
  };

  //when
  const got = {};
  for (const lang of Object.keys(want)) {
    const {w, doc, errors} = await boot(lang);
    await wait(100);
    got[lang] = lineOf(doc, HEAD);
    assert.deepStrictEqual(errors, []);
    w.close();
  }

  //then
  assert.deepStrictEqual(got, want);
  console.log('PASS de, es, fr and tr translate the burst line');
}

(async () => {
  await theParentCardSaysHowManyServicesFailedTogetherAndSince();
  await theLineIsTranslatedInEveryPack();
})().catch((e) => { console.error('FAIL', e.message); console.error(e); process.exit(1); });
