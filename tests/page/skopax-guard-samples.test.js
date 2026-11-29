const assert = require('assert');
const fs = require('fs');
const path = require('path');
const {boot, settings, wait, iso} = require('./skopax-ai-kit');

const TEMPLATE = process.argv[2];
const URLS = '/api/admin/guard-samples';
const GSM_INTRO = 'Guard samples are what the guard saw on each check: the question and, for answers, the answer and the tool data digest. They are kept only while Keep guard samples (days) is above 0, and private chats are never kept. Every load and every delete is recorded in the activity log.';
const GSM_OFF = 'Keeping samples is off. Set Keep guard samples (days) in the Models card above to a number above 0 to start keeping them.';
const GSM_MORE = 'There may be more: only the newest 1000 samples are loaded. Pick fewer days or one kind to see the rest.';
const GSM_BODY = 'This removes every kept guard sample for everyone and cannot be undone.';
const STRINGS = ['Guard samples', 'Days', 'Both', 'Question checks', 'Answer checks', 'Load samples', 'Download (JSON Lines)', 'Delete all samples', 'Verdict', 'Category', 'Masked', 'Answer', 'Tool data digest', 'Context',
  '{n} sample loaded', '{n} samples loaded', '{n} sample deleted', '{n} samples deleted', 'Delete all guard samples?', 'The samples could not be loaded.', 'The samples could not be deleted. Nothing was removed.',
  'No samples were kept in this period.', '(empty)', 'The samples were deleted.', GSM_INTRO, GSM_OFF, GSM_MORE, GSM_BODY];

const CHANGED = ['Guard samples', 'Load samples', 'Delete all samples', 'Download (JSON Lines)', 'Delete all guard samples?', 'No samples were kept in this period.'];

function keepItem(days) {
  return {key: 'guard.keep-samples-days', group: 'Investigator', card: 'Models', label: 'Keep guard samples (days)', help: 'Keeps what the guard saw', kind: 'int', live: true, value: String(days), base: '0', default: '0',
    low: 0, high: 30, source: 'default', by: null, at: null};
}

const question = (n, extra) => Object.assign({id: 'smp' + n, at: iso(n * 5), kind: 'question', model: 'gpt-6.2-sol', mode: 'enforce', verdict: 'pass', category: 'none', masked: 0, question: 'Why is checkout-service slow? #' + n}, extra || {});
const answer = (n, extra) => Object.assign(question(n, {kind: 'answer', question: 'Is shop healthy? #' + n, answer: 'Line one\nLine two  indented\n\nLine four', digest: 'rows=3\n  cpu=0.5', context: 'ctx a\nctx b', masked: 2, verdict: 'hold', category: 'leak'}), extra || {});

function serve(w, o) {
  const orig = w.fetch, seen = {calls: [], answers: o.answers || [], hold: null, deleted: 4, status: 200, delStatus: 200};
  w.fetch = async (p0, init) => {
    const p = String(p0), method = (init && init.method) || 'GET';
    if (!p.startsWith(URLS)) return orig(p0, init);
    seen.calls.push([method, p]);
    if (seen.hold) await seen.hold;
    const status = method === 'DELETE' ? seen.delStatus : seen.status;
    if (status !== 200) return {ok: false, status, json: async () => ({detail: 'no'})};
    const body = method === 'DELETE' ? {deleted: seen.deleted} : seen.rows;
    return {ok: true, status: 200, json: async () => JSON.parse(JSON.stringify(body)), text: async () => JSON.stringify(body)};
  };
  seen.rows = o.rows || [];
  return seen;
}

async function start(o) {
  const opts = o || {};
  const b = await boot(TEMPLATE, {hash: '#t=settings/ai-guard', items: settings().concat([keepItem(opts.days === undefined ? 7 : opts.days)]), lang: opts.lang});
  const srv = serve(b.w, opts);
  return Object.assign(b, {samples: srv});
}

const sec = (doc) => doc.getElementById('gsm');
const sel = (doc, id) => doc.getElementById(id);
const pick = (w, node, v) => { node.value = v; node.dispatchEvent(new w.Event('change', {bubbles: true})); };
const text = (n) => n.textContent.replace(/\s+/g, ' ').trim();
const dayStamp = (w) => { const d = new w.Date(), z = (n) => String(n).padStart(2, '0'); return d.getFullYear() + '-' + z(d.getMonth() + 1) + '-' + z(d.getDate()); };

