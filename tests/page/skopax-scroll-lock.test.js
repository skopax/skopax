const pageHtml = require('./skopax-page');
const assert = require('assert');
const fs = require('fs');
const {JSDOM, VirtualConsole} = require('jsdom');

const TEMPLATE = process.argv[2];
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const iso = (min) => new Date(Date.now() - min * 60000).toISOString();
const KEY = 'log|checkout-service|ERROR|boom';

async function boot(width) {
  const errors = [], scrolled = [];
  const vc = new VirtualConsole();
  vc.on('jsdomError', (e) => errors.push(String(e.message || e)));
  const card = {key: KEY, sev: 'warn', status: 'open', svc: 'checkout-service', label: 'ERROR lines', src: 'logs', sig: 'log', now: 1, firstSeen: iso(30), lastSeen: iso(1), ns: 'shop'};
  const state = {rev: 1, updatedAt: iso(0), sweptIso: iso(1), nextIso: new Date(Date.now() + 59 * 60000).toISOString(), sources: {prom: 'ok'}, summary: {level: 'warn', headline: 'x', points: [], at: iso(1)},
    anomalies: [card], services: [], history: [], logTop: [], routes: [], cloudflare: {checks: [], edge: [], certs: []}, pmm: [], deploys: []};
  const html = pageHtml(TEMPLATE, {view: 'board'}).replace('/*__SKOPAX_DATA__*/', JSON.stringify(state));
  const view = {y: 0, width};
  const dom = new JSDOM(html, {
    url: 'https://skopax.example.com/#t=anoms', runScripts: 'dangerously', pretendToBeVisual: true, virtualConsole: vc,
    beforeParse(w) {
      w.scrollTo = (x, y) => { scrolled.push(y); view.y = y; };
      Object.defineProperty(w, 'pageYOffset', {get: () => view.y});
      w.Element.prototype.scrollIntoView = function () {};
      w.matchMedia = (q) => ({get matches() { const m = /max-width: (\d+)px/.exec(q); return !!m && view.width <= Number(m[1]); }, media: q, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {}});
      w.fetch = async (path) => {
        const p = String(path);
        const ok = (body) => ({ok: true, status: 200, json: async () => JSON.parse(JSON.stringify(body)), text: async () => JSON.stringify(body)});
        if (p.startsWith('/api/me')) return ok({loginEnabled: true, user: 'nina.white@example.com', operator: true, teams: [], tags: []});
        if (p.startsWith('/api/actions') || p.startsWith('/api/deploy-reports') || p.startsWith('/api/requests')) return ok([]);
        if (p.startsWith('/api/rev')) return ok({rev: 1});
        return {ok: false, status: 404, json: async () => ({})};
      };
    },
  });
  await wait(500);
  return {w: dom.window, doc: dom.window.document, errors, scrolled, view};
}

const css = () => fs.readFileSync(TEMPLATE, 'utf8');
const locked = (doc) => doc.body.style.position === 'fixed';

async function everyScrollingPanelStopsTheWheelAtItsEdges() {
  //given
  const text = css();

  //then
  ['.cd-panel', '.int-panel', '.modal-wrap', '.modal .json-body', '.json-view', '.pal-list', '.fb-menu'].forEach((sel) => {
    const lines = text.split('\n').filter((l) => /overscroll-behavior: contain;/.test(l) && l.split('{')[0].split(',').map((x) => x.trim()).indexOf(sel) >= 0);
    assert.ok(lines.length, sel + ' has overscroll-behavior: contain');
  });
  assert.ok(/\.int-pop-body \{[^}]*overscroll-behavior: contain;/.test(text) && /\.fb-sheet-b \{[^}]*overscroll-behavior: contain;/.test(text), 'the catalog and the phone Filters sheet keep theirs');
  return 'every scrolling drawer, panel, sheet and dialog has overscroll-behavior: contain';
}

async function theDrawerLocksThePageOnAPhoneAndGivesTheSamePositionBack() {
  //given
  const t = await boot(390);
  t.view.y = 420;
  const tile = t.doc.querySelector('#anoms .tile .tile-open');

  //when
  tile.click();
  await wait(80);
  const open = [locked(t.doc), t.doc.body.style.top];
  t.doc.querySelector('.card-drawer .cd-close').click();
  await wait(80);

  //then
  assert.deepStrictEqual(open, [true, '-420px'], 'the page is held where it was while the drawer is open');
  assert.ok(!locked(t.doc) && t.doc.body.style.top === '', 'and free again after it closes');
  assert.strictEqual(t.scrolled[t.scrolled.length - 1], 420, 'at the same scroll position');
  assert.deepStrictEqual(t.errors, []);
  t.w.close();
  return 'on a phone the drawer locks the page and the close gives back the same scroll position';
}

async function onADesktopTheDrawerLeavesTheBoardScrollable() {
  //given
  const t = await boot(1440);

  //when
  t.doc.querySelector('#anoms .tile .tile-open').click();
  await wait(80);

  //then
  assert.ok(t.doc.querySelector('.card-drawer'), 'the drawer is open');
  assert.ok(!locked(t.doc), 'the page is not locked beside the Board');
  assert.deepStrictEqual(t.errors, []);
  t.w.close();
  return 'on a desktop the drawer only stops the chaining and leaves the Board scrollable';
}

