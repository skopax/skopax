const pageHtml = require('./skopax-page');
const assert = require('assert');
const fs = require('fs');
const path = require('path');
const {JSDOM, VirtualConsole} = require('jsdom');

const TEMPLATE = process.argv[2];
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const iso = (min) => new Date(Date.now() - min * 60000).toISOString();
const STOPPED = 'log|checkout-service|ERROR|boom', EVENT = 'log|push-service|ERROR|send', FIRING = 'log|shop-web|ERROR|plain', CRIT = 'log|payments-service|ERROR|crit', CRIT_STOPPED = 'log|cart-service|ERROR|gone';
const ALL = [STOPPED, EVENT, FIRING, CRIT, CRIT_STOPPED].sort();
const pack = (lang) => JSON.parse(fs.readFileSync(path.join(path.dirname(TEMPLATE), '..', 'locale', lang, 'page.json'), 'utf8')).page;

function cards() {
  const card = (key, num, more) => Object.assign({key, num, sev: 'warn', status: 'open', svc: key.split('|')[1], label: 'ERROR lines', src: 'logs', sig: 'log', now: 1, firstSeen: iso(90), lastSeen: iso(1)}, more || {});
  return [card(STOPPED, 41, {status: 'cleared', clearedAt: iso(20)}),
    card(EVENT, 42, {status: 'cleared', clearedAt: iso(25), cause: {kind: 'event', what: 'the push send', firstSeen: iso(90)}}),
    card(FIRING, 43), card(CRIT, 44, {sev: 'crit'}), card(CRIT_STOPPED, 45, {sev: 'crit', status: 'cleared', clearedAt: iso(15)})];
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

const tileOf = (doc, key) => [...doc.querySelectorAll('#anoms .tile')].find((t) => t.dataset.key === key);
const grp = (doc) => doc.querySelector('#bf-lists .fb-w[data-g="state"]');
const items = (doc) => [...grp(doc).querySelectorAll('.fb-i')];
const pick = (doc, id) => items(doc).find((b) => b.dataset.type === id).click();
const checked = (doc) => items(doc).filter((b) => b.getAttribute('aria-checked') === 'true').map((b) => b.dataset.type);
const said = (doc) => grp(doc).querySelector('.fb-b').textContent.replace(/\s+/g, ' ').trim();
const shown = (doc) => [...doc.querySelectorAll('#anoms .tile, #anoms article.inc')].map((t) => t.dataset.key).sort();
const hash = (w) => decodeURIComponent(w.location.hash);
const badge = (doc) => { const b = doc.getElementById('fb-sheet-n'); return b.hidden ? '' : b.textContent; };

async function aStoppedTileShowsTheGreenMarkWithItsTimeAndAFiringTileShowsNothing() {
  //given
  const {w, doc, errors} = await boot('board');

  //when
  const mark = (k) => tileOf(doc, k).querySelector('.tile-top .tile-stopped');
  const stopped = mark(STOPPED), event = mark(EVENT);
  const line = [...tileOf(doc, STOPPED).querySelectorAll('.tile-top > *')].map((e) => e.className.split(' ')[0]);
  const sr = (k) => tileOf(doc, k).querySelector('.tile-open .sr').textContent;
  const full = w.eval('daytime')(cards()[0].clearedAt);
  const hm = w.eval('hm')(cards()[0].clearedAt);

  //then
  assert.strictEqual(stopped.textContent, 'Stopped ' + hm);
  assert.match(stopped.textContent, /^Stopped \d{2}:\d{2}$/);
  assert.strictEqual(stopped.getAttribute('title'), 'Stopped firing ' + full);
  assert.strictEqual(event.textContent, 'Stopped ' + w.eval('hm')(cards()[1].clearedAt));
  assert.strictEqual(event.getAttribute('title'), 'Stopped after the event ' + w.eval('daytime')(cards()[1].clearedAt));
  assert.deepStrictEqual(line, ['sev', 'tile-num', 'tile-stopped', 'tile-age'], 'the mark sits between the number and the age');
  assert.ok(sr(STOPPED).includes('Stopped firing ' + full), 'screen readers hear it: ' + sr(STOPPED));
  assert.ok(sr(EVENT).includes('Stopped after the event'), sr(EVENT));
  assert.strictEqual(stopped.getAttribute('aria-hidden'), 'true', 'the sr text carries it, the mark is not read twice');
  for (const k of [FIRING, CRIT]) {
    assert.strictEqual(mark(k), null, k + ' shows no mark');
    assert.ok(!/Stopped/.test(tileOf(doc, k).textContent), k + ' says nothing about stopping');
  }
  assert.deepStrictEqual(errors, []);
  w.close();
}

async function anEarlierDayShowsTheDayAndMonthAndAMissingTimeShowsTheWord() {
  //given
  const {w, doc, errors} = await boot('board');
  const old = Object.assign({}, cards()[0], {clearedAt: new Date(Date.now() - 3 * 86400000).toISOString()});
  const none = Object.assign({}, cards()[0], {clearedAt: undefined});
  const eventNone = Object.assign({}, cards()[1], {clearedAt: undefined});

  //when
  const mark = (a) => w.eval('tile')(a).querySelector('.tile-stopped');
  const got = mark(old), bare = mark(none), bareEvent = mark(eventNone);
  const day = w.eval('dayMonth')(new Date(old.clearedAt));

  //then
  assert.strictEqual(got.textContent, 'Stopped ' + day);
  assert.match(got.textContent, /^Stopped \d{1,2} [A-Z][a-z]{2}$/);
  assert.strictEqual(got.getAttribute('title'), 'Stopped firing ' + w.eval('daytime')(old.clearedAt));
  assert.strictEqual(bare.textContent, 'Stopped firing');
  assert.strictEqual(bareEvent.textContent, 'Stopped after the event');
  assert.deepStrictEqual(errors, []);
  w.close();
}

async function theGermanMarkIsTranslatedWithTimeAndWithDate() {
  //given
  const {w, doc, errors} = await boot('board', '#t=anoms/all', 'de');

  //when
  const today = tileOf(doc, STOPPED).querySelector('.tile-stopped');

  //then
  assert.match(today.textContent, /^Gestoppt \d{2}:\d{2}$/, today.textContent);
  assert.ok(/^Nicht mehr aktiv \d/.test(today.getAttribute('title')), today.getAttribute('title'));
  assert.deepStrictEqual(errors, []);
  w.close();
}

async function aDatedMarkReadsTheLanguagesOwnWordAndMonthInEveryLanguage() {
  const got = {}, want = {};
  for (const lang of ['de', 'es', 'fr', 'tr']) {
    //given
    const raw = JSON.parse(fs.readFileSync(path.join(path.dirname(TEMPLATE), '..', 'locale', lang, 'page.json'), 'utf8'));
    const {w, errors} = await boot('board', '#t=anoms/all', lang);
    const old = Object.assign({}, cards()[0], {clearedAt: new Date(Date.now() - 3 * 86400000).toISOString()});

    //when
    const english = w.eval('dayMonth')(new Date(old.clearedAt));
    const [day, month] = english.split(' ');
    got[lang] = [w.eval('tile')(old).querySelector('.tile-stopped').textContent, errors];
    want[lang] = [raw.page['Stopped {0}'].replace('{0}', day + ' ' + raw.months[month]), []];
    w.close();
  }

  //then
  assert.deepStrictEqual(got, want);
}

async function aCardTitleThatReadsStoppedAndANumberIsLeftAloneInEveryLanguage() {
  //given
  const out = {};
  for (const lang of ['de', 'es', 'fr', 'tr']) {
    const {w, doc, errors} = await boot('board', '#t=anoms/all', lang);
    const title = tileOf(doc, FIRING).querySelector('.tile-svc');
    title.textContent = 'Stopped 3 workers';
    const loose = doc.createElement('p');
    loose.textContent = 'Stopped 3 workers';
    doc.getElementById('anoms').appendChild(loose);

    //when
    await wait(150);
    out[lang] = [title.textContent, loose.textContent, w.eval('tx')('Stopped 3 workers'), errors];
    w.close();
  }

  //then
  for (const lang of Object.keys(out)) assert.deepStrictEqual(out[lang], ['Stopped 3 workers', 'Stopped 3 workers', 'Stopped 3 workers', []], lang);
}

async function aClosedOrOffBoardCardIsNeitherFiringNorStopped() {
  //given
  const {w, errors} = await boot('board');
  const base = cards()[0];
  const closed = Object.assign({}, base, {status: 'resolved'});
  const gone = Object.assign({}, base, {live: false});
  const muted = Object.assign({}, cards()[2], {muted: true});
  const typeIs = w.eval('typeIs');

  //when
  const got = [closed, gone, muted].map((a) => [typeIs(a, 'state:firing'), typeIs(a, 'state:stopped')]);

  //then
  assert.deepStrictEqual(got, [[false, false], [false, false], [true, false]]);
  assert.deepStrictEqual(errors, []);
  w.close();
}

async function aClosedCardOffTheBoardGetsNoMark() {
  //given
  const {w, doc, errors} = await boot('board');
  const a = Object.assign({}, cards()[0], {live: false});

  //when
  const tile = w.eval('tile')(a);

  //then
  assert.strictEqual(tile.querySelector('.tile-stopped'), null);
  assert.ok(!/Stopped/.test(tile.querySelector('.tile-open .sr').textContent));
  assert.deepStrictEqual(errors, []);
  w.close();
}

async function theStateMenuHasAllFiringAndStoppedWithCounts() {
  //given
  const {w, doc, errors} = await boot('board');

  //when
  const rows = items(doc).map((b) => [b.dataset.type, b.querySelector('.lbl').textContent, b.querySelector('.count').textContent]);

  //then
  assert.deepStrictEqual(rows, [['state:all', 'All', '5'], ['state:firing', 'Firing', '2'], ['state:stopped', 'Stopped firing', '3']]);
  assert.deepStrictEqual(checked(doc), ['state:all'], 'All is the default');
  assert.strictEqual(said(doc), 'State');
  assert.deepStrictEqual(errors, []);
  w.close();
}

async function theFilterWorksOnBothViewsCombinesCountsAndClears() {
  const out = [];
  for (const view of ['board', 'list']) {
    //given
    const {w, doc, errors} = await boot(view);
    const all = doc.getElementById('fb-clear-all');
    const log = {view}, base = Number(badge(doc) || 0);

    //when
    pick(doc, 'state:stopped');
    log.stopped = {cards: shown(doc), said: said(doc), checked: checked(doc), hash: hash(w), badge: Number(badge(doc)) - base};
    pick(doc, 'state:firing');
    log.firing = {cards: shown(doc), checked: checked(doc), hash: hash(w)};
    doc.querySelector('#bf-lists .fb-w[data-g="sev"] .fb-i[data-type="sev:crit"]').click();
    log.both = {cards: shown(doc), hash: hash(w), badge: Number(badge(doc)) - base};
    pick(doc, 'state:stopped');
    log.crit = {cards: shown(doc), hash: hash(w)};
    all.click();
    log.cleared = {cards: shown(doc), checked: checked(doc), badge: Number(badge(doc) || 0), hash: hash(w), hidden: all.hidden};
    pick(doc, 'state:stopped');
    grp(doc).querySelector('.fb-x').click();
    log.x = {cards: shown(doc), checked: checked(doc)};
    log.errors = errors;
    out.push(log);
    w.close();
  }

  //then
  for (const o of out) {
    assert.deepStrictEqual(o.stopped, {cards: [STOPPED, EVENT, CRIT_STOPPED].sort(), said: 'State: Stopped firing', checked: ['state:stopped'], hash: '#t=anoms/all/state:stopped', badge: 1}, o.view);
    assert.deepStrictEqual(o.firing, {cards: [FIRING, CRIT].sort(), checked: ['state:firing'], hash: '#t=anoms/all/state:firing'}, o.view + ' a second pick replaces the first');
    assert.deepStrictEqual(o.both, {cards: [CRIT], hash: '#t=anoms/all/sev:crit+state:firing', badge: 2}, o.view + ' it combines with another filter');
    assert.deepStrictEqual(o.crit, {cards: [CRIT_STOPPED], hash: '#t=anoms/all/sev:crit+state:stopped'}, o.view);
    assert.deepStrictEqual(o.cleared, {cards: ALL, checked: ['state:all'], badge: 0, hash: '#t=anoms', hidden: true}, o.view + ' Clear all drops it');
    assert.deepStrictEqual(o.x, {cards: ALL, checked: ['state:all']}, o.view + ' the menu cross drops it');
    assert.deepStrictEqual(o.errors, [], o.view);
  }
}

async function aLinkOpensTheFilterAndAnUnknownStateIsDropped() {
  //given
  const good = await boot('board', '#t=anoms/all/state%3Astopped');
  const bad = await boot('board', '#t=anoms/all/state%3Abogus');

  //when
  const got = {good: {cards: shown(good.doc), checked: checked(good.doc)}, bad: {cards: shown(bad.doc), checked: checked(bad.doc)}};

  //then
  assert.deepStrictEqual(got, {good: {cards: [STOPPED, EVENT, CRIT_STOPPED].sort(), checked: ['state:stopped']}, bad: {cards: ALL, checked: ['state:all']}});
  assert.deepStrictEqual(good.errors.concat(bad.errors), []);
  good.w.close(); bad.w.close();
}

async function theTurkishPackTranslatesTheMarkAndTheMenu() {
  //given
  const tr = pack('tr');
  const {w, doc, errors} = await boot('board', '#t=anoms/all', 'tr');

  //when
  const mark = tileOf(doc, STOPPED).querySelector('.tile-stopped').textContent;
  const eventMark = tileOf(doc, EVENT).querySelector('.tile-stopped').textContent;
  const labels = items(doc).map((b) => b.querySelector('.lbl').textContent);
  const name = grp(doc).querySelector('.fb-b').textContent.trim();
  const tips = items(doc).map((b) => b.getAttribute('title'));

  //then
  assert.match(mark, /^Durdu \d{2}:\d{2}$/, mark);
  assert.ok(!/Stopped|event/.test(eventMark) && /^Durdu /.test(eventMark), eventMark);
  assert.deepStrictEqual(labels, [tr['All'], tr['Firing'], tr['Stopped firing']]);
  assert.strictEqual(name, tr['State']);
  assert.deepStrictEqual(tips, [tr['cards whether firing or stopped'], tr['cards that are still firing'], tr['cards that stopped firing']]);
  assert.deepStrictEqual(errors, []);
  w.close();
}

function everyLanguageHasTheNewWords() {
  //given
  const keys = ['Stopped {0}', 'Firing', 'cards whether firing or stopped', 'cards that are still firing', 'cards that stopped firing', 'State', 'Stopped firing', 'All'];

  //then
  for (const lang of ['de', 'es', 'fr', 'tr']) {
    const p = pack(lang);
    for (const k of keys) assert.ok(p[k] && p[k] !== k, lang + ' translates ' + k);
  }
}

function block(css, marker, end) {
  const at = css.indexOf(marker);
  assert.ok(at >= 0, 'missing block ' + marker);
  return css.slice(at, css.indexOf(end || '\n}', at));
}
function channel(v) { v /= 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); }
function lum(hex) { const n = parseInt(hex.slice(1), 16); return 0.2126 * channel(n >> 16) + 0.7152 * channel((n >> 8) & 255) + 0.0722 * channel(n & 255); }
function ratio(a, b) { const [hi, lo] = [lum(a), lum(b)].sort((x, y) => y - x); return (hi + 0.05) / (lo + 0.05); }
function tok(b, name) { const m = new RegExp('(?:^|[\\s;])' + name + ':\\s*(#[0-9a-fA-F]{6});').exec(b); return m ? m[1] : null; }
function cssRule(css, selector) {
  const out = [];
  const re = /([^{}]+)\{([^{}]*)\}/g;
  let m;
  while ((m = re.exec(css))) if (m[1].split(',').map((s) => s.trim()).indexOf(selector) >= 0) out.push(m[2]);
  return out.join(' ');
}

