const pageHtml = require('./skopax-page');
const assert = require('assert');
const {JSDOM, VirtualConsole} = require('jsdom');

const TEMPLATE = process.argv[2];
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const iso = (min) => new Date(Date.now() - min * 60000).toISOString();
const text = (n) => (n ? n.textContent.trim() : '');

const FIELDS = [
  {key: 'url', label: 'URL', kind: 'url', required: true, default: '', help: 'Where it listens', choices: [], low: null, high: null, showIf: null, ui: true},
];
const CHECKS = [{id: 'pulse', label: 'Pulse', period: 900, offset: 0, ran: ['acme']}];
const instance = (name, over) => Object.assign({name, primary: false, enabled: true, source: 'admin', problem: null, values: {url: 'https://' + name + '.example.com'}, secrets: {}, owned: [], offChecks: []}, over || {});
const health = (state, textLine, rows) => ({state, text: textLine, at: iso(2), instances: rows || []});

function catalog(extra) {
  const insts = [instance('main', {primary: true}), instance('east', {enabled: false})].concat(extra || []);
  return {edition: 'community', secretsKey: 'generated', plugins: [
    {id: 'acme', name: 'Acme metrics', version: '1.0.0', category: 'metrics', description: 'Reads Acme.', edition: 'community', icon: true, state: 'ok', reason: null, enabled: true, fields: FIELDS, checks: CHECKS, instances: insts,
      health: health('ok', 'Healthy', insts.map((i) => ({name: i.name, state: i.enabled ? 'ok' : 'off', text: i.enabled ? 'Healthy' : 'Off', at: iso(2)})))},
    {id: 'solo', name: 'Solo logs', version: '1.0.0', category: 'logs', description: 'Reads Solo.', edition: 'community', icon: true, state: 'ok', reason: null, enabled: true, fields: FIELDS, checks: CHECKS, instances: [], health: health('off', 'Not set up yet')},
  ]};
}

function settings() {
  return [
    {key: 'general.timezone', group: 'This workspace', label: 'Timezone', help: 'IANA timezone', kind: 'text', live: true, value: 'Europe/Berlin', base: 'UTC', default: 'UTC', source: 'admin', by: 'alice@example.com', at: iso(60), limit: 60},
    {key: 'investigate.daily-usd', group: 'Investigator', label: 'Daily limit ($)', help: 'Daily spend cap', kind: 'float', live: true, value: '25', base: '25', default: '25', source: 'default', by: null, at: null, low: 0, high: 500},
  ];
}

async function boot(hash) {
  const errors = [], calls = [];
  const vc = new VirtualConsole();
  vc.on('jsdomError', (e) => errors.push(String(e.message || e)));
  const flags = {added: [], fail: null};
  const state = {rev: 1, updatedAt: iso(0), sweptIso: iso(1), nextIso: new Date(Date.now() + 3600000).toISOString(), sources: {prom: 'ok'}, summary: {level: 'ok', headline: 'x', points: [], at: iso(1)},
    anomalies: [], services: [], history: [], logTop: [], routes: [], cloudflare: {checks: [], edge: [], certs: []}, pmm: [], deploys: []};
  const dom = new JSDOM(pageHtml(TEMPLATE).replace('/*__SKOPAX_DATA__*/', JSON.stringify(state)), {
    url: 'https://skopax.example.com/' + (hash || '#t=integrations'), runScripts: 'dangerously', pretendToBeVisual: true, virtualConsole: vc,
    beforeParse(w) {
      w.scrollTo = () => {};
      w.Element.prototype.scrollIntoView = function () {};
      let items = settings();
      w.fetch = async (path, o) => {
        const p = String(path), method = (o && o.method) || 'GET', body = o && o.body ? JSON.parse(o.body) : null;
        const ok = (b, status) => ({ok: true, status: status || 200, json: async () => JSON.parse(JSON.stringify(b)), text: async () => JSON.stringify(b)});
        const bad = (status, detail, field) => ({ok: false, status, json: async () => ({detail, field})});
        if (p.startsWith('/api/me')) return ok({loginEnabled: true, user: 'alice@example.com', userRole: 'admin', operator: true, admin: true, teams: [], tags: []});
        if (p.startsWith('/api/admin')) {
          calls.push([method, p, body]);
          if (p === '/api/admin/plugins' && method === 'GET') return ok(catalog(flags.added));
          if (/^\/api\/admin\/plugins\/[a-z]+\/instances$/.test(p) && method === 'POST') {
            if (flags.fail) return bad(422, flags.fail, 'name');
            flags.added.push(instance(body.name, {enabled: !!body.enabled}));
            return ok(instance(body.name), 201);
          }
          if (p.endsWith('/test') && method === 'POST') return flags.testOk === false ? ok({ok: false, summary: 'refused', ms: 5}) : ok({ok: true, summary: 'answered', ms: 5});
          if (method === 'PATCH' && p.startsWith('/api/admin/plugins/acme/instances/')) return ok({instance: instance(decodeURIComponent(p.split('/').pop()), body && typeof body.enabled === 'boolean' ? {enabled: body.enabled} : {})});
          if (p === '/api/admin/notices') return ok({items: []});
          if (p.startsWith('/api/admin/history')) return ok([]);
          if (p === '/api/admin/features') return ok({edition: 'community', items: []});
          if (p === '/api/admin/plugins') return ok({plugins: []});
          if (p.startsWith('/api/admin/small-talk')) return bad(404, 'none');
          if (p.startsWith('/api/admin/settings')) {
            if (method === 'GET') return ok({items, rev: 3, refreshSeconds: 15});
            if (flags.failSetting) return bad(422, 'Daily limit ($) must be between 0 and 500');
            if (method === 'DELETE') { items = items.map((i) => i.key === new URL(p, 'https://x').searchParams.get('key') ? Object.assign({}, i, {source: 'default', value: i.base}) : i); return ok({item: items.find((i) => i.key === 'general.timezone'), change: {}}); }
          }
          if (p.startsWith('/api/admin/users') || p.startsWith('/api/admin/tokens')) return ok([]);
          return bad(404, 'none');
        }
        if (p.startsWith('/api/actions') || p.startsWith('/api/deploy-reports') || p.startsWith('/api/requests')) return ok([]);
        if (p.startsWith('/api/rev')) return ok({rev: 1});
        return {ok: false, status: 404, json: async () => ({})};
      };
    },
  });
  await wait(200);
  return {w: dom.window, doc: dom.window.document, errors, calls, flags};
}

