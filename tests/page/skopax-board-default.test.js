const pageHtml = require('./skopax-page');
const assert = require('assert');
const fs = require('fs');
const {JSDOM, VirtualConsole} = require('jsdom');

const TEMPLATE = process.argv[2];
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const iso = (min) => new Date(Date.now() - min * 60000).toISOString();
const FIRING = 'log|checkout-service|ERROR|boom', LOOK = 'log|search-api|WARN|slow', BUSY = 'log|inventory-service|ERROR|x', FIXED = 'log|shop-web|WARN|y', QUIET = 'log|bff|ERROR|z', LOOKING = 'log|payments-api|ERROR|npe';
const RUN = {id: 'run7', mode: 'live', trigger: 'cards', startedAt: iso(30), endedAt: iso(26), model: 'claude-opus-5-5', effort: 'medium', outcome: 'done', toolCalls: [{name: 'promql'}, {name: 'promql'}, {name: 'deploys'}], usd: 0.47, turns: 8,
  recap: 'p95 rose after the 2.14.0 deploy.', recommend: 'Roll back to 2.13.4.', suspects: ['the timeout was cut from 3 s to 1 s'], id2: 'x'};

const IMG = '<img src=x onerror=window.__evil=1>', SCRIPT = '<script>window.__evil=2</script>';
const EVIL = {id: 'evil', mode: 'live', trigger: 'cards', startedAt: iso(30), endedAt: iso(26), model: IMG, effort: SCRIPT, outcome: SCRIPT, toolCalls: [{name: IMG}, {name: SCRIPT}], usd: 0.5, turns: 3,
  recap: 'recap ' + IMG + SCRIPT, recommend: 'todo ' + IMG + SCRIPT, suspects: ['why ' + IMG, SCRIPT]};

function state(drop) {
  const card = (key, extra) => Object.assign({key, sev: 'warn', status: 'open', svc: key.split('|')[1], label: 'ERROR lines', src: 'logs', sig: 'log', now: 1, firstSeen: iso(90), lastSeen: iso(1)}, extra || {});
  const all = [card(FIRING, {sev: 'crit', num: 153, recommend: 'Roll back the last deploy.', what: 'Some shoppers cannot pay.', suspects: ['the timeout was cut from 3 s to 1 s']}), card(LOOK, {num: 154, owner: 'carol@example.com', ownerName: 'Carol Diaz'}),
    card(BUSY, {triage: 'progress', owner: 'carol@example.com', ownerName: 'Carol Diaz', num: 149, sev: 'crit'}), card(FIXED, {triage: 'handled', status: 'cleared', clearedAt: iso(30), num: 140}),
    card(QUIET, {muted: {until: iso(-600)}, num: 141}), card(LOOKING, {sev: 'crit', triage: 'investigating', num: 155})].filter((c) => !(drop || []).includes(c.key));
  return {rev: 1, updatedAt: iso(0), sweptIso: iso(1), nextIso: new Date(Date.now() + 59 * 60000).toISOString(), sources: {prom: 'ok'},
    summary: {level: 'warn', headline: 'x', points: [], at: iso(1)}, anomalies: all,
    services: [], history: [], logTop: [], routes: [], cloudflare: {checks: [], edge: [], certs: []}, pmm: [], deploys: []};
}

