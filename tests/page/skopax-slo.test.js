const pageHtml = require('./skopax-page');
const assert = require('assert');
const fs = require('fs');
const path = require('path');
const {JSDOM, VirtualConsole} = require('jsdom');

const TEMPLATE = process.argv[2];
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const iso = (min) => new Date(Date.now() - min * 60000).toISOString();
const EVIL = '<img src=x onerror="window.HIT=1">';
const DAY = 86400;

function points(values, days) {
  const now = Math.floor(Date.now() / 1000), step = (days * DAY) / Math.max(1, values.length - 1);
  return values.map((v, i) => [Math.round(now - days * DAY + i * step), v]);
}

function row(over) {
  return Object.assign({id: 'shop-availability', name: 'Shop availability', service: 'shop', target: 99.9, window: 30, enabled: true, alerts: true, status: 'ok', state: 'ok', reason: '',
    attainment: 99.95, budgetLeft: 0.5, budgetMinutes: 21.6, burns: {'5m': 0.1, '30m': 0.1, '1h': 1.5, '6h': 0.5, '3d': 0.3}, alert: null, card: false, at: iso(2),
    points: points([1, 0.9, 0.8, 0.7, 0.6, 0.5], 30)}, over || {});
}

const DEFS = {instance: 'main', good: 'sum(increase(ok_total[{window}]))', total: 'sum(increase(all_total[{window}]))', ratio: ''};
const LIST = () => [
  row(),
  row({id: 'checkout-latency', name: 'Checkout latency', service: 'checkout', window: 7, target: 99, status: 'high', alert: 'high', card: true, attainment: 99.5, budgetLeft: 0.2, budgetMinutes: 20.2,
    burns: {'5m': 15, '30m': 15, '1h': 14.4, '6h': 3.2, '3d': 1.1}, points: points([1, 0.9, 0.6, 0.2], 7)}),
  row({id: 'orders-spent', name: 'Orders spent', service: 'orders', status: 'crit', attainment: 99.5, budgetLeft: -4, budgetMinutes: -172.8, burns: {'5m': 0, '30m': 0, '1h': 0, '6h': 0.2, '3d': 0.1},
    points: points([0.5, 0.1, -1, -3, -4], 30)}),
  row({id: 'search-slow', name: 'Search slow burn', service: 'search', status: 'warn', alert: 'warn', attainment: 99.8, budgetLeft: 0.7, burns: {'5m': 7, '30m': 7, '1h': 3, '6h': 6.5, '3d': 2}}),
  row({id: 'mail-unknown', name: 'Mail unknown', service: 'mail', status: 'unknown', state: 'unknown', reason: 'Prometheus main answered HTTP 500', attainment: null, budgetLeft: null, budgetMinutes: null, burns: {}, points: points([1, 0.9, null, null, 0.8, 0.7], 30)}),
  row({id: 'billing-off', name: 'Billing off', service: 'billing', status: 'off', enabled: false, state: 'off', attainment: null, budgetLeft: null, budgetMinutes: null, burns: {}, points: []})];
const WORST_FIRST = ['orders-spent', 'checkout-latency', 'search-slow', 'mail-unknown', 'shop-availability', 'billing-off'];

function adminList(items) {
  return {items: items.map((r) => Object.assign({}, r, DEFS)), sources: ['main', 'east'], limits: {slos: 50, name: 80, service: 80, query: 2000, periodSeconds: 300, querySeconds: 20}, choices: {window: [7, 28, 30], placeholder: '{window}',
    rules: {fast: {severity: 'high', limit: 14.4, long: '1h', short: '5m'}, slow: {severity: 'warn', limit: 6, long: '6h', short: '30m'}}}};
}
function readList(items) {
  return {readOnly: true, at: iso(0), items, limits: {slos: 50}, choices: {window: [7, 28, 30], rules: {fast: {severity: 'high', limit: 14.4, long: '1h', short: '5m'}, slow: {severity: 'warn', limit: 6, long: '6h', short: '30m'}}}};
}