async function closingOneOfTwoLayersKeepsThePageLocked() {
  //given
  const t = await boot(390);
  t.view.y = 300;
  t.doc.querySelector('#anoms .tile .tile-open').click();
  await wait(80);

  //when
  t.doc.getElementById('json-wrap').hidden = false;
  await wait(80);
  const both = locked(t.doc);
  t.doc.getElementById('json-wrap').hidden = true;
  await wait(80);
  const afterRun = locked(t.doc);
  t.doc.querySelector('.card-drawer .cd-close').click();
  await wait(80);

  //then
  assert.ok(both && afterRun, 'closing the run viewer keeps the lock for the drawer');
  assert.ok(!locked(t.doc), 'and closing the drawer frees it');
  assert.strictEqual(t.scrolled.filter((y) => y === 300).length, 1, 'the position is restored once');
  assert.deepStrictEqual(t.errors, []);
  t.w.close();

  //given
  const u = await boot(390);
  u.doc.querySelector('#anoms .tile .tile-open').click();
  await wait(80);

  //when
  u.doc.getElementById('json-wrap').hidden = false;
  await wait(80);
  u.doc.querySelector('.card-drawer .cd-close').click();
  await wait(80);

  //then
  assert.ok(locked(u.doc), 'closing the drawer keeps the lock for the run viewer');
  u.doc.getElementById('json-wrap').hidden = true;
  await wait(80);
  assert.ok(!locked(u.doc));
  assert.deepStrictEqual(u.errors, []);
  u.w.close();
  return 'with the drawer and the run viewer open, closing either one keeps the page locked until both are closed';
}

async function theIntegrationsPanelLocksThePageWithItsScrim() {
  //given
  const t = await boot(1440);
  t.view.y = 150;

  //when
  t.doc.getElementById('int-wrap').hidden = false;
  await wait(80);
  const open = locked(t.doc);
  t.doc.getElementById('int-wrap').hidden = true;
  await wait(80);

  //then
  assert.ok(open, 'a panel with a scrim holds the page, even on a desktop');
  assert.ok(!locked(t.doc) && t.scrolled[t.scrolled.length - 1] === 150);
  assert.deepStrictEqual(t.errors, []);
  t.w.close();
  return 'the Integrations panel holds the page while it is open and gives the position back';
}

async function aLayerRemovedWithoutItsClosePathFreesThePage() {
  //given
  const t = await boot(390);
  t.view.y = 260;
  t.doc.querySelector('#anoms .tile .tile-open').click();
  await wait(80);
  const held = locked(t.doc);

  //when
  t.doc.querySelector('.card-drawer').remove();
  await wait(80);

  //then
  assert.ok(held && !locked(t.doc) && t.scrolled[t.scrolled.length - 1] === 260, 'a drawer taken out of the page releases it at the same position');
  assert.deepStrictEqual(t.errors, []);
  t.w.close();
  return 'a layer removed from the page without its close path frees the page';
}

async function wideningTheWindowWithTheDrawerOpenFreesThePage() {
  //given
  const t = await boot(390);
  t.doc.querySelector('#anoms .tile .tile-open').click();
  await wait(80);
  const held = locked(t.doc);

  //when
  t.view.width = 1440;
  t.w.dispatchEvent(new t.w.Event('resize'));
  await wait(80);

  //then
  assert.ok(held && !locked(t.doc) && t.doc.querySelector('.card-drawer'), 'the drawer stays and the page is free');

  //when
  t.view.width = 390;
  t.w.dispatchEvent(new t.w.Event('resize'));
  await wait(80);

  //then
  assert.ok(locked(t.doc), 'narrowing again holds it');
  assert.deepStrictEqual(t.errors, []);
  t.w.close();
  return 'resizing from a phone to a desktop width with the drawer open frees the page';
}

async function thePaletteAndADialogHoldAndFreeThePage() {
  //given
  const t = await boot(1440);

  //when
  t.doc.getElementById('pal').hidden = false;
  await wait(80);
  const pal = locked(t.doc);
  t.doc.getElementById('pal').hidden = true;
  await wait(80);
  const palFree = !locked(t.doc);
  const dialog = t.doc.createElement('div');
  dialog.className = 'modal-wrap';
  t.doc.body.appendChild(dialog);
  await wait(80);
  const dlg = locked(t.doc);
  dialog.remove();
  await wait(80);

  //then
  assert.ok(pal && palFree, 'the palette holds the page while it is open');
  assert.ok(dlg && !locked(t.doc), 'and so does a dialog');
  assert.deepStrictEqual(t.errors, []);
  t.w.close();
  return 'the palette and a dialog hold the page and free it again';
}

async function thePhoneFiltersSheetHoldsThePageWhileItIsOpen() {
  //given
  const t = await boot(390);
  t.view.y = 90;

  //when
  t.doc.getElementById('fb-sheet-btn').click();
  await wait(80);
  const open = locked(t.doc);
  t.doc.getElementById('fb-sheet-close').click();
  await wait(80);

  //then
  assert.ok(open, 'the sheet holds the page');
  assert.ok(!locked(t.doc) && t.scrolled[t.scrolled.length - 1] === 90, 'and gives it back');
  assert.deepStrictEqual(t.errors, []);
  t.w.close();
  return 'the phone Filters sheet holds the page while it is open';
}

(async () => {
  for (const t of [everyScrollingPanelStopsTheWheelAtItsEdges, theDrawerLocksThePageOnAPhoneAndGivesTheSamePositionBack, onADesktopTheDrawerLeavesTheBoardScrollable, closingOneOfTwoLayersKeepsThePageLocked, theIntegrationsPanelLocksThePageWithItsScrim, thePhoneFiltersSheetHoldsThePageWhileItIsOpen, aLayerRemovedWithoutItsClosePathFreesThePage, wideningTheWindowWithTheDrawerOpenFreesThePage, thePaletteAndADialogHoldAndFreeThePage]) console.log('PASS ' + await t());
  process.exit(0);
})().catch((e) => { console.error('FAIL', e.message); console.error(e); process.exit(1); });