async function boot(hash, o) {
  o = o || {};
  const errors = [], posted = [];
  const vc = new VirtualConsole();
  vc.on('jsdomError', (e) => errors.push(String(e.message || e)));
  const dom = new JSDOM(pageHtml(TEMPLATE, {view: o.view || 'board'}).replace('/*__SKOPAX_DATA__*/', JSON.stringify(state(o.drop))), {
    url: 'https://skopax.example.com/' + (hash || '#t=anoms'), runScripts: 'dangerously', pretendToBeVisual: true, virtualConsole: vc,
    beforeParse(w) {
      w.scrollTo = () => {};
      w.Element.prototype.scrollIntoView = function () {};
      if (o.stored) Object.keys(o.stored).forEach((k) => w.localStorage.setItem(k, o.stored[k]));
      w.fetch = async (path, init) => {
        const p = String(path);
        const ok = (body) => ({ok: true, status: 200, json: async () => JSON.parse(JSON.stringify(body)), text: async () => JSON.stringify(body)});
        if (p.startsWith('/api/actions') && init && init.method === 'POST') { const b = JSON.parse(init.body); posted.push(b); if (o.failUnmute && b.type === 'unmute') return {ok: false, status: 500, json: async () => ({detail: 'nope'})}; return ok({id: 'x' + posted.length, type: b.type, status: 'done', result: 'ok'}); }
        if (p.startsWith('/api/me')) return ok({loginEnabled: true, user: 'alice@example.com', operator: true, slack: false, jira: false, teams: [], tags: []});
        if (p.startsWith('/api/investigations/run7')) return ok(RUN);
        if (p.startsWith('/api/investigations/evil')) return ok(EVIL);
        if (p.startsWith('/api/actions') || p.startsWith('/api/deploy-reports') || p.startsWith('/api/requests')) return ok([]);
        if (p.startsWith('/api/rev')) return ok({rev: 1});
        return {ok: false, status: 404, json: async () => ({})};
      };
    },
  });
  await wait(450);
  return {w: dom.window, doc: dom.window.document, errors, posted};
}

const css = () => fs.readFileSync(TEMPLATE, 'utf8');
const rule = (text, sel) => { const ms = [...text.matchAll(new RegExp('(?:^|[}\\n])\\s*' + sel.replace(/[.*+?^${}()|[\]\\]/g, '\\$&') + ' \\{([^}]*)\\}', 'g'))]; return ms.length ? ms[ms.length - 1][1] : null; };
const tileOf = (doc, key) => [...doc.querySelectorAll('#anoms .tile')].find((x) => x.dataset.key === key);
const colOf = (doc, key) => { const t = tileOf(doc, key); return t ? t.closest('.bcol').dataset.col : null; };
const colEl = (doc, col) => doc.querySelector('#anoms .bcol[data-col="' + col + '"]');
const typeSearch = async (w, doc, text) => { const box = doc.getElementById('card-search'); box.value = text; box.dispatchEvent(new w.Event('input', {bubbles: true})); await wait(60); };
const mainBtn = (doc, name) => [...doc.querySelectorAll('.card-drawer .acts .card-main > .btn')].find((b) => b.textContent.trim() === name);

async function theBoardShowsEveryColumnOnItsDefaultLinkAndStatusIsNotAFilterThere() {
  //given
  const {w, doc, errors} = await boot('#t=anoms');

  //when
  const where = [FIRING, LOOK, BUSY, FIXED, QUIET].map((k) => colOf(doc, k));
  const status = doc.querySelector('#bf-lists .fb-w[data-g="status"]');
  const states = [...status.querySelectorAll('.fb-i')].map((b) => b.dataset.f);

  //then
  assert.deepStrictEqual(where, ['open', 'open', 'progress', 'done', 'muted'], 'a card in every status sits in its own column with the default filter');
  assert.strictEqual(status.querySelector('.fb-b').textContent.replace(/\s+/g, ' ').trim(), 'Status', 'the button names no pick, there is nothing to undo');
  assert.deepStrictEqual(states.filter((s) => ['all', 'open', 'progress', 'taken', 'muted', 'cleared'].includes(s)), [], 'the columns already show every status, so the list offers none of them');
  assert.ok(states.includes('recurring') && states.includes('archived') && states.includes('closed'), 'the other lists stay reachable');
  assert.strictEqual(doc.getElementById('fb-clear-all').hidden, true);
  assert.deepStrictEqual(errors, []);
  w.close();
  return 'the Board shows a card in each column by default and the Status list holds only the lists that are not columns';
}