async function boot(opts) {
  opts = opts || {};
  const errors = [], calls = [];
  const vc = new VirtualConsole();
  vc.on('jsdomError', (e) => errors.push(String(e.message || e)));
  const state = {rev: 1, updatedAt: iso(0), sweptIso: iso(1), nextIso: new Date(Date.now() + 3600000).toISOString(), sources: {prom: 'ok'}, summary: {level: 'ok', headline: 'x', points: [], at: iso(1)},
    anomalies: [], services: [], history: [], logTop: [], routes: [], cloudflare: {checks: [], edge: [], certs: []}, pmm: [], deploys: []};
  const admin = !!opts.admin, srv = {items: opts.items || LIST()};
  const dom = new JSDOM(pageHtml(TEMPLATE).replace('/*__SKOPAX_DATA__*/', JSON.stringify(state)), {
    url: 'https://skopax.example.com/' + (opts.hash || ''), runScripts: 'dangerously', pretendToBeVisual: true, virtualConsole: vc,
    beforeParse(w) {
      w.localStorage.setItem('skopax-live', '1');
      if (opts.lang) { w.SKOPAX_I18N = {[opts.lang]: JSON.parse(fs.readFileSync(path.join(__dirname, '..', '..', 'skopax', 'locale', opts.lang, 'page.json'), 'utf8')).page}; w.document.cookie = 'skopax_lang=' + opts.lang + '; path=/'; }
      w.scrollTo = () => {};
      w.Element.prototype.scrollIntoView = function () { calls.push(['scroll', this.id]); };
      w.fetch = async (p0, o) => {
        const p = String(p0), method = (o && o.method) || 'GET', body = o && o.body ? JSON.parse(o.body) : null;
        const ok = (b, status) => ({ok: true, status: status || 200, json: async () => JSON.parse(JSON.stringify(b)), text: async () => JSON.stringify(b)});
        const bad = (status, detail) => ({ok: false, status, json: async () => ({detail})});
        if (p.startsWith('/api/me')) return ok(opts.guest ? {loginEnabled: true, user: null, operator: false, admin: false} : {loginEnabled: true, user: 'alice@example.com', userRole: admin ? 'admin' : 'viewer', operator: admin, admin, teams: [], tags: []});
        if (p.startsWith('/api/slos') || p.startsWith('/api/admin/slos')) {
          calls.push([method, p, body]);
          if (opts.netFail) throw new TypeError('network down');
          if (opts.guest) return bad(401, 'Log in first');
          if (opts.broken) return bad(500, 'boom');
          if (p === '/api/slos') return ok(readList(srv.items));
          if (!admin) return bad(403, 'Admins only');
          if (p === '/api/admin/slos' && method === 'GET') return ok(adminList(srv.items));
          if (p === '/api/admin/slos/preview') return opts.previewFails ? ok({ok: false, reason: 'Prometheus main is unreachable'}) : ok({ok: true, reason: '', attainment: 99.95, budgetLeft: 0.5, budgetMinutes: 21.6, burns: {'5m': 0, '30m': 0, '1h': 14.4, '6h': 1, '3d': 0.3}, alert: 'high', rule: 'fast', held: false});
          if (p === '/api/admin/slos' && method === 'POST') {
            if (opts.refuse) return bad(422, 'the target must be above 0 and below 100');
            srv.items.push(row({id: body.id || 'made-one', name: body.name, service: body.service, status: 'unknown', state: null, attainment: null, budgetLeft: null, budgetMinutes: null, burns: {}, points: []}));
            return ok(body, 201);
          }
          if (p.startsWith('/api/admin/slos/') && method === 'PUT') return ok(body);
          if (p.startsWith('/api/admin/slos/') && method === 'DELETE') { srv.items = srv.items.filter((x) => x.id !== p.split('/').pop()); return {ok: true, status: 204, json: async () => null}; }
        }
        if (p.startsWith('/api/admin')) return opts.admin ? ok({items: [], limits: {}, choices: {}, presets: []}) : bad(403, 'Admins only');
        if (p.startsWith('/api/integrations')) return ok({plugins: [], items: []});
        if (p.startsWith('/api/actions') || p.startsWith('/api/deploy-reports') || p.startsWith('/api/requests')) return ok([]);
        if (p.startsWith('/api/rev')) return ok({rev: 1});
        return {ok: false, status: 404, json: async () => ({}), text: async () => ''};
      };
    }});
  await wait(opts.settle || 300);
  return {w: dom.window, doc: dom.window.document, dom, errors, calls, srv};
}

const sloCalls = (calls) => calls.filter((c) => /^\/api\/(admin\/)?slos/.test(c[1]));
const rowsOf = (doc) => [...doc.querySelectorAll('#slos .slo-row')];
const text = (el, sel) => (el.querySelector(sel) || {textContent: null}).textContent;
const open = async (b) => { b.doc.getElementById('tab-slos').click(); await wait(150); };

async function theSlosRowSitsInTheFoldedMoreGroupAndLoadsForTheHealthMarkOnly() {
  //given
  const b = await boot();
  const order = [...b.doc.querySelectorAll('#snav a.tab[data-tab]')].map((t) => t.dataset.tab);
  const more = b.doc.querySelector('#snav .s-grp[data-grp="more"]');
  const early = sloCalls(b.calls).map((c) => c[1]);
  const startedFolded = more.classList.contains('folded');
  //when
  await open(b);
  //then
  assert.deepStrictEqual(order.slice(order.indexOf('svcs'), order.indexOf('reps') + 1), ['svcs', 'info', 'lat', 'rels', 'reps'], 'Observe keeps its five rows');
  assert.deepStrictEqual([...more.querySelectorAll('a.tab[data-tab]')].map((t) => t.dataset.tab), ['slos', 'review', 'docs']);
  assert.ok(startedFolded, 'More starts folded');
  assert.ok(!more.classList.contains('folded'), 'and opens while the SLOs page is current, so its row is never alone under a folded header');
  assert.strictEqual(b.doc.getElementById('tab-slos').textContent.replace(/[0-9\u2013\/ ]/g, ''), 'SLOs');
  assert.deepStrictEqual(early, ['/api/slos'], 'the cache route is read once at start, for the row health only');
  assert.deepStrictEqual(sloCalls(b.calls).map((c) => c[1]), ['/api/slos', '/api/slos'], 'and once more when the page opens');
  assert.ok(!b.doc.getElementById('panel-slos').hidden && b.doc.getElementById('panel-anoms').hidden);
  assert.strictEqual(b.w.location.hash, '#t=slos');
  assert.deepStrictEqual(b.errors, []);
  b.dom.window.close();
  console.log('PASS the SLOs row sits in the folded More group and the page opens from it');
}