function theMarkIsGreenAndReadableInBothThemesAndWrapsOnANarrowTile() {
  //given
  const css = fs.readFileSync(TEMPLATE, 'utf8');
  const blocks = {light: block(css, '\n:root {'), darkMedia: block(css, '\n  :root:not([data-theme="light"]) {\n', '\n  }'), darkTheme: block(css, '\n:root[data-theme="dark"] {')};

  //when
  const mark = cssRule(css, '.tile-stopped'), top = cssRule(css, '.tile-top');

  //then
  for (const [name, b] of Object.entries(blocks)) {
    const fg = tok(b, '--stop'), bg = tok(b, '--stop-bg');
    assert.ok(fg && bg, name + ' defines the stopped colours');
    const g = parseInt(fg.slice(3, 5), 16), r = parseInt(fg.slice(1, 3), 16), bl = parseInt(fg.slice(5, 7), 16);
    assert.ok(g > r && g > bl, name + ' stopped colour is green: ' + fg);
    assert.ok(ratio(fg, bg) >= 4.5, name + ' contrast ' + ratio(fg, bg).toFixed(2));
    assert.ok(ratio(fg, tok(b, '--surface') || tok(b, '--bg')) >= 4.5 || !tok(b, '--surface'), name + ' on the surface');
  }
  assert.match(mark, /color:\s*var\(--stop\)/);
  assert.match(mark, /background:\s*var\(--stop-bg\)/);
  assert.match(mark, /min-width:\s*0/);
  assert.match(mark, /overflow-wrap:\s*anywhere/);
  assert.match(top, /flex-wrap:\s*wrap/);
}

