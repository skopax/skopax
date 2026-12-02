const pageHtml = require('./skopax-page');
const assert = require('assert');
const {JSDOM, VirtualConsole} = require('jsdom');

const TEMPLATE = process.argv[2];
const {short} = require('./skopax-zone');
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const iso = (min) => new Date(Date.now() - min * 60000).toISOString();

function card(key, src, sig, extra) {
  return Object.assign({key, src, sig, svc: key.split('|')[1].split('/').pop(), ns: 'web', label: sig, sev: 'warn', status: 'open', now: 1, firstSeen: iso(60), lastSeen: iso(1)}, extra || {});
}

function state(extra) {
  return {rev: 1, updatedAt: iso(0), sweptIso: iso(1), nextIso: new Date(Date.now() + 59 * 60000).toISOString(), sources: {prom: 'ok'},
    summary: {level: 'warn', headline: 'Typos', points: [], at: iso(1)},
    anomalies: (extra || []).concat([
      card('page-typos|pages//shipping-calculator', 'pagescan', 'page-typos', {url: 'https://shop.example.com/shipping-calculator?amount=1000', what: '1 typo on https://shop.example.com/shipping-calculator?amount=1000: "bettter" \u2192 "better". Found by the page scan.', knownCause: 'the <b>CMS</b> team fixes typos on Fridays'}),
      card('page-typos|pages//gift-cards', 'pagescan', 'page-typos', {status: 'cleared', clearedAt: iso(30), sev: 'info'}),
      card('page-layout|pages//garden-chairs', 'pagescan', 'page-layout', {gone: {status: 404, since: '2026-11-09T12:45:00Z'}}),
      card('log|members/sms-sender|ERROR', 'logs', 'log', {sev: 'crit'}),
    ]),
    services: [], history: [], logTop: [], routes: [], cloudflare: {checks: [], edge: [], certs: []}, pmm: [], deploys: []};
}

async function boot(hash, extra) {
  const errors = [];
  const vc = new VirtualConsole();
  vc.on('jsdomError', (e) => errors.push(String(e.message || e)));
  const html = pageHtml(TEMPLATE).replace('/*__SKOPAX_DATA__*/', JSON.stringify(state(extra)));
  const dom = new JSDOM(html, {
    url: 'https://skopax.example.com/' + hash, runScripts: 'dangerously', pretendToBeVisual: true, virtualConsole: vc,
    beforeParse(w) {
      w.scrollTo = () => {};
      w.Element.prototype.scrollIntoView = function () {};
      w.fetch = async (path) => {
        const p = String(path);
        const ok = (body) => ({ok: true, status: 200, json: async () => JSON.parse(JSON.stringify(body)), text: async () => JSON.stringify(body)});
        if (p.startsWith('/api/me')) return ok({loginEnabled: true, user: null, operator: false});
        if (p.startsWith('/api/actions') || p.startsWith('/api/deploy-reports')) return ok([]);
        if (p.startsWith('/api/rev')) return ok({rev: 1});
        if (p.startsWith('/api/nodes')) return ok({nodes: []});
        return {ok: false, status: 404, json: async () => ({})};
      };
    },
  });
  await wait(300);
  const doc = dom.window.document;
  return {w: dom.window, doc, errors,
    shown: () => [...doc.querySelectorAll('#anoms article.inc')].map((c) => c.dataset.key),
    chip: (t) => doc.querySelector('#bf-lists .fb-i[data-type="' + t + '"]'),
    note: () => doc.getElementById('filter-note')};
}