async function aLinkToAnSloOpensItsPageAndRowAndMoreOpensForIt() {
  //given
  const b = await boot({hash: '#t=slos/checkout-latency'});
  //then
  assert.ok(!b.doc.querySelector('#snav .s-grp[data-grp="more"]').classList.contains('folded'), 'More is open while the SLOs page is current');
  assert.ok(!b.doc.getElementById('panel-slos').hidden);
  assert.deepStrictEqual(rowsOf(b.doc).filter((r) => r.getAttribute('aria-current') === 'true').map((r) => r.dataset.id), ['checkout-latency']);
  assert.strictEqual(b.doc.getElementById('tab-slos').getAttribute('aria-current'), 'page');
  b.dom.window.close();
  console.log('PASS a link to an SLO opens its row, and More opens for it');
}

async function aBurningSloMarksItsRowAndTheFoldedMoreHeading() {
  //given
  const hot = await boot();
  const calm = await boot({items: [row()]});
  const tab = (b) => b.doc.getElementById('tab-slos');
  const sum = (b) => b.doc.querySelector('#snav .s-grp[data-grp="more"] .g-sum');
  //then
  assert.ok(tab(hot).classList.contains('k-crit') && tab(hot).classList.contains('hot'), 'budget spent is the worst row');
  assert.ok(sum(hot).classList.contains('hot') && sum(hot).classList.contains('k-crit'), 'the folded heading carries it');
  assert.strictEqual(sum(hot).textContent, '1');
  assert.ok(!tab(calm).classList.contains('hot') && !sum(calm).classList.contains('hot'));
  //when
  const fast = await boot({items: [row({id: 'a-fast', status: 'high'}), row({id: 'a-slow', status: 'warn'})]});
  //then
  assert.ok(tab(fast).classList.contains('k-high') && sum(fast).classList.contains('k-high'));
  hot.dom.window.close(); calm.dom.window.close(); fast.dom.window.close();
  console.log('PASS a burning SLO marks its row and the folded More heading');
}

async function oneRowPerSloSortedWorstFirstWhateverOrderTheServerSends() {
  //given
  const b = await boot({items: LIST().reverse()});
  //when
  await open(b);
  //then
  assert.deepStrictEqual(rowsOf(b.doc).map((r) => r.dataset.id), WORST_FIRST);
  assert.deepStrictEqual(rowsOf(b.doc).map((r) => r.dataset.status), ['crit', 'high', 'warn', 'unknown', 'ok', 'off']);
  assert.deepStrictEqual(rowsOf(b.doc).map((r) => text(r, '.slo-status')), ['Budget spent', 'Fast burn', 'Slow burn', 'Unknown', 'On track', 'Off']);
  assert.deepStrictEqual(b.errors, []);
  b.dom.window.close();
  console.log('PASS one row per SLO, worst first: budget spent, fast burn, slow burn, unknown, on track, off');
}

async function aRowShowsAttainmentAgainstTargetTheBudgetBarAndTheBurnRates() {
  //given
  const b = await boot();
  await open(b);
  const r = rowsOf(b.doc).find((x) => x.dataset.id === 'shop-availability');
  //when
  const bar = r.querySelector('.slo-bar');
  //then
  assert.strictEqual(text(r, '.slo-name a'), 'Shop availability');
  assert.strictEqual(text(r, '.slo-svc'), 'shop');
  assert.strictEqual(text(r, '.slo-att'), '99.95 % of 99.9 %');
  assert.strictEqual(text(r, '.slo-window'), '30 days');
  assert.strictEqual(bar.getAttribute('role'), 'meter');
  assert.deepStrictEqual([bar.getAttribute('aria-valuemin'), bar.getAttribute('aria-valuemax'), bar.getAttribute('aria-valuenow')], ['0', '100', '50']);
  assert.strictEqual(bar.firstElementChild.style.width, '50%');
  assert.strictEqual(text(r, '.slo-left'), '50 % left');
  assert.strictEqual(text(r, '.slo-mins'), '21.6 min of full outage left');
  assert.deepStrictEqual([...r.querySelectorAll('.slo-burn')].map((x) => [x.dataset.span, x.textContent.replace(/\s+/g, ' ').trim()]), [['1h', '1 h 1.5x'], ['6h', '6 h 0.5x'], ['3d', '3 d 0.3x']]);
  assert.ok(r.querySelector('svg.slo-chart') && r.querySelector('svg.slo-chart polyline'));
  assert.deepStrictEqual(b.errors, []);
  b.dom.window.close();
  console.log('PASS a row shows attainment against the target, the budget bar with minutes, the three burn rates and a chart');
}