async function anEmptyColumnSaysSoInOneLine() {
  //given
  const {w, doc, errors} = await boot('#t=anoms', {drop: [BUSY, FIXED, QUIET]});

  //when
  const said = ['progress', 'done', 'muted'].map((c) => colEl(doc, c).querySelector('.bcol-empty').textContent);

  //then
  assert.deepStrictEqual(said, ['Nothing in progress yet', 'Nothing done yet', 'Nothing muted']);
  assert.ok(!colEl(doc, 'open').querySelector('.bcol-empty'), 'a column with cards has no empty line');
  assert.deepStrictEqual(errors, []);
  w.close();
  return 'an empty column reads Nothing in progress yet, Nothing done yet or Nothing muted instead of a bare dash';
}

async function searchHasOneClearControlAndACountThatMatchesWhatShows() {
  //given
  const {w, doc, errors} = await boot('#t=anoms');
  const clear = doc.getElementById('fb-clear-all');
  const found = doc.getElementById('card-search-n');
  const note = doc.getElementById('filter-note');

  //when
  await typeSearch(w, doc, 'zzzz');
  const none = {text: found.textContent, tiles: doc.querySelectorAll('#anoms .tile').length, clear: clear.hidden, noteOn: note.classList.contains('on'), board: doc.querySelectorAll('#anoms .board').length, status: [...doc.querySelectorAll('#bf-lists .fb-w[data-g="status"] .fb-i[aria-checked="true"]')].map((b) => b.dataset.f)};
  await typeSearch(w, doc, 'search');
  const one = {text: found.textContent, tiles: [...doc.querySelectorAll('#anoms .tile')].map((t) => t.dataset.key), clear: clear.hidden};
  clear.click();
  await wait(60);
  const back = {box: doc.getElementById('card-search').value, clear: clear.hidden, tiles: doc.querySelectorAll('#anoms .tile').length};

  //then
  assert.deepStrictEqual(none, {text: 'No card matches', tiles: 0, clear: false, noteOn: false, board: 1, status: []}, 'no hit says so once and the status stays on every column');
  assert.deepStrictEqual(one, {text: '1 card found in every list', tiles: [LOOK], clear: false});
  assert.deepStrictEqual(back, {box: '', clear: true, tiles: 6}, 'the one Clear all empties the box and every filter');
  assert.ok(!doc.querySelector('#anoms > p.muted'), 'no second no-match line under the board');
  assert.ok(['clear-all', 'clear-f', 'all-f', 'clear-type'].every((id) => !doc.getElementById(id)), 'no second clear control');
  assert.deepStrictEqual(errors, []);
  w.close();
  return 'a search keeps every column, says No card matches once and has Clear all as its only clear control';
}