(async () => {
  const jobs = [
    ['green mark on a stopped tile', aStoppedTileShowsTheGreenMarkWithItsTimeAndAFiringTileShowsNothing],
    ['earlier day and no time', anEarlierDayShowsTheDayAndMonthAndAMissingTimeShowsTheWord],
    ['german', theGermanMarkIsTranslatedWithTimeAndWithDate],
    ['dated mark in every language', aDatedMarkReadsTheLanguagesOwnWordAndMonthInEveryLanguage],
    ['title kept', aCardTitleThatReadsStoppedAndANumberIsLeftAloneInEveryLanguage],
    ['no mark off the board', aClosedCardOffTheBoardGetsNoMark],
    ['closed and off-board cards match neither state', aClosedOrOffBoardCardIsNeitherFiringNorStopped],
    ['state menu', theStateMenuHasAllFiringAndStoppedWithCounts],
    ['state filter on both views', theFilterWorksOnBothViewsCombinesCountsAndClears],
    ['link and unknown state', aLinkOpensTheFilterAndAnUnknownStateIsDropped],
    ['turkish', theTurkishPackTranslatesTheMarkAndTheMenu],
    ['every language', async () => everyLanguageHasTheNewWords()],
    ['colours and wrap', async () => theMarkIsGreenAndReadableInBothThemesAndWrapsOnANarrowTile()],
  ];
  for (const [name, job] of jobs) {
    try { await job(); console.log('PASS ' + name); } catch (e) {
      console.error('FAIL ' + name + ': ' + e.message.replace(/\x1b\[[0-9;]*m/g, '').split('\n').slice(0, 12).join(' | ')); process.exitCode = 1;
    }
  }
  process.exit(process.exitCode || 0);
})();