const panel = (doc) => doc.getElementById('int-panel');
const tile = (doc, id) => [...doc.querySelectorAll('#integrations .int-tile')].filter((s) => s.dataset.id === id)[0];
const itab = (doc, name) => [...panel(doc).querySelectorAll('.int-itab')].filter((b) => b.dataset.name === name)[0];
const setValue = (w, el, v) => { el.value = v; el.dispatchEvent(new w.Event('input', {bubbles: true})); el.dispatchEvent(new w.Event('change', {bubbles: true})); };
const footButtons = (doc) => [...panel(doc).querySelectorAll('.int-foot button')];

async function open(t, id, name) {
  t.doc.defaultView.setOpen('integrations');
  await wait(150);
  if (tile(t.doc, id)) tile(t.doc, id).querySelector('.int-open').click();
  else {
    t.doc.getElementById('int-add-btn').click();
    await wait(30);
    [...t.doc.querySelectorAll('#int-pop .int-pick')].filter((b) => b.dataset.id === id)[0].click();
  }
  if (name) itab(t.doc, name).click();
  await wait(60);
}

async function theSelectedInstanceShowsOnceAndTheFooterHasOnePrimaryAndOneSecondary() {
  //given
  const t = await boot();

  //when
  await open(t, 'acme', 'main');
  const doc = t.doc;

  //then
  const named = [...panel(doc).querySelectorAll('*')].filter((n) => n.children.length === 0 && text(n) === 'main');
  assert.strictEqual(named.length, 1, 'the selected instance name shows once, on its tab');
  assert.strictEqual(panel(doc).querySelectorAll('.int-ihealth').length, 0, 'and its health is not repeated under the tab');
  const labels = footButtons(doc).map(text);
  assert.deepStrictEqual(labels, ['Test connection', 'Delete', 'Save'].filter((l) => l !== 'Delete' || footButtons(doc).some((b) => b.classList.contains('int-del'))), 'Test connection and Save');
  assert.strictEqual(footButtons(doc).filter((b) => !b.classList.contains('sec') && !b.classList.contains('int-del')).length, 1, 'one primary');
  assert.strictEqual(panel(doc).querySelector('.int-cancel'), null, 'no Cancel: the panel close control does it');
  assert.ok(panel(doc).querySelector('.int-close'));
  assert.deepStrictEqual(t.errors, []);
  t.w.close();
  console.log('PASS the instance panel shows the selected instance once and its footer has one primary and one secondary action');
}

