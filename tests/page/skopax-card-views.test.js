const pageHtml = require('./skopax-page');
const assert = require('assert');
const {JSDOM, VirtualConsole} = require('jsdom');

const TEMPLATE = process.argv[2];
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const iso = (min) => new Date(Date.now() - min * 60000).toISOString();
const OLD = 'log|old-service|WARN|gone', NEW = 'log|checkout-service|ERROR|boom', WAIT = 'log|payments-api|ERROR|npe', PROG = 'log|inventory-service|ERROR|x', DONE = 'log|shop-web|WARN|y', MUTED = 'log|bff|ERROR|z';

function state(more) {
  const card = (key, extra) => Object.assign({key, sev: 'warn', status: 'open', svc: key.split('|')[1], label: 'ERROR lines', src: 'logs', sig: 'log', now: 1, firstSeen: iso(90), lastSeen: iso(1)}, extra || {});
  return {rev: 1, updatedAt: iso(0), sweptIso: iso(1), nextIso: new Date(Date.now() + 59 * 60000).toISOString(), sources: {prom: 'ok'},
    summary: {level: 'warn', headline: 'x', points: [], at: iso(1)},
    anomalies: [card(NEW, {sev: 'crit', num: 153, owner: 'alice@example.com', tags: [{id: 'data', by: 'rule', at: iso(5)}]}), card(WAIT, {status: 'cleared', clearedAt: iso(20), num: 150, sevSet: {sev: 'warn', by: 'carol@example.com', at: iso(10), auto: 'crit'}, sevAuto: 'crit'}),
      card(PROG, {triage: 'progress', owner: 'Carol Diaz', num: 149, ticket: 'OPS-1234'}), card(DONE, {triage: 'handled', status: 'cleared', clearedAt: iso(30), num: 140}), card(MUTED, {muted: {until: iso(-600)}, num: 141}),
      card(OLD, {triage: 'handled', status: 'cleared', clearedAt: iso(3 * 24 * 60), triagedAt: iso(3 * 24 * 60), num: 120})].concat(more || []),
    services: [], history: [], logTop: [], routes: [], cloudflare: {checks: [], edge: [], certs: []}, pmm: [], deploys: []};
}

async function boot(hash, stored, opts) {
  const errors = [], posted = [];
  const o = opts || {};
  const vc = new VirtualConsole();
  vc.on('jsdomError', (e) => errors.push(String(e.message || e)));
  const dom = new JSDOM(pageHtml(TEMPLATE, {view: o.view || 'list'}).replace('/*__SKOPAX_DATA__*/', JSON.stringify(state(o.more))), {
    url: 'https://skopax.example.com/' + (hash || '#t=anoms/all'), runScripts: 'dangerously', pretendToBeVisual: true, virtualConsole: vc,
    beforeParse(w) {
      w.scrollTo = () => {};
      w.Element.prototype.scrollIntoView = function () {};
      if (stored) Object.keys(stored).forEach((k) => w.localStorage.setItem(k, stored[k]));
      w.fetch = async (path, init) => {
        const p = String(path);
        const ok = (body) => ({ok: true, status: 200, json: async () => JSON.parse(JSON.stringify(body)), text: async () => JSON.stringify(body)});
        if (p.startsWith('/api/actions') && init && init.method === 'POST') { const b = JSON.parse(init.body); posted.push(b); return ok({id: 'x' + posted.length, type: b.type, status: o.refuse ? 'failed' : 'done', result: o.refuse || 'ok'}); }
        if (p.startsWith('/api/me')) return ok({loginEnabled: true, user: o.guest ? null : 'alice@example.com', operator: o.guest ? false : true, teams: [], tags: [{id: 'developer', label: 'Developer'}, {id: 'data', label: 'Data'}, {id: 'infra', label: 'Infrastructure'}, {id: 'analyst', label: 'Analyst'}], jiraUrl: 'https://jira.example.com', task: {projects: ['OPS']}});
        if (p.startsWith('/api/actions') || p.startsWith('/api/deploy-reports') || p.startsWith('/api/requests')) return ok([]);
        if (p.startsWith('/api/rev')) return ok({rev: 1});
        return {ok: false, status: 404, json: async () => ({})};
      };
    },
  });
  await wait(450);
  return {w: dom.window, doc: dom.window.document, errors, posted};
}

const tileOf = (doc, key) => [...doc.querySelectorAll('#anoms .tile')].find((x) => x.dataset.key === key);
const colEl = (doc, col) => doc.querySelector('#anoms .bcol[data-col="' + col + '"]');
function drag(w, doc, key, col, inner) {
  const t = tileOf(doc, key);
  t.dispatchEvent(new w.Event('dragstart', {bubbles: true}));
  const marks = [...doc.querySelectorAll('#anoms .bcol')].map((c) => c.dataset.col + ':' + (c.classList.contains('drop-ok') ? 'ok' : 'no'));
  const over = new w.Event('dragover', {bubbles: true, cancelable: true});
  const target = inner ? colEl(doc, col).querySelector(inner) : colEl(doc, col);
  target.dispatchEvent(over);
  const allowed = over.defaultPrevented;
  target.dispatchEvent(new w.Event('drop', {bubbles: true, cancelable: true}));
  return {marks, allowed};
}