async function takeAndResolveSayWhereTheCardWentWithAnOpenCardLinkAndNoUndo() {
  //given
  const {w, doc, errors, posted} = await boot('#t=anoms');
  tileOf(doc, FIRING).querySelector('.tile-open').click();
  await wait(80);

  //when
  mainBtn(doc, 'Take it').click();
  await wait(80);
  const toast = doc.querySelector('#toasts .toast');

  //then
  assert.deepStrictEqual(posted.map((b) => [b.type, b.key]), [['take', FIRING]]);
  assert.ok(toast && /^#153 moved to In progress/.test(toast.querySelector('.toast-t').textContent), toast && toast.textContent);
  assert.strictEqual(toast.querySelector('.toast-undo'), null, 'a take cannot be undone exactly, so it promises no Undo');
  assert.strictEqual(toast.querySelector('.toast-open').textContent, 'Open card');
  assert.ok(doc.querySelector('.card-drawer'), 'the drawer stays open');
  assert.ok(!/hidden by the current filter/.test(doc.getElementById('toasts').textContent), 'nothing is hidden by a filter on the board');

  //when
  doc.querySelector('.card-drawer .cd-close').click();
  toast.querySelector('.toast-open').click();
  await wait(60);

  //then
  assert.ok(doc.querySelector('.card-drawer'), 'Open card opens the card again');
  assert.strictEqual(doc.querySelector('#toasts .toast-open'), null);

  //when
  doc.querySelector('.card-drawer .cd-close').click();
  tileOf(doc, LOOK).querySelector('.tile-open').click();
  await wait(60);
  mainBtn(doc, 'Resolve').click();
  doc.querySelector('.card-drawer .res-go').click();
  await wait(80);
  const resolved = doc.querySelector('#toasts .toast');

  //then
  assert.deepStrictEqual(posted.map((b) => b.type), ['take', 'resolve']);
  assert.ok(/moved to Done/.test(resolved.querySelector('.toast-t').textContent), resolved.textContent);
  assert.strictEqual(resolved.querySelector('.toast-undo'), null, 'a resolve offers no Undo either');
  assert.deepStrictEqual(errors, []);
  w.close();
  return 'Take and Resolve say where the card went with an Open card link and promise no Undo';
}

const markMuted = (w, key) => w.eval('CARDS.filter(function (x) { return x.key === ' + JSON.stringify(key) + '; })[0].muted = {until: "2099-01-01T00:00:00Z"}');

async function muteOffersAnUndoThatUnmutesOnlyWhileTheCardIsStillMuted() {
  //given
  const {w, doc, errors, posted} = await boot('#t=anoms');
  tileOf(doc, LOOK).querySelector('.tile-open').click();
  await wait(80);
  const mute = [...doc.querySelectorAll('.card-drawer .card-more-box button')].find((b) => b.textContent.trim() === 'Mute 24 h');

  //when
  mute.click();
  await wait(80);
  markMuted(w, LOOK);
  const toast = doc.querySelector('#toasts .toast');
  toast.querySelector('.toast-undo').click();
  await wait(80);

  //then
  assert.ok(/moved to Muted/.test(toast.querySelector('.toast-t').textContent), toast.textContent);
  assert.deepStrictEqual(posted.map((b) => [b.type, b.key, b.hours]), [['mute', LOOK, 24], ['unmute', LOOK, undefined]], 'Undo of a mute unmutes');
  assert.strictEqual(doc.querySelector('#toasts .toast-undo'), null, 'the toast goes once it is undone');
  assert.deepStrictEqual(errors, []);
  w.close();
  return 'a mute offers Undo that unmutes';
}

async function aStaleUndoDoesNothingAndSaysSo() {
  //given
  const {w, doc, errors, posted} = await boot('#t=anoms');
  tileOf(doc, LOOK).querySelector('.tile-open').click();
  await wait(80);
  [...doc.querySelectorAll('.card-drawer .card-more-box button')].find((b) => b.textContent.trim() === 'Mute 24 h').click();
  await wait(80);

  //when
  const toast = doc.querySelector('#toasts .toast');
  toast.querySelector('.toast-undo').click();
  await wait(80);

  //then
  assert.deepStrictEqual(posted.map((b) => b.type), ['mute'], 'a colleague unmuted it meanwhile, so nothing is sent');
  assert.deepStrictEqual([...doc.querySelectorAll('#toasts .toast-t')].map((n) => n.textContent), ['#154 changed since; nothing undone']);
  assert.deepStrictEqual(errors, []);
  w.close();
  return 'an Undo for a card that is no longer muted sends nothing and says it changed';
}

async function aFailedUndoSaysSoInsideTheToastAndCanBeTriedAgain() {
  //given
  const {w, doc, errors, posted} = await boot('#t=anoms', {failUnmute: true});
  tileOf(doc, LOOK).querySelector('.tile-open').click();
  await wait(80);
  [...doc.querySelectorAll('.card-drawer .card-more-box button')].find((b) => b.textContent.trim() === 'Mute 24 h').click();
  await wait(80);
  markMuted(w, LOOK);
  const toast = doc.querySelector('#toasts .toast');

  //when
  toast.querySelector('.toast-undo').click();
  await wait(120);

  //then
  assert.deepStrictEqual(posted.map((b) => b.type), ['mute', 'unmute']);
  assert.strictEqual(toast.querySelector('.toast-t').textContent, 'Could not undo #154; try again');
  assert.strictEqual(toast.querySelector('.toast-undo').disabled, false, 'the button is back for another try');
  assert.deepStrictEqual(errors, []);
  w.close();
  return 'a failed Undo says so in its toast and keeps its button';
}

async function aDragToMutedOffersTheSameUndo() {
  //given
  const {w, doc, errors} = await boot('#t=anoms');

  //when
  w.eval('offerUndo(CARDS.filter(function (x) { return x.key === ' + JSON.stringify(LOOK) + '; })[0], "muted")');

  //then
  assert.ok(doc.querySelector('#toasts .toast-undo'), 'the drag path uses the same Undo');
  assert.strictEqual(w.eval('offerUndo(CARDS[0], "progress") && 1'), 1);
  assert.strictEqual(doc.querySelectorAll('#toasts .toast-undo').length, 1, 'a move to In progress adds an Open card link, not another Undo');
  assert.deepStrictEqual(errors, []);
  w.close();
  return 'a drag to Muted offers Undo and a drag to In progress does not';
}

async function aLinkThatNamesAStatusKeepsItsMeaningOnTheBoardAndTheListFiltersAsBefore() {
  //given
  const none = await boot('#t=anoms');
  const open = await boot('#t=anoms/open');
  const progress = await boot('#t=anoms/progress');
  const muted = await boot('#t=anoms/muted');
  const listOpen = await boot('#t=anoms', {view: 'list'});
  const listProgress = await boot('#t=anoms/progress', {view: 'list'});
  const tiles = (t) => [...t.doc.querySelectorAll('#anoms .tile')].map((n) => n.dataset.key).sort();
  const cards = (t) => [...t.doc.querySelectorAll('#anoms article.inc')].map((n) => n.dataset.key).sort();

  //then
  assert.strictEqual(tiles(none).length, 6, 'no status in the link shows every column');
  assert.deepStrictEqual(tiles(open), [FIRING, LOOK, LOOKING].sort(), 'st=open shows the Open column cards only');
  assert.deepStrictEqual(tiles(progress), [BUSY], 'a progress link shows only In progress');
  assert.deepStrictEqual(tiles(muted), [QUIET], 'a muted link shows only Muted');
  assert.strictEqual(open.doc.querySelector('#filter-note').classList.contains('on'), true, 'the filter line is on');
  assert.match(open.doc.querySelector('#filter-note').textContent, /^Showing Open3/);
  assert.strictEqual(open.doc.getElementById('fb-clear-all').hidden, false, 'with the one Clear all');
  assert.strictEqual(open.w.location.hash, '#t=anoms/open', 'the link keeps its words');
  assert.strictEqual(none.w.location.hash, '#t=anoms');
  assert.deepStrictEqual(cards(listOpen), [FIRING, LOOK, LOOKING].sort(), 'the List filters as before');
  assert.deepStrictEqual(cards(listProgress), [BUSY]);

  //when
  open.doc.getElementById('fb-clear-all').click();
  await wait(60);

  //then
  assert.strictEqual(tiles(open).length, 6, 'Clear all goes back to every column');
  assert.strictEqual(open.w.location.hash, '#t=anoms');
  for (const t of [none, open, progress, muted, listOpen, listProgress]) { assert.deepStrictEqual(t.errors, []); t.w.close(); }
  return 'links that name a status filter the Board too, links that name none show every column, and the List is unchanged';
}

async function theOpenMenuHasNoHoverTooltipsAndSaysWhyAnItemIsOff() {
  //given
  const {w, doc, errors} = await boot('#t=anoms');
  tileOf(doc, FIRING).querySelector('.tile-open').click();
  await wait(80);

  //when
  doc.querySelector('.card-drawer .card-more').click();
  const items = [...doc.querySelectorAll('.card-drawer .card-more-box [role="menuitem"]')];
  const slack = items.find((b) => b.classList.contains('slack-btn'));
  const take = items.find((b) => /^Take with a/.test(b.textContent));
  const sev = items.find((b) => b.classList.contains('sev-act'));

  //then
  assert.deepStrictEqual(items.filter((b) => b.hasAttribute('title')).map((b) => b.textContent.trim()), [], 'no item carries a title, so no tooltip covers the next one');
  assert.match(slack.getAttribute('data-subtitle'), /^Slack is not set up on this service yet/, 'a greyed item says why in its own subtitle');
  assert.strictEqual(slack.getAttribute('aria-disabled'), 'true');
  assert.match(take.getAttribute('data-subtitle'), /^Like Take it/, 'the take item says how it differs from Take it');
  assert.strictEqual(take.textContent.trim(), 'Take with a note');
  assert.ok(sev.querySelector('svg'), 'Change severity has an icon like its siblings');
  assert.ok(/data-subtitle\]::after \{[^}]*content: attr\(data-subtitle\)/.test(css()), 'the subtitle is drawn under the item');
  assert.deepStrictEqual(errors, []);
  w.close();
  return 'an open More menu has no tooltips, gives each greyed item its reason as a subtitle and Change severity an icon';
}