async function aBurningRowNamesItsCardAndAnOverspentBarIsFullAndSaysOverBudget() {
  //given
  const b = await boot();
  await open(b);
  const fast = b.doc.querySelector('.slo-row[data-id="checkout-latency"]'), spent = b.doc.querySelector('.slo-row[data-id="orders-spent"]'), slow = b.doc.querySelector('.slo-row[data-id="search-slow"]');
  //then
  assert.ok(fast.querySelector('.slo-bar').classList.contains('k-high') && slow.querySelector('.slo-bar').classList.contains('k-warn') && spent.querySelector('.slo-bar').classList.contains('k-crit'));
  assert.strictEqual(text(fast, '.slo-card'), 'Card open');
  assert.strictEqual(slow.querySelector('.slo-card'), null, 'a row with no open card says nothing about one');
  assert.strictEqual(spent.querySelector('.slo-bar').firstElementChild.style.width, '0%');
  assert.strictEqual(text(spent, '.slo-left'), 'Over budget by 400 %');
  assert.strictEqual(spent.querySelector('.slo-mins'), null);
  assert.ok(fast.querySelector('.slo-burn[data-span="1h"]').classList.contains('hot') && !fast.querySelector('.slo-burn[data-span="6h"]').classList.contains('hot'), 'a burn at or over its rule is marked');
  assert.deepStrictEqual(b.errors, []);
  b.dom.window.close();
  console.log('PASS burning rows are marked, an overspent bar is empty and says over budget');
}

async function anUnknownSloShowsNoNumbersAndNeverAHundredPercent() {
  //given
  const b = await boot();
  await open(b);
  const r = b.doc.querySelector('.slo-row[data-id="mail-unknown"]');
  //then
  assert.strictEqual(text(r, '.slo-status'), 'Unknown');
  assert.strictEqual(text(r, '.slo-att'), '\u2013');
  assert.strictEqual(text(r, '.slo-left'), 'Not measured');
  assert.strictEqual(r.querySelector('.slo-bar').firstElementChild.style.width, '0%');
  assert.strictEqual(r.querySelector('.slo-bar').getAttribute('aria-valuenow'), null);
  assert.ok(!/100/.test(r.textContent) && !/NaN|undefined|null/.test(r.textContent));
  assert.deepStrictEqual([...r.querySelectorAll('.slo-burn b')].map((x) => x.textContent), ['\u2013', '\u2013', '\u2013']);
  assert.strictEqual(text(r, '.slo-reason'), 'Prometheus main answered HTTP 500');
  assert.deepStrictEqual(b.errors, []);
  b.dom.window.close();
  console.log('PASS an unknown SLO shows dashes, an empty bar and the reason, never 100 %');
}

async function theSummaryCountsWhatIsOnTrackBurningAndUnknown() {
  //given
  const b = await boot();
  //when
  await open(b);
  //then
  assert.strictEqual(b.doc.querySelector('#slos .slo-sum').textContent.replace(/\s+/g, ' ').trim(), '1 of 6 on track \u00b7 3 burning \u00b7 1 unknown');
  assert.strictEqual(b.doc.getElementById('count-slos').textContent, '1/6');
  b.dom.window.close();
  console.log('PASS the summary and the tab count say how many SLOs are on track, burning and unknown');
}

async function everyRowHasAHashLinkAndAPastedLinkMarksAndScrollsToItsRow() {
  //given
  const b = await boot({hash: '#t=slos/checkout-latency'});
  //then
  const picked = rowsOf(b.doc).filter((r) => r.getAttribute('aria-current') === 'true');
  assert.deepStrictEqual(picked.map((r) => r.dataset.id), ['checkout-latency']);
  assert.ok(b.calls.some((c) => c[0] === 'scroll' && c[1] === 'slo-checkout-latency'));
  assert.deepStrictEqual(rowsOf(b.doc).map((r) => r.querySelector('.slo-name a').getAttribute('href')), WORST_FIRST.map((id) => '#t=slos/' + id));
  assert.strictEqual(b.w.location.hash, '#t=slos/checkout-latency');
  assert.deepStrictEqual(sloCalls(b.calls).map((c) => c[1]), ['/api/slos'], 'one read, at start');
  //when
  b.doc.querySelector('.slo-row[data-id="shop-availability"] .slo-name a').click();
  await wait(50);
  //then
  assert.strictEqual(b.w.location.hash, '#t=slos/shop-availability');
  assert.deepStrictEqual(rowsOf(b.doc).filter((r) => r.getAttribute('aria-current') === 'true').map((r) => r.dataset.id), ['shop-availability']);
  //when
  b.doc.getElementById('tab-slos').click();
  await wait(50);
  assert.strictEqual(b.w.location.hash, '#t=slos/shop-availability', 'the tab keeps the picked SLO in its address');
  b.w.location.hash = '#t=slos/nope-such';
  await wait(100);
  assert.deepStrictEqual(rowsOf(b.doc).filter((r) => r.getAttribute('aria-current') === 'true'), [], 'an unknown id marks nothing');
  assert.deepStrictEqual(b.errors, []);
  b.dom.window.close();
  console.log('PASS each SLO has a hash link; opening one marks and scrolls to its row and a bad id marks nothing');
}