async function load(b) {
  sel(b.doc, 'gsm-load').click();
  await wait(60);
}

async function nothingIsFetchedAtOpenAndTheSectionSitsAfterTheGuardSettingsCard() {
  //given
  const b = await start({});

  //when
  const s = sec(b.doc), row = b.doc.querySelector('.adm-row[data-key="guard.keep-samples-days"]');
  const card = row.closest('.adm-card');
  const days = [...sel(b.doc, 'gsm-days').options].map((o) => [o.value, o.selected]);
  const kinds = [...sel(b.doc, 'gsm-kind').options].map((o) => [o.value, o.textContent]);

  //then
  assert.ok(s, 'the Investigator tab has a Guard samples section');
  assert.strictEqual(card.nextElementSibling, s, 'directly after the card with the guard settings');
  assert.strictEqual(s.querySelector('h4').textContent, 'Guard samples');
  assert.deepStrictEqual(b.calls.filter((c) => c[1].startsWith(URLS)), [], 'opening the page reads nothing, every read is recorded');
  assert.deepStrictEqual(b.samples.calls, []);
  assert.deepStrictEqual(days, [['1', false], ['7', true], ['30', false]]);
  assert.deepStrictEqual(kinds, [['', 'Both'], ['question', 'Question checks'], ['answer', 'Answer checks']]);
  assert.ok(/private chats are never kept/.test(text(s.querySelector('.gsm-intro'))), 'a line says what samples are and that private chats are never kept');
  assert.strictEqual(sel(b.doc, 'gsm-load').textContent, 'Load samples');
  assert.strictEqual(sel(b.doc, 'gsm-dl').disabled, true, 'nothing to download before a load');
  assert.strictEqual(s.querySelector('table'), null);
  assert.deepStrictEqual(b.errors, []);
  b.dom.window.close();
  return 'nothing is fetched when the page opens; the section follows the guard settings card with its line and controls, and Download is disabled';
}

async function everyControlCombinationAsksForUpToAThousandRows() {
  //given
  const b = await start({});
  const want = [];

  //when
  for (const d of ['1', '7', '30']) {
    for (const k of ['', 'question', 'answer']) {
      pick(b.w, sel(b.doc, 'gsm-days'), d);
      pick(b.w, sel(b.doc, 'gsm-kind'), k);
      await load(b);
      want.push(['GET', URLS + '?days=' + d + (k ? '&kind=' + k : '') + '&limit=1000']);
    }
  }

  //then
  assert.deepStrictEqual(b.samples.calls, want);
  assert.deepStrictEqual(b.errors, []);
  b.dom.window.close();
  return 'each of the nine Days and Kind combinations sends its own URL with limit 1000, and Both sends no kind';
}

async function theTableListsTheRowsAndARowOpensToTheFullTexts() {
  //given
  const long = 'x'.repeat(130);
  const rows = [question(1, {question: long}), answer(2)];
  const b = await start({rows});

  //when
  await load(b);
  const trs = [...b.doc.querySelectorAll('#gsm tbody tr.gsm-row')];
  const heads = [...b.doc.querySelectorAll('#gsm thead th')].map((t) => t.textContent);
  const first = [...trs[0].children].map((c) => c.textContent);
  const status = text(b.doc.querySelector('#gsm .gsm-msg'));
  const closedBefore = b.doc.querySelectorAll('#gsm tr.gsm-detail:not([hidden])').length;
  trs[1].querySelector('button.gsm-open').click();
  const open = b.doc.querySelector('#gsm tr.gsm-detail:not([hidden])');
  const blocks = [...open.querySelectorAll('pre')].map((p) => p.textContent);
  const labels = [...open.querySelectorAll('.gsm-k')].map((p) => p.textContent);
  trs[0].querySelector('button.gsm-open').click();
  const questionOnly = [...b.doc.querySelectorAll('#gsm tr.gsm-detail:not([hidden]) pre')].map((p) => p.textContent);

  //then
  assert.deepStrictEqual(heads, ['When', 'Kind', 'Model', 'Mode', 'Verdict', 'Category', 'Masked', 'Question']);
  assert.deepStrictEqual(first.slice(1, 7), ['Question', 'gpt-6.2-sol', 'enforce', 'pass', 'none', '0']);
  assert.strictEqual(first[7].length, 121, 'the first 120 characters and an ellipsis');
  assert.strictEqual(first[7], 'x'.repeat(120) + '\u2026');
  assert.strictEqual(status, '2 samples loaded');
  assert.strictEqual(closedBefore, 0);
  assert.deepStrictEqual(labels, ['Question', 'Answer', 'Tool data digest', 'Context']);
  assert.deepStrictEqual(blocks, [rows[1].question, rows[1].answer, rows[1].digest, rows[1].context], 'the full texts, line breaks kept');
  assert.ok(open.querySelector('pre').classList.contains('gsm-block'));
  assert.deepStrictEqual(questionOnly, [long, rows[1].question, rows[1].answer, rows[1].digest, rows[1].context], 'a second row opens too, and both stay open');
  assert.strictEqual(trs[1].querySelector('button.gsm-open').getAttribute('aria-expanded'), 'true');
  assert.deepStrictEqual(b.errors, []);
  b.dom.window.close();
  return 'the table has the eight columns, a long question is cut at 120 characters, and a row opens to the full question, answer, digest and context';
}