const colOf = (doc, key) => { const t = [...doc.querySelectorAll('#anoms .tile')].find((x) => x.dataset.key === key); return t ? t.closest('.bcol').dataset.col : null; };

async function theBoardIsTheDefaultAndAllTopsTheMenu() {
  //given
  const {w, doc, errors} = await boot('#t=anoms/all', null, {view: 'default'});

  //when
  const pressed = [...doc.querySelectorAll('#card-view button')].map((b) => b.dataset.view + ':' + b.getAttribute('aria-pressed'));
  const menu = [doc.querySelectorAll('#bf-main .qf-c[data-f]').length, doc.querySelector('#bf-lists .fb-i[data-f]').dataset.f];

  //then
  assert.ok(doc.querySelector('#anoms .board') && doc.getElementById('anoms').classList.contains('view-board'), 'with nothing stored the Board shows');
  assert.deepStrictEqual(pressed, ['board:true', 'list:false'], 'Board comes first in the toggle and is pressed');
  assert.deepStrictEqual(menu, [0, 'investigating'], 'no state chip leads the row and the board Status list holds no column state');
  assert.deepStrictEqual([...doc.querySelectorAll('#bf-lists .fb-i[data-f]')].map((b) => b.dataset.f).filter((f) => ['all', 'open', 'progress', 'taken', 'muted', 'cleared'].includes(f)), [], 'the columns already show every status');
  assert.deepStrictEqual(errors, []);
  w.close();
  return 'the Board is the default view (List still one click away and remembered), and the Status list on the board holds no column state';
}

async function assigneeAndTagChipsFilterTheBoardTogetherAndALinkKeepsThem() {
  //given
  const {w, doc, errors} = await boot('#t=anoms/all', {'skopax-card-view': 'board'});
  const chips = () => [...doc.querySelectorAll('#bf-main [data-type], #bf-lists .fb-i[data-type]:not([data-type^="sev:"])')].map((b) => b.dataset.type + (b.getAttribute('aria-pressed') === 'true' || b.getAttribute('aria-checked') === 'true' ? '*' : '') + ' ' + b.querySelector('.count').textContent);
  const shown = () => [...doc.querySelectorAll('#anoms .tile')].map((t) => t.dataset.key).sort();
  const chip = (t) => doc.querySelector('#bf-lists .fb-i[data-type="' + t + '"]');

  //when
  const listed = chips();
  const tone = 'th-' + w.tagHue('data');
  const colors = [chip('tag:data').querySelector('.fb-dot').classList.contains(tone), !!doc.querySelector('#anoms .tile .tag.' + tone), !!doc.querySelector('#fb-m-tags .' + tone), doc.querySelector('#bf-main [data-type="who:me"] .lbl').textContent];
  chip('who:u:alice').click();
  const nina = shown();
  chip('tag:data').click();
  const both = {cards: shown(), hash: w.location.hash, menu: doc.querySelector('#bf-lists .fb-i[data-type="tag:data"]').getAttribute('aria-checked')};
  chip('who:u:alice').click();
  chip('who:none').click();
  const swapped = shown();
  const reload = await boot('#t=anoms/all/' + encodeURIComponent('who:u:alice+tag:data'), {'skopax-card-view': 'board'});

  //then
  assert.deepStrictEqual(listed, ['who:me 1', 'state:all* 5', 'state:firing 3', 'state:stopped 2', 'tag:developer 0', 'tag:data 1', 'tag:infra 0', 'tag:analyst 0', 'tag:- 4', 'who:any 2', 'who:none 3', 'who:u:alice 1', 'who:u:carol.diaz 1', 'log 5'], 'Mine sits first in view, then the lists hold every tag ending with Untagged, Assigned, Unassigned, each person with cards and the types');
  assert.deepStrictEqual([...doc.querySelectorAll('#bf-lists .fb-w')].map((g) => g.dataset.g), ['status', 'sev', 'state', 'tags', 'who', 'type'], 'Status, Severity, State, then Tags, Assignee and Type');
  assert.deepStrictEqual(colors, [true, true, true, 'Mine'], 'each tag has its own colour on the tile and as a dot in the Tags list; the chip reads Mine');
  assert.deepStrictEqual(nina, [NEW]);
  assert.deepStrictEqual(both, {cards: [NEW], hash: '#t=anoms/all/' + encodeURIComponent('who:u:alice+tag:data'), menu: 'true'}, 'an assignee and a tag combine, the link and the lists follow');
  assert.deepStrictEqual(swapped, [], 'unticking the first assignee and ticking another keeps the tag');
  assert.deepStrictEqual([...reload.doc.querySelectorAll('#anoms .tile')].map((t) => t.dataset.key), [NEW], 'a copied link keeps both');
  assert.deepStrictEqual(errors.concat(reload.errors), []);
  w.close(); reload.w.close();
  return 'the Assignee list (Unassigned, people with initials) and the Tags list sit beside the Mine chip; picks combine, the lists and the link follow';
}

