const pageHtml = require('./skopax-page');
const assert = require('assert');
const fs = require('fs');
const {JSDOM, VirtualConsole} = require('jsdom');

const TEMPLATE = process.argv[2];
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const iso = (min) => new Date(Date.now() - min * 60000).toISOString();
const KEY = 'log|checkout-service|ERROR|boom';
const KEY_REASON = 'No AI key: add one in Settings';
const MODEL_REASON = 'The AI model is not known: pick one in Settings';
const OFF_REASON = 'The investigator is off: an admin turns it on in Settings';

function stateWith() {
  return {rev: 5, updatedAt: iso(0), sweptIso: iso(1), nextIso: iso(120), sweptAt: '21:04', nextRun: '22:04', offline: null, serverPasses: {prom: {at: iso(7)}},
    sources: {prom: 'ok'}, summary: {level: 'warn', headline: 'h', points: [], at: iso(1)},
    anomalies: [{key: KEY, svc: 'checkout-service', label: 'ERROR pattern', sev: 'warn', status: 'open', now: 40, d1: 5, d7: 4, firstSeen: iso(30), lastSeen: iso(1), ns: '-', src: 'logs'}],
    services: [], history: [], logTop: [], routes: [], cloudflare: {checks: [], edge: [], certs: []}, deploys: []};
}

