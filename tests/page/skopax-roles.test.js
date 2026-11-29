const pageHtml = require('./skopax-page');
const assert = require('assert');
const {JSDOM, VirtualConsole} = require('jsdom');

const TEMPLATE = process.argv[2];
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const iso = (min) => new Date(Date.now() - min * 60000).toISOString();
const KEY = 'log|checkout-service|ERROR|boom';
const gone = (n) => !n || n.hidden || n.classList.contains('ro-gone');
const text = (n) => (n ? n.textContent.trim() : '');

const ROLES = {
  anon: {loginEnabled: true, user: null, userRole: null, operator: false, admin: false},
  viewer: {loginEnabled: true, user: 'vic@example.com', userRole: 'viewer', operator: false, admin: false},
  operator: {loginEnabled: true, user: 'olga@example.com', userRole: 'operator', operator: true, admin: false},
  admin: {loginEnabled: true, user: 'alice@example.com', userRole: 'admin', operator: true, admin: true},
  off: {loginEnabled: false, user: null, userRole: null, operator: false, admin: false},
};

function state() {
  return {rev: 1, updatedAt: iso(0), sweptIso: iso(1), nextIso: new Date(Date.now() + 3600000).toISOString(), sources: {prom: 'ok'}, summary: {level: 'warn', headline: 'h', points: [], at: iso(1)},
    anomalies: [{key: KEY, num: 7, svc: 'checkout-service', label: 'ERROR lines', sev: 'warn', status: 'open', now: 40, d1: 5, d7: 4, firstSeen: iso(30), lastSeen: iso(1), ns: '-', src: 'logs', sig: 'log'}],
    services: [], history: [], logTop: [], routes: [], cloudflare: {checks: [], edge: [], certs: []}, deploys: []};
}

const SPEND = new Set(['usd', 'spentToday', 'cap']);
function strip(v) {
  if (Array.isArray(v)) return v.map(strip);
  if (v && typeof v === 'object') return Object.fromEntries(Object.entries(v).filter(([k]) => !SPEND.has(k)).map(([k, x]) => [k, strip(x)]));
  return v;
}

const INFO = {mode: 'live', enabled: true, stopped: null, spentToday: 3.4, cap: 20, lastRun: iso(9), problem: null};
function board() {
  return {at: iso(0), mode: 'live', enabled: true, halted: null, problem: null, unplaced: [], waiting: [],
    rooms: [{id: 'r0', name: 'Room 1', takes: 'questions', run: null}],
    recent: [{id: 'run-1', trigger: 'cards', keys: [KEY], startedAt: iso(30), outcome: 'done', toolCalls: 4, usd: 0.42}],
    limits: {slackAsks: 0, slackAskCap: 10, gateCalls: 0, gateCap: 60, spentToday: 3.4, cap: 20, askers: [], perPersonCap: 4, pageAsks: 0, pageAskCap: 6}};
}