async function draggingATileMovesTheCardAndOnlyMutedAsksHowLong() {
  //given
  const {w, doc, errors, posted} = await boot('#t=anoms/all', {'skopax-card-view': 'board'});

  //when
  const toProgress = drag(w, doc, NEW, 'progress');
  await wait(80);
  const toOpenFromProgress = drag(w, doc, PROG, 'open');
  await wait(80);
  const doneToOpen = drag(w, doc, DONE, 'open');
  await wait(80);
  const mutedToDone = drag(w, doc, MUTED, 'done');
  doc.querySelector('.resolve-pick .rp-yes').click();
  await wait(80);
  const note = doc.getElementById('board-note').textContent;
  const sent = posted.splice(0).map((b) => b.type + ' ' + b.key);
  const toMuted = drag(w, doc, WAIT, 'muted');
  await wait(30);
  const dialog = doc.querySelector('.mute-pick');
  const options = [...dialog.querySelectorAll('input[name="mp"]')].map((r) => r.value);
  dialog.querySelector('input[value="known"]').click();
  dialog.querySelector('input[value="known"]').dispatchEvent(new w.Event('change', {bubbles: true}));
  dialog.querySelector('.mp-why').value = 'month end batch';
  dialog.querySelector('.mp-yes').click();
  await wait(80);
  const muted = posted.splice(0);
  drag(w, doc, NEW, 'muted');
  await wait(30);
  doc.querySelector('.mute-pick .mp-no').click();
  await wait(30);
  const cancelled = {sent: posted.length, open: !!doc.querySelector('.mute-pick')};
  const blocked = [drag(w, doc, NEW, 'open').allowed, drag(w, doc, DONE, 'muted').allowed];
  await wait(30);

  //then
  assert.deepStrictEqual(toProgress.marks, ['open:no', 'progress:ok', 'done:ok', 'muted:ok'], 'while dragging, the columns it can go to are marked');
  assert.ok(toProgress.allowed && toOpenFromProgress.allowed && doneToOpen.allowed && mutedToDone.allowed);
  assert.deepStrictEqual(sent, ['take ' + NEW, 'reopen ' + PROG, 'reopen ' + DONE, 'unmute ' + MUTED, 'resolve ' + MUTED], 'In progress takes, back to Open reopens, a muted card is unmuted first; only Done asks how (skopax-resolve-kinds)');
  assert.ok(note.startsWith('Moved #141 bff ERROR lines to Done'), note);
  assert.ok(toMuted.allowed && dialog, 'Muted needs a duration, so it asks');
  assert.deepStrictEqual(options, ['24', '168', 'known']);
  assert.deepStrictEqual(muted.map((b) => [b.type, b.key, b.reason]), [['known', WAIT, 'month end batch']]);
  assert.deepStrictEqual(cancelled, {sent: 0, open: false}, 'Cancel moves nothing');
  assert.deepStrictEqual(blocked, [false, false], 'an open card is already in Open, and a done card cannot be muted');
  assert.deepStrictEqual(errors, []);
  w.close();
  return 'dragging a tile to In progress takes it, to Done resolves it after asking how, back to Open reopens it (unmuting first when muted), and Muted asks for 24 h, 1 week or known noise with a reason';
}

async function guestsCannotDragAndARefusedMoveSaysWhy() {
  //given
  const guest = await boot('#t=anoms/all', {'skopax-card-view': 'board'}, {guest: true});
  const refused = await boot('#t=anoms/all', {'skopax-card-view': 'board'}, {refuse: 'PROG is critical'});

  //when
  const draggable = [...guest.doc.querySelectorAll('#anoms .tile')].map((t) => t.draggable);
  drag(refused.w, refused.doc, NEW, 'done');
  refused.doc.querySelector('.resolve-pick .rp-yes').click();
  await wait(80);
  const note = refused.doc.getElementById('board-note');

  //then
  assert.ok(draggable.length && draggable.every((d) => d === false), 'without a login no tile can be dragged');
  assert.deepStrictEqual([note.textContent, note.classList.contains('bad')], ['Not moved: PROG is critical', true]);
  assert.deepStrictEqual(guest.errors.concat(refused.errors), []);
  guest.w.close(); refused.w.close();
  return 'tiles are draggable only with the operator role, and a move the server refuses shows its reason above the board';
}