async function aNewInstanceTicksTurnOnAfterSavingAndAnOffInstanceKeepsItsOnSwitch() {
  //given
  const t = await boot();
  await open(t, 'acme', 'east');

  //then
  assert.deepStrictEqual(footButtons(t.doc).map(text).filter((l) => l !== 'Delete'), ['Test connection', 'Save'], 'an existing instance, even an off one, offers Save: its On switch turns it on');

  //when
  panel(t.doc).querySelector('.int-add').click();
  await wait(40);

  //then
  assert.deepStrictEqual(footButtons(t.doc).map(text), ['Test connection', 'Save'], 'a new instance has the same two buttons');
  assert.ok(!panel(t.doc).querySelector('.int-turn-on').checked, 'and an unticked Turn on after saving, not a second Save button');
  assert.strictEqual(text(panel(t.doc).querySelector('.int-turn')), 'Turn on after saving');
  assert.ok(panel(t.doc).querySelector('.int-add').classList.contains('page-add'), 'Add instance has the style of Add integration');
  assert.strictEqual(text(panel(t.doc).querySelector('.int-add')), '+ Add instance');
  assert.deepStrictEqual(t.errors, []);
  t.w.close();
  console.log('PASS a new instance ticks Turn on after saving, an off instance keeps its On switch, and Add instance is styled like Add integration');
}