async function boot(role, hash, opts) {
  opts = opts || {};
  const errors = [], calls = [];
  const vc = new VirtualConsole();
  vc.on('jsdomError', (e) => errors.push(String(e.message || e)));
  const anon = role === 'anon' || role === 'off';
  const dom = new JSDOM(pageHtml(TEMPLATE).replace('/*__SKOPAX_DATA__*/', JSON.stringify(state())), {
    url: 'https://skopax.example.com/' + (hash || '#t=anoms'), runScripts: 'dangerously', pretendToBeVisual: true, virtualConsole: vc,
    beforeParse(w) {
      w.scrollTo = () => {};
      w.Element.prototype.scrollIntoView = function () {};
      w.fetch = async (path, o) => {
        const p = String(path), method = (o && o.method) || 'GET', body = o && o.body ? JSON.parse(o.body) : null;
        const ok = (b, status) => ({ok: true, status: status || 200, json: async () => JSON.parse(JSON.stringify(b)), text: async () => JSON.stringify(b)});
        const bad = (status, detail, field) => ({ok: false, status, json: async () => ({detail, field})});
        const masked = (b) => (anon ? strip(b) : b);
        calls.push([method, p, body]);
        if (opts.hook) { const hooked = await opts.hook(method, p, body, {ok, bad}); if (hooked) return hooked; }
        if (p.startsWith('/api/me')) return ok(Object.assign({chat: true, features: {chat: true, investigator: true}, featureOff: {}, teams: [], tags: []}, ROLES[role]));
        if (p.startsWith('/api/server')) return ok({investigate: masked(Object.assign({}, INFO, opts.info || {})), plugins: []});
        if (p.startsWith('/api/investigator/status')) return ok(masked(board()));
        if (p.startsWith('/api/investigator/usage')) return ok(masked({runs: 2, usd: 0.5, cacheShare: 0.5}));
        if (p.startsWith('/api/requests')) return ok(masked([{id: 'q1', type: 'ask', source: 'slack', status: 'done', text: 'Why?', requestedBy: 'nina', requestedAt: iso(9), cards: [], run: {id: 'run-1', outcome: 'done', usd: 0.31, toolCalls: 2, recap: 'x'}}]));
        if (p.startsWith('/api/investigations')) return ok(masked([{id: 'run-1', mode: 'live', trigger: 'cards', keys: [KEY], startedAt: iso(30), outcome: 'done', toolCalls: 4, usd: 0.42, recap: 'x'}]));
        if (p.startsWith('/api/card-runs')) return ok({});
        if (p.startsWith('/api/notifications')) return anon ? bad(401, 'Log in first') : ok({unread: 0});
        if (p.startsWith('/api/costs')) return anon ? bad(401, 'Log in first') : ok({});
        if (p.startsWith('/api/actions') || p.startsWith('/api/deploy-reports')) return ok([]);
        if (p.startsWith('/api/rev')) return ok({rev: 1});
        if (p.startsWith('/api/admin')) return anon ? bad(401, 'Log in first') : opts.admin ? opts.admin(method, p, body, {ok, bad}) : bad(404, 'none');
        return {ok: false, status: 404, json: async () => ({})};
      };
    },
  });
  await wait(450);
  return {w: dom.window, doc: dom.window.document, errors, calls};
}

const card = (doc) => doc.querySelector('#anoms article.inc[data-key="' + KEY + '"]');
const note = (n) => (n && !gone(n) ? text(n) : '');
const visible = (list) => list.filter((n) => !gone(n));

async function aViewerGetsOneReadOnlyLineInTheDrawerAndNoDeadButtons() {
  //given
  const t = await boot('viewer', '#c=7');

  //when
  const acts = card(t.doc).querySelector('.acts');
  const lines = [...acts.querySelectorAll('.ro-line')];
  const buttons = [...acts.querySelectorAll('button.btn:not(.free), a.chat-btn, .op-in')];

  //then
  assert.strictEqual(lines.length, 1, 'one line per drawer');
  assert.strictEqual(note(lines[0]), 'Read-only: your role can view cards but not change them.');
  assert.deepStrictEqual(visible(buttons).map((b) => text(b)), [], 'no disabled action buttons are shown, only the line');
  assert.ok(gone(card(t.doc).querySelector('.card-ask')), 'the ask-about-this-card box is hidden');
  assert.ok(visible([...card(t.doc).querySelectorAll('.biz-tb')]).length === 0, 'the tag buttons are hidden');
  assert.deepStrictEqual(t.errors, []);
  t.w.close();
  console.log('PASS a viewer gets one read-only line in the card drawer instead of dead action buttons');
}