async function aGuestGetsTheReasonAndNoNumbers() {
  //given
  const b = await boot({guest: true});
  //when
  await open(b);
  //then
  assert.strictEqual(rowsOf(b.doc).length, 0);
  assert.strictEqual(b.doc.querySelector('#slos').textContent.trim(), 'Log in to see SLOs.');
  assert.strictEqual(b.doc.getElementById('count-slos').textContent, '\u2013');
  assert.deepStrictEqual(b.errors, []);
  b.dom.window.close();
  console.log('PASS a guest sees the reason and no numbers');
}

async function aGuestMakesNoSloCallAtAll() {
  //given
  const b = await boot({guest: true});
  //when
  await open(b);
  //then
  assert.deepStrictEqual(sloCalls(b.calls), [], 'not at start and not when the page opens');
  assert.strictEqual(b.doc.querySelector('#slos').textContent.trim(), 'Log in to see SLOs.');
  b.dom.window.close();
  console.log('PASS a guest makes no SLO call at all');
}

async function aNetworkFailureOnTheStartReadIsQuietAndLeavesNoHealthMark() {
  //given
  const b = await boot({netFail: true});
  //then
  const toasts = b.doc.getElementById('fail-toasts');
  assert.ok(!toasts || toasts.textContent.trim() === '', 'no toast: ' + (toasts && toasts.textContent));
  const tab = b.doc.getElementById('tab-slos');
  assert.ok(!tab.classList.contains('hot') && !/k-(crit|high|warn)/.test(tab.className));
  assert.deepStrictEqual(b.errors, []);
  b.dom.window.close();
  console.log('PASS a network failure on the start read is quiet');
}

async function aBrokenServerSaysSoAndKeepsNoStaleRows() {
  //given
  const b = await boot({broken: true});
  //when
  await open(b);
  //then
  assert.strictEqual(b.doc.querySelector('#slos').textContent.trim(), 'SLOs are not available right now.');
  b.dom.window.close();
  console.log('PASS a broken server shows one plain line');
}

async function aViewerGetsNoEditingAndOnlyAdminsSeeTheButtons() {
  //given
  const viewer = await boot();
  await open(viewer);
  //then
  assert.strictEqual(viewer.doc.querySelector('.slo-add'), null);
  assert.strictEqual(viewer.doc.querySelectorAll('.slo-edit').length, 0);
  assert.strictEqual(viewer.doc.querySelectorAll('.slo-form').length, 0);
  assert.deepStrictEqual(sloCalls(viewer.calls).map((c) => c[1]), ['/api/slos', '/api/slos'], 'a viewer reads the cache route at start and on open, never the admin one');
  viewer.dom.window.close();
  //given
  const admin = await boot({admin: true});
  await open(admin);
  //then
  assert.deepStrictEqual(sloCalls(admin.calls).map((c) => c[1]), ['/api/admin/slos', '/api/admin/slos'], 'an admin reads the editing route at start and on open');
  assert.ok(admin.doc.querySelector('.slo-add'));
  assert.strictEqual(admin.doc.querySelectorAll('.slo-edit').length, 6);
  assert.deepStrictEqual(admin.errors, []);
  admin.dom.window.close();
  console.log('PASS only an admin sees Add and Edit, and a viewer never calls the admin route');
}

const type = (w, el, value) => { el.value = value; el.dispatchEvent(new w.Event('input', {bubbles: true})); el.dispatchEvent(new w.Event('change', {bubbles: true})); };
const field = (doc, name) => doc.querySelector('#slos .slo-form [name="' + name + '"]');

async function anAdminAddsAnSloWithPreviewAndTheBodyIsPlainJson() {
  //given
  const b = await boot({admin: true});
  await open(b);
  b.doc.querySelector('.slo-add').click();
  await wait(30);
  //when
  type(b.w, field(b.doc, 'name'), 'Cart availability');
  type(b.w, field(b.doc, 'service'), 'cart');
  type(b.w, field(b.doc, 'good'), 'sum(increase(cart_ok[{window}]))');
  type(b.w, field(b.doc, 'total'), 'sum(increase(cart_all[{window}]))');
  type(b.w, field(b.doc, 'target'), '99.5');
  type(b.w, field(b.doc, 'window'), '28');
  b.doc.querySelector('.slo-preview-btn').click();
  await wait(80);
  const shown = b.doc.querySelector('.slo-preview').textContent.replace(/\s+/g, ' ').trim();
  b.doc.querySelector('.slo-save').click();
  await wait(150);
  //then
  const posts = b.calls.filter((c) => c[0] === 'POST');
  assert.deepStrictEqual(posts.map((c) => c[1]), ['/api/admin/slos/preview', '/api/admin/slos']);
  assert.deepStrictEqual(posts[1][2], {name: 'Cart availability', enabled: true, alerts: true, service: 'cart', instance: 'main', good: 'sum(increase(cart_ok[{window}]))', total: 'sum(increase(cart_all[{window}]))', ratio: '', target: '99.5', window: 28});
  assert.deepStrictEqual(posts[0][2], posts[1][2]);
  assert.ok(/99\.95 %/.test(shown) && /50 % left/.test(shown) && /Fast burn/.test(shown) && /Nothing is saved/.test(shown), shown);
  assert.ok(!b.doc.querySelector('.slo-form'), 'the form closes after a save');
  assert.ok(rowsOf(b.doc).some((r) => r.dataset.id === 'made-one' || text(r, '.slo-name a') === 'Cart availability'));
  assert.deepStrictEqual(b.errors, []);
  b.dom.window.close();
  console.log('PASS an admin previews and adds an SLO with a plain JSON body');
}

