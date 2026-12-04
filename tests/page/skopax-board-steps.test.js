const pageHtml = require('./skopax-page');
const assert = require('assert');
const fs = require('fs');
const path = require('path');
const {JSDOM, VirtualConsole} = require('jsdom');

const TEMPLATE = process.argv[2];
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const iso = (min) => new Date(Date.now() - min * 60000).toISOString();
let COUNT = 176, MOVE = false;
const TOTAL = 176, DEEP = 100, CRITS = 10;
const keyOf = (i) => 'log|svc-' + String(i).padStart(3, '0') + '|ERROR|boom';
const pack = (lang) => JSON.parse(fs.readFileSync(path.join(path.dirname(TEMPLATE), '..', 'locale', lang, 'page.json'), 'utf8')).page;

function cards() {
  const out = [];
  for (let i = 0; i < COUNT; i++) out.push({key: keyOf(i), num: i + 1, sev: i < CRITS ? 'crit' : 'warn', status: 'open', svc: 'svc-' + i, label: 'ERROR lines', src: 'logs', sig: 'log', now: 1, firstSeen: iso(90), lastSeen: iso(1 + i / 1000)});
  if (MOVE) {
    out.forEach((c) => { c.triage = 'handled'; });
    out.push(Object.assign({}, out[0], {key: keyOf(999), num: 999, sev: 'info', triage: 'progress', lastSeen: iso(5000)}));
  }
  return out;
}
function state() {
  return {rev: 1, updatedAt: iso(0), sweptIso: iso(1), nextIso: new Date(Date.now() + 59 * 60000).toISOString(), sources: {prom: 'ok'},
    summary: {level: 'warn', headline: 'x', points: [], at: iso(1)}, anomalies: cards(),
    services: [], history: [], logTop: [], routes: [], cloudflare: {checks: [], edge: [], certs: []}, pmm: [], deploys: []};
}

async function boot(view, hash, lang) {
  const errors = [];
  const vc = new VirtualConsole();
  vc.on('jsdomError', (e) => errors.push(String(e.message || e)));
  const dom = new JSDOM(pageHtml(TEMPLATE, {view}).replace('/*__SKOPAX_DATA__*/', JSON.stringify(state())), {
    url: 'https://skopax.example.com/' + (hash || '#t=anoms/all'), runScripts: 'dangerously', pretendToBeVisual: true, virtualConsole: vc,
    beforeParse(w) {
      if (lang) {
        const raw = JSON.parse(fs.readFileSync(path.join(path.dirname(TEMPLATE), '..', 'locale', lang, 'page.json'), 'utf8'));
        w.SKOPAX_I18N = {[lang]: Object.assign({}, raw.page, {'@rules': raw.rules, '@months': raw.months, '@days': raw.days, '@tails': raw.tails, '@th': raw.headers})};
        w.document.cookie = 'skopax_lang=' + lang + '; path=/';
      }
      w.scrollTo = () => {};
      w.Element.prototype.scrollIntoView = function () {};
      w.fetch = async (p) => {
        p = String(p);
        const ok = (body) => ({ok: true, status: 200, json: async () => JSON.parse(JSON.stringify(body)), text: async () => JSON.stringify(body)});
        if (p.startsWith('/api/me')) return ok({loginEnabled: true, user: 'alice@example.com', operator: true, teams: [], tags: []});
        if (p.startsWith('/api/actions') || p.startsWith('/api/deploy-reports') || p.startsWith('/api/requests')) return ok([]);
        if (p.startsWith('/api/rev')) return ok({rev: 1});
        if (p.startsWith('/api/state')) return ok(state());
        return {ok: false, status: 404, json: async () => ({})};
      };
    },
  });
  await wait(450);
  return {w: dom.window, doc: dom.window.document, errors};
}

const col = (doc) => doc.querySelector('#anoms .bcol-open');
const tiles = (doc) => col(doc).querySelectorAll('.tile').length;
const btn = (doc, cls) => col(doc).querySelector('.' + cls);
const press = async (doc, cls) => { btn(doc, cls).click(); await wait(150); };