async function theDrawerOpensNarrowSaysItsStatusOnceAndShowsTheSuspects() {
  //given
  const {w, doc, errors} = await boot('#t=anoms');
  tileOf(doc, BUSY).querySelector('.tile-open').click();
  await wait(80);
  const drawer = doc.querySelector('.card-drawer');
  const head = drawer.querySelector('.inc-title');

  //when
  const badge = head.querySelector('.c-status').textContent.trim();
  const line = drawer.querySelector('.card-state');
  const order = [...head.children].map((c) => c.className.split(' ')[1]);

  //then
  assert.ok(!drawer.classList.contains('wide'), 'the first drawer opens narrow so the sidebar keeps its width');
  assert.strictEqual(badge, 'In progress');
  assert.ok(!line || !/^In progress/.test(line.textContent), 'the line under the header adds to the badge: ' + (line && line.textContent));
  assert.strictEqual(drawer.querySelectorAll('.inc-tags .tag.k-cleared').length, 0, 'no third status chip');
  assert.deepStrictEqual(order, ['c-num', 'c-sev', 'c-name', 'c-status', 'c-asg'].slice(0, order.length), 'the badges follow the number in the same row');
  assert.ok(/display: flex/.test(rule(css(), '.card-drawer .inc-title')), 'the drawer header is one flowing row of badges with the title under it');
  assert.ok(/order: 2/.test(rule(css(), '.card-drawer .inc-title .c-name')) && /flex: 1 1 100%/.test(rule(css(), '.card-drawer .inc-title .c-name')));
  assert.ok(/font-size: 0\.9rem/.test(rule(css(), '.cd-details > .card-what p, .cd-details > .card-todo p')), 'What happened and What to do read at the same size');
  assert.deepStrictEqual(errors, []);
  w.close();

  //given
  const second = await boot('#t=anoms');
  tileOf(second.doc, FIRING).querySelector('.tile-open').click();
  await wait(80);

  //then
  assert.match(second.doc.querySelector('.card-drawer .cd-details > .sus').textContent, /the timeout was cut/, 'suspects show without opening Technical details');
  assert.ok(!second.doc.querySelector('.card-drawer .tech-fold .sus'));
  second.w.close();
  return 'the drawer opens narrow, the header badges sit together left of the title, the status is said once and the suspects are in view';
}