async function jiraCreateAndLinkSitInTheTicketGroupOfTheMenu() {
  //given
  const {w, doc, errors, posted} = await boot('#t=anoms/all');
  const acts = (key) => [...doc.querySelectorAll('#anoms article.inc')].find((c) => c.dataset.key === key).querySelector('.acts');

  //when
  const free = acts(NEW).querySelector('.card-more-box');
  const labels = [...free.querySelectorAll('.jira-act')].map((b) => b.textContent);
  const folded = [...free.querySelectorAll('.jira-act')].every((b) => b.getAttribute('role') === 'menuitem');
  [...free.querySelectorAll('.jira-act')].find((b) => b.textContent === 'Link ticket').click();
  const form = acts(NEW).querySelector('.jira-form');
  const shown = !form.hidden;
  const input = form.querySelector('input');
  input.value = 'disk is full';
  form.querySelector('.jira-go').click();
  const refused = {msg: form.querySelector('.jira-msg').textContent, sent: posted.length};
  input.value = 'ops-145';
  form.querySelector('.jira-go').click();
  await wait(80);
  const linked = acts(PROG).querySelector('.card-more-box');
  const open = linked.querySelector('a.jira-key');

  //then
  assert.deepStrictEqual(labels, ['Create Jira task', 'Link ticket'], 'a card without a ticket shows both as text buttons, and Link names no Jira while Jira is off');
  assert.strictEqual(folded, true, 'they are items of the More menu, in its ticket group');
  assert.ok(shown, 'Link opens a field for the key');
  assert.deepStrictEqual(refused, {msg: 'Type the ticket key, like OPS-123', sent: 0}, 'words with no key are not sent (no Jira search on this service, so it asks for the key)');
  assert.deepStrictEqual(posted.map((b) => [b.type, b.key, b.ticket]), [['link', NEW, 'OPS-145']]);
  assert.deepStrictEqual([open.textContent, open.getAttribute('href'), [...linked.querySelectorAll('.jira-act')].map((b) => b.textContent)], ['OPS-1234 \u2197', 'https://jira.example.com/browse/OPS-1234', ['Change ticket']], 'a card with a ticket links it and offers Change ticket');
  assert.deepStrictEqual(errors, []);
  w.close();
  return 'Create Jira task and Link ticket sit in the ticket group of the More menu; Link takes a key (or a pick from the Jira search) and a card with a ticket shows it with Change ticket';
}

async function severityChangesFromTheCardAndAHandSetOneSaysSo() {
  //given
  const {w, doc, errors, posted} = await boot('#t=anoms/all');
  const inc = (key) => [...doc.querySelectorAll('#anoms article.inc')].find((c) => c.dataset.key === key);

  //when
  const open = inc(NEW).querySelector('.acts .sev-act');
  const folded = !!open.closest('.card-more-box');
  open.click();
  const picks = [...inc(NEW).querySelectorAll('.sev-form .sev-pick')].map((b) => b.textContent);
  [...inc(NEW).querySelectorAll('.sev-pick')].find((b) => b.dataset.sev === 'info').click();
  await wait(80);
  const hand = inc(WAIT).querySelector('.tag.sev-hand');
  const handPicks = [...inc(WAIT).querySelectorAll('.sev-form .sev-pick')].map((b) => b.dataset.sev + (b.getAttribute('aria-pressed') === 'true' ? '*' : ''));

  //then
  assert.ok(open.textContent === 'Change severity' && folded && open.getAttribute('role') === 'menuitem', 'Change severity is an item of the More menu');
  assert.deepStrictEqual(picks, ['Critical', 'High', 'Warning', 'Move to Information'], 'no Back to the signal while the signal decides');
  assert.deepStrictEqual(posted.map((b) => [b.type, b.key, b.sev]), [['severity', NEW, 'info']]);
  assert.ok(hand && /set by hand by carol/.test(hand.title) && /the signal says Critical/.test(hand.title), 'a hand-set severity shows a tag saying who set it and what the signal says');
  assert.deepStrictEqual(handPicks, ['crit', 'high', 'warn*', 'info', 'auto'], 'it can go back to the signal');
  assert.deepStrictEqual(errors, []);
  w.close();
  return 'Change severity offers Critical, Warning and Info (plus Back to the signal once set by hand), and a hand-set card carries a Severity by hand tag naming who and the signal\'s own severity';
}