async function boot(info, extra, narrow) {
  const errors = [];
  const vc = new VirtualConsole();
  vc.on('jsdomError', (e) => errors.push(String(e.message || e)));
  const state = stateWith();
  const html = pageHtml(TEMPLATE).replace('/*__SKOPAX_DATA__*/', JSON.stringify(state).replace(/<\//g, '<\\/'));
  const dom = new JSDOM(html, {
    url: 'https://skopax.example.com/', runScripts: 'dangerously', pretendToBeVisual: true, virtualConsole: vc,
    beforeParse(w) {
      if (!narrow) w.localStorage.setItem('skopax-live', '1');
      w.scrollTo = () => {};
      w.Element.prototype.scrollIntoView = function () {};
      w.fetch = async (p, opt) => {
        const path = String(p);
        if (opt && opt.method === 'PUT') return {ok: true, status: 200, json: async () => Object.assign({}, info, {stopped: {by: 'dora.lane', at: iso(0)}})};
        const body = path.startsWith('/api/me') ? Object.assign({loginEnabled: true, user: 'dora.lane@example.com', operator: true, admin: true, chat: true, features: {chat: true, investigator: true}}, extra || {})
          : path.startsWith('/api/rev') ? {rev: state.rev} : path.startsWith('/api/server') ? {investigate: info} : [];
        return {ok: true, status: 200, json: async () => body, text: async () => JSON.stringify(body)};
      };
    },
  });
  await wait(400);
  return {dom, w: dom.window, doc: dom.window.document, errors};
}

const live = (more) => Object.assign({mode: 'live', enabled: true, stopped: null, spentToday: 3.4, cap: 20, lastRun: iso(9), problem: null}, more || {});
const shown = (n) => !n.hidden;

async function noKeyShowsInTheTopBarAndDisablesEveryAskEntry() {
  //given
  const t = await boot(live({mode: 'shadow', enabled: false, problem: 'key'}));
  const {doc} = t;

  //when
  doc.getElementById('inv-btn').click();

  //then
  const btn = doc.getElementById('inv-btn');
  assert.strictEqual(btn.textContent, 'Investigator \u00b7 no key', 'the top bar says there is no key instead of the spend');
  assert.ok(btn.classList.contains('off'), 'and looks off');
  assert.strictEqual(doc.getElementById('inv-state').textContent, KEY_REASON);
  for (const id of ['inv-ask', 'req-ask', 'ask-btn']) {
    const b = doc.getElementById(id);
    assert.strictEqual(b.getAttribute('aria-disabled'), 'true', id + ' is disabled');
    assert.strictEqual(b.title, KEY_REASON, id + ' says why');
  }
  assert.strictEqual(doc.getElementById('inv-chat').getAttribute('aria-disabled'), null, 'opening the Chat page stays possible, to read the old chats');
  assert.ok(shown(doc.getElementById('req-why')) && doc.getElementById('req-why').textContent === KEY_REASON, 'Requests says it in the page, not only in a tooltip');
  assert.ok(shown(doc.getElementById('chat-why')) && doc.getElementById('chat-why').textContent.indexOf(KEY_REASON + '. ') === 0, 'Chat says it above the chat, and that a message waits');
  assert.match(doc.querySelector('#pod-ctl .pod-why').textContent, /^No AI key: add one in Settings$/, 'History says it too');
  assert.deepStrictEqual(t.errors, []);
  t.w.close();
  console.log('PASS with no AI key the top bar says no key and every Ask entry is disabled with that reason');
}

async function aWorkingInvestigatorLeavesAskEnabledAndSilent() {
  //given
  const t = await boot(live());
  const {doc} = t;

  //when
  doc.getElementById('inv-btn').click();

  //then
  for (const id of ['inv-ask', 'req-ask', 'ask-btn']) assert.strictEqual(doc.getElementById(id).getAttribute('aria-disabled'), null, id + ' stays usable');
  assert.ok(!shown(doc.getElementById('req-why')) && !shown(doc.getElementById('chat-why')), 'no note');
  assert.strictEqual(doc.getElementById('inv-btn').textContent, 'Investigator \u00b7 $3.40 / $20.00');
  assert.strictEqual(doc.querySelector('#pod-ctl .pod-why'), null);
  t.w.close();
  console.log('PASS a working investigator leaves the Ask entries enabled and says nothing');
}

async function anUnknownModelAndAnOffModeSayTheirOwnReasons() {
  //given
  const model = await boot(live({enabled: false, problem: 'model'}));
  const off = await boot({mode: 'off', enabled: false, stopped: null, spentToday: 0, cap: 20, problem: null});
  const switched = await boot(live(), {features: {chat: true, investigator: false}, featureOff: {investigator: 'Server text: switched off.'}});

  //then
  assert.strictEqual(model.doc.getElementById('inv-btn').textContent, 'Investigator \u00b7 no model');
  assert.strictEqual(model.doc.getElementById('inv-ask').title, MODEL_REASON);
  assert.ok(off.doc.getElementById('inv-btn').hidden, 'no menu while the mode is off');
  assert.strictEqual(off.doc.getElementById('req-ask').getAttribute('aria-disabled'), 'true', 'but Requests still cannot ask');
  assert.strictEqual(off.doc.getElementById('req-ask').title, OFF_REASON);
  assert.strictEqual(off.doc.getElementById('req-why').textContent, OFF_REASON);
  assert.strictEqual(switched.doc.getElementById('req-ask').title, 'Server text: switched off.', 'a switched-off investigator gives the server text');
  assert.ok(off.doc.querySelector('#reqs .req-ask-or').hidden, 'the empty Requests text does not offer a disabled button');
  assert.ok(model.doc.querySelector('#reqs .req-ask-or').hidden, 'and a model problem hides it too');
  assert.ok(switched.doc.querySelector('#reqs .req-ask-or').hidden, 'and so does a switched-off investigator');
  for (const x of [model, off, switched]) x.w.close();
  console.log('PASS an unknown model, an off mode and a switched-off investigator each give their own reason');
}

async function oneVerbAsksEverywhere() {
  //given
  const t = await boot(live());
  const {doc} = t;

  //then
  assert.strictEqual(doc.getElementById('inv-ask').textContent, 'Ask AI\u2026');
  assert.strictEqual(doc.getElementById('req-ask').textContent, 'Ask AI');
  assert.strictEqual(doc.getElementById('ask-btn').textContent, 'Ask AI');
  assert.strictEqual(doc.getElementById('ask-title').textContent, 'Ask AI');
  assert.strictEqual(doc.getElementById('ask-yes').textContent, 'Ask');
  assert.strictEqual(doc.getElementById('inv-chat').textContent, 'Open chat', 'the other item is the page, so it is not an asking verb');
  const body = doc.body.cloneNode(true);
  body.querySelectorAll('script, style').forEach((n) => n.remove());
  const text = body.textContent;
  assert.ok(!/Ask the investigator|Ask in chat/.test(text), 'no second verb is left on the page');
  t.w.close();
  console.log('PASS Ask AI is the one verb for the top bar, Requests, History and the ask dialog');
}

async function theStoppedBannerAndTagOpenTheInvestigatorMenu() {
  //given
  const t = await boot(live({stopped: {by: 'alice@example.com', at: iso(5)}}));
  const {doc, w} = t;
  const pop = doc.getElementById('inv-pop');

  //when
  const link = doc.querySelector('#banner [data-inv-open]'), hash = w.location.hash;
  link.click();

  //then
  assert.match(doc.getElementById('banner').textContent, /^Investigator stopped \u00b7 by alice@example\.com .* \u00b7 the checks still run; Resume from the Investigator menu at the top$/);
  assert.ok(!pop.hidden, 'the banner link opens the Investigator menu and the same click does not close it');
  assert.strictEqual(doc.getElementById('inv-btn').getAttribute('aria-expanded'), 'true');
  assert.strictEqual(w.location.hash, hash, 'and nothing navigates away');

  //when
  doc.body.click();
  assert.ok(pop.hidden, 'a click elsewhere still closes it');
  const tag = doc.getElementById('off-tag');
  tag.click();

  //then
  assert.strictEqual(tag.tagName, 'BUTTON');
  assert.ok(!tag.hidden && !pop.hidden, 'the tag opens the same menu');
  assert.strictEqual(tag.title, 'The checks still run; only the investigator is stopped. Resume from the Investigator menu at the top.');
  assert.ok(/Resume/.test(doc.getElementById('inv-stop').textContent), 'where the button says Resume');
  t.w.close();
  console.log('PASS the stopped banner and tag say to resume from the Investigator menu and open it');
}

async function withTheMenuHiddenTheBannerLinkGoesToHistory() {
  //given
  const t = await boot({mode: 'off', enabled: false, stopped: {by: 'alice@example.com', at: iso(5)}, spentToday: 0, cap: 20, problem: null});

  //when
  const link = t.doc.querySelector('#banner [data-inv-open]');
  const event = new t.w.MouseEvent('click', {bubbles: true, cancelable: true});
  link.dispatchEvent(event);

  //then
  assert.ok(t.doc.getElementById('inv-btn').hidden, 'there is no menu to open');
  assert.strictEqual(event.defaultPrevented, false, 'so the link keeps its address');
  assert.strictEqual(link.getAttribute('href'), '#t=acts', 'which is History, where Resume lives too');
  t.w.close();
  console.log('PASS with no menu the banner link falls back to History');
}

async function theStoppedTagIsOnlyForTheCrampedBar() {
  //given
  const css = fs.readFileSync(TEMPLATE, 'utf8');

  //then
  assert.match(css, /@media \(min-width: 641px\) \{ \.top \.off-tag \{ display: none; \} \}/, 'on a wide bar the button already says stopped, so the tag leaves the search box alone');
  console.log('PASS the stopped tag shows only where the Investigator button is icon only');
}

async function stoppedBeatsRunningOnThePill() {
  //given
  const t = await boot(live({stopped: {by: 'alice@example.com', at: iso(5)}}));
  const run = {id: 'r9', trigger: 'cards', keys: [KEY], startedAt: iso(3), toolCalls: 2, usd: 0.1, room: 'investigator-room-0'};

  //when
  t.w.runTake({halted: 'stopped', rooms: [{id: 'investigator-room-0', run}], unplaced: [], waiting: [], recent: []});
  t.w.runShowPaint();

  //then
  const pill = t.doc.getElementById('run-pill');
  assert.ok(!pill.hidden);
  assert.strictEqual(pill.querySelector('.rp-say').textContent, 'Investigator paused', 'a stopped investigator is not "Investigating"');
  assert.deepStrictEqual([...pill.querySelectorAll('.rp-bit')].map((x) => x.textContent), ['1 finishing']);
  assert.ok(pill.classList.contains('run-warn') && pill.classList.contains('run-paused') && !pill.querySelector('.run-ind'));
  t.w.close();
  console.log('PASS a stopped investigator with a run still finishing reads paused on the pill');
}

async function stoppingRefreshesTheBoardAtOnce() {
  //given
  const t = await boot(live());
  const calls = [];
  t.w.loadInvestigator = () => calls.push('board');
  t.doc.getElementById('inv-btn').click();

  //when
  t.doc.getElementById('inv-stop').click();
  t.doc.getElementById('inv-stop').click();
  await wait(60);

  //then
  assert.deepStrictEqual(calls, ['board'], 'the pill does not wait for the next poll');
  t.w.close();
  console.log('PASS stopping refreshes the run board at once so the pill follows');
}

async function historyHeaderGroupsActionsApartFromTheGuardFilter() {
  //given
  const t = await boot(live({stopped: {by: 'alice@example.com', at: iso(5)}}));
  t.w.ADMIN_OK = true;

  //when
  t.w.renderPodRuns();

  //then
  const ctl = t.doc.getElementById('pod-ctl');
  assert.deepStrictEqual([...ctl.querySelectorAll('.pod-acts > button')].map((b) => b.textContent), ['Resume', 'Ask AI'], 'the actions share one group');
  assert.deepStrictEqual([...ctl.querySelectorAll('.pod-filter > button')].map((b) => b.textContent), ['Guard objected'], 'the run filter sits apart from them');
  assert.ok(ctl.querySelector('.pod-state').textContent.startsWith('live'), 'the state line comes first');
  t.w.close();
  console.log('PASS the History header keeps the actions in one group and the guard filter in its own');
}

async function theStoppedNoteSaysWhereToResumeInEveryPack() {
  //given
  const WORDS = ['Resume from the Investigator menu at the top', 'The checks still run; only the investigator is stopped. Resume from the Investigator menu at the top.', 'Not every source answered', 'Open chat', 'Ask AI',
    'Ask AI\u2026', 'Ask', KEY_REASON, MODEL_REASON, OFF_REASON, 'Investigator \u00b7 no key', 'Investigator \u00b7 no model', 'The AI investigator is switched off', 'Messages you send now wait until it is fixed.',
    'No AI key: add one in Settings. Nothing runs until there is one.', 'The AI model is not known: pick one in Settings. Nothing runs until it is set.', 'No AI key', 'No AI model', '{0} finishing',
    'The investigator is on but has no AI key: add one in Settings', 'The investigator is on but its AI model is not known: pick one in Settings', 'Opens the Chat page: talk with the investigator in a private chat'];
  for (const lang of ['de', 'es', 'fr', 'tr']) {
    //when
    const pack = JSON.parse(fs.readFileSync(TEMPLATE.replace('/web/template.html', '/locale/' + lang + '/page.json'), 'utf8')).page;
    const missing = WORDS.filter((w) => typeof pack[w] !== 'string' || !pack[w]);

    //then
    assert.deepStrictEqual(missing, [], lang);
  }
  console.log('PASS every built-in pack carries the new investigator state words');
}

async function thePhoneChatLosesItsIntroAndItsSecondFrame() {
  //given
  const css = fs.readFileSync(TEMPLATE, 'utf8');
  const phone = css.slice(css.indexOf('@media (max-width: 640px), (max-height: 500px) and (pointer: coarse) {'));

  //then
  assert.match(phone, /#panel-chat > \.toolbar \{ display: none; \}/, 'the intro leaves the phone chat');
  assert.match(phone, /\.chat-frame \{ height: calc\(100dvh - \d+px\); min-height: 360px; border: 0; border-radius: 0;/, 'the frame fills the width and has no border of its own');
  console.log('PASS the phone chat gets the height and drops the intro and the double frame');
}

(async () => {
  await noKeyShowsInTheTopBarAndDisablesEveryAskEntry();
  await aWorkingInvestigatorLeavesAskEnabledAndSilent();
  await anUnknownModelAndAnOffModeSayTheirOwnReasons();
  await oneVerbAsksEverywhere();
  await theStoppedBannerAndTagOpenTheInvestigatorMenu();
  await withTheMenuHiddenTheBannerLinkGoesToHistory();
  await theStoppedTagIsOnlyForTheCrampedBar();
  await stoppedBeatsRunningOnThePill();
  await stoppingRefreshesTheBoardAtOnce();
  await historyHeaderGroupsActionsApartFromTheGuardFilter();
  await theStoppedNoteSaysWhereToResumeInEveryPack();
  await thePhoneChatLosesItsIntroAndItsSecondFrame();
})().catch((e) => { console.error(e); process.exit(1); });
