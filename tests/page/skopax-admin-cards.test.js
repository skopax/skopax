const pageHtml = require('./skopax-page');
const assert = require('assert');
const {JSDOM, VirtualConsole} = require('jsdom');

const TEMPLATE = process.argv[2];
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const iso = (min) => new Date(Date.now() - min * 60000).toISOString();

function item(key, group, label, kind, value, extra) {
  return Object.assign({key, group, label, help: label + ' help text', kind, live: true, value, base: value, default: value, source: 'default', by: null, at: null}, extra || {});
}

function items() {
  return [
    item('slack.channel', 'Slack', 'Channel', 'text', 'C0123', {card: 'Channel and posting', order: 0, channelName: 'alerts'}),
    item('slack.thread-hours', 'Slack', 'Thread window (h)', 'float', '6', {card: 'Threads and reminders', order: 200, unit: 'h', shortLabel: 'Thread window', default: '2', base: '2', source: 'admin', by: 'dora.lane@example.com', at: iso(5), low: 0, high: 72}),
    item('slack.ask-cap', 'Slack', 'Slack requests per hour', 'int', '10', {card: 'Questions', order: 100, unit: 'per hour', low: 0, high: 100}),
    item('slack.thread-summary', 'Slack', 'Thread summaries', 'bool', 'true', {card: 'Questions', order: 103}),
    item('slack.state-notes', 'Slack', 'Status notes in threads', 'bool', 'false', {card: 'Threads and reminders', order: 203}),
    item('general.timezone', 'General', 'Timezone', 'text', 'UTC', {card: 'Time', order: 100}),
    item('investigate.daily-usd', 'Investigator', 'Daily limit ($)', 'float', '25', {card: 'Spend and limits', order: 100, unit: '$', low: 0, high: 500}),
    item('investigate.model', 'Investigator', 'Card model', 'choice', 'claude-opus-5-5', {card: 'Models', order: 0, choices: ['claude-opus-5-5', 'claude-sonnet-5-5']}),
  ];
}

async function boot(hash, extra) {
  const errors = [], calls = [];
  const vc = new VirtualConsole();
  vc.on('jsdomError', (e) => errors.push(String(e.message || e)));
  const state = {rev: 1, updatedAt: iso(0), sweptIso: iso(1), nextIso: new Date(Date.now() + 3600000).toISOString(), sources: {prom: 'ok'}, summary: {level: 'ok', headline: 'x', points: [], at: iso(1)},
    anomalies: [], services: [], history: [], logTop: [], routes: [], cloudflare: {checks: [], edge: [], certs: []}, pmm: [], deploys: []};
  let list = items().concat(extra || []);
  const hist = [];
  const dom = new JSDOM(pageHtml(TEMPLATE).replace('/*__SKOPAX_DATA__*/', JSON.stringify(state)), {
    url: 'https://skopax.example.com/' + hash, runScripts: 'dangerously', pretendToBeVisual: true, virtualConsole: vc,
    beforeParse(w) {
      w.scrollTo = () => {};
      w.Element.prototype.scrollIntoView = function () {};
      w.fetch = async (path, opts) => {
        const p = String(path), method = (opts && opts.method) || 'GET';
        const ok = (body) => ({ok: true, status: 200, json: async () => JSON.parse(JSON.stringify(body)), text: async () => JSON.stringify(body)});
        if (p.startsWith('/api/admin')) {
          calls.push([method, p, opts && opts.body ? JSON.parse(opts.body) : null]);
          if (p.startsWith('/api/admin/history')) return ok(hist);
          if (p === '/api/admin/notices') return ok({items: []});
          if (p === '/api/admin/features') return ok({edition: 'community', items: []});
          if (p === '/api/admin/anthropic-key') return ok({using: null, admin: false, config: false, unreadable: false, updatedBy: null, updatedAt: null, note: null});
          if (p.startsWith('/api/admin/small-talk')) return {ok: false, status: 404, json: async () => ({})};
          if (p.startsWith('/api/admin/settings') && method === 'GET') return ok({items: list, rev: 3, refreshSeconds: 15});
          if (p.startsWith('/api/admin/settings')) {
            const b = JSON.parse(opts.body), was = list.find((i) => i.key === b.key);
            const next = Object.assign({}, was, {value: b.value, source: 'admin', by: 'dora.lane@example.com', at: iso(0)});
            list = list.map((i) => i.key === b.key ? next : i);
            hist.unshift({id: 'h' + (hist.length + 1), seq: hist.length + 1, key: b.key, old: was.value, new: b.value, by: 'dora.lane@example.com', at: iso(0)});
            return ok({item: next, change: {}});
          }
          return ok([]);
        }
        if (p.startsWith('/api/me')) return ok({loginEnabled: true, user: 'dora.lane@example.com', userRole: 'admin', operator: true, admin: true, teams: [], tags: []});
        if (p.startsWith('/api/rev')) return ok({rev: 1});
        if (p.startsWith('/api/nodes')) return ok({nodes: []});
        if (p.startsWith('/api/actions') || p.startsWith('/api/deploy-reports') || p.startsWith('/api/requests')) return ok([]);
        return {ok: false, status: 404, json: async () => ({})};
      };
    },
  });
  await wait(400);
  return {w: dom.window, doc: dom.window.document, errors, calls};
}

