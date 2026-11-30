const fs = require('fs');
const path = require('path');
const pageHtml = require('./skopax-page');
const assert = require('assert');
const {JSDOM, VirtualConsole} = require('jsdom');

const TEMPLATE = process.argv[2];
const PANEL_JS = fs.readFileSync(path.join(__dirname, '..', '..', 'skopax', 'plugins', 'kubernetes', 'panel.js'), 'utf8');
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const iso = (min) => new Date(Date.now() - min * 60000).toISOString();
const SLOT = '<script type="text/plain" id="plugin-scripts"></script>';
const ICON = '/plugins/kubernetes/icon.svg';
const PLUGINS = [{id: 'kubernetes', name: 'Kubernetes', icon: ICON, tab: 'nodes', passes: ['nodes'], instances: [], pages: [{tab: 'nodes', label: 'Nodes', group: 'connect', icon: ICON}]}];

function kubernetes() {
  const inst = (name, url) => ({name, primary: name === 'hub', enabled: true, source: 'admin', problem: null, values: {mode: 'agent', url}, secrets: {token: {set: true}}, offChecks: []});
  return {id: 'kubernetes', name: 'Kubernetes', version: '0.1.0', category: 'infrastructure', description: 'Nodes', origin: 'builtin', state: 'ok', reason: null, enabled: true, icon: false,
    fields: [{key: 'mode', label: 'Mode', kind: 'choice', required: false, default: 'agent', help: '', choices: ['in-cluster', 'agent'], showIf: null},
      {key: 'url', label: 'Agent URL', kind: 'url', required: false, default: '', help: '', choices: [], showIf: null},
      {key: 'token', label: 'Token', kind: 'secret', required: false, default: '', help: '', choices: [], showIf: null}],
    checks: [], rules: [], tools: [], setup: {steps: ['Install the agent.'], docs: 'https://kube.example.com/docs', docsLabel: 'Guide'},
    instances: [inst('hub', 'https://hub.example.com'), inst('east', 'https://east.example.com')],
    health: {state: 'ok', text: 'Connected', at: iso(1), instances: []}};
}

function nodeRows() {
  return [
    {name: 'hub', role: 'agent', status: 'Ready', since: iso(600), lastSeen: iso(1), via: 'https://hub.example.com', version: 'abc12345', plugin: 'kubernetes'},
    {name: 'east', role: 'agent', status: 'Ready', since: iso(600), lastSeen: iso(1), via: 'https://east.example.com', version: 'abc12345', plugin: 'kubernetes'},
    {name: 'local', role: 'master', status: 'Ready', since: iso(600), lastSeen: iso(1), via: 'in-cluster', plugin: 'kubernetes'},
  ];
}

