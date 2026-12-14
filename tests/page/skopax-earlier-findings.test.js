const pageHtml = require('./skopax-page');
const fs = require('fs');
const path = require('path');
const assert = require('assert');
const {JSDOM, VirtualConsole} = require('jsdom');

const TEMPLATE = process.argv[2];
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const iso = (min) => new Date(Date.now() - min * 60000).toISOString();
const DAY = 1440;
const OLD = 'log|checkout-service|ERROR|old', FRESH = 'log|checkout-service|ERROR|fresh', BARE = 'log|checkout-service|ERROR|bare', PERSON = 'log|checkout-service|ERROR|person';
const OLD_NOTE_FRESH_LOOK = 'log|checkout-service|ERROR|oldnote', OLD_LOOK_FRESH_NOTE = 'log|checkout-service|ERROR|oldlook', BUSINESS = 'log|checkout-service|ERROR|business';
const LINE = 'From an earlier firing, investigated ';

function card(key, extra) {
  return Object.assign({key, svc: key.split('|')[1], label: key.split('|')[3], sev: 'warn', status: 'open', now: 12, d1: 2, d7: 3, firstSeen: iso(60), lastSeen: iso(1), ns: '-', src: 'logs',
    short: 'ERROR burst', what: 'x'}, extra || {});
}
const looked = (at) => ({suspects: ['one client retried'], recommend: 'ask the client team', assessedAt: at});
const noted = (at, by) => ({noteBy: by || 'pod', note: {text: 'a retry loop', at}});
const CARDS = [
  card(OLD, Object.assign(looked(iso(2 * DAY)), noted(iso(2 * DAY)))),
  card(FRESH, Object.assign(looked(iso(20)), noted(iso(20)))),
  card(BARE, {suspects: ['one client retried'], recommend: 'ask the client team', noteBy: 'pod', note: {text: 'a retry loop'}}),
  card(PERSON, Object.assign(looked(iso(20)), noted(iso(2 * DAY), 'person'))),
  card(OLD_NOTE_FRESH_LOOK, Object.assign(looked(iso(20)), noted(iso(2 * DAY)))),
  card(OLD_LOOK_FRESH_NOTE, Object.assign(looked(iso(2 * DAY)), noted(iso(20)))),
  card(BUSINESS, {suspects: ['one client retried'], assessedAt: iso(2 * DAY), business: {text: 'Some shoppers cannot pay.', kind: 'action', by: 'rule', at: iso(20)}}),
  card('log|checkout-service|ERROR|odd', {suspects: ['one client retried'], recommend: 'ask the client team', assessedAt: 'soon', noteBy: 'pod', note: {text: 'a retry loop', at: 'later'}}),
];

async function boot(opts) {
  opts = opts || {};
  const errors = [];
  const vc = new VirtualConsole();
  vc.on('jsdomError', (e) => errors.push(String(e.message || e)));
  const state = {rev: 1, updatedAt: iso(0), sweptIso: iso(1), nextIso: iso(-59), sources: {prom: 'ok'}, summary: {level: 'warn', headline: 'h', points: [], at: iso(1)},
    anomalies: CARDS, services: [], history: [], logTop: [], routes: [], cloudflare: {checks: [], edge: [], certs: []}, deploys: []};
  const dom = new JSDOM(pageHtml(TEMPLATE).replace('/*__SKOPAX_DATA__*/', JSON.stringify(state)), {
    url: 'https://skopax.example.com/', runScripts: 'dangerously', pretendToBeVisual: true, virtualConsole: vc,
    beforeParse(w) {
      if (opts.lang) {
        const raw = JSON.parse(fs.readFileSync(path.join(path.dirname(TEMPLATE), '..', 'locale', opts.lang, 'page.json'), 'utf8'));
        w.SKOPAX_I18N = {[opts.lang]: Object.assign({}, raw.page, {'@rules': raw.rules, '@months': raw.months, '@days': raw.days, '@tails': raw.tails, '@th': raw.headers})};
        w.document.cookie = 'skopax_lang=' + opts.lang + '; path=/';
      }
      w.scrollTo = () => {};
      w.Element.prototype.scrollIntoView = function () {};
      w.fetch = async (p) => {
        const url = String(p);
        const ok = (body) => ({ok: true, status: 200, json: async () => JSON.parse(JSON.stringify(body)), text: async () => JSON.stringify(body)});
        if (url.startsWith('/api/me')) return ok({loginEnabled: true, user: 'op@example.com', operator: true, jira: true, teams: [], tags: [], task: {project: 'OPS', projects: ['OPS'], points: 1}});
        if (url.startsWith('/api/actions') || url.startsWith('/api/deploy') || url.startsWith('/api/requests') || url.startsWith('/api/investigations')) return ok([]);
        if (url.startsWith('/api/rev')) return ok({rev: 1});
        if (url.startsWith('/api/state')) return ok(state);
        return {ok: false, status: 404, json: async () => ({})};
      };
    },
  });
  await wait(300);
  return {w: dom.window, doc: dom.window.document, errors};
}
const article = (doc, k) => doc.querySelector('#anoms article.inc[data-key="' + k + '"]');
function expand(a) { if (!a.classList.contains('open')) a.querySelector('.inc-title .fold').click(); }
const under = (art, heading) => {
  const h = [...art.querySelectorAll('h5')].find((x) => x.firstChild && x.firstChild.textContent === heading);
  return h ? h.nextElementSibling : null;
};
const marks = (art) => [...art.querySelectorAll('.earlier')].map((x) => x.textContent);