async function eachSectionSplitsIntoTitledCardsInTableOrder() {
  //given
  const {w, doc, errors} = await boot('#t=settings/slack-slack');
  const slack = doc.querySelector('#set-body .set-rows');

  //then
  assert.deepStrictEqual([...slack.querySelectorAll('.adm-card-h')].map((h) => h.firstChild.textContent), ['Channel and posting', 'Questions', 'Threads and reminders']);
  assert.deepStrictEqual([...slack.querySelectorAll('.adm-card')].map((c) => [...c.querySelectorAll('.adm-row')].map((r) => r.dataset.key)),
    [['slack.channel'], ['slack.ask-cap', 'slack.thread-summary'], ['slack.thread-hours', 'slack.state-notes']]);
  assert.deepStrictEqual(errors, []);
  w.close();
  return 'a Settings page splits into titled cards in the order the server gives';
}

async function theWorkHoursSettingsShowInTheirOwnCardOnTheSlackPage() {
  //given
  const hours = [
    item('notify.work-hours', 'Slack', 'Only Critical outside work hours', 'bool', 'false', {card: 'Work hours', order: 400}),
    item('notify.work-start', 'Slack', 'Work hours start', 'text', '09:00', {card: 'Work hours', order: 401, limit: 200}),
    item('notify.work-end', 'Slack', 'Work hours end', 'text', '18:00', {card: 'Work hours', order: 402, limit: 200}),
    item('notify.work-days', 'Slack', 'Work days', 'list', 'mon, tue, wed, thu, fri', {card: 'Work hours', order: 403, limit: 200}),
  ];
  const {w, doc, errors} = await boot('#t=settings/slack-slack', hours);
  const card = doc.querySelector('#set-body .adm-card[data-card="Work hours"]');
  const row = (key) => card.querySelector('.adm-row[data-key="' + key + '"]');

  //then
  assert.ok(card, 'the Slack page has a Work hours card');
  assert.deepStrictEqual([...card.querySelectorAll('.adm-row')].map((r) => r.dataset.key), ['notify.work-hours', 'notify.work-start', 'notify.work-end', 'notify.work-days']);
  assert.ok(!row('notify.work-hours').querySelector('input.adm-in[type="checkbox"][role="switch"]').checked, 'the switch is off by default');
  assert.strictEqual(row('notify.work-start').querySelector('.adm-in').value, '09:00');
  assert.strictEqual(row('notify.work-end').querySelector('.adm-in').value, '18:00');
  assert.strictEqual(row('notify.work-days').querySelector('.adm-in').value, 'mon, tue, wed, thu, fri');
  assert.deepStrictEqual(errors, []);
  w.close();
  return 'the work hours settings show in their own card on the Slack page';
}

async function rowsShowUnitsSwitchesAChangedDotAndOneMetaColumn() {
  //given
  const {w, doc, errors} = await boot('#t=settings/slack-slack');
  const row = (key) => doc.querySelector('#set-body .adm-row[data-key="' + key + '"]');

  //then
  assert.strictEqual(row('slack.thread-hours').querySelector('.adm-num .adm-unit').textContent, 'h');
  const name = row('slack.thread-hours').querySelector('.adm-n b');
  assert.deepStrictEqual([name.firstChild.textContent, name.querySelector('.sr').textContent, name.textContent], ['Thread window', ' (h)', 'Thread window (h)'], 'the unit shows once, beside the field; screen readers still hear the full label');
  assert.strictEqual(row('slack.ask-cap').querySelector('.adm-unit').textContent, 'per hour');
  const sw = row('slack.thread-summary').querySelector('input.adm-in[type="checkbox"][role="switch"]');
  assert.ok(sw && sw.checked && !row('slack.state-notes').querySelector('.adm-sw').checked, 'bool settings are switches');
  assert.ok(sw.getAttribute('aria-labelledby') === 'adm-slack-thread-summary-l', 'the switch is named by its label');
  assert.ok(row('slack.thread-hours').querySelector('.adm-n .adm-dot').getAttribute('aria-label').endsWith(': 2'), 'a value changed from the default has a dot');
  assert.ok(!row('slack.channel').querySelector('.adm-dot'), 'a default value has none');
  assert.strictEqual(row('slack.channel').querySelector('.adm-channel-name').textContent, 'Posts to #alerts', 'a channel id shows the channel name under it');
  const meta = row('slack.thread-hours').querySelector('.adm-m');
  assert.ok(meta.querySelector('.tag.k-act') && !meta.querySelector('.adm-reset') && row('slack.thread-hours').querySelector('.adm-ctl > .adm-reset'), 'the source tag has the meta column, Reset sits beside the input');
  assert.ok(row('slack.channel').querySelector('.adm-m .tag.plain'), 'a default row has its source tag there too');
  assert.deepStrictEqual(errors, []);
  w.close();
  return 'rows show the unit beside a number, bool settings as switches, a dot when changed from the default, and source tag with Reset in one column';
}

