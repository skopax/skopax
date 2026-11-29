const pageHtml = require('./skopax-page');
const assert = require('assert');
const fs = require('fs');
const path = require('path');
const {JSDOM, VirtualConsole} = require('jsdom');

const TEMPLATE = process.argv[2];
const PHONE = '(max-width: 640px), (max-height: 500px) and (pointer: coarse)';
const FOLDS = 'skopax-sidebar-folds';
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const iso = (min) => new Date(Date.now() - min * 60000).toISOString();
const PACKS = ['de', 'es', 'fr', 'tr'];

function cards() {
  const card = (key, more) => Object.assign({key, sev: 'warn', status: 'open', svc: key.split('|')[1], label: 'ERROR lines', src: 'logs', sig: 'log', now: 1, firstSeen: iso(90), lastSeen: iso(1)}, more || {});
  return [card('log|checkout-service|ERROR|boom', {sev: 'crit', num: 153}), card('log|cart-service|WARN|z', {num: 141}), card('log|shop-web|ERROR|npe', {sev: 'high', num: 142})];
}

function state(list) {
  return {rev: 1, updatedAt: iso(0), sweptIso: iso(1), nextIso: new Date(Date.now() + 3e6).toISOString(), sources: {prom: 'ok'}, summary: {level: 'ok', headline: 'x', points: [], at: iso(1)},
    anomalies: list || [], services: [], history: [], logTop: [], routes: [], cloudflare: {checks: [], edge: [], certs: []}, pmm: [], deploys: []};
}

function pages(n) {
  return [{id: 'demo', name: 'Demo', icon: '/plugins/demo/icon.svg', tab: null, passes: [], instances: [], pages: Array.from({length: n}, (_, i) => ({tab: 'demo' + i, label: 'Demo ' + i, group: 'observe', icon: '/plugins/demo/icon.svg'}))}];
}

async function boot(opts) {
  opts = opts || {};
  const errors = [];
  const vc = new VirtualConsole();
  vc.on('jsdomError', (e) => errors.push(String(e.message || e).slice(0, 160)));
  const me = Object.assign({loginEnabled: true, user: 'alice@example.com', operator: true, admin: false, teams: [], tags: [], chat: true}, opts.me || {});
  const dom = new JSDOM(pageHtml(TEMPLATE, {view: opts.view || 'list'}).replace('/*__SKOPAX_DATA__*/', JSON.stringify(state(opts.cards))), {
    url: 'https://skopax.example.com/' + (opts.hash || '#t=anoms'), runScripts: 'dangerously', pretendToBeVisual: true, virtualConsole: vc,
    beforeParse(w) {
      w.localStorage.setItem('skopax-sidebar', 'full');
      Object.keys(opts.stored || {}).forEach((k) => w.localStorage.setItem(k, opts.stored[k]));
      w.scrollTo = () => {};
      w.Element.prototype.scrollIntoView = function () {};
      if (opts.before) opts.before(w);
      w.fetch = async (p) => {
        p = String(p);
        const ok = (b) => ({ok: true, status: 200, json: async () => JSON.parse(JSON.stringify(b)), text: async () => JSON.stringify(b)});
        if (p.startsWith('/api/me')) return ok(me);
        if (p.startsWith('/api/server')) return ok({plugins: opts.plugins || [], tz: 'UTC'});
        if (p.startsWith('/api/slos')) return ok({readOnly: true, at: iso(0), items: opts.slos || [], limits: {slos: 50}, choices: {window: [7, 30]}});
        if (p.startsWith('/api/tool-usage')) return ok(opts.tools || {days: 7, since: iso(7 * 1440), runs: 0, runsWithTools: 0, calls: 0, errors: 0, toolsUsed: 0, toolsDefined: 0, tools: []});
        if (p.startsWith('/api/activity')) return ok(opts.activity || []);
        if (p.startsWith('/api/deploys')) return ok([]);
        if (p.startsWith('/api/admin/settings')) return ok({items: [], rev: 1, refreshSeconds: 15});
        if (p.startsWith('/api/actions') || p.startsWith('/api/deploy-reports') || p.startsWith('/api/requests')) return ok([]);
        if (p.startsWith('/api/rev')) return ok({rev: 1});
        return {ok: false, status: 404, json: async () => ({}), text: async () => ''};
      };
    },
  });
  await wait(opts.wait || 350);
  return {dom, w: dom.window, doc: dom.window.document, errors, close() { dom.window.close(); }};
}

const grp = (doc, id) => doc.querySelector('#snav > .s-grp[data-grp="' + id + '"]');
const head = (doc) => grp(doc, 'plugins').querySelector('.g-btn');
const open = (doc) => head(doc).getAttribute('aria-expanded');
const shown = (w, doc, tab) => w.getComputedStyle(doc.getElementById('tab-' + tab)).display !== 'none';
const sum = (doc) => head(doc).querySelector('.g-sum').textContent;

