require('./focus');
const pageHtml = require('./skopax-page');
const assert = require('assert');
const {JSDOM, VirtualConsole} = require('jsdom');

const TEMPLATE = process.argv[2];
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const iso = (min) => new Date(Date.now() - min * 60000).toISOString();
const EVIL = '<img src=x onerror=alert(1)>"\'';

function tile(id, name, via, names, extra) {
  const instances = (names || ['main']).map((n, i) => Object.assign({name: n, primary: i === 0, pass: id, status: 'ok'}, via && via.inst ? {via: via.inst[i]} : {}));
  const out = {id, name, icon: '/plugins/' + id + '/icon.svg', tab: id, passes: [], instances, pages: [{tab: id, label: name + ' page', group: 'observe', icon: '/plugins/' + id + '/icon.svg'}]};
  if (via && via.id) out.via = {id: via.id, name: via.name};
  return Object.assign(out, extra || {});
}

const VIA = {id: 'prometheus', name: 'Prometheus', inst: ['prod-prom']};
const PLUGINS = [tile('prometheus', 'Prometheus', null), tile('batch', 'Batch jobs', VIA, ['shop-jobs']), tile('plain', 'Plain board', null)];

function catalog() {
  return {edition: 'community', secretsKey: 'generated', plugins: [
    {id: 'prometheus', name: 'Prometheus', version: '1.0.0', category: 'metrics', description: 'Errors and latency.', edition: 'community', icon: true, state: 'ok', reason: null, enabled: true, fields: [], checks: [], instances: [],
      health: {state: 'off', text: 'Not set up yet', at: null, instances: []}},
  ]};
}

async function boot(opts) {
  opts = opts || {};
  const errors = [];
  const vc = new VirtualConsole();
  vc.on('jsdomError', (e) => errors.push(String(e.message || e)));
  const state = {rev: 1, updatedAt: iso(0), sweptIso: iso(1), nextIso: new Date(Date.now() + 3600000).toISOString(), sources: {prom: 'ok'}, summary: {level: 'ok', headline: 'x', points: [], at: iso(1)},
    anomalies: [], services: [], history: [], logTop: [], routes: [], cloudflare: {checks: [], edge: [], certs: []}, pmm: [], deploys: []};
  const admin = opts.admin === true;
  const dom = new JSDOM(pageHtml(TEMPLATE).replace('/*__SKOPAX_DATA__*/', JSON.stringify(state)), {
    url: 'https://skopax.example.com/#t=anoms', runScripts: 'dangerously', pretendToBeVisual: true, virtualConsole: vc,
    beforeParse(w) {
      w.scrollTo = () => {};
      w.Element.prototype.scrollIntoView = function () {};
      w.localStorage.setItem('skopax-sidebar', 'full');
      if (opts.pack) { w.SKOPAX_I18N = opts.pack; w.document.cookie = 'skopax_lang=' + Object.keys(opts.pack)[0] + '; path=/'; }
      w.fetch = async (path) => {
        const p = String(path);
        const ok = (b) => ({ok: true, status: 200, json: async () => JSON.parse(JSON.stringify(b)), text: async () => JSON.stringify(b)});
        if (p.startsWith('/api/me')) return ok({loginEnabled: true, user: 'alice@example.com', operator: true, admin, teams: [], tags: []});
        if (p.startsWith('/api/server')) return ok({plugins: opts.plugins || PLUGINS, tz: 'UTC'});
        if (p === '/api/admin/plugins') return admin ? ok(catalog()) : {ok: false, status: 403, json: async () => ({detail: 'Admins only'})};
        if (p.startsWith('/api/admin/settings')) return ok({items: [], rev: 1, refreshSeconds: 15});
        if (p.startsWith('/api/admin/notices')) return ok({items: []});
        if (p.startsWith('/api/admin/')) return ok([]);
        if (p.startsWith('/api/actions') || p.startsWith('/api/deploy-reports') || p.startsWith('/api/requests')) return ok([]);
        if (p.startsWith('/api/rev')) return ok({rev: 1});
        return {ok: false, status: 404, json: async () => ({}), text: async () => ''};
      };
    }});
  await wait(opts.settle || 400);
  return {dom, w: dom.window, doc: dom.window.document, errors};
}