async function aRatioQueryReplacesTheGoodAndTotalFieldsInTheBody() {
  //given
  const b = await boot({admin: true});
  await open(b);
  b.doc.querySelector('.slo-add').click();
  await wait(30);
  //when
  type(b.w, field(b.doc, 'shape'), 'ratio');
  type(b.w, field(b.doc, 'name'), 'Cart ratio');
  type(b.w, field(b.doc, 'service'), 'cart');
  type(b.w, field(b.doc, 'ratio'), 'sum(rate(a[{window}])) / sum(rate(b[{window}]))');
  type(b.w, field(b.doc, 'target'), '99.9');
  const visible = [...b.doc.querySelectorAll('.slo-form .slo-f')].filter((x) => !x.hidden).map((x) => x.querySelector('[name]').name);
  b.doc.querySelector('.slo-save').click();
  await wait(100);
  //then
  const sent = b.calls.find((c) => c[0] === 'POST' && c[1] === '/api/admin/slos')[2];
  assert.deepStrictEqual([sent.good, sent.total, sent.ratio], ['', '', 'sum(rate(a[{window}])) / sum(rate(b[{window}]))']);
  assert.ok(visible.includes('ratio') && !visible.includes('good') && !visible.includes('total'));
  b.dom.window.close();
  console.log('PASS the ratio shape sends one query and hides the pair');
}

async function aRefusedSaveKeepsTheFormAndShowsTheReason() {
  //given
  const b = await boot({admin: true, refuse: true});
  await open(b);
  b.doc.querySelector('.slo-add').click();
  await wait(30);
  type(b.w, field(b.doc, 'name'), 'Cart availability');
  //when
  b.doc.querySelector('.slo-save').click();
  await wait(100);
  //then
  assert.ok(b.doc.querySelector('.slo-form'));
  assert.ok(/the target must be above 0/.test(b.doc.querySelector('.slo-form .adm-msg.bad').textContent));
  assert.strictEqual(b.doc.querySelector('.slo-save').disabled, false);
  b.dom.window.close();
  console.log('PASS a refused save keeps the form and shows the reason');
}

async function aFailedPreviewSaysTheSloWouldBeUnknownAndSavesNothing() {
  //given
  const b = await boot({admin: true, previewFails: true});
  await open(b);
  b.doc.querySelector('.slo-edit').click();
  await wait(30);
  //when
  b.doc.querySelector('.slo-preview-btn').click();
  await wait(80);
  //then
  assert.ok(/would be unknown: Prometheus main is unreachable/.test(b.doc.querySelector('.slo-preview').textContent));
  assert.deepStrictEqual(b.calls.filter((c) => c[0] !== 'GET').map((c) => c[1]), ['/api/admin/slos/preview']);
  b.dom.window.close();
  console.log('PASS a failed preview says the SLO would be unknown');
}

async function editingKeepsTheIdAndDeleteAsksTwice() {
  //given
  const b = await boot({admin: true});
  await open(b);
  const first = rowsOf(b.doc)[0];
  first.querySelector('.slo-edit').click();
  await wait(30);
  //then
  assert.strictEqual(field(b.doc, 'id'), null, 'the id is only asked for on a new SLO');
  assert.strictEqual(field(b.doc, 'name').value, 'Orders spent');
  assert.strictEqual(field(b.doc, 'good').value, DEFS.good);
  //when
  type(b.w, field(b.doc, 'alerts'), 'off');
  b.doc.querySelector('.slo-save').click();
  await wait(100);
  const put = b.calls.find((c) => c[0] === 'PUT');
  //then
  assert.strictEqual(put[1], '/api/admin/slos/orders-spent');
  assert.strictEqual(put[2].alerts, false);
  //when
  rowsOf(b.doc)[0].querySelector('.slo-edit').click();
  await wait(30);
  const del = b.doc.querySelector('.slo-delete');
  del.click();
  const asked = del.textContent;
  assert.deepStrictEqual(b.calls.filter((c) => c[0] === 'DELETE'), [], 'one click only asks');
  del.click();
  await wait(100);
  //then
  assert.strictEqual(asked, 'Delete for good?');
  assert.deepStrictEqual(b.calls.filter((c) => c[0] === 'DELETE').map((c) => c[1]), ['/api/admin/slos/orders-spent']);
  assert.ok(!rowsOf(b.doc).some((r) => r.dataset.id === 'orders-spent'));
  b.dom.window.close();
  console.log('PASS an edit keeps the id and a delete asks twice');
}