async function aLongColumnGrowsInStepsAndShrinksBack() {
  //given
  const {w, doc, errors} = await boot('board');
  const log = [];

  //when
  log.push([tiles(doc), btn(doc, 'bcol-more-next').textContent, !!btn(doc, 'bcol-more-less')]);
  await press(doc, 'bcol-more-next');
  log.push([tiles(doc), btn(doc, 'bcol-more-next').textContent, !!btn(doc, 'bcol-more-less')]);
  const first = [...col(doc).querySelectorAll('.tile')][15].querySelector('.tile-open');
  const focusedAfterMore = doc.activeElement;
  while (btn(doc, 'bcol-more-next')) await press(doc, 'bcol-more-next');
  log.push([tiles(doc), !!btn(doc, 'bcol-more-next'), !!btn(doc, 'bcol-more-less')]);
  await press(doc, 'bcol-more-less');
  log.push([tiles(doc), btn(doc, 'bcol-more-next').textContent, !!btn(doc, 'bcol-more-less')]);
  const focusedAfterFewer = doc.activeElement;

  //then
  assert.deepStrictEqual(log, [[15, 'Show 30 more (161 left)', false], [45, 'Show 30 more (131 left)', true], [TOTAL, false, true], [15, 'Show 30 more (161 left)', false]]);
  assert.strictEqual(focusedAfterMore, first, 'focus lands on the first new tile');
  assert.strictEqual(focusedAfterFewer, btn(doc, 'bcol-more-next'), 'focus lands on the button that replaced it');
  assert.deepStrictEqual(errors, []);
  w.close();
}

async function theLastStepNamesOnlyTheRest() {
  //given
  const {w, doc, errors} = await boot('board');

  //when
  const seen = [];
  while (btn(doc, 'bcol-more-next')) { seen.push(btn(doc, 'bcol-more-next').textContent); await press(doc, 'bcol-more-next'); }

  //then
  assert.deepStrictEqual(seen, ['Show 30 more (161 left)', 'Show 30 more (131 left)', 'Show 30 more (101 left)', 'Show 30 more (71 left)', 'Show 30 more (41 left)', 'Show 11 more']);
  assert.deepStrictEqual(errors, []);
  w.close();
}

async function aColumnOfSixteenShowsEveryCardAndNoButtons() {
  //given
  COUNT = 16;
  const {w, doc, errors} = await boot('board');
  COUNT = TOTAL;

  //when
  const got = [tiles(doc), !!btn(doc, 'bcol-more-next'), !!btn(doc, 'bcol-more-less')];

  //then
  assert.deepStrictEqual(got, [16, false, false]);
  assert.deepStrictEqual(errors, []);
  w.close();
}

async function anOpenCardDeepInTheListIsAddedAfterTheShownPartWithoutExpandingTheColumn() {
  //given
  const {w, doc, errors} = await boot('board', '#t=anoms/all');
  const keys = cards().map((c) => c.key);

  //when
  w.eval('DRAWER = ' + JSON.stringify(keys[DEEP]));
  w.eval('setFilter(filter)');
  await wait(200);
  const shown = [...col(doc).querySelectorAll('.tile')].map((t) => t.dataset.key);

  //then
  assert.strictEqual(shown.length, 16);
  assert.deepStrictEqual(shown.slice(0, 15), keys.slice(0, 15));
  assert.strictEqual(shown[15], keys[DEEP]);
  assert.strictEqual(btn(doc, 'bcol-more-next').textContent, 'Show 30 more (160 left)');
  assert.strictEqual(btn(doc, 'bcol-more-less'), null);
  assert.deepStrictEqual(errors, []);
  w.close();
}

async function aCardResolvedFromTheDrawerDoesNotOpenTheColumnItMovesInto() {
  //given
  MOVE = true;
  let booted;
  try { booted = await boot('board', '#t=anoms/all'); } catch (e) { MOVE = false; throw e; }
  const {w, doc, errors} = booted;
  const done = () => doc.querySelector('#anoms .bcol-done');
  const count = () => done().querySelectorAll('.tile').length;
  const before = count();

  //when
  w.eval('DRAWER = ' + JSON.stringify(keyOf(999)));
  w.eval('ALL.find(function (a) { return a.key === ' + JSON.stringify(keyOf(999)) + '; }).triage = "handled"');
  w.eval('setFilter(filter)');
  await wait(200);
  const keysNow = [...done().querySelectorAll('.tile')].map((t) => t.dataset.key);

  //then
  MOVE = false;
  assert.strictEqual(before, 15);
  assert.strictEqual(keysNow.length, 16);
  assert.strictEqual(keysNow[15], keyOf(999));
  assert.strictEqual(done().querySelector('.bcol-more-next').textContent, 'Show 30 more (161 left)');
  assert.strictEqual(done().querySelector('.bcol-more-less'), null);
  assert.deepStrictEqual(errors, []);
  w.close();
  MOVE = false;
}

const shownKeys = (doc) => [...col(doc).querySelectorAll('.tile')].map((t) => t.dataset.key);
const redraw = async (w) => { w.eval('setFilter(filter)'); await wait(200); };
const openDrawerAt = async (w, key) => { w.eval('DRAWER = ' + JSON.stringify(key)); await redraw(w); };