const line = (doc) => doc.getElementById('plug-via');
const badge = (doc, tab) => doc.querySelector('#tab-' + tab + ' .s-via');

async function aViewerSeesPlainDataFromLineWithTheLogo() {
  //given
  const {dom, w, doc, errors} = await boot();

  //when
  doc.getElementById('tab-batch').click();
  await wait(50);

  //then
  const l = line(doc);
  assert.ok(l && !l.hidden, 'the line shows on the page');
  assert.strictEqual(l.textContent.trim(), 'Data from Prometheus (prod-prom)');
  assert.strictEqual(l.querySelector('img').getAttribute('src'), '/plugins/prometheus/icon.svg');
  assert.strictEqual(l.querySelector('a'), null, 'a viewer gets plain text');
  assert.strictEqual(l.nextElementSibling.id, 'panel-batch', 'it sits right above the page it belongs to');
  assert.ok(l.hasAttribute('data-no-tx') || l.querySelector('[data-no-tx]'));
  assert.deepStrictEqual(errors, []);
  w.close();
  return 'a viewer sees Data from Prometheus with the logo and the instance, as plain text, above the plug-in page';
}

async function aPageWithoutASourceShowsNoLine() {
  //given
  const {dom, w, doc, errors} = await boot();

  //when
  doc.getElementById('tab-plain').click();
  await wait(50);

  //then
  assert.ok(!line(doc) || line(doc).hidden, 'no line on a plug-in without a source');
  assert.strictEqual(badge(doc, 'plain'), null);
  assert.strictEqual(badge(doc, 'prometheus'), null);
  doc.getElementById('tab-anoms').click();
  await wait(30);
  assert.ok(!line(doc) || line(doc).hidden, 'and none on a core page');
  assert.deepStrictEqual(errors, []);
  w.close();
  return 'a plug-in without a source and the core pages show no line and no badge';
}

async function severalSourceInstancesAreListedOnHover() {
  //given
  const plugins = [tile('prometheus', 'Prometheus', null), tile('batch', 'Batch jobs', {id: 'prometheus', name: 'Prometheus', inst: ['prod-prom', 'eu-prom']}, ['shop-jobs', 'eu-jobs'])];
  const {w, doc, errors} = await boot({plugins});

  //when
  doc.getElementById('tab-batch').click();
  await wait(50);

  //then
  assert.strictEqual(line(doc).textContent.trim(), 'Data from Prometheus');
  assert.strictEqual(line(doc).title, 'Data from Prometheus: prod-prom, eu-prom');
  assert.strictEqual(badge(doc, 'batch').title, 'Data from Prometheus');
  assert.deepStrictEqual(errors, []);
  w.close();
  return 'with several source instances the line names the plug-in and lists the instances on hover';
}

async function aSourceWithoutAnInstanceNameShowsOnlyThePlugin() {
  //given
  const plugins = [tile('prometheus', 'Prometheus', null), tile('batch', 'Batch jobs', {id: 'prometheus', name: 'Prometheus'}, ['shop-jobs'])];
  const {w, doc} = await boot({plugins});

  //when
  doc.getElementById('tab-batch').click();
  await wait(50);

  //then
  assert.strictEqual(line(doc).textContent.trim(), 'Data from Prometheus');
  assert.ok(!line(doc).title);
  w.close();
  return 'a source with no named instance shows just the plug-in';
}

async function anAdminGetsALinkThatOpensThePrometheusPanel() {
  //given
  const {w, doc, errors} = await boot({admin: true});
  doc.getElementById('tab-batch').click();
  await wait(50);
  const a = line(doc).querySelector('a');

  //when
  a.click();
  await wait(400);

  //then
  assert.ok(a, 'an admin gets a link');
  assert.strictEqual(a.textContent, 'Prometheus');
  assert.ok(/settings\/integrations/.test(a.getAttribute('href')));
  assert.strictEqual(w.curTab, 'settings');
  assert.strictEqual(doc.getElementById('int-wrap').hidden, false, 'the panel is open');
  assert.ok(/Prometheus/.test(doc.getElementById('int-panel').textContent));
  assert.strictEqual(w.INT_PANEL.id, 'prometheus');
  assert.deepStrictEqual(errors, []);
  w.close();
  return 'an admin sees the source as a link that opens the Prometheus panel in Settings > Integrations';
}