async function aLinkOpensTheFilterAndTypeAndTheChipsKeepTheLinkCurrent() {
  //given
  const {w, doc, errors, shown, chip, note} = await boot('#t=anoms/all/page-typos');

  //then
  assert.deepStrictEqual(shown(), ['page-typos|pages//shipping-calculator', 'page-typos|pages//gift-cards'], 'all typo cards, open and cleared');
  assert.ok(note().classList.contains('on') && /Showing All \u00b7 Typos\s*2/.test(note().querySelector('.fn-cur').textContent));
  assert.strictEqual(chip('page-typos').getAttribute('aria-checked'), 'true');
  assert.deepStrictEqual([...doc.querySelectorAll('#fb-m-type .fb-i[data-type]')].map((b) => [b.querySelector('.lbl').textContent, b.querySelector('.count').textContent]),
    [['Typos', '2'], ['Layout', '1'], ['Log errors', '1']], 'the types on the page, most cards first, with readable names');
  assert.strictEqual(w.location.hash, '#t=anoms/all/page-typos');

  //when
  chip('page-typos').click();
  chip('page-layout').click();

  //then
  assert.deepStrictEqual(shown(), ['page-layout|pages//garden-chairs']);
  assert.strictEqual(w.location.hash, '#t=anoms/all/page-layout', 'the link follows the chip');

  //when
  chip('page-layout').click();

  //then
  assert.strictEqual(shown().length, 4, 'a second click shows every type again');
  assert.strictEqual(w.location.hash, '#t=anoms/all', 'All is written out, since Open is the default');
  assert.deepStrictEqual(errors, []);
  w.close();
  console.log('PASS #t=anoms/all/page-typos opens All with Typos, a type chip filters and updates the link, a second click clears it');
}

async function anOpenTypeWithNothingOpenSaysSoAndEveryTypeClearsIt() {
  //given
  const {w, doc, errors, shown, chip, note} = await boot('#t=anoms/open/page-layout');

  //when
  chip('page-layout').click();
  chip('page-typos').click();
  const typos = shown();
  doc.querySelector('#bf-lists .fb-i[data-f="cleared"]').click();
  const cleared = shown();
  const hash = w.location.hash;
  doc.querySelector('#bf-lists .fb-w[data-g="type"] .fb-x').click();

  //then
  assert.deepStrictEqual(typos, ['page-typos|pages//shipping-calculator'], 'Open with Typos: only the open typo');
  assert.deepStrictEqual(cleared, ['page-typos|pages//gift-cards'], 'the type stays while the filter changes');
  assert.strictEqual(hash, '#t=anoms/cleared/page-typos');
  assert.ok(!/Typos/.test(note().textContent) && w.location.hash === '#t=anoms/cleared', 'The Type list clear clears only the type');
  assert.deepStrictEqual(errors, []);
  w.close();
  console.log('PASS the type survives a filter change, the link carries both, and The Type list clear clears only the type');
}

async function anEmptyTypeExplainsAndACardLinkIsNeverHiddenByTheType() {
  //given
  const {w, doc, errors, shown} = await boot('#t=anoms/open/cert-expiry');

  //when
  const empty = doc.querySelector('#anoms .empty-card').textContent;
  w.location.hash = '#a=' + encodeURIComponent('log|members/sms-sender|ERROR');
  w.dispatchEvent(new w.HashChangeEvent('hashchange'));
  await wait(50);

  //then
  assert.ok(/No open Certificates cards here: All shows the stopped, muted and cleared ones too\./.test(empty));
  assert.ok(shown().includes('log|members/sms-sender|ERROR'), 'a card link drops a type that would hide the card');
  assert.ok(doc.querySelector('#anoms article.inc.linked'));
  assert.deepStrictEqual(errors, []);
  w.close();
  console.log('PASS a type with no open cards explains itself, and a card link clears a type that would hide the card');
}

async function aShortTypeLinkOpensOpenWithThatType() {
  //given
  const {w, errors, shown} = await boot('#t=anoms/page-typos');

  //then
  assert.deepStrictEqual(shown(), ['page-typos|pages//shipping-calculator']);
  assert.strictEqual(w.location.hash, '#t=anoms/open/page-typos', 'the link is written out in full');
  assert.deepStrictEqual(errors, []);
  w.close();
  console.log('PASS #t=anoms/page-typos opens Open with Typos and writes the full link');
}