async function aSwitchSavesLikeAnyOtherRowAndSurvivesARepaint() {
  //given
  const {w, doc, errors, calls} = await boot('#t=settings/slack-slack');
  const row = (key) => doc.querySelector('#set-body .adm-row[data-key="' + key + '"]');
  const save = row('slack.state-notes').querySelector('.adm-save');

  //when
  row('slack.state-notes').querySelector('.adm-sw').click();
  row('slack.thread-hours').querySelector('.adm-in').value = '8';
  row('slack.thread-hours').querySelector('.adm-in').dispatchEvent(new w.Event('input'));
  const enabled = !save.disabled;
  row('slack.thread-hours').querySelector('.adm-save').click();
  await wait(60);

  //then
  assert.ok(enabled, 'flipping a switch enables Save');
  assert.ok(row('slack.state-notes').querySelector('.adm-sw').checked, 'the unsaved switch keeps its new state through the repaint after another save');
  assert.ok(!row('slack.state-notes').querySelector('.adm-save').disabled);

  //when
  row('slack.state-notes').querySelector('.adm-save').click();
  await wait(60);

  //then
  assert.deepStrictEqual(calls.filter((c) => c[0] === 'PUT').map((c) => c[2]), [{key: 'slack.thread-hours', value: '8'}, {key: 'slack.state-notes', value: 'true'}]);
  assert.strictEqual(row('slack.state-notes').querySelector('.adm-msg').textContent, 'Saved, live within 15 s on every pod');
  assert.deepStrictEqual(errors, []);
  w.close();
  return 'a switch enables Save, keeps an unsaved flip through a repaint, and saves true or false';
}

async function theInvestigatorTabGroupsItsRowsIntoCards() {
  //given
  const {w, doc, errors} = await boot('#t=settings/ai-spend');

  //then
  assert.ok(!doc.querySelector('#set-body .adm-card-h'), 'a page with one card shows no card title');
  assert.strictEqual(doc.querySelector('#set-body .adm-row[data-key="investigate.daily-usd"] .adm-num.pre .adm-unit').textContent, '$');
  assert.deepStrictEqual(errors, []);
  w.close();
  return 'Spend & reports shows a dollar limit with the $ before the field';
}


async function aHistoryLineRevertsTheRowInItsCard() {
  //given
  const {w, doc, errors, calls} = await boot('#t=settings/slack-slack');
  const row = () => doc.querySelector('#set-body .adm-row[data-key="slack.thread-hours"]');
  row().querySelector('.adm-in').value = '8';
  row().querySelector('.adm-in').dispatchEvent(new w.Event('input'));
  row().querySelector('.adm-save').click();
  await wait(60);

  //when
  doc.defaultView.setOpen('workspace-changes');
  await wait(80);
  const line = doc.querySelector('#changes .adm-hist tbody tr');
  const named = line.children[2].textContent;
  line.querySelector('.adm-revert').click();
  await wait(60);

  //then
  assert.strictEqual(named, 'Thread window (h)', 'the History line names the setting by its full label');
  assert.deepStrictEqual(calls.filter((c) => c[0] === 'PUT').map((c) => c[2]), [{key: 'slack.thread-hours', value: '8'}, {key: 'slack.thread-hours', value: '6'}]);
  assert.strictEqual(doc.getElementById('adm-ch-msg').textContent, 'Reverted Thread window (h)');
  doc.defaultView.setOpen('slack-slack');
  await wait(80);
  assert.strictEqual(row().closest('.adm-card').dataset.card, 'Threads and reminders');
  assert.strictEqual(row().querySelector('.adm-in').value, '6', 'Revert repaints the row inside its card');
  assert.deepStrictEqual(errors, []);
  w.close();
  return 'a History line names the setting and its Revert repaints the row inside its card';
}

(async () => {
  for (const t of [eachSectionSplitsIntoTitledCardsInTableOrder, theWorkHoursSettingsShowInTheirOwnCardOnTheSlackPage, rowsShowUnitsSwitchesAChangedDotAndOneMetaColumn, aSwitchSavesLikeAnyOtherRowAndSurvivesARepaint,
    theInvestigatorTabGroupsItsRowsIntoCards, aHistoryLineRevertsTheRowInItsCard]) console.log('PASS ' + await t());
})().catch((e) => { console.log('FAIL ' + e.message); console.error(e); process.exit(1); });