async function thePanelHasAScrimThatClosesIt() {
  //given
  const t = await boot();
  await open(t, 'acme', 'main');
  const wrap = t.doc.getElementById('int-wrap');
  const scrim = wrap.querySelector('.int-scrim');

  //then
  assert.ok(!wrap.hidden && scrim, 'the open panel sits on a scrim');
  assert.match(t.doc.querySelector('style, head').ownerDocument.documentElement.innerHTML, /\.int-scrim \{ position: fixed; inset: 0; background: rgba\(10, 13, 18, 0\.55\)/);

  //when
  scrim.click();

  //then
  assert.ok(wrap.hidden, 'a click on the scrim closes the panel');
  t.w.close();
  console.log('PASS the instance panel has a scrim, and a click on it closes the panel');
}

async function theNameRuleIsUpFrontAndARefusedNameShowsInlineWithoutAToast() {
  //given
  const t = await boot();
  await open(t, 'solo');
  const doc = t.doc;
  const name = () => panel(doc).querySelector('.int-name-in');

  //then
  assert.strictEqual(text(panel(doc).querySelector('.int-name-rule')), '1 to 20 lower-case letters, digits or dashes, starting and ending with a letter or digit', 'the rule shows before any save');
  assert.ok(name().placeholder && name().placeholder !== '', 'with an example in the box');
  assert.strictEqual(name().getAttribute('aria-describedby'), panel(doc).querySelector('.int-name-rule').id);

  //when
  t.flags.fail = 'The name cache is reserved: a built-in setting or another plug-in already uses it, so pick a different name';
  setValue(t.w, name(), 'cache');
  setValue(t.w, panel(doc).querySelector('.int-form .int-in'), 'https://x.example.com');
  panel(doc).querySelector('.int-form').dispatchEvent(new t.w.Event('submit', {bubbles: true, cancelable: true}));
  await wait(80);

  //then
  assert.strictEqual(doc.querySelectorAll('.toast.fail').length, 0, 'a 422 shown inline is not toasted too');
  assert.strictEqual(text(panel(doc).querySelector('.int-name .int-field-msg')), t.flags.fail, 'the reserved name says why, inline');
  assert.match(t.flags.fail, /reserved: .*already uses it/);
  assert.deepStrictEqual(t.errors, []);
  t.w.close();
  console.log('PASS the name rule shows up front with an example and a refused name shows inline with its reason and no toast');
}

async function addingAnInstanceSwitchesThePanelToItWithAnAddedNotice() {
  //given
  const t = await boot();
  await open(t, 'acme', 'main');
  panel(t.doc).querySelector('.int-add').click();
  await wait(40);

  //when
  setValue(t.w, panel(t.doc).querySelector('.int-name-in'), 'west');
  setValue(t.w, panel(t.doc).querySelector('.int-form .int-in'), 'https://west.example.com');
  panel(t.doc).querySelector('.int-turn-on').click();
  panel(t.doc).querySelector('.int-form').dispatchEvent(new t.w.Event('submit', {bubbles: true, cancelable: true}));
  await wait(120);

  //then
  assert.ok(!t.doc.getElementById('int-wrap').hidden, 'the panel stays open');
  assert.strictEqual(itab(t.doc, 'west').getAttribute('aria-selected'), 'true', 'and switches to the new instance');
  assert.strictEqual(text(panel(t.doc).querySelector('.int-panel-note')), 'Added and turned on');
  assert.deepStrictEqual(t.calls.filter((c) => c[0] === 'POST').map((c) => [c[1], c[2].name, c[2].enabled]), [['/api/admin/plugins/acme/instances', 'west', true]]);
  assert.deepStrictEqual(t.errors, []);
  t.w.close();
  console.log('PASS a successful add switches the panel to the new instance with an Added and turned on notice');
}

async function aGoodTestTicksTurnOnAfterSavingAndAFailedOneDoesNot() {
  //given
  const t = await boot();
  await open(t, 'acme', 'main');
  panel(t.doc).querySelector('.int-add').click();
  await wait(40);
  const box = () => panel(t.doc).querySelector('.int-turn-on');
  setValue(t.w, panel(t.doc).querySelector('.int-form .int-in'), 'https://x.example.com');

  //when
  t.flags.testOk = false;
  panel(t.doc).querySelector('.int-test').click();
  await wait(80);
  const afterBad = box().checked;
  t.flags.testOk = true;
  panel(t.doc).querySelector('.int-test').click();
  await wait(80);
  const afterGood = box().checked;
  box().click();

  //then
  assert.deepStrictEqual([afterBad, afterGood, box().checked], [false, true, false], 'a failed test leaves it unticked, a good one ticks it, and the person can untick it again');
  t.w.close();
  console.log('PASS a good Test connection ticks Turn on after saving, a failed one does not, and it can be unticked');
}

async function theOnSwitchRefusesWhileTheFormHasUnsavedEdits() {
  //given
  const t = await boot();
  await open(t, 'acme', 'east');
  const sw = () => panel(t.doc).querySelector('.int-inst .int-on');
  setValue(t.w, panel(t.doc).querySelector('.int-form .int-in'), 'https://changed.example.com');

  //when
  sw().click();
  await wait(60);

  //then
  assert.strictEqual(sw().checked, false, 'the switch stays as it was');
  assert.strictEqual(text(panel(t.doc).querySelector('.int-row-msg')), 'Save your changes first');
  assert.deepStrictEqual(t.calls.filter((c) => c[0] === 'PATCH'), [], 'and nothing is sent');
  t.w.close();
  console.log('PASS the On switch refuses with Save your changes first while the form has unsaved edits');
}

async function theOnSwitchLetsAnInstanceBeTurnedOffWhileTheFormHasUnsavedEdits() {
  //given
  const t = await boot();
  await open(t, 'acme', 'main');
  const sw = () => panel(t.doc).querySelector('.int-inst .int-on');
  setValue(t.w, panel(t.doc).querySelector('.int-form .int-in'), 'https://changed.example.com');
  const before = sw().checked;

  //when
  sw().click();
  await wait(300);

  //then
  assert.strictEqual(before, true);
  assert.notStrictEqual(text(panel(t.doc).querySelector('.int-row-msg')), 'Save your changes first');
  assert.strictEqual(t.calls.filter((c) => c[0] === 'PATCH' && c[2] && c[2].enabled === false).length, 1, 'switching off is sent');
  assert.strictEqual(panel(t.doc).querySelector('.int-form .int-in').value, 'https://changed.example.com', 'the unsaved edit is still in the field');
  t.w.close();
  console.log('PASS turning an instance off is allowed while the form has unsaved edits, only turning it on is held back');
}

async function savedOffSaysSoWithTestAndTurnOnButtonsAndAMcpStyleLockBlocksTurnOn() {
  //given
  const t = await boot();
  await open(t, 'acme', 'main');
  panel(t.doc).querySelector('.int-add').click();
  await wait(40);
  setValue(t.w, panel(t.doc).querySelector('.int-name-in'), 'west');
  setValue(t.w, panel(t.doc).querySelector('.int-form .int-in'), 'https://west.example.com');

  //when
  panel(t.doc).querySelector('.int-form').dispatchEvent(new t.w.Event('submit', {bubbles: true, cancelable: true}));
  await wait(120);
  const note = panel(t.doc).querySelector('.int-panel-note');
  const buttons = [...note.querySelectorAll('button')].map(text);
  const tab = text(itab(t.doc, 'west').closest('.int-icard').querySelector('.int-icard-s'));
  note.querySelector('.int-off-on').click();
  await wait(80);
  const patch = t.calls.filter((c) => c[0] === 'PATCH').map((c) => [c[1], c[2]]);

  //then
  assert.strictEqual(text(note.querySelector('.int-off-t')), 'Saved, but off: it checks nothing yet. Test the connection, then turn it on.');
  assert.deepStrictEqual(buttons, ['Test connection', 'Turn on']);
  assert.strictEqual(tab, 'Off', 'the instance tab says Off');
  assert.deepStrictEqual(patch, [['/api/admin/plugins/acme/instances/west', {enabled: true}]], 'Turn on sends what the On switch sends');

  //given
  const lock = document => {};
  const fake = t.doc.createElement('p');
  panel(t.doc).querySelector('.int-inst .int-on').disabled = true;
  t.w.intOffBanner(fake, {name: 'west'});
  const before = t.calls.filter((c) => c[0] === 'PATCH').length;

  //when
  fake.querySelector('.int-off-on').click();
  await wait(40);

  //then
  assert.strictEqual(t.calls.filter((c) => c[0] === 'PATCH').length, before, 'a locked switch (unconfirmed MCP warnings) blocks Turn on');
  assert.strictEqual(text(fake), 'Confirm the warnings first, then turn it on');
  assert.deepStrictEqual(t.errors, []);
  t.w.close();
  console.log('PASS a new instance saved off says so with Test connection and Turn on buttons, and a locked switch blocks Turn on');
}

async function addIntegrationLeavesOneSearchBox() {
  //given
  const t = await boot();
  t.doc.defaultView.setOpen('integrations');
  await wait(150);
  const page = t.doc.getElementById('integrations');
  const searchBoxes = () => [...t.doc.querySelectorAll('#integrations input[type="search"]')].filter((i) => !i.closest('.int-find-w') || !page.classList.contains('int-picking'));

  //when
  const before = searchBoxes().length;
  t.doc.getElementById('int-add-btn').click();
  await wait(40);
  const during = searchBoxes().length;
  const own = !!t.doc.querySelector('#int-pop .int-search');
  t.doc.getElementById('int-add-btn').click();
  await wait(40);

  //then
  assert.strictEqual(before, 1);
  assert.ok(own, 'the picker keeps its own search');
  assert.strictEqual(during, 1, 'while it is open the page search steps aside: one search box');
  assert.ok(!page.classList.contains('int-picking'), 'and it is back when the picker closes');
  assert.match(t.doc.documentElement.innerHTML, /#integrations\.int-picking \.int-find-w \{ visibility: hidden; \}/);
  assert.deepStrictEqual(t.errors, []);
  t.w.close();
  console.log('PASS Add integration never shows a second search box under the page search');
}

async function aSettingCardPutsResetNextToItsInputAndShowsAnErrorOnce() {
  //given
  const t = await boot('#t=settings/workspace-this');
  await wait(250);
  const doc = t.doc;
  const row = (key) => doc.querySelector('.adm-row[data-key="' + key + '"]');
  const reset = row('general.timezone').querySelector('.adm-reset');

  //then
  assert.ok(reset, 'a value set here has Reset');
  assert.strictEqual(text(reset), 'Reset to default');
  assert.ok(reset.classList.contains('btn') && reset.classList.contains('small'), 'a proper small button');
  assert.strictEqual(reset.parentNode, row('general.timezone').querySelector('.adm-ctl'), 'in the same row as the input');
  assert.ok(row('general.timezone').querySelector('.adm-ctl > .adm-in'), 'beside the input');

  //when
  t.flags.failSetting = true;
  reset.click();
  await wait(80);

  //then
  assert.strictEqual(doc.querySelectorAll('.toast.fail').length, 0, 'a refused Reset shows inline only');
  assert.match(text(row('general.timezone').querySelector('.adm-msg')), /must be between 0 and 500/);
  assert.deepStrictEqual(t.errors, []);
  t.w.close();
  console.log('PASS a setting card has Reset beside its input and shows a refused change once, inline');
}

(async () => {
  await theSelectedInstanceShowsOnceAndTheFooterHasOnePrimaryAndOneSecondary();
  await aNewInstanceTicksTurnOnAfterSavingAndAnOffInstanceKeepsItsOnSwitch();
  await thePanelHasAScrimThatClosesIt();
  await theNameRuleIsUpFrontAndARefusedNameShowsInlineWithoutAToast();
  await addingAnInstanceSwitchesThePanelToItWithAnAddedNotice();
  await aGoodTestTicksTurnOnAfterSavingAndAFailedOneDoesNot();
  await theOnSwitchRefusesWhileTheFormHasUnsavedEdits();
  await theOnSwitchLetsAnInstanceBeTurnedOffWhileTheFormHasUnsavedEdits();
  await savedOffSaysSoWithTestAndTurnOnButtonsAndAMcpStyleLockBlocksTurnOn();
  await addIntegrationLeavesOneSearchBox();
  await aSettingCardPutsResetNextToItsInputAndShowsAnErrorOnce();
})().catch((e) => { console.error('FAIL', e.message); console.error(e); process.exit(1); });