async function exactlyAThousandRowsSaysThereMayBeMore() {
  //given
  const many = Array.from({length: 1000}, (_, n) => question(n));
  const b = await start({rows: many});

  //when
  await load(b);
  const msg = text(b.doc.querySelector('#gsm .gsm-msg')), more = b.doc.querySelector('#gsm .gsm-more');
  b.samples.rows = many.slice(0, 999);
  await load(b);
  const after = text(b.doc.querySelector('#gsm .gsm-msg')), none = b.doc.querySelector('#gsm .gsm-more');

  //then
  assert.ok(msg.startsWith('1000 samples loaded'), msg);
  assert.ok(more && /may be more/.test(more.textContent), 'a full thousand may be cut off');
  assert.strictEqual(after, '999 samples loaded');
  assert.strictEqual(none, null);
  assert.deepStrictEqual(b.errors, []);
  b.dom.window.close();
  return 'exactly 1000 rows add a note that there may be more, 999 do not';
}

async function sampleTextIsOnlyEverPlacedAsInertText() {
  //given
  const evil = ['<img src=x onerror=window.__pwn=1>', '<script>window.__pwn=2</script>', '"><svg onload=window.__pwn=3>', "' onmouseover='window.__pwn=4", 'javascript:window.__pwn=5', 'Download CSV', '{n} samples loaded'];
  const rows = evil.map((v, n) => answer(n, {id: 'e' + n, question: v, answer: v, digest: v, context: v, model: v, mode: v, verdict: v, category: v}));
  const b = await start({rows, lang: 'tr'});

  //when
  await load(b);
  b.doc.querySelectorAll('#gsm button.gsm-open').forEach((x) => x.click());
  const all = [...b.doc.querySelectorAll('#gsm *')];
  const attrs = all.flatMap((n) => [...n.attributes].map((a) => n.tagName + ':' + a.name + '=' + a.value));
  const cells = [...b.doc.querySelectorAll('#gsm tr.gsm-row')].map((r) => [...r.children].slice(2, 8).map((c) => c.textContent));
  const previews = [...b.doc.querySelectorAll('#gsm tr.gsm-row')].map((r) => r.lastElementChild.textContent);
  const blocks = [...b.doc.querySelectorAll('#gsm pre')].map((p) => p.textContent);

  //then
  assert.deepStrictEqual(b.doc.querySelectorAll('#gsm img, #gsm script, #gsm svg, #gsm a, #gsm iframe').length, 0, 'no element is built from sample text');
  assert.strictEqual(b.w.__pwn, undefined, 'nothing ran');
  assert.deepStrictEqual(attrs.filter((a) => /<|onerror|onload|onmouseover|javascript|__pwn/.test(a)), [], 'no attribute holds sample text');
  assert.deepStrictEqual(previews, evil, 'the question preview is the exact text');
  assert.deepStrictEqual(cells.map((c) => c[0]), evil, 'the model cell is the exact text');
  assert.deepStrictEqual(cells.map((c) => c.slice(1, 5)), evil.map((v) => [v, v, v, '2']));
  assert.deepStrictEqual(blocks, evil.flatMap((v) => [v, v, v, v]), 'the detail blocks are the exact text and are never translated');
  assert.deepStrictEqual(b.errors, []);
  b.dom.window.close();
  return 'sample text with markup, scripts, quotes and translation keys is only ever shown as plain text: no element, no attribute, no translation';
}