async function movingAnInFlightCardToInformationSaysItStaysOnTheBoardUntilItIsDone() {
  //given
  const {w, doc, errors, posted} = await boot('#t=anoms/all');
  const inc = (key) => [...doc.querySelectorAll('#anoms article.inc')].find((c) => c.dataset.key === key);
  const toasts = () => [...doc.querySelectorAll('#toasts .toast .toast-t')].map((t) => t.textContent);
  const info = (key) => [...inc(key).querySelectorAll('.sev-pick')].find((b) => b.dataset.sev === 'info');

  //when
  info(WAIT).click();
  await wait(80);
  const calm = toasts();
  info(NEW).click();
  await wait(80);
  const said = toasts();

  //then
  assert.deepStrictEqual(calm, [], 'a card nobody works on just leaves the board: no notice');
  assert.strictEqual(said.length, 1);
  assert.ok(/^#153 stays on the board while it has an owner, a ticket or work in progress; it moves to Information when none of those remain$/.test(said[0]), 'the notice says it stays on the board and will move: ' + said[0]);
  assert.deepStrictEqual(posted.map((b) => [b.type, b.key, b.sev]), [['severity', WAIT, 'info'], ['severity', NEW, 'info']]);
  assert.deepStrictEqual(errors, []);
  w.close();
  return 'Move to Information on a card someone works on says it stays on the board until the work is done';
}

async function tilesAndRowsTitleACardByItsMessageOrItsBusinessSentence() {
  //given
  const {w, doc, errors} = await boot('#t=anoms/all', {'skopax-card-view': 'board'});
  const title = (card) => w.cardTitle(card);

  //when
  const got = [
    title({key: 'log|payments-api|WARN|Store not found.(error.store.not-found)'}),
    title({key: 'log|web-bff|WARN|Store not found.(Store not found.)'}),
    title({key: 'log|shop-web|WARN|OrderDetailPage - Api: getStoreDetails - Request data: {"slug":"brightshop"} - service error:'}),
    title({key: 'log|shop-web|WARN|Error in HTTP response: {"url":"http://api-gateway-public/x"}'}),
    title({key: 'page-typos|example.com/x', svc: 'example.com/x', tags: [{id: 'bizdev'}], business: {text: 'example.com/x: change "a.b" to "a. b" in the copy.'}}),
    title({key: 'integrity-fail|identity/session-service|ANDROID', svc: 'session-service', label: 'integrity failure share'}),
  ];
  const tileOfNew = [...doc.querySelectorAll('#anoms .tile')].find((t) => t.dataset.key === NEW);
  const info = title({key: 'page-typos|example.com/y', svc: 'example.com/y', tags: [{id: 'bizdev'}], business: {text: 'The sale page is down for visitors.', kind: 'info'}});
  const east = w.tile({key: 'no-access|-/argo|applications', svc: 'argo', label: 'Argo CD cannot read applications', sev: 'warn', status: 'open', cluster: 'east', firstSeen: new Date().toISOString()});

  //then
  assert.deepStrictEqual(got, ['Store not found', 'Store not found', 'OrderDetailPage \u00b7 getStoreDetails', 'Error in HTTP response', '', '']);
  assert.strictEqual(info, 'The sale page is down for visitors.', 'an info sentence is not a recommendation');
  assert.ok(east.querySelector('.tile-sig').textContent.endsWith('instance east') && east.querySelector('.tile-open').title.includes('instance east') && !east.title, 'the tile names the instance');
  assert.deepStrictEqual([tileOfNew.querySelector('.tile-title').textContent, tileOfNew.querySelector('.tile-sig').textContent], ['boom', 'checkout-service \u00b7 ERROR lines'], 'the tile leads with the message and puts the service and signal under it');
  assert.deepStrictEqual(errors, []);
  w.close();
  return 'a card is titled by its log message (no request data, JSON or repeated code) or, for a business team, by its sentence without the page address; others keep service and label';
}

async function aCardWithNoChangeFor48HoursMovesToArchivedAndShowsNowhereElse() {
  //given
  const {w, doc, errors} = await boot('#t=anoms/all', {'skopax-card-view': 'board'});
  const tiles = () => [...doc.querySelectorAll('#anoms .tile')].map((t) => t.dataset.key);

  //when
  const onBoard = tiles().includes(OLD);
  const chip = doc.querySelector('#bf-lists .fb-i[data-f="archived"]');
  const counted = chip.querySelector('.count').textContent;
  chip.click();
  const archivedView = {tiles: tiles(), hash: w.location.hash};
  w.location.hash = '#a=' + encodeURIComponent(OLD);
  await wait(200);
  const linked = doc.querySelector('#anoms .card-drawer article.inc');
  const rules = [
    w.archivedCard({status: 'cleared', sev: 'warn', clearedAt: iso(3 * 24 * 60)}),
    w.archivedCard({status: 'open', sev: 'warn', firstSeen: iso(9 * 24 * 60), triagedAt: iso(3 * 24 * 60), triage: 'progress'}),
    w.archivedCard({status: 'cleared', sev: 'info', clearedAt: iso(47 * 60)}),
    w.archivedCard({status: 'cleared', sev: 'info', clearedAt: iso(49 * 60)}),
  ];
  w.D.archiveHours = 100;
  const longer = w.archivedCard({status: 'cleared', sev: 'info', clearedAt: iso(49 * 60)});

  //then
  assert.strictEqual(onBoard, false, 'a card resolved three days ago is off the board');
  assert.strictEqual(counted, '1', 'Archived counts it');
  assert.deepStrictEqual(archivedView, {tiles: [OLD], hash: '#t=anoms/archived'}, 'the Archived list shows only archived cards, and a link keeps it');
  assert.ok(linked && linked.dataset.key === OLD, 'a card link to an archived card opens it under Archived');
  assert.deepStrictEqual(rules, [false, false, false, true], 'a waiting card nobody acted on and a still-firing card never archive; 48 h is the line');
  assert.strictEqual(longer, false, 'the hours come from the Admin setting in the state');
  assert.deepStrictEqual(errors, []);
  w.close();
  return 'a card that is not firing (or is muted) and had no change for 48 h (Admin setting) leaves the board, lists and counts for Archived, which a link still opens; waiting and firing cards stay';
}

async function theListHasColumnsAndARowStillOpensForDetails() {
  //given
  const {w, doc, errors} = await boot('#t=anoms/all');

  //when
  const head = doc.querySelector('#anoms .grp .lhead');
  const cols = [...head.querySelectorAll('.c')].map((c) => c.textContent);
  const card = [...doc.querySelectorAll('#anoms article.inc')].find((c) => c.dataset.key === NEW);
  const cells = Object.fromEntries([...card.querySelectorAll('.inc-title > .c')].map((c) => [c.className.split(' ')[1], c.textContent.trim()]));
  const pressed = doc.querySelector('#card-view [data-view="list"]').getAttribute('aria-pressed');
  card.querySelector('.inc-title').click();

  //then
  assert.deepStrictEqual(cols, ['#', 'Sev', 'Card', 'Status', 'Assignee', 'Age']);
  assert.strictEqual(pressed, 'true', 'List shows when it was picked');
  assert.ok(doc.getElementById('anoms').classList.contains('view-list'));
  assert.ok(cells['c-num'].startsWith('#153') && cells['c-name'] === 'checkout-service/boom' && cells['c-status'] === 'Open' && cells['c-asg'] === '@alice' && cells['c-age'] === '1 h' && Object.keys(cells).length === 6, JSON.stringify(cells));
  assert.ok(card.querySelector('.tech-fold .tech-tags .biz-tag').textContent === 'Data', 'the tags move into Technical details');
  assert.ok(card.classList.contains('open') && !card.querySelector('.inc-more').hidden, 'a row still opens for its details');
  assert.deepStrictEqual(errors, []);
  w.close();
  return 'the List view has one header per group with #, Sev, Card, Status, Assignee and Age, each card fills those columns, and a row still opens for details';
}

async function theBoardPutsCardsInStatusColumnsAndATileOpensTheCardInASidePanel() {
  //given
  const {w, doc, errors} = await boot('#t=anoms/all');

  //when
  doc.querySelector('#card-view [data-view="board"]').click();
  await wait(50);
  const cols = [...doc.querySelectorAll('#anoms .bcol')].map((c) => c.dataset.col + ' ' + c.querySelector('.count').textContent);
  const placed = [NEW, WAIT, PROG, DONE, MUTED].map((k) => colOf(doc, k));
  const saved = w.localStorage.getItem('skopax-card-view');
  const tile = [...doc.querySelectorAll('#anoms .tile')].find((t) => t.dataset.key === NEW);
  tile.click();
  await wait(50);
  const drawer = doc.querySelector('#anoms .card-drawer');
  const inDrawer = drawer && drawer.querySelector('article.inc');
  const info = {role: drawer.getAttribute('role'), title: drawer.querySelector('.cd-t').textContent, open: inDrawer.classList.contains('open'), key: inDrawer.dataset.key, focus: doc.activeElement.className};
  drawer.dispatchEvent(new w.KeyboardEvent('keydown', {key: 'Escape', bubbles: true}));
  await wait(20);
  const after = {gone: !doc.querySelector('#anoms .card-drawer'), focus: doc.activeElement === [...doc.querySelectorAll('#anoms .tile')].find((t) => t.dataset.key === NEW).querySelector('.tile-open')};
  const again = await boot('#t=anoms/all', {'skopax-card-view': 'board'});

  //then
  assert.deepStrictEqual(cols, ['open 2', 'progress 1', 'done 1', 'muted 1']);
  assert.deepStrictEqual(placed, ['open', 'open', 'progress', 'done', 'muted'], 'each card sits in the column of its status; a stopped card nobody acted on is still Open');
  assert.strictEqual(saved, 'board', 'the choice is kept in this browser');
  assert.deepStrictEqual(info, {role: 'dialog', title: 'Card #153', open: true, key: NEW, focus: 'btn sec small cd-close'}, 'a tile opens the full card, expanded, in a side panel');
  assert.deepStrictEqual(after, {gone: true, focus: true}, 'Escape closes the panel and gives the focus back to the tile');
  assert.ok(again.doc.querySelector('#anoms .board') && again.doc.querySelector('#card-view [data-view="board"]').getAttribute('aria-pressed') === 'true', 'a reload keeps the Board');
  assert.deepStrictEqual(errors.concat(again.errors), []);
  w.close(); again.w.close();
  return 'the Board puts every card in its status column (Open, In progress, Done, Muted), a tile opens the full card in a side panel that Escape closes, and the choice survives a reload';
}

async function theFiltersStillNarrowTheBoardAndACardLinkOpensItsPanel() {
  //given
  const {w, doc, errors} = await boot('#t=anoms/open', {'skopax-card-view': 'board'});

  //when
  const openOnly = [...doc.querySelectorAll('#anoms .tile')].map((t) => t.dataset.key).sort();
  const search = doc.getElementById('card-search');
  search.value = 'inventory';
  search.dispatchEvent(new w.Event('input', {bubbles: true}));
  await wait(400);
  const searched = [...doc.querySelectorAll('#anoms .tile')].map((t) => t.dataset.key);
  search.value = '';
  search.dispatchEvent(new w.Event('input', {bubbles: true}));
  await wait(400);
  w.location.hash = '#a=' + encodeURIComponent(PROG);
  await wait(200);
  const linked = doc.querySelector('#anoms .card-drawer article.inc');

  //then
  assert.deepStrictEqual(openOnly, [NEW, WAIT].sort(), 'an Open link that names the filter keeps its meaning on the Board');
  assert.deepStrictEqual(searched, [PROG], 'search narrows the Board');
  assert.ok(linked && linked.dataset.key === PROG, 'a card link opens that card in the side panel');
  assert.deepStrictEqual(errors, []);
  w.close();
  return 'a link that names Open filters the Board, search still decides which cards the Board shows, and a card link opens its side panel';
}

async function waitingAndInvestigatedCardsStayInOpenAndOnlyALiveRunTagsTheTile() {
  //given
  const DIVED = 'log|orders-service|ERROR|dived', LOOKING = 'log|profile-service|WARN|looking';
  const more = [
    {key: DIVED, sev: 'warn', status: 'open', svc: 'orders-service', label: 'ERROR lines', src: 'logs', sig: 'log', now: 3, firstSeen: iso(80), lastSeen: iso(1), num: 160, triage: 'dived', note: {text: 'PayCo 502s, nothing to fix on our side', at: iso(10)}},
    {key: LOOKING, sev: 'warn', status: 'open', svc: 'profile-service', label: 'WARN lines', src: 'logs', sig: 'log', now: 2, firstSeen: iso(70), lastSeen: iso(2), num: 161, triage: 'investigating'},
  ];
  const {w, doc, errors} = await boot('#t=anoms/all', null, {more});
  doc.querySelector('#card-view [data-view="board"]').click();
  await wait(50);
  const tags = (key) => [...tileOf(doc, key).querySelectorAll('.tile-foot .tag')].map((x) => x.textContent);
  const order = [...colEl(doc, 'open').querySelectorAll('.tile')].map((x) => x.dataset.key);

  //then
  assert.deepStrictEqual([NEW, LOOKING, DIVED, WAIT].map((k) => colOf(doc, k)), ['open', 'open', 'open', 'open'], 'firing, investigated and stopped cards nobody acted on are all Open');
  assert.deepStrictEqual([...doc.querySelectorAll('#anoms .bcol')].map((c) => c.dataset.col), ['open', 'progress', 'done', 'muted'], 'no New or Waiting column');
  assert.strictEqual(colEl(doc, 'open').querySelector('.bcol-h').title, 'firing, or stopped with nobody acting on it yet; critical first, firing before stopped');
  assert.deepStrictEqual(order, [NEW, DIVED, LOOKING, WAIT], 'critical first, then the firing ones, the stopped one last');
  assert.deepStrictEqual([tags(DIVED), tags(LOOKING), tags(WAIT)], [[], ['Investigating'], []], 'only a live investigation shows on the tile; investigated and stopped are left to the panel');
  assert.deepStrictEqual(tags(NEW), ['Data']);
  assert.ok(colEl(doc, 'done').querySelector('.bcol-h svg.bcol-tick') && [...doc.querySelectorAll('.bcol-h svg.bcol-tick')].length === 1, 'only the Done column carries the green tick');
  assert.strictEqual(colEl(doc, 'done').querySelector('.bcol-h h3').textContent, 'Done');
  assert.strictEqual(doc.querySelector('#bf-lists .fb-i[data-f="stale"]'), null, 'no separate Waiting entry in the Status list');
  assert.strictEqual(doc.querySelector('#bf-lists .fb-i[data-f="open"]'), null, 'the board Status list has no Open entry, the columns show every status');
  assert.strictEqual(colEl(doc, 'open').querySelector('.bcol-h .count').textContent, '4', 'the Open column counts them all, the investigated and the stopped card included');
  assert.strictEqual(doc.getElementById('count-anoms').textContent, '4', 'the Anomalies tab shows one Open count');
  assert.deepStrictEqual(errors, []);
  w.close();
  console.log('PASS on the board waiting and investigated cards stay Open with an Investigated, Investigating or Cleared tag; the Status list and the tab show one Open count');
}

async function aDropAnywhereInAColumnMovesTheCardAndTheColumnsFillTheBoard() {
  //given
  const {w, doc, errors, posted} = await boot('#t=anoms/all', {'skopax-card-view': 'board'});
  const style = (el) => w.getComputedStyle(el);

  //when
  const empty = colEl(doc, 'progress');
  [...empty.querySelectorAll('.tile')].forEach((t) => t.remove());
  const zero = empty.querySelectorAll('.tile').length === 0;
  const moved = drag(w, doc, NEW, empty.dataset.col, '.bcol-body');
  await wait(80);

  //then
  assert.strictEqual(style(doc.querySelector('#anoms .board')).getPropertyValue('align-items'), 'stretch', 'every column is as tall as the board');
  assert.ok(/\.board \{[^}]*min-height: max\(14rem, calc\(100vh - var\(--top-h\)/.test(require('fs').readFileSync(TEMPLATE, 'utf8')) && style(colEl(doc, 'progress').querySelector('.bcol-body')).getPropertyValue('align-content') === 'start', 'the board reaches the bottom of the screen and cards stay at the top');
  assert.ok(zero, 'the column has no cards');
  assert.ok(moved.allowed, 'the body area below the header accepts the drag, not only a tile');
  assert.deepStrictEqual(posted.map((b) => b.key), [NEW], 'the drop on the column body sent the move');
  assert.deepStrictEqual(errors, []);
  w.close();
  return 'a drop on the empty area of a column, or on a column with no cards, moves the card, and the columns stretch to the board height';
}

async function aBusinessRecommendationNeverReplacesTheTitleOrWhatHappened() {
  //given
  const {w, doc, errors} = await boot('#t=anoms/all', {'skopax-card-view': 'board'});
  const key = 'log|checkout-bff|ERROR|boom';
  const card = {key, svc: 'checkout-bff', label: 'ERROR logs', what: 'ERROR lines rose from 2 to 40 in the last hour.', recommend: 'Roll back the release.', tags: [{id: 'bizdev'}],
    business: {text: 'Back office: stop the campaign until checkout works again.', kind: 'action'}};
  const info = Object.assign({}, card, {business: {text: 'Checkout is slow for visitors.', kind: 'info'}});
  const bare = Object.assign({}, card, {recommend: ''});
  const section = (a, cls) => { const d = doc.createElement('div'); d.innerHTML = w.whatHtml(a) + w.todoHtml(a, true); const n = d.querySelector(cls); return n ? n.querySelector('p').textContent : null; };

  //when
  const got = [w.cardTitle(card), w.cardTitle(bare), section(card, '.card-what'), section(card, '.card-todo'), section(bare, '.card-what'), section(bare, '.card-todo')];

  //then
  assert.deepStrictEqual(got, ['boom', 'boom', 'ERROR lines rose from 2 to 40 in the last hour.', 'Roll back the release.', 'ERROR lines rose from 2 to 40 in the last hour.', 'Back office: stop the campaign until checkout works again.']);
  assert.strictEqual(w.cardTitle(info), 'Checkout is slow for visitors.', 'an info sentence still says what happened');
  assert.strictEqual(section(info, '.card-what'), 'Checkout is slow for visitors.');
  assert.deepStrictEqual(errors, []);
  w.close();
  return 'a recommendation for a business team never replaces the card title or What happened';
}

async function aPageTyposActionCardTileIsNeverBlankAndAStaleDraftIsNotShown() {
  //given
  const {w, errors} = await boot('#t=anoms/all', {'skopax-card-view': 'board'});
  const typo = w.tile({key: 'page-typos|example.com/x', svc: 'example.com/x', label: 'typos', sev: 'warn', status: 'open', firstSeen: new Date().toISOString(), tags: [{id: 'bizdev'}],
    business: {text: 'example.com/x: change "a.b" to "a. b" in the copy.', kind: 'action'}});
  const old = '2026-01-01T08:00:00Z', back = '2026-01-01T18:00:00Z';
  const draft = (extra) => Object.assign({text: 'Morning text.', at: old}, extra || {});

  //when
  const title = typo.querySelector('.tile-svc').textContent.trim();
  const got = [w.draftOf({slackDraft: draft()}) !== null, w.draftOf({slackDraft: draft(), resolvedBackAt: back}), w.draftOf({slackDraft: draft({at: '2026-01-01T19:00:00Z'}), resolvedBackAt: back}) !== null,
    w.draftOf({slackDraft: draft({at: '2026-01-01T19:00:00Z', since: old}), resolvedBackAt: back}), w.draftOf({slackDraft: draft({at: 'not a time'}), resolvedBackAt: back})];

  //then
  assert.ok(title.length > 0 && !title.startsWith('Recommended'), 'the tile of an action card keeps a title: ' + title);
  assert.deepStrictEqual(got, [true, null, true, null, null]);
  assert.deepStrictEqual(errors, []);
  w.close();
  return 'a page-typos action card keeps a title and a draft from before the card came back is not shown';
}

(async () => {
  console.log('PASS ' + await theBoardIsTheDefaultAndAllTopsTheMenu());
  console.log('PASS ' + await assigneeAndTagChipsFilterTheBoardTogetherAndALinkKeepsThem());
  console.log('PASS ' + await draggingATileMovesTheCardAndOnlyMutedAsksHowLong());
  console.log('PASS ' + await guestsCannotDragAndARefusedMoveSaysWhy());
  console.log('PASS ' + await jiraCreateAndLinkSitInTheTicketGroupOfTheMenu());
  console.log('PASS ' + await severityChangesFromTheCardAndAHandSetOneSaysSo());
  console.log('PASS ' + await movingAnInFlightCardToInformationSaysItStaysOnTheBoardUntilItIsDone());
  console.log('PASS ' + await tilesAndRowsTitleACardByItsMessageOrItsBusinessSentence());
  console.log('PASS ' + await aBusinessRecommendationNeverReplacesTheTitleOrWhatHappened());
  console.log('PASS ' + await aPageTyposActionCardTileIsNeverBlankAndAStaleDraftIsNotShown());
  console.log('PASS ' + await aCardWithNoChangeFor48HoursMovesToArchivedAndShowsNowhereElse());
  console.log('PASS ' + await theListHasColumnsAndARowStillOpensForDetails());
  console.log('PASS ' + await theBoardPutsCardsInStatusColumnsAndATileOpensTheCardInASidePanel());
  console.log('PASS ' + await theFiltersStillNarrowTheBoardAndACardLinkOpensItsPanel());
  console.log('PASS ' + await aDropAnywhereInAColumnMovesTheCardAndTheColumnsFillTheBoard());
  await waitingAndInvestigatedCardsStayInOpenAndOnlyALiveRunTagsTheTile();
})().catch((e) => { console.error('FAIL', e.message); console.error(e); process.exit(1); });