async function theSidebarRowCarriesAVerySmallBadge() {
  //given
  const {w, doc, errors} = await boot();
  const row = doc.getElementById('tab-batch'), b = badge(doc, 'batch');

  //then
  assert.ok(b, 'the row has the badge');
  assert.strictEqual(b.getAttribute('title'), 'Data from Prometheus');
  assert.strictEqual(b.getAttribute('aria-label'), 'Data from Prometheus');
  assert.strictEqual(b.getAttribute('role'), 'img');
  const img = b.querySelector('img');
  assert.strictEqual(img.getAttribute('src'), '/plugins/prometheus/icon.svg');
  assert.ok(Number(img.getAttribute('width')) <= 12 && Number(img.getAttribute('height')) <= 12);
  assert.strictEqual(img.getAttribute('alt'), '');
  assert.deepStrictEqual([...row.children].map((c) => c.className.split(' ')[0]), ['i', 'lbl', 's-via', 'end']);
  assert.strictEqual(row.querySelector('.lbl').textContent, 'Batch jobs page');
  assert.strictEqual(row.dataset.label, 'Batch jobs page');
  assert.deepStrictEqual(errors, []);
  w.close();
  return 'the plug-in row carries a tiny source logo after its label with a tip and an accessible name';
}

async function theBadgeNeverChangesTheFoldedGroupCount() {
  //given
  const many = (via) => ['a', 'b', 'c', 'd', 'e'].map((id) => tile('pl-' + id, 'Plug ' + id, via ? VIA : null, ['main'], {}));
  const withVia = await boot({plugins: [tile('prometheus', 'Prometheus', null)].concat(many(true))});
  const without = await boot({plugins: [tile('prometheus', 'Prometheus', null)].concat(many(false))});
  const sum = (t) => [...t.doc.querySelectorAll('#snav > .s-grp[data-grp="plugins"] .g-sum')].map((s) => [s.textContent, s.className]);
  const folded = (t) => t.doc.querySelector('#snav > .s-grp[data-grp="plugins"]').classList.contains('folded');

  //then
  assert.ok(folded(withVia) && folded(without), 'six plug-in pages fold the group');
  assert.ok(badge(withVia.doc, 'pl-a') && !badge(without.doc, 'pl-a'));
  assert.deepStrictEqual(sum(withVia), sum(without));
  assert.deepStrictEqual(sum(withVia), [['', 'g-sum']]);
  withVia.w.close();
  without.w.close();
  return 'the folded Plug-ins group shows the same count with and without the badges';
}

async function namesAreEscapedAndLeftUntranslated() {
  //given
  const plugins = [tile('prometheus', 'Prometheus', null), tile('batch', 'Batch jobs', {id: 'prometheus', name: EVIL, inst: [EVIL]}, [EVIL])];
  const {w, doc, errors} = await boot({plugins});

  //when
  doc.getElementById('tab-batch').click();
  await wait(50);

  //then
  assert.strictEqual(line(doc).textContent.trim(), 'Data from ' + EVIL + ' (' + EVIL + ')');
  assert.strictEqual(line(doc).querySelectorAll('img').length, 1, 'only the logo is an image');
  assert.strictEqual(badge(doc, 'batch').getAttribute('aria-label'), 'Data from ' + EVIL);
  assert.strictEqual(badge(doc, 'batch').querySelectorAll('img').length, 1);
  assert.ok(line(doc).querySelector('[data-no-tx]') || line(doc).hasAttribute('data-no-tx'));
  assert.deepStrictEqual(errors, []);
  w.close();
  return 'plug-in and instance names are escaped and marked data-no-tx';
}