async function typeCountsFollowTheFilterAndTheViewCopiesItsLink() {
  //given
  const {w, doc, errors, chip, note} = await boot('#t=anoms/cleared');
  const types = () => [...doc.querySelectorAll('#fb-m-type .fb-i[data-type]')].map((b) => [b.dataset.type, b.querySelector('.count').textContent]);
  let copied = null;
  Object.defineProperty(w.navigator, 'clipboard', {configurable: true, value: {writeText: async (t) => { copied = t; }}});

  //then
  assert.deepStrictEqual(types(), [['page-typos', '1']], 'under Cleared only the cleared typo counts, other types are not offered');

  //when
  doc.querySelector('#bf-lists .fb-i[data-f="open"]').click();

  //then
  assert.deepStrictEqual(types(), [['page-layout', '1'], ['log', '1'], ['page-typos', '1']], 'under Open the open cards count, ties by name');

  //when
  chip('page-layout').click();

  //when
  doc.getElementById('copy-f').click();
  await wait(20);

  //then
  assert.strictEqual(copied, 'https://skopax.example.com/#t=anoms/open/page-layout');
  assert.ok(/Copied/.test(doc.getElementById('copy-f').textContent));
  assert.strictEqual(types().length, 3, 'every type stays listed with the active one pressed');
  assert.ok(note().querySelector('#copy-f'), 'the filter line keeps its Copy link');
  assert.deepStrictEqual(errors, []);
  w.close();
  console.log('PASS type counts follow the chosen filter, the Types group folds to the active type, and Copy link copies the filter and type link');
}

async function aPageCardOpensItsPageFromTheHeadAndFromItsText() {
  //given
  const {w, doc, errors} = await boot('#t=anoms/open');
  const cardOf = (k) => doc.querySelector('#anoms article.inc[data-key="' + k + '"]');
  const page = cardOf('page-typos|pages//shipping-calculator');

  //then
  const head = page.querySelector('.inc-title a.open-page');
  assert.ok(head, 'the folded head carries the page link');
  assert.strictEqual(head.getAttribute('href'), 'https://shop.example.com/shipping-calculator?amount=1000');
  assert.strictEqual(head.getAttribute('target'), '_blank');
  assert.ok(/Open page/.test(head.textContent));
  assert.ok(!page.classList.contains('open'), 'the card is still folded');

  //when
  head.click();

  //then
  assert.ok(!page.classList.contains('open'), 'clicking the link does not unfold the card');
  const inText = page.querySelector('.what a');
  assert.strictEqual(inText && inText.getAttribute('href'), 'https://shop.example.com/shipping-calculator?amount=1000', 'the URL in the card text is a link');
  assert.strictEqual(page.querySelector('.known').textContent, 'Known cause \u00b7 the <b>CMS</b> team fixes typos on Fridays', 'a known cause from the plug-in shows as text');
  assert.ok(!cardOf('log|members/sms-sender|ERROR').querySelector('.known'), 'a card without one shows none');
  assert.ok(!cardOf('page-layout|pages//garden-chairs').querySelector('a.open-page'), 'a card without a url gets no link');
  assert.ok(!cardOf('log|members/sms-sender|ERROR').querySelector('a.open-page'));
  const gone = cardOf('page-layout|pages//garden-chairs');
  assert.strictEqual(gone.querySelector('.inc-tags .page-gone').textContent, 'Page gone \u00b7 404', 'a removed page says so in the tag row');
  assert.strictEqual(gone.querySelector('.card-todo p').textContent, 'The page answers HTTP 404 since ' + short('2026-11-09T12:45:00Z') + ': if it was taken down on purpose, Resolve this card.', 'What to do says what to do about a gone page');
  assert.ok(!page.querySelector('.page-gone') && !page.querySelector('.card-todo'), 'a live page gets neither');
  assert.deepStrictEqual(errors, []);
  w.close();
  console.log('PASS a page card opens its page from the folded head and from the URL in its text');
}

async function everyPluginSigHasAReadableTypeNameAndOldPageGlobalsAreGone() {
  //given
  const t = await boot('');
  const w = t.w;

  //when
  const names = ['no-access', 'db-disk', 'hpa-max', 'jvm-heap', 'apm-fail', 'airbyte-failed', 'varnish-fields', 'varnish-cache-fields', 'logflow-fields', 'csp-fields',
    'lf-errors', 'cf-health', 'edge-conn', 'kafka-broker', 'redis-down', 'qan-load', 'pg-saturation', 'mongo-state', 'logs-stopped'].map((x) => [x, w.typeName(x)]);

  //then
  names.forEach(([sig, name]) => assert.ok(name !== sig.replace(/-/g, ' ') && /^[A-Z]/.test(name), sig + ' shows as ' + name));
  assert.strictEqual(w.typeName('no-access'), 'No access');
  for (const old of ['CAP', 'LF', 'KF', 'kfK', 'AB', 'abAll', 'EG', 'egAll', 'JB', 'jbAll']) assert.strictEqual(typeof w[old], 'undefined', old + ' is not a page global any more');
  w.close();
  console.log('PASS every plug-in signature has a readable type name, and the old section globals are gone');
}