async function resolveSubmitsWithTheKindItNamesAndThePickedKindLooksPicked() {
  //given
  const {w, doc, errors, posted} = await boot('#t=anoms');
  tileOf(doc, LOOK).querySelector('.tile-open').click();
  await wait(80);

  //when
  mainBtn(doc, 'Resolve').click();
  const form = doc.querySelector('.card-drawer .res-form');
  const go = form.querySelector('.res-go');
  const labels = [go.textContent];
  form.querySelector('.res-kind[data-kind="handled"]').click();
  labels.push(go.textContent);
  form.querySelector('.res-kind[data-kind="duplicate"]').click();
  labels.push(go.textContent);
  form.querySelector('.res-kind[data-kind="fixed"]').click();
  labels.push(go.textContent);
  go.click();
  await wait(80);

  //then
  assert.deepStrictEqual(labels, ['Resolve as fixed', 'Resolve as no action needed', 'Resolve as a duplicate', 'Resolve as fixed']);
  assert.strictEqual(mainBtn(doc, 'Resolve').textContent.trim(), 'Resolve', 'the opener keeps its own word');
  assert.deepStrictEqual(posted.map((b) => [b.type, b.kind]), [['resolve', 'fixed']]);
  const picked = rule(css(), '.res-kinds .btn.res-kind[aria-pressed="true"], .res-kinds .btn.res-kind[aria-pressed="true"]:hover');
  assert.ok(picked && /accent-soft/.test(picked) && !/btn-bg/.test(picked), 'the picked kind is a soft segment, not a second primary bar: ' + picked);
  assert.deepStrictEqual(errors, []);
  w.close();
  return 'the Resolve form submits with Resolve as fixed, no action needed or a duplicate, and the picked kind is a segment';
}

