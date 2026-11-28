const pageHtml = require('./skopax-page');
const assert = require('assert');
const {JSDOM, VirtualConsole} = require('jsdom');

const TEMPLATE = process.argv[2];
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const iso = (min) => new Date(Date.now() - min * 60000).toISOString().replace(/\.\d{3}Z$/, 'Z');
const KEY = 'log|shop|ERROR|boom';
const UNTIL = new Date(Date.now() + 5 * 3600000).toISOString().replace(/\.\d{3}Z$/, 'Z');
const ROW = {plugin: 'pagerduty', name: 'PagerDuty', instance: 'main', service: 'shop', names: ['Alice Example'], until: UNTIL, pageable: true};

function state() {
  const card = {key: KEY, num: 12, sev: 'high', status: 'open', svc: 'shop', label: 'ERROR lines', src: 'logs', sig: 'log', now: 5, d1: 1, d7: 2, firstSeen: iso(30), lastSeen: iso(1), what: 'text'};
  return {rev: 1, updatedAt: iso(0), sweptIso: iso(1), nextIso: new Date(Date.now() + 59 * 60000).toISOString(), sources: {prom: 'ok'}, summary: {level: 'warn', headline: 'x', points: [], at: iso(1)},
    anomalies: [card], services: [], history: [], logTop: [], routes: [], cloudflare: {checks: [], edge: [], certs: []}, pmm: [], deploys: []};
}

async function boot(opts) {
  opts = opts || {};
  const errors = [], posts = [], asked = [];
  const vc = new VirtualConsole(); vc.on('jsdomError', (e) => errors.push(String(e.message || e)));
  const dom = new JSDOM(pageHtml(TEMPLATE, {view: 'board'}).replace('/*__SKOPAX_DATA__*/', JSON.stringify(state())), {
    url: 'https://skopax.example.com/#t=anoms/all', runScripts: 'dangerously', pretendToBeVisual: true, virtualConsole: vc,
    beforeParse(w) {
      w.scrollTo = () => {}; w.Element.prototype.scrollIntoView = function () {};
      const kept = {};
      Object.defineProperty(w, 'localStorage', {value: {getItem: (k) => (k in kept ? kept[k] : null), setItem: (k, v) => { kept[k] = String(v); }, removeItem: (k) => { delete kept[k]; }}, configurable: true});
      w.fetch = async (p, init) => {
        p = String(p);
        const ok = (b) => ({ok: true, status: 200, json: async () => JSON.parse(JSON.stringify(b)), text: async () => JSON.stringify(b)});
        if (init && init.method === 'POST' && p.startsWith('/api/actions')) { posts.push(JSON.parse(init.body)); return {ok: true, status: 201, json: async () => opts.result || {id: 'x', status: 'done', result: 'paged Alice Example (on call for shop)'}, text: async () => ''}; }
        if (p.startsWith('/api/oncall')) { asked.push(p); return ok({rows: opts.rows || [ROW]}); }
        if (p.startsWith('/api/me')) return ok(Object.assign({loginEnabled: true, user: 'op@example.com', operator: true, slack: false, tags: [], routes: [], onCall: true}, opts.me || {}));
        if (p.startsWith('/api/actions')) return ok([]);
        if (p.startsWith('/api/deploy-reports') || p.startsWith('/api/requests')) return ok([]);
        if (p.startsWith('/api/rev')) return ok({rev: 1});
        if (p.startsWith('/api/state')) return ok(state());
        return {ok: false, status: 404, json: async () => ({})};
      };
    }});
  await wait(400);
  return {w: dom.window, doc: dom.window.document, errors, posts, asked};
}
async function openCard(doc) {
  [...doc.querySelectorAll('#anoms .tile')].find((t) => t.dataset.key === KEY).click();
  await wait(150);
  return doc.querySelector('.card-drawer article.inc');
}
const pageItem = (art) => [...art.querySelectorAll('.card-more-box [role="menuitem"]')].find((n) => n.textContent.trim() === 'Page on-call');