async function aSignedOutReaderIsToldToLogInOnceAndAnOperatorSeesNoLine() {
  //given
  const anon = await boot('anon', '#c=7');
  const operator = await boot('operator', '#c=7');

  //then
  const line = card(anon.doc).querySelector('.acts .ro-line');
  assert.strictEqual(note(line), 'Log in to take action. Log in');
  assert.match(line.querySelector('a').getAttribute('href'), /^\/login\?next=/);
  assert.strictEqual(card(anon.doc).querySelectorAll('.acts .ro-line').length, 1);
  assert.deepStrictEqual(visible([...card(anon.doc).querySelectorAll('.acts button.btn:not(.free), .acts a.chat-btn')]), []);
  assert.strictEqual(note(card(operator.doc).querySelector('.acts .ro-line')), '', 'an operator sees no line');
  assert.ok(visible([...card(operator.doc).querySelectorAll('.acts button.btn:not(.free)')]).length > 0, 'and keeps the action buttons');
  assert.ok(!gone(card(operator.doc).querySelector('.acts a.chat-btn')), 'and Ask AI');
  assert.deepStrictEqual(anon.errors.concat(operator.errors), []);
  anon.w.close(); operator.w.close();
  console.log('PASS a signed-out reader gets a Log in line once and an operator gets no line');
}

async function loginNotSetUpSaysSoOnce() {
  //given
  const t = await boot('off', '#c=7');

  //then
  assert.strictEqual(note(card(t.doc).querySelector('.acts .ro-line')), 'Read-only: actions are off until login is set up on this service.');
  assert.deepStrictEqual(visible([...card(t.doc).querySelectorAll('.acts button.btn:not(.free)')]), []);
  t.w.close();
  console.log('PASS with login not set up the drawer says actions are off, once');
}

async function aNonRoleReasonKeepsItsDisabledButton() {
  //given
  const t = await boot('operator', '#t=reqs', {info: {problem: 'key'}});

  //then
  const ask = t.doc.getElementById('req-ask');
  assert.ok(!gone(ask), 'the operator still sees the ask button');
  assert.strictEqual(ask.getAttribute('aria-disabled'), 'true');
  assert.strictEqual(ask.title, 'No AI key: add one in Settings');
  assert.strictEqual(note(t.doc.getElementById('req-ro')), '', 'and no read-only line');
  t.w.close();
  console.log('PASS a non-role reason (no AI key) keeps its disabled button and reason for an operator');
}

async function theAskEntriesFollowTheServerRuleWhichIsOperatorForBoth() {
  //given
  const seen = {};
  const off = (n) => !!n && n.classList.contains('ro-gone');
  for (const role of ['anon', 'viewer', 'operator', 'admin']) {
    const t = await boot(role, '#c=7');
    t.doc.getElementById('inv-btn').click();
    seen[role] = {
      drawerAsk: !off(card(t.doc).querySelector('.acts a.chat-btn')), drawerBox: !off(card(t.doc).querySelector('.card-ask')), requests: !off(t.doc.getElementById('req-ask')),
      menuAsk: !off(t.doc.getElementById('inv-ask')), menuChat: !off(t.doc.getElementById('inv-chat')), podAsk: !off(t.doc.getElementById('ask-btn')),
    };
    t.w.close();
  }

  //then
  const none = {drawerAsk: false, drawerBox: false, requests: false, menuAsk: false, menuChat: false, podAsk: false};
  const all = {drawerAsk: true, drawerBox: true, requests: true, menuAsk: true, menuChat: true, podAsk: true};
  assert.deepStrictEqual(seen, {anon: none, viewer: none, operator: all, admin: all}, 'POST /api/actions (ask) and POST /api/chats are both operator on the server, so every Ask entry follows it');
  console.log('PASS the drawer Ask AI and box and the Requests, menu and History asks all follow the one server rule (operator)');
}