async function aLinkPartNamedLikeAnObjectMemberLeavesTheFilterEmptyAndNamesStayPlain() {
  //given
  for (const part of ['constructor', 'toString', '__proto__', 'valueOf', 'hasOwnProperty', 'state:constructor']) {
    const {w, errors, shown, note} = await boot('#t=anoms/all/' + part);

    //then
    assert.strictEqual(w.typeF, '', part + ' leaves the filter empty');
    assert.strictEqual(shown().length, 4, part + ' shows every card');
    assert.ok(!note().querySelector('.fn-cur') || !/function|Object/.test(note().textContent), part + ' shows no odd label');
    assert.deepStrictEqual(errors, [], part + ' throws nothing');
    w.close();
  }

  //given
  const {w, errors} = await boot('');
  const typed = w.ALL.concat(w.CARDS)[0];

  //when
  const names = ['constructor', 'toString', '__proto__', 'tag:constructor', 'who:constructor', 'state:constructor', 'sev:constructor', 'tag:__proto__'].map((t) => w.typeName(t));
  const hits = ['constructor', 'toString', '__proto__', 'tag:constructor'].map((t) => w.typeIs(typed, t));

  //then
  names.forEach((n) => assert.strictEqual(typeof n, 'string', 'a name is always text, got ' + typeof n));
  assert.deepStrictEqual(names.slice(0, 3), ['constructor', 'toString', '__proto__']);
  assert.ok(hits.every((h) => h === false), 'no card matches a name the page does not own');
  assert.strictEqual(w.typeName('page-typos'), 'Typos');
  assert.strictEqual(w.typeName('access'), 'No access');
  assert.strictEqual(w.typeName('state:firing'), 'Firing');
  assert.strictEqual(w.typeName('who:none'), 'Unassigned');
  assert.deepStrictEqual(errors, []);
  w.close();
  console.log('PASS a link part named like an Object member leaves the filter empty, and every name lookup reads own entries only');
}

async function aCardWhoseSeverityAndSourceAreObjectMembersRendersNormally() {
  //given
  const odd = card('log|odd/constructor|ERROR', 'constructor', 'constructor', {sev: 'warn', svc: 'odd', label: 'Odd'});
  const {w, doc, errors, shown} = await boot('#t=anoms/all', [odd]);

  //then
  assert.ok(shown().indexOf('log|odd/constructor|ERROR') >= 0, 'the card is on the board');
  const html = doc.getElementById('anoms').innerHTML;
  assert.ok(!/undefined|function /.test(html), 'no undefined class or function text in the board');
  assert.strictEqual(w.sourceLabel({source: 'constructor'}), 'constructor');
  assert.strictEqual(w.sourceLabel({source: 'toString', requestedBy: 'a@example.com'}), 'toString');
  assert.ok(!/undefined/.test(w.state('constructor', '')), 'sev and state helpers fall back');
  assert.deepStrictEqual(errors, []);
  w.close();
  console.log('PASS a card whose severity and source are Object member names renders a normal label with no undefined class');
}

(async () => {
  await aPageCardOpensItsPageFromTheHeadAndFromItsText();
  await typeCountsFollowTheFilterAndTheViewCopiesItsLink();
  await aShortTypeLinkOpensOpenWithThatType();
  await aLinkOpensTheFilterAndTypeAndTheChipsKeepTheLinkCurrent();
  await anOpenTypeWithNothingOpenSaysSoAndEveryTypeClearsIt();
  await anEmptyTypeExplainsAndACardLinkIsNeverHiddenByTheType();
  await everyPluginSigHasAReadableTypeNameAndOldPageGlobalsAreGone();
  await aLinkPartNamedLikeAnObjectMemberLeavesTheFilterEmptyAndNamesStayPlain();
  await aCardWhoseSeverityAndSourceAreObjectMembersRendersNormally();
})().catch((e) => { console.error('FAIL', e.message); console.error(e); process.exit(1); });