async function theJsonLinesDownloadIsTheLoadedRowsAndNeedsNoSecondRequest() {
  //given
  const rows = [question(1, {question: 'caf\u00e9 \u2028 "q"'}), answer(2, {answer: 'a\u2029b'}), question(3, {extra: 'kept'})];
  const b = await start({rows});
  const got = [];
  b.w.URL.createObjectURL = (blob) => { got.push({blob}); return 'blob:samples'; };
  b.w.URL.revokeObjectURL = () => {};
  b.w.HTMLAnchorElement.prototype.click = function () { got[got.length - 1].name = this.download; got[got.length - 1].href = this.href; };
  const before = b.doc.getElementById('gsm-dl').disabled;

  //when
  await load(b);
  const during = b.doc.getElementById('gsm-dl').disabled, asked = b.samples.calls.length;
  b.doc.getElementById('gsm-dl').click();
  const body = await got[0].blob.text();
  const lines = body.split('\n');

  //then
  assert.deepStrictEqual([before, during], [true, false]);
  assert.strictEqual(got.length, 1);
  assert.strictEqual(got[0].name, 'guard-samples-' + dayStamp(b.w) + '.jsonl');
  assert.ok(/^guard-samples-\d{4}-\d{2}-\d{2}\.jsonl$/.test(got[0].name));
  assert.strictEqual(got[0].href, 'blob:samples', 'nothing from a sample is in the URL');
  assert.strictEqual(lines.length, 4, 'one line per row and a closing line break');
  assert.strictEqual(lines[3], '');
  assert.deepStrictEqual(lines.slice(0, 3), rows.map((r) => JSON.stringify(r).replace(/\u2028/g, '\\u2028').replace(/\u2029/g, '\\u2029')), 'each line is the row, with the two line separators escaped');
  assert.ok(!/[\u2028\u2029]/.test(body), 'no raw line separator can cut a row');
  assert.ok(lines[0].includes('\\u2028') && lines[1].includes('\\u2029'));
  assert.deepStrictEqual(lines.slice(0, 3).map((l) => JSON.parse(l)), rows, 'each line parses back to the exact API row');
  assert.deepStrictEqual(Object.keys(JSON.parse(lines[1])), Object.keys(rows[1]));
  assert.strictEqual(b.samples.calls.length, asked, 'no second request');
  assert.ok(/ndjson|jsonl|json/.test(got[0].blob.type));
  assert.deepStrictEqual(b.errors, []);
  b.dom.window.close();
  return 'Download (JSON Lines) is disabled before a load, then saves one JSON object per loaded row from memory under a dated name, with no request and nothing from a sample in a URL';
}

async function deleteAsksFirstCancelSendsNothingAndConfirmEmptiesTheTable() {
  //given
  const b = await start({rows: [question(1), answer(2)]});
  await load(b);
  const del = b.doc.getElementById('gsm-del'), wrap = b.doc.getElementById('cf-wrap');

  //when
  del.click();
  await wait(20);
  const asked = [wrap.hidden, b.doc.getElementById('cf-title').textContent, b.doc.getElementById('cf-text').textContent, b.doc.getElementById('cf-yes').textContent];
  b.doc.getElementById('cf-no').click();
  await wait(40);
  const afterCancel = [b.samples.calls.filter((c) => c[0] === 'DELETE').length, b.doc.querySelectorAll('#gsm tr.gsm-row').length];
  del.click();
  await wait(20);
  b.doc.getElementById('cf-yes').click();
  await wait(80);
  const sent = b.samples.calls.filter((c) => c[0] === 'DELETE');

  //then
  assert.deepStrictEqual(asked.slice(0, 2), [false, 'Delete all guard samples?']);
  assert.ok(/every kept (guard )?sample for everyone/.test(asked[2]) && /cannot be undone/.test(asked[2]), asked[2]);
  assert.strictEqual(asked[3], 'Delete all samples');
  assert.deepStrictEqual(afterCancel, [0, 2], 'cancel sends nothing and keeps the table');
  assert.deepStrictEqual(sent, [['DELETE', URLS]]);
  assert.strictEqual(b.doc.querySelectorAll('#gsm tr.gsm-row').length, 0, 'the table is empty');
  assert.strictEqual(b.doc.querySelector('#gsm table'), null);
  assert.strictEqual(text(b.doc.querySelector('#gsm .gsm-msg')), '4 samples deleted');
  assert.strictEqual(b.doc.getElementById('gsm-dl').disabled, true);
  assert.deepStrictEqual(b.errors, []);
  b.dom.window.close();
  return 'Delete all samples asks first (cancel sends nothing), then sends DELETE, shows the count removed and empties the table';
}