function sheet() {
  const dom = new JSDOM(pageHtml(TEMPLATE).replace('/*__SKOPAX_DATA__*/', '{}'));
  const top = [...dom.window.document.querySelector('style').sheet.cssRules];
  dom.window.close();
  return top;
}
const flat = (list) => list.flatMap((r) => r.cssRules && !r.selectorText ? flat([...r.cssRules]) : r.selectorText ? [r] : []);
const phoneRules = (top) => top.filter((r) => r.media && r.media.mediaText === PHONE).flatMap((r) => [...r.cssRules]).filter((r) => r.selectorText);
const value = (rules, selector, prop) => rules.filter((r) => r.selectorText.split(',').map((s) => s.trim()).indexOf(selector) >= 0).map((r) => r.style.getPropertyValue(prop)).filter(Boolean).slice(-1)[0] || '';
const text = () => fs.readFileSync(TEMPLATE, 'utf8');
const rule = (src, sel) => { const m = new RegExp('(?:^|[}\\n])\\s*' + sel.replace(/[.*+?^${}()|[\]\\]/g, '\\$&') + ' \\{([^}]*)\\}').exec(src); return m ? m[1] : null; };
const px = (v) => Number(String(v).replace('px', ''));

async function pluginPagesGetOneFoldedGroupWhenThereAreMany() {
  //given
  const many = await boot({plugins: pages(6)});
  const few = await boot({plugins: pages(3)});

  //when
  const ids = [...many.doc.querySelectorAll('#snav > .s-grp')].map((g) => g.dataset.grp);
  const inObserve = [...many.doc.querySelectorAll('#snav > .s-grp[data-grp="observe"] a.tab')].some((a) => /^tab-demo/.test(a.id));
  const rows = [...grp(many.doc, 'plugins').querySelectorAll('a.tab')].map((a) => a.id);

  //then
  assert.deepStrictEqual(ids, ['main', 'observe', 'activity', 'connect', 'plugins', 'more'], 'one group of its own, before More');
  assert.strictEqual(head(many.doc).querySelector('.g-t').textContent, 'Plug-ins');
  assert.ok(!inObserve, 'no plug-in row sits in Observe any more');
  assert.deepStrictEqual(rows, ['tab-demo0', 'tab-demo1', 'tab-demo2', 'tab-demo3', 'tab-demo4', 'tab-demo5']);
  assert.deepStrictEqual([open(many.doc), shown(many.w, many.doc, 'demo0'), sum(many.doc)], ['false', false, '6'], 'more than four pages start folded and the header counts them');
  assert.deepStrictEqual([open(few.doc), shown(few.w, few.doc, 'demo0')], ['true', true], 'four or fewer start open');
  assert.deepStrictEqual(many.errors.concat(few.errors), []);
  many.close(); few.close();
  return 'plug-in pages live in their own Plug-ins group, folded by default above four pages';
}

async function theFoldedStateIsRememberedInThisBrowser() {
  //given
  const t = await boot({plugins: pages(6)});

  //when
  head(t.doc).click();
  await wait(30);
  const unfolded = [open(t.doc), shown(t.w, t.doc, 'demo3')];
  const stored = t.w.localStorage.getItem(FOLDS);
  const again = await boot({plugins: pages(6), stored: {[FOLDS]: stored}});
  const remembered = [open(again.doc), shown(again.w, again.doc, 'demo3')];
  head(again.doc).click();
  await wait(30);
  const refolded = JSON.parse(again.w.localStorage.getItem(FOLDS));
  const third = await boot({plugins: pages(6), stored: {[FOLDS]: JSON.stringify(refolded)}});
  const blocked = await boot({plugins: pages(6), before: (w) => { Object.defineProperty(w, 'localStorage', {get() { throw new Error('blocked'); }}); }});

  //then
  assert.deepStrictEqual(unfolded, ['true', true]);
  assert.deepStrictEqual(JSON.parse(stored), {plugins: 'open'});
  assert.deepStrictEqual(remembered, ['true', true], 'an open group stays open after a reload');
  assert.deepStrictEqual(refolded, {plugins: 'folded'});
  assert.strictEqual(open(third.doc), 'false', 'and a folded one stays folded');
  assert.strictEqual(open(blocked.doc), 'false', 'blocked storage falls back to the default');
  assert.deepStrictEqual(t.errors.concat(again.errors, third.errors), []);
  [t, again, third, blocked].forEach((x) => x.close());
  return 'the Plug-ins fold is remembered per browser and survives blocked storage';
}