async function aRunRecordOpensAsAReadablePageWithTheRawJsonOneClickAway() {
  //given
  const {w, doc, errors} = await boot('#t=anoms');
  const link = doc.createElement('a');
  link.href = '/api/investigations/run7';
  link.dataset.json = 'Run record';
  link.textContent = 'Run record';
  doc.body.appendChild(link);

  //when
  link.click();
  await wait(120);
  const view = doc.getElementById('json-view'), raw = doc.getElementById('json-body'), toggle = doc.getElementById('json-toggle');
  const facts = [...view.querySelectorAll('.rv-facts dt')].map((n) => n.textContent);
  const shown = {view: view.hidden, raw: raw.hidden, toggle: toggle.textContent};
  toggle.click();
  const flipped = {view: view.hidden, raw: raw.hidden, toggle: toggle.textContent, json: /"toolCalls"/.test(raw.textContent)};

  //then
  assert.deepStrictEqual(facts, ['Outcome', 'Started', 'Took', 'Model', 'Cost', 'Turns']);
  assert.match(view.textContent, /p95 rose after the 2\.14\.0 deploy\./);
  assert.match(view.textContent, /Roll back to 2\.13\.4\./);
  assert.deepStrictEqual([...view.querySelectorAll('.rv-tools li')].map((n) => n.textContent.replace(/\s+/g, ' ').trim()), ['promql \u00d7 2', 'deploys']);
  assert.ok(view.textContent.includes('3 tool calls'));
  assert.deepStrictEqual(shown, {view: false, raw: true, toggle: 'Show raw JSON'}, 'people see the readable run first');
  assert.deepStrictEqual(flipped, {view: true, raw: false, toggle: 'Hide raw JSON', json: true}, 'the raw JSON is one click away');
  assert.deepStrictEqual(errors, []);
  w.close();
  return 'a run record opens as a summary with the raw JSON behind one button';
}

async function aRunRecordFullOfMarkupShowsItAsTextAndRunsNothing() {
  //given
  const {w, doc, errors} = await boot('#t=anoms');
  const link = doc.createElement('a');
  link.href = '/api/investigations/evil';
  link.dataset.json = 'Run record';
  doc.body.appendChild(link);

  //when
  link.click();
  await wait(150);
  const view = doc.getElementById('json-view');

  //then
  assert.strictEqual(view.querySelectorAll('img, script').length, 0, 'no element is built from the record');
  assert.strictEqual(w.__evil, undefined, 'nothing ran');
  for (const field of ['model', 'effort', 'outcome', 'recap', 'recommend', 'suspects', 'tool names']) {
    const want = {model: IMG, effort: SCRIPT, outcome: SCRIPT, recap: 'recap ' + IMG + SCRIPT, recommend: 'todo ' + IMG + SCRIPT, suspects: 'why ' + IMG, 'tool names': IMG}[field];
    assert.ok(view.textContent.includes(want), field + ' shows its markup as literal text');
  }
  assert.deepStrictEqual(errors, []);
  w.close();
  return 'a run record with markup in every field shows it as text and builds no element';
}