async function boot(role, cfg) {
  cfg = cfg || {};
  const errors = [], calls = [];
  const items = (cfg.items || []).map((i) => Object.assign({}, i));
  const vc = new VirtualConsole();
  vc.on('jsdomError', (e) => errors.push(String(e.message || e)));
  const state = {rev: 5, updatedAt: iso(0), sweptIso: iso(1), nextIso: new Date(Date.now() + 59 * 60000).toISOString(), sources: {prom: 'ok'},
    summary: {level: 'ok', headline: 'x', points: [], at: iso(1)}, anomalies: [], services: [], history: [], routes: [], deploys: [], nodes: nodeRows(), serverPasses: cfg.passes || {}};
  const admin = role === 'admin';
  const panel = '<script>\n' + PANEL_JS.replace(/<\/script/gi, '<\\/script') + '\n</script>';
  const html = pageHtml(TEMPLATE).replace(SLOT, () => panel).replace('/*__SKOPAX_DATA__*/', JSON.stringify(state).replace(/<\//g, '<\\/'));
  const dom = new JSDOM(html, {
    url: 'https://skopax.example.com/#t=nodes', runScripts: 'dangerously', pretendToBeVisual: true, virtualConsole: vc,
    beforeParse(w) {
      w.scrollTo = () => {};
      w.Element.prototype.scrollIntoView = function () {};
      w.fetch = async (p, opts) => {
        const url = String(p), method = (opts && opts.method) || 'GET', body = opts && opts.body ? JSON.parse(opts.body) : null;
        const ok = (b, status) => ({ok: true, status: status || 200, json: async () => JSON.parse(JSON.stringify(b)), text: async () => JSON.stringify(b)});
        if (url.startsWith('/api/admin') || url.startsWith('/api/integrations')) calls.push([method, url, body]);
        if (url.startsWith('/api/me')) return ok({loginEnabled: true, user: 'alice@example.com', userRole: role, operator: true, admin, teams: [], tags: []});
        if (url.startsWith('/api/server')) return ok({plugins: PLUGINS, tz: 'UTC'});
        if (url === '/api/integrations') return ok({edition: 'community', readOnly: !admin, plugins: [kubernetes()]});
        if (url === '/api/admin/plugins' && method === 'GET') return ok({edition: 'community', secretsKey: 'generated', plugins: [kubernetes()].concat(cfg.plugins || [])});
        if (url.startsWith('/api/admin/plugins/kubernetes/instances/') && method === 'PATCH') return ok({instance: {name: 'east'}});
        if (url.startsWith('/api/admin/plugins/kubernetes/instances') && method === 'POST') return ok({name: body.name}, 201);
        if (url === '/api/admin/notices') return ok({items: []});
        if (url.startsWith('/api/admin/custom-checks')) return ok({items: [], limits: {checks: 50, periodSeconds: 300}, choices: {}, presets: []});
        if (url === '/api/admin/settings' && method === 'PUT') {
          if (cfg.refuse) return {ok: false, status: 422, json: async () => ({detail: 'Memory warn % must be between 1 and 100'}), text: async () => ''};
          const item = items.find((i) => i.key === body.key);
          Object.assign(item, {value: body.value, source: 'admin', by: 'alice@example.com', at: iso(0)});
          return ok({item, change: {}});
        }
        if (url.startsWith('/api/admin/settings') && cfg.settingsFail === 'network') throw new TypeError('network down');
        if (url.startsWith('/api/admin/settings') && cfg.settingsReply) return ok(cfg.settingsReply);
        if (url.startsWith('/api/admin/settings')) return ok({items, rev: 1, refreshSeconds: 15});
        if (url.startsWith('/api/actions') || url.startsWith('/api/deploy-reports') || url.startsWith('/api/requests')) return ok([]);
        if (url.startsWith('/api/rev')) return ok({rev: state.rev});
        if (url.startsWith('/api/state')) return ok(state);
        return {ok: false, status: 404, json: async () => ({}), text: async () => ''};
      };
    },
  });
  await wait(500);
  const doc = dom.window.document;
  return {w: dom.window, doc, errors, calls, section: doc.getElementById('panel-nodes')};
}

async function anAdminEditsANodeInTheIntegrationsDrawerAndSavesThroughTheSameEndpoint() {
  //given
  const {w, doc, errors, calls, section} = await boot('admin');
  const edits = [...section.querySelectorAll('.node-edit')];

  //then
  assert.deepStrictEqual(edits.map((b) => b.dataset.edit), ['hub', 'east'], 'a node row has Edit only when a Kubernetes instance of that name exists');
  assert.strictEqual(section.querySelectorAll('tr.node-row').length, 3);
  assert.ok(!section.querySelector('tr.node-row[data-node="local"] .node-edit'), 'a row with no instance has no Edit');
  assert.ok(section.querySelector('.node-add'), 'and the page has + Add node');
  assert.strictEqual(doc.getElementById('tab-nodes').closest('[data-grp]').dataset.grp, 'plugins', 'Nodes sits in the Plug-ins group');
  const group = [...doc.getElementById('tab-nodes').closest('[data-grp]').querySelectorAll('a.tab')].map((a) => a.id);
  assert.ok(group.indexOf('tab-nodes') >= 0, 'and is one of its rows');

  //when
  edits[1].click();
  await wait(300);

  //then
  const drawer = doc.getElementById('int-wrap');
  assert.ok(!drawer.hidden, 'the drawer opens');
  const form = drawer.querySelector('form.int-form, .int-form');
  assert.ok(form, 'with the instance form');
  assert.strictEqual(form.dataset.name, 'east', 'for that instance');
  assert.strictEqual(form.dataset.plugin, 'kubernetes');
  assert.strictEqual(doc.getElementById('panel-nodes').hidden, false, 'the Nodes page stays where it is');

  //when
  const url = drawer.querySelector('#int-kubernetes-east-url');
  url.value = 'https://east2.example.com';
  url.dispatchEvent(new w.Event('input', {bubbles: true}));
  await wait(50);
  const save = [...drawer.querySelectorAll('button')].find((b) => /^Save/.test(b.textContent) && !b.disabled);
  assert.ok(save, 'Save is offered once a field changed');
  save.click();
  await wait(300);

  //then
  const patch = calls.filter((c) => c[0] === 'PATCH');
  assert.deepStrictEqual(patch.map((c) => c[1]), ['/api/admin/plugins/kubernetes/instances/east'], 'the same save endpoint as the Integrations page');
  assert.strictEqual(patch[0][2].values.url, 'https://east2.example.com');
  assert.deepStrictEqual(errors, []);
  w.close();
  return 'an admin edits a node from the Nodes page in the Integrations drawer and saves through the same endpoint';
}

async function anAdminAddsANodeWithANewKubernetesInstanceForm() {
  //given
  const {w, doc, errors, section} = await boot('admin');

  //when
  section.querySelector('.node-add').click();
  await wait(300);

  //then
  const drawer = doc.getElementById('int-wrap');
  assert.ok(!drawer.hidden, 'the drawer opens');
  const form = drawer.querySelector('.int-form');
  assert.ok(form && (form.dataset.name === undefined || form.dataset.name === ''), 'a new instance form, with no instance name yet');
  assert.strictEqual(form.dataset.plugin, 'kubernetes');
  assert.deepStrictEqual(errors, []);
  w.close();
  return '+ Add node opens a new Kubernetes instance form';
}

function knob(key, label, value) {
  return {key: 'kubernetes.' + key, group: 'Kubernetes', plugin: 'kubernetes', card: 'Node heartbeat', label, help: label + ' help', kind: 'int', live: true, value, base: value, default: value, source: 'default', by: null, at: null, low: 1, high: 100};
}
const KNOBS = [knob('mem_warn', 'Memory warn %', '85'), knob('mem_crit', 'Memory crit %', '95'), knob('conn_warn', 'Connections warn', '900'), knob('cpu_warn', 'CPU warn %', '85'), knob('rt_times', 'Response time times', '3'), knob('rt_floor_us', 'Response time floor us', '2000')];

async function theSettingsOfThePluginAreInThePanelOpenedFromNodesWithoutVisitingSettingsAndSave() {
  //given
  const {w, doc, errors, calls, section} = await boot('admin', {items: KNOBS});
  const before = calls.filter((c) => c[1] === '/api/admin/settings').length;

  //when
  section.querySelector('.node-edit[data-edit="east"]').click();
  await wait(400);

  //then
  const set = doc.querySelector('#int-panel .int-plugset');
  assert.strictEqual(before, 0, 'no Settings page was visited and the list was not loaded');
  assert.ok(set, 'the panel shows the plug-in settings');
  assert.deepStrictEqual([...set.querySelectorAll('.adm-row')].map((r) => r.dataset.key), KNOBS.map((k) => k.key), 'with every key of the card');
  assert.strictEqual(calls.filter((c) => c[1] === '/api/admin/settings').length, 1, 'loaded once, when the panel opened');
  assert.ok([...set.querySelectorAll('.adm-key')].every((k) => k.title === k.textContent && k.title), 'every key carries its full text as a title');

  //when
  const row = set.querySelector('.adm-row[data-key="kubernetes.mem_warn"]');
  const input = row.querySelector('input.adm-in');
  const other = set.querySelector('.adm-row[data-key="kubernetes.mem_crit"] input.adm-in');
  other.value = '97';
  other.dispatchEvent(new w.Event('input', {bubbles: true}));
  input.value = '90';
  input.dispatchEvent(new w.Event('input', {bubbles: true}));
  const save = row.querySelector('.adm-save');
  assert.strictEqual(save.disabled, false, 'Save is on once the value changed');
  assert.notStrictEqual(w.getComputedStyle(row.querySelector('.adm-acts')).display, 'none');
  save.click();
  await wait(400);

  //then
  const puts = calls.filter((c) => c[0] === 'PUT' && c[1] === '/api/admin/settings');
  assert.deepStrictEqual(puts.map((c) => c[2]), [{key: 'kubernetes.mem_warn', value: '90'}], 'one PUT with that key and value');
  const after = doc.querySelector('#int-panel .adm-row[data-key="kubernetes.mem_warn"]');
  assert.ok(/Saved/.test(after.querySelector('.adm-msg').textContent) && after.querySelector('.adm-msg').classList.contains('ok'), 'the success message shows');
  assert.strictEqual(after.querySelector('input.adm-in').value, '90', 'the value stays after the panel repaints');
  assert.strictEqual(doc.querySelector('#int-panel .adm-row[data-key="kubernetes.mem_crit"] input.adm-in').value, '97', 'an unsaved edit in another row is kept');
  assert.ok(after.querySelector('.adm-reset'), 'Reset to default is offered for a saved value');
  assert.ok(doc.querySelector('#int-panel .int-form'), 'the instance form is still there');
  assert.deepStrictEqual(errors, []);
  w.close();
  return 'the panel opened from Nodes loads and shows the plug-in settings, saves one with one PUT, shows the result and keeps the value';
}

async function aRefusedSettingShowsItsErrorInlineWithoutAToastAndAnOffRowSaysWhy() {
  //given
  const off = Object.assign({}, KNOBS[3], {off: 'Switched off while the plug-in is off'});
  const {w, doc, errors, section} = await boot('admin', {items: KNOBS.slice(0, 3).concat([off]), refuse: true});

  //when
  section.querySelector('.node-edit[data-edit="east"]').click();
  await wait(400);
  const row = doc.querySelector('#int-panel .adm-row[data-key="kubernetes.mem_warn"]');
  const input = row.querySelector('input.adm-in');
  input.value = '900';
  input.dispatchEvent(new w.Event('input', {bubbles: true}));
  row.querySelector('.adm-save').click();
  await wait(300);

  //then
  const msg = doc.querySelector('#int-panel .adm-row[data-key="kubernetes.mem_warn"] .adm-msg');
  assert.ok(/between 1 and 100/.test(msg.textContent) && msg.classList.contains('bad'), 'the refusal is inline');
  assert.strictEqual(doc.querySelector('#int-panel .adm-row[data-key="kubernetes.mem_warn"] input.adm-in').value, '900', 'the typed value stays');
  assert.ok(!doc.querySelector('.toast, #toasts .toast, [role="alert"]:not(:empty)'), 'no toast');
  const offRow = doc.querySelector('#int-panel .adm-row[data-key="kubernetes.cpu_warn"]');
  assert.ok(offRow.classList.contains('adm-off') && /Switched off/.test(offRow.querySelector('.adm-off-why').textContent) && offRow.querySelector('input.adm-in').disabled, 'a switched-off row says why and is not editable');
  assert.deepStrictEqual(errors, []);
  w.close();
  return 'a refused value shows inline with no toast and a disabled row explains itself';
}

async function theSettingsLoaderIsAdminOnlyQuietAndTriesOncePerOpen() {
  //given
  const viewer = await boot('viewer', {items: KNOBS});
  viewer.w.INT_PANEL = {id: 'kubernetes', name: 'east', from: {}};

  //when
  viewer.w.intSettingsLoad();
  await wait(100);

  //then
  assert.ok(!viewer.calls.some((c) => c[1] === '/api/admin/settings') && !viewer.doc.querySelector('#int-panel .int-plugset'), 'a viewer path never asks for admin settings');
  viewer.w.close();

  //given
  const bad = await boot('admin', {items: KNOBS, settingsReply: {rev: 1}});

  //when
  bad.section.querySelector('.node-edit[data-edit="east"]').click();
  await wait(700);

  //then
  assert.strictEqual(bad.calls.filter((c) => c[1] === '/api/admin/settings').length, 1, 'a reply without items is tried exactly once');
  const note = bad.doc.querySelector('#int-panel .int-plugset-fail');
  assert.ok(note && /Settings could not be loaded/.test(note.textContent) && note.querySelector('button'), 'and the panel says so with Retry');
  assert.ok(!bad.doc.querySelector('#int-panel .int-plugset'));
  bad.w.close();

  //given
  const down = await boot('admin', {items: KNOBS, settingsFail: 'network'});

  //when
  down.section.querySelector('.node-edit[data-edit="east"]').click();
  await wait(500);

  //then
  assert.ok(down.doc.querySelector('#int-panel .int-plugset-fail'), 'a network failure shows the same line');
  assert.ok(!down.doc.querySelector('.toast, #toasts > *, [role="alert"]:not(:empty)'), 'with no toast');

  //when
  down.w.INT_PANEL.settings = '';
  down.w.document.querySelector('#int-panel .int-plugset-fail button').click();
  await wait(300);

  //then
  assert.strictEqual(down.calls.filter((c) => c[1] === '/api/admin/settings').length, 2, 'Retry makes one more attempt');
  assert.deepStrictEqual(viewer.errors.concat(bad.errors, down.errors), []);
  down.w.close();
  return 'the settings loader is admin-only, quiet, tries once per open and offers Retry';
}

function reader(id, name, instances, checks, extra) {
  return Object.assign({id, name, version: '1.0.0', category: 'logs', description: name, origin: 'builtin', state: 'ok', reason: null, enabled: true, icon: false,
    fields: [{key: 'url', label: 'URL', kind: 'url', required: true, default: '', help: '', choices: [], showIf: null}, {key: 'via-node', label: 'Through agent node', kind: 'instance', required: false, default: '', help: '', choices: ['kubernetes'], showIf: null}],
    checks, rules: [], tools: [], instances, health: {state: 'ok', text: 'Healthy', at: iso(3), instances: instances.map((i) => ({name: i.name, state: 'ok', text: 'Healthy', at: iso(3)}))}}, extra || {});
}
const via = (name, node, off, primary) => ({name, primary: !!primary, enabled: true, source: 'admin', problem: null, values: {url: 'https://' + name + '.example.com', 'via-node': node}, secrets: {}, offChecks: off || []});
const READS = [{op: 'search', args: ['query'], keys: ['url']}, {op: 'count', args: [], keys: ['url']}];
const THROUGH = {plugins: [
  reader('elasticsearch', 'Elasticsearch', [via('test', 'east', [], false), via('local', '', [], true)], [{id: 'errors', label: 'Error patterns', period: 300, offset: 0, ran: []}], {agentReads: READS}),
  reader('acme', 'Acme DCS', [via('dcs', 'east', ['lag'], true)], [{id: 'lag', label: 'Queue lag', period: 600, offset: 0, ran: []}], {origin: 'package', agentReads: []})]};

async function theNodeListsWhatRunsThroughItWithItsChecksAndEditOpensThatInstance() {
  //given
  const {w, doc, errors, section} = await boot('admin', THROUGH);
  const east = () => section.querySelector('tr.node-row[data-node="east"] + tr.node-more');

  //then
  const rows = [...east().querySelectorAll('.node-run')];
  assert.strictEqual(east().querySelector('.node-runs h4').textContent, 'Runs through this node');
  assert.deepStrictEqual(rows.map((r) => [r.dataset.plugin, r.dataset.inst]), [['elasticsearch', 'test'], ['acme', 'dcs']], 'both instances, from two plug-ins');
  assert.ok(rows[0].querySelector('.int-ico') && /Elasticsearch/.test(rows[0].querySelector('.node-run-h b').textContent) && /Healthy/.test(rows[0].querySelector('.node-run-health').textContent), 'icon, plug-in name and health');
  assert.ok(!east().querySelector('.node-job'), 'no scheduled check is listed: the server runs none for an instance that goes through a node');
  assert.ok(rows.every((r) => /Reads through this node; scheduled checks do not run for it\./.test(r.querySelector('.node-reads').textContent)), 'each says it reads through the node');
  assert.strictEqual(rows[0].querySelector('.node-ops code').textContent, 'search, count', 'the reads the plug-in declares');
  assert.ok(!rows[1].querySelector('.node-ops'), 'a plug-in with no declared reads lists none');
  assert.ok(rows.every((r) => r.querySelector('b[data-no-tx]') && r.querySelector('code[data-no-tx]')), 'plug-in, instance and read names are never translated');
  assert.ok(/Nothing runs through this node yet\./.test(section.querySelector('tr.node-row[data-node="hub"] + tr.node-more .node-runs-none').textContent), 'a node with nothing through it says so');
  assert.ok(!section.querySelector('tr.node-row[data-node="local"] + tr.node-more .node-runs'), 'the in-cluster node has no section');

  //when
  rows[1].querySelector('.node-job-edit').click();
  await wait(400);

  //then
  const form = doc.querySelector('#int-wrap .int-form');
  assert.ok(!doc.getElementById('int-wrap').hidden && form && form.dataset.plugin === 'acme' && form.dataset.name === 'dcs', 'Edit opens that plug-in panel on that instance');
  assert.deepStrictEqual(errors, []);
  w.close();
  return 'a node lists the instances that run through it with their health and declared reads, no scheduled checks, and Edit opens the right panel';
}

async function aViewerSeesNoRunsThroughSectionAndMakesNoAdminCall() {
  //given
  const {w, section, errors, calls} = await boot('viewer', THROUGH);
  await wait(200);

  //then
  assert.ok(!section.querySelector('.node-runs') && !section.querySelector('.node-job-edit'), 'a viewer gets no section and no Edit');
  assert.ok(!calls.some((c) => c[1].startsWith('/api/admin')), 'and no admin call');
  assert.deepStrictEqual(errors, []);
  w.close();
  return 'a viewer sees no Runs through this node section and makes no admin call';
}

async function aViewerSeesNoEditOrAddButtons() {
  //given
  const {w, section, errors} = await boot('viewer');

  //then
  assert.ok(section.querySelector('tr.node-row'), 'the node rows show');
  assert.ok(!section.querySelector('.node-edit') && !section.querySelector('.node-add'), 'with no Edit and no + Add node');
  assert.deepStrictEqual(errors, []);
  w.close();
  return 'a viewer sees the Nodes page read-only';
}

(async () => {
  for (const t of [anAdminEditsANodeInTheIntegrationsDrawerAndSavesThroughTheSameEndpoint, anAdminAddsANodeWithANewKubernetesInstanceForm, theSettingsOfThePluginAreInThePanelOpenedFromNodesWithoutVisitingSettingsAndSave, aRefusedSettingShowsItsErrorInlineWithoutAToastAndAnOffRowSaysWhy, theSettingsLoaderIsAdminOnlyQuietAndTriesOncePerOpen, theNodeListsWhatRunsThroughItWithItsChecksAndEditOpensThatInstance, aViewerSeesNoRunsThroughSectionAndMakesNoAdminCall, aViewerSeesNoEditOrAddButtons]) {
    console.log('PASS ' + await t());
  }
  process.exit(0);
})().catch((e) => { console.error('FAIL ' + (e && e.stack || e)); process.exit(1); });