async function anActivePluginPageUnfoldsItsGroupAndAlertsShowInTheHeader() {
  //given
  const folded = JSON.stringify({plugins: 'folded'});
  const t = await boot({plugins: pages(6), stored: {[FOLDS]: folded}, hash: '#t=demo2'});
  await wait(120);
  const click = async (el) => { el.click(); await wait(50); };

  //when
  const onIt = [open(t.doc), shown(t.w, t.doc, 'demo2'), shown(t.w, t.doc, 'demo4'), t.w.localStorage.getItem(FOLDS)];
  await click(t.doc.getElementById('tab-anoms'));
  const away = open(t.doc);
  await click(t.doc.getElementById('tab-demo2'));
  const back = open(t.doc);
  await click(head(t.doc));
  const foldedActive = [open(t.doc), sum(t.doc), shown(t.w, t.doc, 'demo2'), shown(t.w, t.doc, 'demo4')];
  t.doc.getElementById('count-demo4').textContent = '3';
  await wait(80);
  const alert = [open(t.doc), sum(t.doc), shown(t.w, t.doc, 'demo4')];
  await click(t.doc.getElementById('tab-anoms'));
  const left = [open(t.doc), sum(t.doc)];

  //then
  assert.deepStrictEqual(onIt, ['true', true, true, folded], 'opening a plug-in page unfolds its group without changing the saved choice');
  assert.strictEqual(away, 'false', 'leaving it folds the group back');
  assert.strictEqual(back, 'true');
  assert.deepStrictEqual(foldedActive, ['false', '1', true, false], 'folded by hand, the active page stays visible and is the one counted');
  assert.deepStrictEqual(alert, ['false', '2', false], 'a plug-in page with an alert count is counted in the folded header too');
  assert.deepStrictEqual(left, ['false', '1'], 'a fold chosen by hand stays, and only the alert is counted once the page is left');
  assert.deepStrictEqual(t.errors, []);
  t.close();
  return 'an active plug-in page unfolds its group, and active or alerting pages show in the folded header count';
}

async function moreOpensForTheSloPageAndFoldsBack() {
  //given
  const t = await boot({hash: '#t=slos'});
  const review = await boot({hash: '#t=review'});
  const more = (x) => x.doc.getElementById('side-more-list').classList.contains('folded');

  //when
  const onSlos = [more(t), t.w.localStorage.getItem(FOLDS)];
  t.doc.getElementById('tab-anoms').click();
  await wait(50);
  const left = more(t);

  //then
  assert.deepStrictEqual(onSlos, [false, null], 'the SLOs row is never alone under a folded More, and nothing is saved');
  assert.strictEqual(left, true, 'More folds back when you leave');
  assert.strictEqual(more(review), true, 'Review and Docs keep the older rule: More stays folded, the row stays visible');
  assert.deepStrictEqual(t.errors.concat(review.errors), []);
  t.close(); review.close();
  return 'More opens for the SLOs page and folds back, so that row never hangs under a folded header';
}

async function theGroupGoesWhenThePagesGo() {
  //given
  const t = await boot({plugins: pages(2)});

  //when
  t.w.setPlugins([]);
  await wait(30);

  //then
  assert.strictEqual(grp(t.doc, 'plugins'), null);
  assert.deepStrictEqual(t.errors, []);
  t.close();
  return 'the Plug-ins group disappears with its last page';
}