async function aDeleteAnswerWithoutACountSaysSoWithoutANumber() {
  //given
  const b = await start({rows: [question(1)]});
  await load(b);
  const orig = b.w.fetch;
  b.w.fetch = async (p, init) => (init && init.method === 'DELETE' && String(p).startsWith(URLS)) ? {ok: true, status: 200, json: async () => ({})} : orig(p, init);

  //when
  b.doc.getElementById('gsm-del').click();
  await wait(20);
  b.doc.getElementById('cf-yes').click();
  await wait(80);

  //then
  assert.strictEqual(text(b.doc.querySelector('#gsm .gsm-msg')), 'The samples were deleted.');
  assert.strictEqual(b.doc.querySelectorAll('#gsm tr.gsm-row').length, 0);
  assert.deepStrictEqual(b.errors, []);
  b.dom.window.close();
  return 'a delete answer without a valid count says the samples were deleted, with no number';
}

async function aFailedDeleteShowsAnErrorAndKeepsTheTable() {
  //given
  const b = await start({rows: [question(1)]});
  await load(b);
  b.samples.delStatus = 500;

  //when
  b.doc.getElementById('gsm-del').click();
  await wait(20);
  b.doc.getElementById('cf-yes').click();
  await wait(80);

  //then
  assert.strictEqual(b.doc.querySelectorAll('#gsm tr.gsm-row').length, 1, 'nothing is removed from the view');
  assert.strictEqual(text(b.doc.querySelector('#gsm .gsm-err')), 'The samples could not be deleted. Nothing was removed.');
  assert.strictEqual(b.doc.getElementById('gsm-dl').disabled, false);
  assert.deepStrictEqual(b.errors, []);
  b.dom.window.close();
  return 'a failed delete shows an error line and leaves the loaded table as it was';
}

async function emptyAndFailedLoadsSayWhatHappened() {
  //given
  const off = await start({days: 0, rows: []});
  const on = await start({days: 7, rows: []});
  const bad = await start({days: 7, rows: []});
  bad.samples.status = 500;

  //when
  await load(off);
  await load(on);
  await load(bad);
  const say = (b) => text(b.doc.querySelector('#gsm .gsm-msg'));

  //then
  assert.ok(/Keeping samples is off/.test(say(off)) && /Keep guard samples \(days\)/.test(say(off)), say(off));
  assert.strictEqual(say(on), 'No samples were kept in this period.');
  assert.strictEqual(say(bad), 'The samples could not be loaded.');
  assert.ok(!/No samples|none/i.test(say(bad)), 'a failure never says there are none');
  assert.ok(!bad.doc.querySelector('#gsm table') && !on.doc.querySelector('#gsm table'));
  [off, on, bad].forEach((b) => { assert.deepStrictEqual(b.errors, []); b.dom.window.close(); });
  return 'an empty load says keeping is off (days 0) or that none were kept in the period, and a failed load says it could not be loaded';
}

async function aNoAccessAnswerClearsTheLoadedSamples() {
  //given
  const b = await start({rows: [answer(1), question(2)]});
  await load(b);
  b.doc.querySelector('#gsm button.gsm-open').click();
  const had = b.doc.querySelectorAll('#gsm tr.gsm-row').length;

  //when
  b.samples.status = 403;
  await load(b);
  const after = [b.doc.querySelectorAll('#gsm tr.gsm-row').length, b.doc.querySelectorAll('#gsm pre').length, b.doc.getElementById('gsm-dl').disabled, text(b.doc.querySelector('#gsm .gsm-msg'))];
  b.samples.status = 200;
  b.samples.delStatus = 401;
  await load(b);
  b.doc.getElementById('gsm-del').click();
  await wait(20);
  b.doc.getElementById('cf-yes').click();
  await wait(80);
  const denied = [b.doc.querySelectorAll('#gsm tr.gsm-row').length, text(b.doc.querySelector('#gsm .gsm-msg'))];

  //then
  assert.strictEqual(had, 2);
  assert.deepStrictEqual(after.slice(0, 3), [0, 0, true]);
  assert.ok(/^Admins only/.test(after[3]), after[3]);
  assert.deepStrictEqual(denied[0], 0);
  assert.ok(/^Admins only/.test(denied[1]), denied[1]);
  assert.deepStrictEqual(b.errors, []);
  b.dom.window.close();
  return 'a 403 on load or a 401 on delete shows the usual Admins only line and clears every loaded sample';
}