const PARITY = require('./summary-parity.json');

async function theStripBadgeAndCountsFollowTheServerRuleOnEverySharedCase() {
  const label = {crit: 'Critical', high: 'High', warn: 'Warning', info: 'Info', ok: 'All clear'};
  for (const c of PARITY) {
    //given
    const serve = state();
    serve.anomalies = c.cards.map((x) => Object.assign({svc: x.key.split('|')[1], label: 'x', src: 'logs', sig: 'log', now: 1, firstSeen: iso(60), lastSeen: iso(1)}, x));

    //when
    const dom = new JSDOM(pageHtml(TEMPLATE, {view: 'board'}).replace('/*__SKOPAX_DATA__*/', JSON.stringify(serve)), {url: 'https://skopax.example.com/#t=anoms', runScripts: 'dangerously', pretendToBeVisual: true,
      beforeParse(w) { w.scrollTo = () => {}; w.fetch = async () => ({ok: false, status: 404, json: async () => ({})}); }});
    await wait(300);
    const w = dom.window;
    const strip = JSON.parse(w.eval('JSON.stringify((function () { var s = stripCards(A); return {open: s.open.length, level: stripLevel(s)}; })())'));

    //then
    assert.deepStrictEqual(strip, {open: c.open, level: c.level}, c.name + ': the client rule matches the server rule');
    assert.strictEqual(w.document.querySelector('#reco .sev').textContent, label[c.level], c.name + ': the badge shows that level');
    w.close();
  }
  return 'the strip level and open count match the server rule on every shared case';
}

async function theLevelBadgeAgreesWithTheCountsBesideIt() {
  //given
  const {w, doc, errors} = await boot('#t=anoms');

  //when
  const badge = doc.querySelector('#reco .sev').textContent;
  const counts = doc.querySelector('#reco .brief-when').textContent;

  //then
  assert.strictEqual(badge, 'Critical', 'two critical cards count as open, so the badge says Critical although the server level says warning');
  assert.match(counts, /^2 critical \u00b7 1 warning open$/);
  assert.deepStrictEqual(errors, []);
  w.close();
  return 'the strip badge is the worst severity of the same open cards the counts beside it list';
}

(async () => {
  for (const t of [theBoardShowsEveryColumnOnItsDefaultLinkAndStatusIsNotAFilterThere, anEmptyColumnSaysSoInOneLine, searchHasOneClearControlAndACountThatMatchesWhatShows, takeAndResolveSayWhereTheCardWentWithAnOpenCardLinkAndNoUndo, muteOffersAnUndoThatUnmutesOnlyWhileTheCardIsStillMuted, aStaleUndoDoesNothingAndSaysSo, aFailedUndoSaysSoInsideTheToastAndCanBeTriedAgain, aDragToMutedOffersTheSameUndo, aLinkThatNamesAStatusKeepsItsMeaningOnTheBoardAndTheListFiltersAsBefore, theOpenMenuHasNoHoverTooltipsAndSaysWhyAnItemIsOff, theDrawerOpensNarrowSaysItsStatusOnceAndShowsTheSuspects, resolveSubmitsWithTheKindItNamesAndThePickedKindLooksPicked,
    aRunRecordOpensAsAReadablePageWithTheRawJsonOneClickAway, theLevelBadgeAgreesWithTheCountsBesideIt, aRunRecordFullOfMarkupShowsItAsTextAndRunsNothing, theStripBadgeAndCountsFollowTheServerRuleOnEverySharedCase]) {
    try { console.log('PASS ' + await t()); } catch (e) { console.log('FAIL ' + t.name + ': ' + (e && e.stack || e)); process.exitCode = 1; }
  }
  process.exit(process.exitCode || 0);
})();