async function aChosenCountSurvivesAColumnThatShrinksBelowItAndGrowsBack() {
  //given
  COUNT = 47;
  const {w, doc, errors} = await boot('board', '#t=anoms/all');
  COUNT = TOTAL;
  await press(doc, 'bcol-more-next');
  const grown = [tiles(doc), btn(doc, 'bcol-more-next').textContent];

  //when
  w.eval('ALL.slice(44, 47).forEach(function (a) { a.triage = "handled"; })');
  await redraw(w);
  const shrunk = [tiles(doc), btn(doc, 'bcol-more-next')];
  w.eval('ALL.slice(44, 47).forEach(function (a) { delete a.triage; })');
  await redraw(w);
  const back = [tiles(doc), btn(doc, 'bcol-more-next').textContent];

  //then
  assert.deepStrictEqual(grown, [45, 'Show 2 more']);
  assert.deepStrictEqual(shrunk, [44, null]);
  assert.deepStrictEqual(back, [45, 'Show 2 more']);
  assert.deepStrictEqual(errors, []);
  w.close();
}

async function theDrawerTileAtTheFifteenthSixteenthAndLastOfSixteenSitsRightAndStepsAddExactlyTheirCount() {
  const keys = cards().map((c) => c.key);
  const out = {};
  for (const [name, count, at] of [['fifteenth of 17', 17, 14], ['sixteenth of 17', 17, 15], ['sixteenth of 16', 16, 15]]) {
    //given
    COUNT = count;
    const {w, doc, errors} = await boot('board', '#t=anoms/all');
    COUNT = TOTAL;

    //when
    await openDrawerAt(w, keys[at]);
    const log = {shown: shownKeys(doc).length, same: shownKeys(doc).slice(0, 15).join() === keys.slice(0, 15).join(), held: shownKeys(doc)[at] === keys[at], more: btn(doc, 'bcol-more-next') && btn(doc, 'bcol-more-next').textContent};
    if (btn(doc, 'bcol-more-next')) { await press(doc, 'bcol-more-next'); log.after = shownKeys(doc).length; log.order = shownKeys(doc).join() === keys.slice(0, count).join(); log.gone = !btn(doc, 'bcol-more-next'); }
    out[name] = Object.assign(log, {errors});
    w.close();
  }

  //then
  assert.deepStrictEqual(out['fifteenth of 17'], {shown: 15, same: true, held: true, more: 'Show 2 more', after: 17, order: true, gone: true, errors: []});
  assert.deepStrictEqual(out['sixteenth of 17'], {shown: 16, same: true, held: true, more: 'Show 1 more', after: 17, order: true, gone: true, errors: []});
  assert.deepStrictEqual(out['sixteenth of 16'], {shown: 16, same: true, held: true, more: null, errors: []});
}

async function aStepNextToADeepOpenCardAddsExactlyItsCountAndKeepsTheDrawerTileAfterThem() {
  //given
  const {w, doc, errors} = await boot('board', '#t=anoms/all');
  const keys = cards().map((c) => c.key);
  await openDrawerAt(w, keys[DEEP]);

  //when
  await press(doc, 'bcol-more-next');
  const got = shownKeys(doc);

  //then
  assert.strictEqual(got.length, 46);
  assert.deepStrictEqual(got.slice(0, 45), keys.slice(0, 45));
  assert.strictEqual(got[45], keys[DEEP]);
  assert.strictEqual(btn(doc, 'bcol-more-next').textContent, 'Show 30 more (130 left)');
  assert.deepStrictEqual(errors, []);
  w.close();
}

async function closingTheDrawerDropsTheTileItAppendedAndKeepsFocusOnTheTileBefore() {
  //given
  COUNT = 17;
  const {w, doc, errors} = await boot('board', '#t=anoms/all');
  COUNT = TOTAL;
  const keys = cards().map((c) => c.key).slice(0, 17);
  await openDrawerAt(w, keys[15]);
  const before = [tiles(doc), btn(doc, 'bcol-more-next').textContent];

  //when
  w.eval('closeDrawer()');
  await wait(200);
  const after = [shownKeys(doc), btn(doc, 'bcol-more-next').textContent];
  const focused = doc.activeElement;
  const prior = [...col(doc).querySelectorAll('.tile')][14].querySelector('.tile-open');

  //then
  assert.deepStrictEqual(before, [16, 'Show 1 more']);
  assert.deepStrictEqual(after, [keys.slice(0, 15), 'Show 2 more']);
  assert.strictEqual(focused, prior);
  assert.deepStrictEqual(errors, []);
  w.close();
}

async function closingADrawerOnATileThatWasInTheColumnKeepsItAndItsFocus() {
  //given
  const {w, doc, errors} = await boot('board', '#t=anoms/all');
  const keys = cards().map((c) => c.key);
  await openDrawerAt(w, keys[3]);

  //when
  w.eval('closeDrawer()');
  await wait(100);

  //then
  assert.strictEqual(tiles(doc), 15);
  assert.strictEqual(doc.activeElement, [...col(doc).querySelectorAll('.tile')][3].querySelector('.tile-open'));
  assert.deepStrictEqual(errors, []);
  w.close();
}