async function requestsAndTheInvestigatorSayTheirLineOnce() {
  //given
  const viewer = await boot('viewer', '#t=reqs');
  const anon = await boot('anon', '#t=reqs');
  const operator = await boot('operator', '#t=reqs');
  const admin = await boot('admin', '#t=reqs');
  for (const t of [viewer, anon, operator, admin]) t.doc.getElementById('inv-btn').click();
  const lines = (t, id) => note(t.doc.getElementById(id));

  //then
  assert.strictEqual(lines(viewer, 'req-ro'), 'Read-only: your role can read requests but not ask the investigator.');
  assert.strictEqual(lines(anon, 'req-ro'), 'Log in to ask the investigator. Log in');
  assert.strictEqual(lines(operator, 'req-ro'), '');
  assert.ok(gone(viewer.doc.getElementById('req-ask')) && gone(anon.doc.getElementById('req-ask')));
  assert.strictEqual(lines(viewer, 'inv-ro'), 'Read-only: your role can see the investigator but not ask or stop it.');
  assert.strictEqual(lines(anon, 'inv-ro'), 'Log in to ask or stop the investigator. Log in');
  assert.strictEqual(lines(operator, 'inv-ro'), 'Only admins can stop or resume the investigator.');
  assert.strictEqual(lines(admin, 'inv-ro'), '');
  const podLines = (t) => visible([...t.doc.querySelectorAll('#pod-ctl .ro-line')]).map(text);
  assert.deepStrictEqual(podLines(viewer), ['Read-only: your role can see the investigator but not ask or stop it.'], 'History says it once');
  assert.deepStrictEqual(podLines(operator), ['Only admins can stop or resume the investigator.']);
  assert.deepStrictEqual(podLines(admin), []);
  for (const t of [viewer, anon, operator]) assert.ok(gone(t.doc.getElementById('inv-stop')) && gone(t.doc.querySelector('#pod-ctl .admin-only')), 'Stop is hidden for everyone but an admin');
  assert.ok(!gone(admin.doc.getElementById('inv-stop')));
  for (const t of [viewer, anon, operator, admin]) { assert.deepStrictEqual(t.errors, []); t.w.close(); }
  console.log('PASS Requests and the Investigator controls say their read-only line once per surface and hide Stop for everyone but an admin');
}

async function theChatSaysItsLineForAViewerAndKeepsTheLoginTextForAGuest() {
  //given
  const viewer = await boot('viewer', '#t=chat');
  const anon = await boot('anon', '#t=chat');

  //then
  assert.strictEqual(note(viewer.doc.getElementById('chat-ro')), 'Read-only: your role can read chats but not send messages.');
  assert.strictEqual(note(anon.doc.getElementById('chat-ro')), '', 'a guest gets the Log in text in the chat box, not a second line');
  assert.match(text(anon.doc.querySelector('#chat .chat-login')), /^Log in to chat with Skopax\. Log in$/);
  viewer.w.close(); anon.w.close();
  console.log('PASS the Chat page says its read-only line for a viewer and keeps the one Log in text for a guest');
}

async function theBellAndTheMineChipAreHiddenForAnonymousReaders() {
  //given
  const anon = await boot('anon');
  const viewer = await boot('viewer');

  //then
  assert.ok(anon.doc.getElementById('top-bell').hidden, 'no bell without a login');
  assert.ok(!viewer.doc.getElementById('top-bell').hidden);
  assert.strictEqual(anon.doc.querySelector('#bf-main .qf-c[data-type="who:me"]'), null, 'no Mine chip without a login');
  assert.ok(viewer.doc.querySelector('#bf-main .qf-c[data-type="who:me"]'));
  assert.deepStrictEqual(anon.errors.concat(viewer.errors), []);
  anon.w.close(); viewer.w.close();
  console.log('PASS the bell and the Mine chip are hidden for anonymous readers');
}