async function losingAdminClosesTheFormAndReloadsTheReadRoute() {
  //given
  const b = await boot({admin: true});
  await open(b);
  b.doc.querySelector('.slo-add').click();
  await wait(30);
  //when
  b.w.setAdminAccess(false);
  await wait(120);
  //then
  assert.strictEqual(b.doc.querySelector('.slo-form'), null);
  assert.strictEqual(b.doc.querySelector('.slo-add'), null);
  assert.deepStrictEqual(sloCalls(b.calls).map((c) => c[1]), ['/api/admin/slos', '/api/admin/slos', '/api/slos'], 'the read route is asked once more after admin goes');
  b.dom.window.close();
  console.log('PASS losing admin closes the form and reloads the read route');
}

async function hostileTextIsRenderedAsTextAndEmptyDataNeverMakesNaN() {
  //given
  const weird = [row({id: 'evil', name: EVIL, service: EVIL, reason: EVIL, status: 'unknown', state: 'unknown', attainment: null, budgetLeft: null, budgetMinutes: null, burns: {}, points: []}),
    row({id: 'zero', name: 'Zero', points: [], burns: {}, attainment: 0, budgetLeft: 0, budgetMinutes: 0, status: 'crit'}),
    row({id: 'flat', name: 'Flat', points: points([0.5, 0.5], 30)}), row({id: 'lone', name: 'Lone', points: points([0.5], 30)})];
  const b = await boot({items: weird});
  //when
  await open(b);
  //then
  assert.strictEqual(b.w.HIT, undefined);
  assert.strictEqual(b.doc.querySelectorAll('#slos img').length, 0);
  assert.ok(b.doc.querySelector('.slo-row[data-id="evil"] .slo-name a').textContent === EVIL);
  assert.ok(!/NaN|undefined|Infinity/.test(b.doc.querySelector('#slos').innerHTML), b.doc.querySelector('#slos').innerHTML.match(/.{40}(NaN|undefined|Infinity).{40}/));
  assert.strictEqual(b.doc.querySelector('.slo-row[data-id="zero"] .slo-bar').getAttribute('aria-valuenow'), '0');
  assert.deepStrictEqual(b.errors, []);
  b.dom.window.close();
  console.log('PASS hostile names are text and empty or flat data never makes NaN');
}

async function theChartBreaksAtAGapAndDrawsTheZeroLine() {
  //given
  const b = await boot();
  await open(b);
  const chart = (id) => b.doc.querySelector('.slo-row[data-id="' + id + '"] svg.slo-chart');
  //then
  assert.strictEqual(chart('mail-unknown').querySelectorAll('polyline').length, 2, 'a gap splits the line in two');
  assert.strictEqual(chart('shop-availability').querySelectorAll('polyline').length, 1);
  assert.ok(chart('orders-spent').querySelector('.slo-zero'), 'the zero line is drawn when the budget goes under it');
  const ys = [...chart('orders-spent').querySelector('polyline').getAttribute('points').split(' ')].map((p) => Number(p.split(',')[1]));
  assert.ok(ys.every((y) => y >= 0 && y <= 100) && ys[0] < ys[ys.length - 1], 'the budget falls: the line runs down the box');
  assert.match(chart('shop-availability').getAttribute('aria-label'), /^Error budget left over the last 30 days: from 100 % to 50 %$/);
  assert.strictEqual(chart('billing-off'), null, 'an SLO with no history has no chart');
  assert.ok(b.doc.querySelector('.slo-row[data-id="billing-off"] .slo-nochart'));
  b.dom.window.close();
  console.log('PASS the chart breaks at a gap and draws the zero line');
}