async function aShrunkColumnForgetsItsExpansionWhenTheFilterIsCleared() {
  //given
  const {w, doc, errors} = await boot('board', '#t=anoms/all');
  while (tiles(doc) < 105) await press(doc, 'bcol-more-next');
  const grown = tiles(doc);

  //when
  doc.querySelector('#bf-lists .fb-w[data-g="sev"] .fb-i[data-type="sev:crit"]').click();
  await wait(200);
  const narrowed = tiles(doc);
  doc.getElementById('fb-clear-all').click();
  await wait(200);
  const back = [tiles(doc), !!btn(doc, 'bcol-more-less')];

  //then
  assert.strictEqual(grown, 105);
  assert.strictEqual(narrowed, CRITS);
  assert.deepStrictEqual(back, [15, false]);
  assert.deepStrictEqual(errors, []);
  w.close();
}

async function aStopLateInTheEveningReadsAsTimeTheSameDayAndAsDateTheNextDay() {
  //given
  const {w, errors} = await boot('board');
  const late = w.eval('(function () { var d = new Date(); d.setHours(23, 58, 0, 0); return d; })()');
  const sameDay = late.toISOString();
  const nextDay = new Date(late.getTime() - 86400000).toISOString();
  const card = (at) => Object.assign({}, cards()[0], {status: 'cleared', clearedAt: at});

  //when
  const short = w.eval('stoppedShort');
  const today = short(card(sameDay)), yesterday = short(card(nextDay));
  const day = w.eval('dayMonth')(new w.Date(nextDay));

  //then
  assert.strictEqual(today, 'Stopped 23:58');
  assert.strictEqual(yesterday, 'Stopped ' + day);
  assert.deepStrictEqual(errors, []);
  w.close();
}

async function theGermanAndTurkishButtonsAreTranslated() {
  //given
  const out = {};
  for (const lang of ['de', 'tr']) {
    const {w, doc, errors} = await boot('board', '#t=anoms/all', lang);
    await press(doc, 'bcol-more-next');
    out[lang] = {more: btn(doc, 'bcol-more-next').textContent, fewer: btn(doc, 'bcol-more-less').textContent, errors};
    w.close();
  }

  //then
  assert.deepStrictEqual(out.de, {more: '30 weitere anzeigen (131 \u00fcbrig)', fewer: pack('de')['Show fewer'], errors: []});
  assert.deepStrictEqual(out.tr, {more: '30 tane daha g\u00f6ster (131 kald\u0131)', fewer: pack('tr')['Show fewer'], errors: []});
}

function everyLanguageHasTheStepKey() {
  for (const lang of ['de', 'es', 'fr', 'tr']) {
    const p = pack(lang);
    assert.ok(p['Show {0} more ({1} left)'] && p['Show {0} more ({1} left)'].includes('{1}'), lang);
  }
}

(async () => {
  const jobs = [
    ['steps and shrink', aLongColumnGrowsInStepsAndShrinksBack],
    ['last step', theLastStepNamesOnlyTheRest],
    ['sixteen cards', aColumnOfSixteenShowsEveryCardAndNoButtons],
    ['deep open card is appended', anOpenCardDeepInTheListIsAddedAfterTheShownPartWithoutExpandingTheColumn],
    ['resolved card does not open its new column', aCardResolvedFromTheDrawerDoesNotOpenTheColumnItMovesInto],
    ['chosen count survives shrink', aChosenCountSurvivesAColumnThatShrinksBelowItAndGrowsBack],
    ['drawer boundaries', theDrawerTileAtTheFifteenthSixteenthAndLastOfSixteenSitsRightAndStepsAddExactlyTheirCount],
    ['step beside deep drawer', aStepNextToADeepOpenCardAddsExactlyItsCountAndKeepsTheDrawerTileAfterThem],
    ['close drops appended tile', closingTheDrawerDropsTheTileItAppendedAndKeepsFocusOnTheTileBefore],
    ['close keeps in-column tile', closingADrawerOnATileThatWasInTheColumnKeepsItAndItsFocus],
    ['shrunk column resets', aShrunkColumnForgetsItsExpansionWhenTheFilterIsCleared],
    ['late evening stop', aStopLateInTheEveningReadsAsTimeTheSameDayAndAsDateTheNextDay],
    ['de and tr', theGermanAndTurkishButtonsAreTranslated],
    ['every language', async () => everyLanguageHasTheStepKey()],
  ];
  for (const [name, job] of jobs) {
    try { await job(); console.log('PASS ' + name); } catch (e) {
      console.error('FAIL ' + name + ': ' + e.message.replace(/\x1b\[[0-9;]*m/g, '').split('\n').slice(0, 12).join(' | ')); process.exitCode = 1;
    }
  }
  process.exit(process.exitCode || 0);
})();