async function oldFindingsAreMarkedUnderTheirHeadings() {
  //given
  const {w, doc, errors} = await boot();
  const art = article(doc, OLD);

  //when
  expand(art);
  const then = w.dayhm(CARDS[0].assessedAt);

  //then
  assert.strictEqual(under(art, 'What to do').textContent, LINE + then);
  assert.strictEqual(under(art, 'Suspects').textContent, LINE + then);
  assert.strictEqual(art.querySelector('details.dive summary').nextElementSibling.textContent, LINE + w.dayhm(CARDS[0].note.at), 'the note says it inside its fold, under its heading');
  assert.ok(under(art, 'What to do').classList.contains('muted'), 'a quiet text class');
  assert.strictEqual(marks(art).length, 3);
  assert.deepStrictEqual(errors, []);
  w.close();
  return 'findings written before this firing say so under What to do, Suspects and the Investigation heading';
}

async function aFreshCardHasNoMarkAndOddTimesGiveNoMarkAndNoError() {
  //given
  const {w, doc, errors} = await boot();

  //when
  const seen = [FRESH, BARE, 'log|checkout-service|ERROR|odd'].map((k) => { const a = article(doc, k); expand(a); return marks(a); });

  //then
  assert.deepStrictEqual(seen, [[], [], []]);
  assert.deepStrictEqual(errors, []);
  assert.strictEqual(w.earlierAssessment({suspects: ['a'], assessedAt: 5, firstSeen: iso(5)}), null);
  assert.strictEqual(w.earlierAssessment({suspects: ['a'], assessedAt: iso(DAY)}), null);
  assert.strictEqual(w.earlierNote(null), null);
  w.close();
  return 'a fresh card, a card with no assessed time and an unreadable time get no mark and no error';
}

async function onlyTheOldPartIsMarkedAndAPersonsNoteNever() {
  //given
  const {w, doc, errors} = await boot();

  //when
  const byKey = {};
  for (const k of [OLD_NOTE_FRESH_LOOK, OLD_LOOK_FRESH_NOTE, PERSON, BUSINESS]) { const a = article(doc, k); expand(a); byKey[k] = a; }

  //then
  assert.deepStrictEqual(marks(byKey[OLD_NOTE_FRESH_LOOK]), [LINE + w.dayhm(CARDS[4].note.at)], 'old note, fresh suspects: only the note');
  assert.ok(byKey[OLD_NOTE_FRESH_LOOK].querySelector('details.dive .earlier') && !under(byKey[OLD_NOTE_FRESH_LOOK], 'Suspects').classList.contains('earlier'));
  assert.deepStrictEqual(marks(byKey[OLD_LOOK_FRESH_NOTE]), [LINE + w.dayhm(CARDS[5].assessedAt), LINE + w.dayhm(CARDS[5].assessedAt)], 'old suspects, fresh note: What to do and Suspects only');
  assert.strictEqual(byKey[OLD_LOOK_FRESH_NOTE].querySelector('details.dive .earlier'), null);
  assert.deepStrictEqual(marks(byKey[PERSON]), [], "a person's own note is never marked");
  assert.deepStrictEqual(marks(byKey[BUSINESS]), [LINE + w.dayhm(CARDS[6].assessedAt)], 'What to do shows the business sentence there, so only Suspects is marked');
  assert.strictEqual(under(byKey[BUSINESS], 'What to do').classList.contains('earlier'), false);
  assert.deepStrictEqual(errors, []);
  w.close();
  return 'only the old part is marked, a business sentence under What to do is not, and a person note never';
}

async function theTaskTextCarriesTheSameLines() {
  //given
  const {w, doc, errors} = await boot();
  const art = article(doc, OLD), fresh = article(doc, FRESH);

  //when
  expand(art);
  art.querySelector('.jira-btn').click();
  await wait(30);
  const old = doc.getElementById('task-desc').value;
  doc.getElementById('task-no').click();
  expand(fresh);
  fresh.querySelector('.jira-btn').click();
  await wait(30);
  const plain = doc.getElementById('task-desc').value;

  //then
  const then = w.dayhm(CARDS[0].assessedAt);
  assert.ok(old.includes(LINE + w.dayhm(CARDS[0].note.at) + '. Findings: a retry loop'), old);
  assert.ok(old.includes(LINE + then + '. Suspects: one client retried') && old.includes(LINE + then + '. Recommended: ask the client team'), old);
  assert.ok(!plain.includes('earlier firing') && plain.includes('Findings: a retry loop'), plain);
  assert.deepStrictEqual(errors, []);
  w.close();
  return 'the task text starts old findings, suspects and the next step with the same line';
}

async function theLineFollowsThePageLanguage() {
  //given
  const {w, doc, errors} = await boot({lang: 'de'});
  const art = article(doc, OLD);

  //when
  expand(art);
  await wait(30);

  //then
  const shown = marks(art);
  assert.strictEqual(shown.length, 3);
  assert.ok(shown.every((t) => t.startsWith('Aus einem fr\u00fcheren Auftreten, untersucht ')), shown.join(' | '));
  assert.deepStrictEqual(errors, []);
  w.close();
  return 'the line is translated in the page language';
}

(async () => {
  for (const t of [oldFindingsAreMarkedUnderTheirHeadings, aFreshCardHasNoMarkAndOddTimesGiveNoMarkAndNoError, onlyTheOldPartIsMarkedAndAPersonsNoteNever, theTaskTextCarriesTheSameLines, theLineFollowsThePageLanguage]) {
    try { console.log('PASS ' + await t()); } catch (e) { console.log('FAIL ' + t.name + ': ' + (e && e.stack || e)); process.exitCode = 1; }
  }
  process.exit(process.exitCode || 0);
})();