async function skipToContentIsTheFirstStopAndMovesFocus() {
  //given
  const t = await boot();
  const focusable = [...t.doc.querySelectorAll('a[href], button, input, select, textarea, [tabindex]')].filter((e) => !e.hidden && e.getAttribute('tabindex') !== '-1');
  const link = t.doc.getElementById('skip-link');
  const target = t.doc.getElementById('main-content');
  const before = t.w.location.hash;

  //when
  link.focus();
  link.click();

  //then
  assert.strictEqual(focusable[0], link, 'the first focusable element in the page');
  assert.strictEqual(link.textContent, 'Skip to content');
  assert.strictEqual(t.doc.activeElement, target, 'focus moves to the main content');
  assert.strictEqual(t.w.location.hash, before, 'the address is left alone');
  assert.strictEqual(target.getAttribute('tabindex'), '-1');
  const css = text();
  assert.ok(/\.skip \{[^}]*transform: translateY\(-120%\)/.test(css) && /\.skip:focus[^{]*\{[^}]*transform: none/.test(css), 'hidden until it has focus');
  assert.deepStrictEqual(t.errors, []);
  t.close();
  return 'a Skip to content link is the first stop, shows on focus and moves focus to the content without touching the address';
}

async function theSidebarShowsRealCountsFromTheFirstLoad() {
  //given
  const slos = [{id: 'a', name: 'A', service: 'a', target: 99.9, window: 30, enabled: true, status: 'ok', state: 'ok', budgetLeft: 0.5, attainment: 99.95, burns: {}, points: []}, {id: 'b', name: 'B', service: 'b', target: 99.9, window: 30, enabled: true, status: 'crit', state: 'ok', budgetLeft: -1, attainment: 90, burns: {}, points: []}];

  //when
  const quiet = await boot();
  const loaded = await boot({slos});
  const dash = (t) => [...t.doc.querySelectorAll('#side .count')].filter((c) => c.textContent === '\u2013').map((c) => c.id);
  const count = (t, id) => t.doc.getElementById('count-' + id).textContent;

  //then
  assert.deepStrictEqual(dash(quiet), [], 'no dash placeholder before a page is visited');
  assert.deepStrictEqual(['review', 'tools', 'svcs'].map((id) => count(quiet, id)), ['', '', ''], 'a count that needs a fetch shows nothing');
  assert.strictEqual(count(loaded, 'slos'), '1/2', 'the SLO count is real without opening SLOs');
  assert.deepStrictEqual(dash(loaded), []);
  assert.deepStrictEqual(quiet.errors.concat(loaded.errors), []);
  quiet.close(); loaded.close();
  return 'sidebar counts show their real value from the first load and never a dash placeholder';
}

async function tableCuesFollowTheBoxesThroughAResizeObserver() {
  //given
  const seen = {observed: [], dropped: []};
  let observer = null;
  const t = await boot({hash: '#t=tools', before: (w) => {
    w.ResizeObserver = class { constructor(f) { this.f = f; observer = this; } observe(e) { seen.observed.push(e); } unobserve(e) { seen.dropped.push(e); } disconnect() {} };
  }});
  const box = t.doc.querySelector('#tools .box') || t.doc.querySelector('.box');
  Object.defineProperty(box, 'scrollWidth', {configurable: true, value: 1200});
  Object.defineProperty(box, 'clientWidth', {configurable: true, value: 600});

  //when
  await wait(60);
  const watched = seen.observed.indexOf(box) >= 0;
  observer.f([{target: box}]);
  const cues = [box.classList.contains('sc-l'), box.classList.contains('sc-r')];
  Object.defineProperty(box, 'clientWidth', {configurable: true, value: 1200});
  observer.f([{target: box}]);
  const fits = [box.classList.contains('sc-l'), box.classList.contains('sc-r')];
  const gone = t.doc.createElement('div');
  gone.className = 'box';
  t.doc.body.appendChild(gone);
  await wait(80);
  const added = seen.observed.indexOf(gone) >= 0;
  gone.remove();
  t.doc.body.appendChild(t.doc.createElement('i'));
  await wait(80);

  //then
  assert.ok(watched, 'every scrolling box is observed');
  assert.deepStrictEqual(cues, [false, true], 'a resize of the box, like the rail toggling, refreshes its fade');
  assert.deepStrictEqual(fits, [false, false]);
  assert.ok(added && seen.dropped.indexOf(gone) >= 0, 'a box that is gone is no longer observed');
  assert.deepStrictEqual(t.errors, []);
  t.close();

  //given
  const plain = await boot({hash: '#t=tools'});
  const b = plain.doc.querySelector('.box');
  Object.defineProperty(b, 'scrollWidth', {configurable: true, value: 1200});
  Object.defineProperty(b, 'clientWidth', {configurable: true, value: 600});

  //when
  plain.w.dispatchEvent(new plain.w.Event('resize'));
  await wait(80);

  //then
  assert.deepStrictEqual([b.classList.contains('sc-l'), b.classList.contains('sc-r')], [false, true], 'without a ResizeObserver the window resize still refreshes the fade');
  plain.close();
  return 'table fades follow each box through a ResizeObserver, drop removed boxes, and fall back to the window resize';
}

async function thePhoneFiltersSheetOpensClosesAndApplies() {
  //given
  const t = await boot({cards: cards(), view: 'list'});
  const doc = t.doc, w = t.w;
  const btn = doc.getElementById('fb-sheet-btn'), wrap = doc.getElementById('board-filters'), sheetEl = doc.getElementById('fb-sheet');
  const keys = () => [...doc.querySelectorAll('#anoms article.inc')].map((c) => c.dataset.key).sort();
  const all = keys();
  doc.head.insertAdjacentHTML('beforeend', '<style>.fb-sheet-h { display: flex; } .fb-sheet-btn { display: inline-flex; }</style>');

  //when
  btn.click();
  const opened = [wrap.classList.contains('fs-open'), btn.getAttribute('aria-expanded'), sheetEl.getAttribute('role'), sheetEl.getAttribute('aria-modal'), doc.activeElement === doc.getElementById('fb-sheet-close')];
  doc.querySelector('#bf-lists .fb-w[data-g="sev"] .fb-b').click();
  doc.querySelector('#bf-lists .fb-w[data-g="sev"] .fb-i[data-type="sev:crit"]').click();
  await wait(60);
  const applied = keys();
  const badge = [doc.getElementById('fb-sheet-n').textContent, doc.getElementById('fb-sheet-n').hidden];
  doc.getElementById('fb-sheet-close').click();
  const closed = [wrap.classList.contains('fs-open'), btn.getAttribute('aria-expanded'), sheetEl.getAttribute('role'), doc.activeElement === btn, keys().length];
  btn.click();
  const sevBtn = doc.querySelector('#bf-lists .fb-w[data-g="sev"] .fb-b');
  sevBtn.click();
  const esc = () => sevBtn.dispatchEvent(new w.KeyboardEvent('keydown', {key: 'Escape', bubbles: true, cancelable: true}));
  esc();
  const afterFirst = wrap.classList.contains('fs-open');
  esc();
  const afterSecond = wrap.classList.contains('fs-open');
  btn.click();
  doc.getElementById('fb-scrim').click();
  const scrim = wrap.classList.contains('fs-open');
  btn.click();
  doc.getElementById('fb-clear-all').click();
  await wait(60);
  const cleared = [keys().length, doc.getElementById('fb-sheet-n').hidden];

  //then
  assert.strictEqual(all.length, 3);
  assert.deepStrictEqual(opened, [true, 'true', 'dialog', 'true', true], 'it opens as a modal dialog and focus goes inside');
  assert.deepStrictEqual(applied, ['log|checkout-service|ERROR|boom'], 'a filter picked inside the sheet applies to the cards');
  assert.deepStrictEqual(badge, ['1', false], 'the button counts the active filters');
  assert.deepStrictEqual(closed, [false, 'false', 'group', true, 1], 'Close shuts it, hands focus back and keeps the filter');
  assert.deepStrictEqual([afterFirst, afterSecond], [true, false], 'Escape closes an open list first, then the sheet');
  assert.strictEqual(scrim, false, 'a tap outside closes it');
  assert.deepStrictEqual(cleared, [3, true], 'Clear all inside the sheet resets the filters and the count');
  assert.deepStrictEqual(t.errors, []);
  t.close();
  return 'the phone Filters sheet opens as a dialog, applies a filter, counts it, and closes from Close, Escape and a tap outside';
}

async function theFiltersSheetKeepsFocusInsideAndHandsItBackOnEveryPath() {
  //given
  const phone = {on: true, fns: []};
  const t = await boot({cards: cards(), view: 'list', before: (w) => {
    w.matchMedia = (q) => ({get matches() { return q === PHONE ? phone.on : false; }, media: q, addEventListener(type, f) { if (q === PHONE) phone.fns.push(f); }, removeEventListener() {}, addListener() {}, removeListener() {}});
  }});
  const doc = t.doc, w = t.w;
  doc.head.insertAdjacentHTML('beforeend', '<style>.fb-sheet-h { display: flex; } .fb-sheet-btn { display: inline-flex; }</style>');
  const btn = doc.getElementById('fb-sheet-btn'), wrap = doc.getElementById('board-filters');
  const key = (el, k, shift) => { const e = new w.KeyboardEvent('keydown', {key: k, shiftKey: !!shift, bubbles: true, cancelable: true}); el.dispatchEvent(e); return e; };
  const landing = [];
  let reached = 0;
  doc.addEventListener('keydown', () => { reached++; });

  //when
  btn.click();
  doc.getElementById('fb-sheet-close').click();
  landing.push(doc.activeElement === btn);
  btn.click();
  doc.activeElement.blur();
  doc.getElementById('fb-scrim').click();
  landing.push(doc.activeElement === btn);
  btn.click();
  const stops = [...doc.querySelectorAll('#fb-sheet button')].filter((b) => !b.hidden && !b.closest('[hidden]') && b.getAttribute('tabindex') !== '-1');
  stops[stops.length - 1].focus();
  const forward = key(stops[stops.length - 1], 'Tab');
  const wrapped = doc.activeElement === stops[0];
  const back = key(stops[0], 'Tab', true);
  const wrappedBack = doc.activeElement === stops[stops.length - 1];
  btn.focus();
  key(btn, 'Tab');
  const pulled = doc.activeElement === stops[0];
  reached = 0;
  const esc = key(stops[0], 'Escape');
  landing.push(doc.activeElement === btn);
  const escSeen = reached;
  const escClosed = !wrap.classList.contains('fs-open');
  const idle = key(doc.body, 'Escape');
  btn.click();
  phone.on = false;
  phone.fns.forEach((f) => f());
  const widened = [wrap.classList.contains('fs-open'), doc.getElementById('fb-sheet').getAttribute('role')];
  const free = key(doc.body, 'Escape');

  //then
  assert.deepStrictEqual(landing, [true, true, true], 'Close, a tap on the scrim and Escape all hand focus back to the Filters button');
  assert.ok(forward.defaultPrevented && wrapped && back.defaultPrevented && wrappedBack, 'Tab cycles inside the sheet in both directions');
  assert.ok(pulled, 'focus that strays outside is pulled back in');
  assert.strictEqual(doc.getElementById('fb-sheet').getAttribute('aria-modal'), null, 'aria-modal is off once it is closed');
  assert.ok(esc.defaultPrevented && escClosed && escSeen === 0, 'Escape that closes the sheet goes no further, so the palette never sees it');
  assert.ok(!idle.defaultPrevented, 'an Escape with the sheet shut is left alone');
  assert.deepStrictEqual(widened, [false, 'group'], 'widening past the phone breakpoint closes the sheet');
  assert.ok(!free.defaultPrevented, 'so Escape is not intercepted on a desktop');
  assert.deepStrictEqual(t.errors, []);
  t.close();
  return 'the Filters sheet traps Tab, returns focus on every way out, closes when the window widens and swallows only the Escape it used';
}

async function aFoldedHeaderTellsAnAlertFromATotal() {
  //given
  const t = await boot({plugins: pages(6)});
  const cls = () => head(t.doc).querySelector('.g-sum').className;

  //when
  const total = [sum(t.doc), cls()];
  t.doc.getElementById('count-demo4').textContent = '3';
  await wait(60);
  const alert = [sum(t.doc), cls()];
  t.doc.getElementById('count-demo4').textContent = '';
  await wait(60);
  const calls = [];
  const real = t.w.sideMarkFolds;
  t.w.sideMarkFolds = function () { calls.push(1); return real.apply(this, arguments); };
  for (let i = 0; i < 5; i++) t.doc.getElementById('count-demo' + i).textContent = String(i + 1);
  await wait(60);
  const more = t.doc.getElementById('side-more').querySelector('.g-sum').className;

  //then
  assert.deepStrictEqual(total, ['6', 'g-sum'], 'nothing to flag: a plain muted total, no dot');
  assert.deepStrictEqual(alert, ['1', 'g-sum hot k-info'], 'an alert is a count with a dot and a colour');
  assert.strictEqual(calls.length, 1, 'a burst of changes across rows marks the headings once');
  assert.strictEqual(more, 'g-sum', 'More follows the same rule');
  assert.ok(/\.g-sum:not\(\.hot\) \{ background: transparent;/.test(text()), 'and the total is drawn differently from an alert');
  assert.deepStrictEqual(t.errors, []);
  t.close();
  return 'a folded header shows a plain muted total when nothing is flagged, and a dotted coloured count only for alerts, redrawn once per burst';
}

async function theGroupFoldsWhenItGrowsPastFourUnlessChosen() {
  //given
  const t = await boot({plugins: pages(3)});
  const chosen = await boot({plugins: pages(3), stored: {[FOLDS]: JSON.stringify({plugins: 'open'})}});

  //when
  const before = open(t.doc);
  t.w.setPlugins(pages(6));
  chosen.w.setPlugins(pages(6));
  await wait(40);
  const after = [open(t.doc), open(chosen.doc)];
  t.w.setPlugins(pages(3));
  t.w.setPlugins(pages(7));
  await wait(40);

  //then
  assert.strictEqual(before, 'true');
  assert.deepStrictEqual(after, ['false', 'true'], 'growth applies the folded default, a saved choice wins');
  assert.deepStrictEqual(t.errors.concat(chosen.errors), []);
  t.close(); chosen.close();
  return 'a Plug-ins group that grows past four pages takes the folded default unless a state was chosen';
}

async function theCosmeticLoginPagesUseThePrimaryColourToo() {
  //given
  const web = path.dirname(TEMPLATE);
  const files = [fs.readFileSync(path.join(web, 'setup.html'), 'utf8'), fs.readFileSync(path.join(web, '..', 'app.py'), 'utf8').split('PAGE_STYLE = (')[1].split('\n)\n')[0]];
  const gaps = text();

  //then
  files.forEach((f) => {
    assert.ok(!/#1d58d4|#3a6fe0|#79a6ff/i.test(f), 'no old blue');
    assert.ok(/background:#0a5f7d/.test(f) && /background:#3cc8f0/.test(f), 'the primary colour in both themes');
  });
  assert.ok(/\.layout \{ --stack: 8px; \}/.test(gaps) && /\.layout \{ row-gap: var\(--stack, 16px\); \}/.test(gaps) && /html\[data-density="compact"\] \.layout \{ --stack: 10px; \}/.test(gaps), 'phone and compact spacing keep applying with .main as display: contents');
  return 'setup and the inline fallback use the primary colour, and the stack gap follows phone and compact density';
}

async function theActivityRailKnowsWhenItIsEmpty() {
  //given
  const empty = await boot();
  const busy = await boot({activity: [{id: 'a1', t: iso(2), who: 'pod', kind: 'run', text: 'looked at checkout'}]});

  //then
  assert.ok(empty.doc.getElementById('live').classList.contains('is-empty'));
  assert.ok(!busy.doc.getElementById('live').classList.contains('is-empty'));
  const css = text();
  assert.ok(/@container content \(max-width: 900px\) \{[^@]*\.live\.is-empty \{ display: none; \}/.test(css), 'an empty rail is hidden once the page is one column');
  assert.ok(/\.end-attr \{ order: 100; \}/.test(css) && /\.live \{ order: 99; \}/.test(css), 'the version line is the last thing on the page');
  empty.close(); busy.close();
  return 'an empty Activity rail is flagged and hidden on a single column, and the version line closes the page';
}

async function onePageHeaderPatternAcrossThePages() {
  //given
  const admin = {admin: true, userRole: 'admin', operator: true};
  const t = await boot({hash: '#t=reqs', me: admin});
  const css = text();

  //when
  const add = ['#req-ask'].map((s) => t.doc.querySelector(s));
  const crumb = rule(css, '.crumb');
  const page = rule(css, '.page-add');

  //then
  assert.ok(add.every((b) => b && b.classList.contains('page-add')), 'Ask AI is a page-add button');
  assert.ok(/flex: 0 0 clamp\(7rem, 16vw, 15rem\)/.test(crumb) && /width: clamp\(7rem, 16vw, 15rem\)/.test(crumb), 'the title slot has one fixed width, so the search box never shifts');
  assert.ok(/min-height: 34px/.test(page) && /padding: 6px 14px/.test(page) && /font-size: 0.86rem/.test(page), 'one size for every primary Add');
  assert.ok(/@container content \(min-width: 901px\) \{ \.layout\.no-live \{ padding-inline-end: calc\(var\(--live-tab, 30px\) \+ var\(--live-gap, 20px\)\); \} \}/.test(css), 'pages without the rail keep its width free, so the content edge is the same everywhere');
  assert.ok(/\.live\.is-closed \{ width: var\(--live-tab, 30px\); \}/.test(css));
  assert.ok(/\.mcp-info \{[^}]*font-size: 0\.875rem/.test(css) && !/\.mcp-info \.mcp-lead \{[^}]*font-size/.test(css), 'Connect MCP body text is 14 px');
  assert.ok(t.doc.querySelector('#panel-hist > .toolbar > .panel-note').textContent.length > 20, 'Events has an intro');
  t.close();

  return 'every work page uses one header pattern: fixed title slot, one Add size, one content edge, 14 px Connect MCP, an Events intro';
}

async function sloAddButtonLivesInTheHeader() {
  //given
  const src = fs.readFileSync(path.join(path.dirname(TEMPLATE), 'static', 'slo.js'), 'utf8');

  //then
  assert.ok(/\(document\.querySelector\('#panel-slos \.slos-head'\) \|\| top\)\.appendChild\(add\)/.test(src), 'the button goes to the header row');
  assert.ok(/'btn page-add slo-add/.test(src));
  const int = fs.readFileSync(path.join(path.dirname(TEMPLATE), 'static', 'integrations.js'), 'utf8');
  assert.ok(/'btn page-add int-add-btn'/.test(int) && /'btn sec page-add int-add-mcp'/.test(int));
  assert.ok(/else acts\.appendChild\(picker\)/.test(int) && /intActsOrder\(acts, picker\)/.test(int) && /m\.matches\) acts\.insertBefore\(picker, acts\.firstChild\)/.test(int) && /addEventListener\('change'/.test(int) && int.indexOf('head.appendChild(acts)') > 0, 'the primary Add integration is the last, rightmost item of the header actions, and the first on a phone so it never scrolls out of sight');
  return 'the primary Add buttons of SLOs and Integrations sit in the header row, rightmost';
}

async function phoneTargetsAreAtLeast44Px() {
  //given
  const top = sheet(), phone = phoneRules(top), css = text();

  //when
  const size = (sel) => [px(value(phone, sel, 'width')), px(value(phone, sel, 'height'))];
  const hit = value(phone, '.int-switch::before', 'inset').split(' ').map(px);

  //then
  assert.deepStrictEqual(size('.top .run-pill'), [44, 44], 'the run pill is a 44 px button');
  assert.deepStrictEqual(size('.top #inv-btn'), [44, 44], 'the Investigator button is 44 px');
  assert.deepStrictEqual(size('.ibtn'), [44, 44], 'and so are the bell and the theme button');
  assert.strictEqual(px(value(phone, '.sg-pill', 'min-height')), 44, 'the status chip is 44 px tall');
  assert.ok(17 - 2 * hit[0] >= 44 && 30 - 2 * hit[1] >= 44, 'the integration switch keeps its look and gets a 44 px hit area: ' + hit);
  assert.ok(px(value(phone, '.top-bell .b-num', 'top')) >= 0 && px(value(phone, '.top-bell .b-num', 'right')) >= 0, 'the bell badge sits inside its button, not clipped');
  const one = ['border-radius', 'box-sizing'].map((p) => [value(phone, '.top .run-pill', p), value(phone, '.top #inv-btn', p)]);
  assert.ok(one.every((pair) => pair[0] === pair[1] && pair[0]), 'the run pill and Investigator button share one shape');
  assert.strictEqual(value(phone, '.top #inv-btn', 'background-color'), 'transparent');
  assert.strictEqual(value(phone, '.top .run-pill', 'background-color'), 'transparent');
  assert.ok(/@container content \(max-width: 480px\) \{ \.cstrip \{ grid-template-columns: repeat\(2, minmax\(0, 1fr\)\);/.test(css), 'Costs and Tools tiles are 2-up');
  assert.ok(/\.int-h-acts \{ display: flex; flex: 1 1 100%; gap: 8px; overflow-x: auto;/.test(css.slice(css.indexOf(PHONE))) && /\.int-chips \{ flex-wrap: nowrap; overflow-x: auto;/.test(css.slice(css.indexOf(PHONE))), 'Integrations header buttons and chips each scroll on one row');
  assert.ok(value(phone, '.board-tabs', 'margin-inline') === '-16px', 'the status chips scroll edge to edge instead of being cut');
  assert.ok(value(phone, '.bf.fs-open > .fb-sheet', 'position') === 'fixed' && value(phone, '.fb-sheet-btn', 'display') === 'inline-flex' && value(phone, '.fb-sheet', 'display') === 'none', 'the Filters button and sheet exist on a phone only');
  return 'phone targets are 44 px, the top bar shares one icon-button shape, tiles are 2-up and chip rows scroll';
}

async function theLoginButtonUsesThePrimaryColourAndEditNameUsesAPencil() {
  //given
  const login = fs.readFileSync(path.join(path.dirname(TEMPLATE), 'login.html'), 'utf8');
  const t = await boot({me: {user: 'alice@example.com', name: 'Alice', canEditName: true, userRole: 'viewer'}});
  const pencil = 'M17 3a2.828 2.828 0 1 1 4 4L7.5 20.5 2 22l1.5-5.5L17 3z';

  //when
  const icon = t.doc.querySelector('#um-name svg path').getAttribute('d');

  //then
  assert.ok(!/#1d58d4|#3a6fe0|#79a6ff/i.test(login), 'no blue left on the login page');
  assert.ok(/button\{[^}]*background:#0a5f7d/.test(login) && /button\{[^}]*background:#3cc8f0/.test(login), 'the app primary colour in both themes');
  assert.strictEqual(icon, pencil, 'Edit name has a pencil');
  t.close();
  return 'the login button uses the primary colour and Edit name has a pencil';
}

async function theNewStringsAreInEveryPack() {
  //given
  const keys = ['Skip to content', 'Plug-ins', 'Every time a card started firing, escalated, came back or stopped firing, newest first.'];
  const root = path.join(path.dirname(TEMPLATE), '..', 'locale');

  //when
  const packs = PACKS.map((l) => JSON.parse(fs.readFileSync(path.join(root, l, 'page.json'), 'utf8')).page);

  //then
  packs.forEach((p, i) => keys.forEach((k) => assert.ok(typeof p[k] === 'string' && p[k] && (p[k] !== k || (k === 'Plug-ins' && PACKS[i] !== 'tr')), PACKS[i] + ' translates ' + k)));
  return 'Skip to content, Plug-ins and the Events intro read in de, es, fr and tr';
}

(async () => {
  const checks = [pluginPagesGetOneFoldedGroupWhenThereAreMany, theFoldedStateIsRememberedInThisBrowser, anActivePluginPageUnfoldsItsGroupAndAlertsShowInTheHeader, theGroupGoesWhenThePagesGo, moreOpensForTheSloPageAndFoldsBack,
    skipToContentIsTheFirstStopAndMovesFocus, theSidebarShowsRealCountsFromTheFirstLoad, tableCuesFollowTheBoxesThroughAResizeObserver, thePhoneFiltersSheetOpensClosesAndApplies, theFiltersSheetKeepsFocusInsideAndHandsItBackOnEveryPath, aFoldedHeaderTellsAnAlertFromATotal, theGroupFoldsWhenItGrowsPastFourUnlessChosen, theCosmeticLoginPagesUseThePrimaryColourToo, theActivityRailKnowsWhenItIsEmpty,
    onePageHeaderPatternAcrossThePages, sloAddButtonLivesInTheHeader, phoneTargetsAreAtLeast44Px, theLoginButtonUsesThePrimaryColourAndEditNameUsesAPencil, theNewStringsAreInEveryPack];
  for (const check of checks) console.log('PASS ' + await check());
})().catch((e) => { console.error('FAIL', e.message); console.error(e); process.exit(1); });