async function theLineAndTheTipFollowTheLanguage() {
  //given
  const {w, doc, errors} = await boot({pack: {de: {'Data from {0}': 'Daten von {0}'}}});

  //when
  doc.getElementById('tab-batch').click();
  await wait(50);

  //then
  assert.strictEqual(line(doc).textContent.trim(), 'Daten von Prometheus (prod-prom)');
  assert.strictEqual(badge(doc, 'batch').title, 'Daten von Prometheus');
  assert.deepStrictEqual(errors, []);
  w.close();
  return 'the line and the badge tip use the translated Data from {0}';
}

async function aRefreshedTileUpdatesTheBadgeAndTheLine() {
  //given
  const {w, doc} = await boot();
  doc.getElementById('tab-batch').click();
  await wait(50);

  //when
  w.setPlugins([tile('prometheus', 'Prometheus', null), tile('batch', 'Batch jobs', null, ['shop-jobs'])]);
  await wait(50);

  //then
  assert.strictEqual(badge(doc, 'batch'), null, 'the badge goes when the source goes');
  assert.ok(line(doc).hidden, 'and so does the line');
  w.setPlugins([tile('prometheus', 'Prometheus', null), tile('batch', 'Batch jobs', VIA, ['shop-jobs'])]);
  await wait(50);
  assert.ok(badge(doc, 'batch') && !line(doc).hidden);
  w.close();
  return 'a refreshed tile adds or removes the badge and the line';
}

async function aRepeatedSourceInstanceNameShowsOnce() {
  //given
  const plugins = [tile('prometheus', 'Prometheus', null), tile('batch', 'Batch jobs', {id: 'prometheus', name: 'Prometheus', inst: ['prod-prom', 'prod-prom']}, ['shop-jobs', 'eu-jobs'])];
  const {w, doc} = await boot({plugins});

  //when
  doc.getElementById('tab-batch').click();
  await wait(50);

  //then
  assert.strictEqual(line(doc).textContent.trim(), 'Data from Prometheus (prod-prom)');
  assert.ok(!line(doc).title);
  w.close();
  return 'the same source instance name on several instances shows once';
}

async function theAdminLinkOpensThePanelWhenIntegrationsAreAlreadyLoaded() {
  //given
  const {w, doc, errors} = await boot({admin: true});
  w.setOpen('integrations');
  await wait(300);
  w.intClose(false);
  doc.getElementById('tab-batch').click();
  await wait(100);
  assert.ok(w.INTEG, 'the integrations data is already loaded');
  assert.strictEqual(doc.getElementById('int-wrap').hidden, true, 'and the panel is closed');

  //when
  line(doc).querySelector('a').click();
  await wait(400);

  //then
  assert.strictEqual(w.curTab, 'settings');
  assert.strictEqual(doc.getElementById('int-wrap').hidden, false);
  assert.strictEqual(w.INT_PANEL.id, 'prometheus');
  assert.deepStrictEqual(errors, []);
  w.close();
  return 'the admin link opens the Prometheus panel when the integrations data was loaded before';
}

(async () => {
  console.log('PASS ' + await aViewerSeesPlainDataFromLineWithTheLogo());
  console.log('PASS ' + await aPageWithoutASourceShowsNoLine());
  console.log('PASS ' + await severalSourceInstancesAreListedOnHover());
  console.log('PASS ' + await aSourceWithoutAnInstanceNameShowsOnlyThePlugin());
  console.log('PASS ' + await anAdminGetsALinkThatOpensThePrometheusPanel());
  console.log('PASS ' + await theSidebarRowCarriesAVerySmallBadge());
  console.log('PASS ' + await theBadgeNeverChangesTheFoldedGroupCount());
  console.log('PASS ' + await namesAreEscapedAndLeftUntranslated());
  console.log('PASS ' + await theLineAndTheTipFollowTheLanguage());
  console.log('PASS ' + await aRefreshedTileUpdatesTheBadgeAndTheLine());
  console.log('PASS ' + await aRepeatedSourceInstanceNameShowsOnce());
  console.log('PASS ' + await theAdminLinkOpensThePanelWhenIntegrationsAreAlreadyLoaded());
})().catch((e) => { console.error('FAIL', e.message); console.error(e); process.exit(1); });