async function spendIsHiddenFromSignedOutReadersEverywhereItShowed() {
  //given
  const anon = await boot('anon', '#t=inv');
  const viewer = await boot('viewer', '#t=inv');
  const page = (t) => text(t.doc.getElementById('inv'));

  //then
  assert.strictEqual(text(anon.doc.querySelector('#inv-btn .ib-t')), 'Investigator', 'the top bar shows no spend');
  assert.doesNotMatch(anon.doc.getElementById('inv-btn').title, /\$/);
  assert.doesNotMatch(text(anon.doc.getElementById('inv-state')), /\$/);
  assert.doesNotMatch(page(anon), /Spend today|\$|Cost/, 'the Investigator page shows no spend, cap or cost column');
  assert.doesNotMatch(text(anon.doc.querySelector('#pod-ctl .pod-state')), /\$/, 'History shows none either');
  assert.strictEqual(text(viewer.doc.querySelector('#inv-btn .ib-t')), 'Investigator \u00b7 $3.40 / $20.00', 'a signed-in viewer keeps what Costs shows them');
  assert.match(page(viewer), /Spend today/);
  assert.match(page(viewer), /\$0\.42/);
  assert.deepStrictEqual(anon.errors.concat(viewer.errors), []);
  anon.w.close(); viewer.w.close();
  console.log('PASS spend, cap and cost are hidden from signed-out readers on the top bar, the Investigator page and History, and kept for a signed-in viewer');
}

async function escapeClosesThePaletteBeforeThePhoneFiltersSheet() {
  //given
  const t = await boot('admin', '#t=anoms');
  const {w, doc} = t;
  const pal = doc.getElementById('pal');
  const sheetOpen = () => doc.getElementById('board-filters').classList.contains('fs-open');
  const press = (target) => target.dispatchEvent(new w.KeyboardEvent('keydown', {key: 'Escape', bubbles: true, cancelable: true}));
  doc.dispatchEvent(new w.KeyboardEvent('keydown', {key: 'k', ctrlKey: true, bubbles: true, cancelable: true}));
  w.fbSheet(true, true);

  //when
  const before = [!pal.hidden, sheetOpen()];
  press(doc.activeElement || doc.body);
  const afterFirst = [!pal.hidden, sheetOpen()];
  press(doc.activeElement || doc.body);
  const afterSecond = [!pal.hidden, sheetOpen()];

  //then
  assert.deepStrictEqual(before, [true, true]);
  assert.deepStrictEqual(afterFirst, [false, true], 'the first Escape closes the palette only');
  assert.deepStrictEqual(afterSecond, [false, false], 'the second closes the sheet');
  assert.deepStrictEqual(t.errors, []);
  w.close();
  console.log('PASS Escape closes the topmost layer only: the palette first, then the Filters sheet');
}

async function theSideObserversAreDroppedWhenTheirGroupBoxIsDetached() {
  //given
  const t = await boot('admin', '#t=anoms');
  const {w} = t;
  const groups = w.SIDE_OBS.length;

  //when
  for (let i = 0; i < 4; i++) w.sideGroups();

  //then
  assert.ok(groups > 0, 'the labelled groups are observed');
  assert.strictEqual(w.SIDE_OBS.length, groups, 'a rebuild does not pile up observers');
  assert.ok(w.SIDE_OBS.every((e) => e.box.isConnected), 'every kept observer watches a box on the page');
  assert.deepStrictEqual(t.errors, []);
  w.close();
  console.log('PASS the side groups drop and disconnect the observers of detached boxes');
}

(async () => {
  await aViewerGetsOneReadOnlyLineInTheDrawerAndNoDeadButtons();
  await aSignedOutReaderIsToldToLogInOnceAndAnOperatorSeesNoLine();
  await loginNotSetUpSaysSoOnce();
  await aNonRoleReasonKeepsItsDisabledButton();
  await theAskEntriesFollowTheServerRuleWhichIsOperatorForBoth();
  await requestsAndTheInvestigatorSayTheirLineOnce();
  await theChatSaysItsLineForAViewerAndKeepsTheLoginTextForAGuest();
  await theBellAndTheMineChipAreHiddenForAnonymousReaders();
  await spendIsHiddenFromSignedOutReadersEverywhereItShowed();
  await escapeClosesThePaletteBeforeThePhoneFiltersSheet();
  await theSideObserversAreDroppedWhenTheirGroupBoxIsDetached();
})().catch((e) => { console.error('FAIL', e.message); console.error(e); process.exit(1); });