async function theCardShowsWhoIsOnCallAndUntilWhen() {
  //given
  const {w, doc, errors, asked} = await boot();

  //when
  const art = await openCard(doc);
  const line = art.querySelector('.oncall');

  //then
  assert.ok(line, 'the on-call line shows');
  assert.strictEqual(line.textContent, 'On call: Alice Example (until ' + w.dayhm(UNTIL) + ')');
  assert.deepStrictEqual(asked, ['/api/oncall?key=' + encodeURIComponent(KEY)]);
  assert.deepStrictEqual(errors, []);
  w.close();
  return 'an open card shows On call: <name> (until <time>) from the on-call answer';
}

async function pagingNeedsAConfirmThatNamesThePersonAndTheService() {
  //given
  const {w, doc, errors, posts} = await boot();
  const art = await openCard(doc);
  const item = pageItem(art);

  //then
  assert.ok(item, 'an operator gets Page on-call in the menu');

  //when
  item.click();
  await wait(30);

  //then
  assert.strictEqual(doc.getElementById('cf-wrap').hidden, false);
  assert.strictEqual(doc.getElementById('cf-title').textContent, 'Page on-call?');
  const said = doc.getElementById('cf-text').textContent;
  assert.ok(said.includes('Alice Example') && said.includes('shop') && said.includes('#12 ERROR lines'), said);
  assert.deepStrictEqual(posts, [], 'nothing is sent before the confirm');

  //when
  doc.getElementById('cf-no').click();
  await wait(30);

  //then
  assert.deepStrictEqual(posts, [], 'cancel sends nothing');

  //when
  pageItem(art).click();
  await wait(30);
  doc.getElementById('cf-yes').click();
  await wait(100);

  //then
  assert.deepStrictEqual(posts.map((p) => [p.type, p.key, p.target]), [['oncall', KEY, KEY]]);
  assert.deepStrictEqual(errors, []);
  w.close();
  return 'Page on-call asks first, names the person and the service, and posts one oncall action only after Page';
}

async function aFailedPageShowsItsErrorAndNoSuccess() {
  //given
  const {w, doc, errors} = await boot({result: {id: 'x', status: 'failed', result: 'Paging is switched off on this PagerDuty instance'}});
  const art = await openCard(doc);

  //when
  pageItem(art).click();
  await wait(30);
  doc.getElementById('cf-yes').click();
  await wait(150);

  //then
  const toasts = [...doc.querySelectorAll('.toast, #fail-toasts *')].map((n) => n.textContent).join(' ');
  assert.ok(toasts.includes('Paging is switched off on this PagerDuty instance'), toasts);
  assert.ok(!toasts.includes('paged '), toasts);
  assert.deepStrictEqual(errors, []);
  w.close();
  return 'a failed page shows the error and no success';
}

async function aViewerSeesTheLineButNoPageAction() {
  //given
  const {w, doc, errors} = await boot({me: {operator: false, userRole: 'viewer'}});

  //when
  const art = await openCard(doc);

  //then
  assert.ok(art.querySelector('.oncall'));
  assert.strictEqual(pageItem(art), undefined);
  assert.deepStrictEqual(errors, []);
  w.close();
  return 'a viewer sees who is on call and no Page on-call';
}

async function noOfferWithoutAKeyOrWithoutTheFlag() {
  //given
  const unpageable = await boot({rows: [Object.assign({}, ROW, {pageable: false})]});
  const off = await boot({me: {onCall: false}});

  //when
  const a = await openCard(unpageable.doc);
  const b = await openCard(off.doc);

  //then
  assert.ok(a.querySelector('.oncall') && !pageItem(a), 'no key or paging off: the line, no action');
  assert.strictEqual(b.querySelector('.oncall'), null);
  assert.deepStrictEqual(off.asked, [], 'no request when on-call is not set up');
  for (const p of [unpageable, off]) { assert.deepStrictEqual(p.errors, []); p.w.close(); }
  return 'no action without a key and no request when on-call is off';
}

(async () => {
  for (const t of [theCardShowsWhoIsOnCallAndUntilWhen, pagingNeedsAConfirmThatNamesThePersonAndTheService, aFailedPageShowsItsErrorAndNoSuccess, aViewerSeesTheLineButNoPageAction, noOfferWithoutAKeyOrWithoutTheFlag]) {
    try { console.log('PASS ' + await t()); } catch (e) { console.log('FAIL ' + t.name + ': ' + (e && e.stack || e)); process.exitCode = 1; }
  }
  process.exit(process.exitCode || 0);
})();