async function theChartAndBarUseThemeTokensOnlyInBothThemes() {
  //given
  const css = fs.readFileSync(TEMPLATE, 'utf8');
  const style = css.slice(css.indexOf('<style>'), css.indexOf('</style>'));
  const rules = [...style.matchAll(/([^{}]+)\{([^{}]*)\}/g)].map((m) => [m[1].trim(), m[2]]).filter(([s]) => /\.slo-/.test(s));
  //when
  const used = new Set();
  rules.forEach(([, body]) => (body.match(/var\(--[\w-]+/g) || []).forEach((v) => used.add(v.slice(4))));
  const literal = rules.filter(([, body]) => /#[0-9a-fA-F]{3,8}\b|rgba?\(/.test(body.replace(/color-mix\([^)]*\)/g, '')));
  const root = style.match(/:root\s*\{([\s\S]*?)\n\}/)[1], dark = style.match(/:root\[data-theme="dark"\]\s*\{([\s\S]*?)\n\}/)[1];
  const own = [...used].filter((t) => !['--v', '--c', '--cb'].includes(t));
  const missing = own.filter((t) => !new RegExp(t + ':').test(root));
  const unthemed = own.filter((t) => !new RegExp(t + ':').test(dark) && !/^--(font|ease|sp|set)-/.test(t));
  //then
  assert.ok(rules.length >= 8, 'the page has its own styles');
  assert.deepStrictEqual(literal.map(([s]) => s), [], 'no colour literal: every colour is a theme token');
  assert.deepStrictEqual(missing, [], 'every token is defined for the light theme');
  assert.deepStrictEqual(unthemed, [], 'and for the dark theme');
  console.log('PASS the SLO chart and bar use theme tokens only, defined for light and dark');
}

async function everyTextOfThePageIsTranslatedInTheFourLanguages() {
  const walk = (doc) => {
    const out = [];
    const root = doc.getElementById('panel-slos'), tw = doc.createTreeWalker(root, 4);
    while (tw.nextNode()) { const t = tw.currentNode.nodeValue.trim(); if (t) out.push(t); }
    root.querySelectorAll('[title],[aria-label],[placeholder]').forEach((e) => ['title', 'aria-label', 'placeholder'].forEach((a) => { if (e.getAttribute(a)) out.push(e.getAttribute(a)); }));
    return out;
  };
  const data = new Set(['Shop availability', 'shop', 'Checkout latency', 'checkout', 'Orders spent', 'orders', 'Search slow burn', 'search', 'Mail unknown', 'mail', 'Billing off', 'billing', 'Prometheus main answered HTTP 500',
    'Prometheus main is unreachable', 'main', 'east', 'Cart availability', 'SLO', 'SLOs', 'ID', 'x', '\u00b7', '\u2013', '%', '{window}', 'sum(increase(http_requests_total{code!~"5.."}[{window}]))', '5 min', '30 min']);
  const shape = (s) => s.replace(/\d+(?:[.,:]\d+)*/g, '{0}');
  const drive = async (lang) => {
    const b = await boot({admin: true, lang, hash: '#t=slos'});
    b.doc.querySelector('.slo-add').click();
    await wait(30);
    b.doc.querySelector('.slo-preview-btn').click();
    await wait(80);
    const got = walk(b.doc);
    b.dom.window.close();
    return got;
  };
  const english = await drive(undefined);
  const SAME = {fr: ['Service'], de: ['Name', 'Service', 'Alerts'], es: [], tr: ['Prometheus instance']};
  for (const lang of ['de', 'es', 'fr', 'tr']) {
    const got = await drive(lang);
    const left = english.filter((s, i) => got[i] === s && !data.has(s) && /[A-Za-z]{3}/.test(shape(s).replace(/\{0\}/g, '')) && !SAME[lang].includes(s));
    assert.deepStrictEqual([...new Set(left)], [], lang + ': every text has a translation');
    assert.strictEqual(got.length, english.length, lang + ' draws the same page');
  }
  console.log('PASS every text of the SLOs page and its form is translated in de, es, fr and tr');
}

(async () => {
  await theSlosRowSitsInTheFoldedMoreGroupAndLoadsForTheHealthMarkOnly();
  await aLinkToAnSloOpensItsPageAndRowAndMoreOpensForIt();
  await aBurningSloMarksItsRowAndTheFoldedMoreHeading();
  await oneRowPerSloSortedWorstFirstWhateverOrderTheServerSends();
  await aRowShowsAttainmentAgainstTargetTheBudgetBarAndTheBurnRates();
  await aBurningRowNamesItsCardAndAnOverspentBarIsFullAndSaysOverBudget();
  await anUnknownSloShowsNoNumbersAndNeverAHundredPercent();
  await theSummaryCountsWhatIsOnTrackBurningAndUnknown();
  await everyRowHasAHashLinkAndAPastedLinkMarksAndScrollsToItsRow();
  await aGuestGetsTheReasonAndNoNumbers();
  await aGuestMakesNoSloCallAtAll();
  await aNetworkFailureOnTheStartReadIsQuietAndLeavesNoHealthMark();
  await aBrokenServerSaysSoAndKeepsNoStaleRows();
  await aViewerGetsNoEditingAndOnlyAdminsSeeTheButtons();
  await anAdminAddsAnSloWithPreviewAndTheBodyIsPlainJson();
  await aRatioQueryReplacesTheGoodAndTotalFieldsInTheBody();
  await aRefusedSaveKeepsTheFormAndShowsTheReason();
  await aFailedPreviewSaysTheSloWouldBeUnknownAndSavesNothing();
  await editingKeepsTheIdAndDeleteAsksTwice();
  await losingAdminClosesTheFormAndReloadsTheReadRoute();
  await hostileTextIsRenderedAsTextAndEmptyDataNeverMakesNaN();
  await theChartBreaksAtAGapAndDrawsTheZeroLine();
  await theChartAndBarUseThemeTokensOnlyInBothThemes();
  await everyTextOfThePageIsTranslatedInTheFourLanguages();
})().catch((e) => { console.error(e); process.exit(1); });