async function losingAdminClearsTheLoadedSamples() {
  //given
  const b = await start({rows: [answer(1)]});
  await load(b);

  //when
  b.w.setAdminAccess(false);
  b.w.setAdminAccess(true);
  await wait(300);
  const s = sec(b.doc);

  //then
  assert.ok(s, 'the section is drawn again');
  assert.strictEqual(s.querySelectorAll('tr.gsm-row').length + s.querySelectorAll('table').length, 0, 'nothing loaded survives losing admin');
  assert.strictEqual(b.doc.getElementById('gsm-dl').disabled, true);
  assert.deepStrictEqual(b.errors, []);
  b.dom.window.close();
  return 'losing the admin role drops the loaded samples';
}

async function aLoadInFlightIsNotRepaintedOverByTheNextRender() {
  //given
  const b = await start({rows: [question(1)]});
  let release;
  b.samples.hold = new Promise((r) => { release = r; });

  //when
  sel(b.doc, 'gsm-load').click();
  await wait(20);
  const busy = [sel(b.doc, 'gsm-load').disabled, text(b.doc.querySelector('#gsm .gsm-msg'))];
  release();
  await wait(60);

  //then
  assert.deepStrictEqual(busy, [true, 'Loading\u2026']);
  assert.strictEqual(b.doc.querySelectorAll('#gsm tr.gsm-row').length, 1);
  assert.deepStrictEqual(b.errors, []);
  b.dom.window.close();
  return 'while loading, the button is disabled and says Loading, then the table appears';
}

async function theSectionTextsAreTranslatedInEveryPack() {
  //given
  const root = path.join(__dirname, '..', '..', 'skopax', 'locale');
  const packs = ['de', 'es', 'fr', 'tr'].map((l) => [l, JSON.parse(fs.readFileSync(path.join(root, l, 'page.json'), 'utf8')).page]);

  //when
  const missing = packs.map(([l, p]) => [l, STRINGS.filter((k) => !p[k] || (CHANGED.indexOf(k) >= 0 && p[k] === k))]);
  const b = await start({lang: 'de'});
  const heading = b.doc.querySelector('#gsm h4').textContent;

  //then
  assert.deepStrictEqual(missing, packs.map(([l]) => [l, []]));
  assert.strictEqual(heading, packs[0][1]['Guard samples']);
  assert.notStrictEqual(heading, 'Guard samples');
  assert.deepStrictEqual(b.errors, []);
  b.dom.window.close();
  return 'every new string has a de, es, fr and tr translation and the section shows it';
}

(async () => {
  console.log('PASS ' + await nothingIsFetchedAtOpenAndTheSectionSitsAfterTheGuardSettingsCard());
  console.log('PASS ' + await everyControlCombinationAsksForUpToAThousandRows());
  console.log('PASS ' + await theTableListsTheRowsAndARowOpensToTheFullTexts());
  console.log('PASS ' + await exactlyAThousandRowsSaysThereMayBeMore());
  console.log('PASS ' + await sampleTextIsOnlyEverPlacedAsInertText());
  console.log('PASS ' + await theJsonLinesDownloadIsTheLoadedRowsAndNeedsNoSecondRequest());
  console.log('PASS ' + await deleteAsksFirstCancelSendsNothingAndConfirmEmptiesTheTable());
  console.log('PASS ' + await aFailedDeleteShowsAnErrorAndKeepsTheTable());
  console.log('PASS ' + await aDeleteAnswerWithoutACountSaysSoWithoutANumber());
  console.log('PASS ' + await emptyAndFailedLoadsSayWhatHappened());
  console.log('PASS ' + await aNoAccessAnswerClearsTheLoadedSamples());
  console.log('PASS ' + await losingAdminClearsTheLoadedSamples());
  console.log('PASS ' + await aLoadInFlightIsNotRepaintedOverByTheNextRender());
  console.log('PASS ' + await theSectionTextsAreTranslatedInEveryPack());
})().catch((e) => { console.error('FAIL', e.message); console.error(e); process.exit(1); });
