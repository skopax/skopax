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

function defaultRows() {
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
  const rows = cfg.nodes || defaultRows();
  const state = {rev: 5, updatedAt: iso(0), sweptIso: iso(1), nextIso: new Date(Date.now() + 59 * 60000).toISOString(), sources: {prom: 'ok'},
    summary: {level: 'ok', headline: 'x', points: [], at: iso(1)}, anomalies: [], services: [], history: [], routes: [], deploys: [], nodes: rows, serverPasses: cfg.passes || {}};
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
  return {w: dom.window, doc, errors, calls, state, section: doc.getElementById('panel-nodes')};
}


const STAMP = (min) => iso(min);
const cron = (name, status, over) => Object.assign({namespace: 'shop', name, schedule: '0 3 * * *', suspend: status === 'suspended', lastSchedule: STAMP(90), lastSuccess: STAMP(89), active: 0, status}, over || {});
const failedJob = (name, min, reason, over) => Object.assign({namespace: 'shop', name, owner: 'nightly-report', started: STAMP(min), completed: null, succeeded: 0, failed: 3, active: 0, reason}, over || {});
const block = (crons, failed, over) => Object.assign({state: 'ok', at: iso(1), cronJobs: crons, failedJobs: failed, jobCount: failed.length + 2, capped: false}, over || {});
const row = (name, role, jobs) => Object.assign({name, role, status: 'Ready', since: iso(600), lastSeen: iso(1), via: role === 'master' ? 'in-cluster' : 'https://' + name + '.example.com', version: 'abc12345', plugin: 'kubernetes'}, jobs === undefined ? {} : {jobs});
const READS = [{op: 'search', args: ['query'], keys: ['url']}];
const via = (name, node) => ({name, primary: false, enabled: true, source: 'admin', problem: null, values: {url: 'https://' + name + '.example.com', 'via-node': node}, secrets: {}, offChecks: []});
const RUNS = {plugins: [{id: 'elasticsearch', name: 'Elasticsearch', version: '1.0.0', category: 'logs', description: 'Elasticsearch', origin: 'builtin', state: 'ok', reason: null, enabled: true, icon: false, agentReads: READS,
  fields: [{key: 'url', label: 'URL', kind: 'url', required: true, default: '', help: '', choices: [], showIf: null}], checks: [], rules: [], tools: [], instances: [via('test', 'hub')],
  health: {state: 'ok', text: 'Healthy', at: iso(3), instances: [{name: 'test', state: 'ok', text: 'Healthy', at: iso(3)}]}}]};

const MANY = Array.from({length: 12}, (_, i) => cron('cron-' + String(i).padStart(2, '0'), 'ok'));
const NODES = [
  row('hub', 'agent', block([cron('nightly-report', 'ok'), cron('weekly-rollup', 'failed', {lastSuccess: STAMP(3000)}), cron('stale-sync', 'missed', {schedule: '*/5 * * * *'}), cron('legacy', 'suspended', {namespace: 'ops', lastSchedule: null, lastSuccess: null})],
    [failedJob('nightly-report-29001', 300, 'BackoffLimitExceeded'), failedJob('nightly-report-29003', 30, 'DeadlineExceeded'), failedJob('adhoc-1', 120, 'BackoffLimitExceeded', {owner: null, namespace: 'ops'})])),
  row('east', 'agent', block([], [], {jobCount: 0})),
  row('local', 'master', {state: 'forbidden', at: iso(1)}),
  row('north', 'agent', {state: 'old-agent', at: iso(1)}),
  row('west', 'agent', {state: 'failed', at: iso(1)}),
  row('plain', 'agent'),
  row('big', 'agent', block(MANY, [])),
];

const text = (el) => (el ? el.textContent.replace(/\s+/g, ' ').trim() : '');
const more = (section, name) => section.querySelector('tr.node-row[data-node="' + name + '"] + tr.node-more');

async function aNodeShowsItsCronJobsWithStatusAndItsFailedJobsNewestFirst() {
  //given
  const {w, section, errors} = await boot('admin', {nodes: NODES});
  const hub = more(section, 'hub');

  //then
  assert.strictEqual(text(hub.querySelector('.node-jobs h4')), 'Jobs');
  const crons = [...hub.querySelectorAll('tr.node-cron')];
  assert.deepStrictEqual(crons.map((r) => text(r.querySelector('td b'))), ['nightly-report', 'weekly-rollup', 'stale-sync', 'legacy'], 'the CronJobs in the order the server sent them');
  assert.deepStrictEqual(crons.map((r) => text(r.querySelector('.tag'))), ['On schedule', 'Failed', 'Run missed', 'Schedule paused']);
  assert.deepStrictEqual(crons.map((r) => [...r.querySelector('.tag').classList].filter((c) => /^k-/.test(c))[0]), ['k-ok', 'k-crit', 'k-warn', 'k-muted']);
  assert.strictEqual(text(crons[0].querySelector('code[data-no-tx]')), 'shop', 'the namespace');
  assert.strictEqual(text(crons[2].querySelectorAll('code')[1]), '*/5 * * * *', 'the schedule');
  assert.ok(/\d\d:\d\d/.test(text(crons[0].children[2])) && /\d+[mh]/.test(text(crons[0].children[2])), 'the last run');
  assert.strictEqual(text(crons[3].children[2]), '\u2013', 'a CronJob that never ran shows a dash');
  assert.deepStrictEqual(crons.map((r) => r.querySelector('.tag').dataset.status), ['ok', 'failed', 'missed', 'suspended']);
  assert.deepStrictEqual([...hub.querySelectorAll('.node-crons th')].map(text), ['CronJob', 'Schedule', 'Last run', 'Status']);
  const failed = [...hub.querySelectorAll('tr.node-failed-job')];
  assert.deepStrictEqual(failed.map((r) => text(r.querySelector('td b'))), ['nightly-report-29003', 'adhoc-1', 'nightly-report-29001'], 'failed Jobs newest first');
  assert.deepStrictEqual(failed.map((r) => text(r.children[3])), ['DeadlineExceeded', 'BackoffLimitExceeded', 'BackoffLimitExceeded']);
  assert.strictEqual(text(failed[1].children[1]), '\u2013', 'a Job with no owner CronJob shows a dash');
  assert.ok(hub.querySelectorAll('[data-no-tx]').length >= crons.length * 3 + failed.length * 4, 'namespaces, job names, schedules and reasons are never translated');
  assert.strictEqual(text(hub.querySelector('.node-jobs-fold')), 'Hide', 'seven rows start open and can be folded');
  assert.deepStrictEqual(errors, []);
  w.close();
  return 'a node lists its CronJobs with status tags and its failed Jobs newest first, names never translated';
}

async function theSectionSitsAfterRunsThroughThisNodeForAnAdmin() {
  //given
  const {w, section, errors} = await boot('admin', Object.assign({nodes: NODES}, RUNS));
  const hub = more(section, 'hub');

  //then
  const order = [...hub.querySelectorAll('.node-runs, .node-jobs')].map((e) => e.className);
  assert.deepStrictEqual(order, ['node-runs', 'node-jobs'], 'Jobs comes after Runs through this node');
  assert.ok(/Reads through this node; scheduled checks do not run for it\./.test(text(hub.querySelector('.node-reads'))), 'and the earlier section is as before');
  assert.deepStrictEqual(errors, []);
  w.close();
  return 'the Jobs section follows Runs through this node';
}

async function anEmptyClusterSaysSoAndEveryReadStateHasItsOwnPlainLine() {
  //given
  const {w, section, errors} = await boot('admin', {nodes: NODES});

  //then
  assert.strictEqual(text(more(section, 'east').querySelector('.node-jobs-note')), 'No Jobs or CronJobs in the watched namespaces.');
  assert.ok(!more(section, 'east').querySelector('table'), 'and no table');
  assert.strictEqual(text(more(section, 'local').querySelector('.node-jobs-note')), 'Jobs cannot be read: add the rule "batch: jobs, cronjobs: get, list" to the permissions of this node.');
  assert.strictEqual(text(more(section, 'north').querySelector('.node-jobs-note')), 'Update the agent to 0.8.1 to see Jobs.');
  assert.strictEqual(text(more(section, 'west').querySelector('.node-jobs-note')), 'Jobs could not be read.');
  assert.ok(!more(section, 'plain').querySelector('.node-jobs'), 'a node with no read yet has no section');
  assert.ok(!/forbidden|BackoffLimit|\{|state/.test(text(more(section, 'north')) + text(more(section, 'west'))), 'no raw state or error text leaks');
  assert.deepStrictEqual(errors, []);
  w.close();
  return 'the empty state, the permission, the old agent and the failed read each say one plain line';
}

async function moreThanTenRowsFoldByDefaultAndTheChoiceSurvivesARepaint() {
  //given
  const {w, doc, section, state, errors} = await boot('viewer', {nodes: NODES});
  const big = () => more(section, 'big');
  const body = () => big().querySelector('.node-jobs-body');
  const button = () => big().querySelector('.node-jobs-fold');

  //then
  assert.strictEqual(body().hidden, true, 'twelve rows start folded');
  assert.strictEqual(button().getAttribute('aria-expanded'), 'false');
  assert.strictEqual(text(button()), 'Show');
  assert.strictEqual(text(big().querySelector('.node-jobs-h .muted')), '12', 'the row count is shown');
  assert.strictEqual(more(section, 'hub').querySelector('.node-jobs-body').hidden, false, 'seven rows start open');
  assert.ok(!more(section, 'east').querySelector('.node-jobs-fold'), 'an empty section has nothing to fold');

  //when
  button().click();

  //then
  assert.strictEqual(body().hidden, false);
  assert.strictEqual(button().getAttribute('aria-expanded'), 'true');
  assert.strictEqual(text(button()), 'Hide');
  assert.strictEqual(big().querySelectorAll('tr.node-cron').length, 12);

  //when
  state.nodes = NODES.map((n) => Object.assign({}, n));
  doc.dispatchEvent(new w.CustomEvent('skopax:state', {detail: {state}}));
  await wait(50);

  //then
  assert.strictEqual(body().hidden, false, 'a repaint keeps the section open');

  //when
  button().click();
  doc.dispatchEvent(new w.CustomEvent('skopax:state', {detail: {state}}));
  await wait(50);

  //then
  assert.strictEqual(body().hidden, true, 'and keeps it folded after the viewer folds it');
  assert.deepStrictEqual(errors, []);
  w.close();
  return 'more than ten rows start folded, the fold button opens and closes it and a repaint keeps the choice';
}

async function aViewerSeesTheSectionWithoutAnyAdminCall() {
  //given
  const {w, section, errors, calls} = await boot('viewer', Object.assign({nodes: NODES}, RUNS));
  await wait(200);

  //then
  assert.ok(more(section, 'hub').querySelector('.node-jobs tr.node-cron'), 'a viewer sees the CronJobs');
  assert.ok(!more(section, 'hub').querySelector('.node-runs'), 'but not Runs through this node');
  assert.ok(!calls.some((c) => c[1].startsWith('/api/admin')), 'and makes no admin call');
  assert.deepStrictEqual(errors, []);
  w.close();
  return 'a viewer sees the Jobs section and makes no admin call';
}

async function everyValueIsEscaped() {
  //given
  const evil = '<img src=x onerror="window.pwned=1">';
  const nodes = [row('hub', 'agent', block([cron(evil, 'ok', {namespace: evil, schedule: evil}), cron('x', evil)], [failedJob(evil, 5, evil, {owner: evil, namespace: evil})], {at: evil}))];
  const {w, section, errors} = await boot('viewer', {nodes});

  //then
  const hub = more(section, 'hub');
  assert.ok(!hub.querySelector('img') && !w.pwned, 'no element was made from a value');
  assert.ok(text(hub).indexOf(evil) >= 0, 'the value shows as text');
  assert.ok(!/onerror/.test([...hub.querySelectorAll('*')].map((e) => [...e.attributes].map((a) => a.name).join(' ')).join(' ')), 'and no attribute was made from it');
  assert.deepStrictEqual(errors, []);
  w.close();
  return 'names, namespaces, schedules, reasons and statuses are escaped';
}

async function aSignedOutReaderSeesOnlyCountsAndAPlainLineToSignIn() {
  //given
  const nodes = [row('hub', 'agent', {state: 'ok', at: iso(1), cronJobs: 4, failedJobs: 2, jobCount: 9, capped: false}), row('east', 'agent', {state: 'forbidden', at: iso(1)})];
  const {w, section, errors} = await boot('viewer', {nodes});

  //then
  const hub = more(section, 'hub');
  assert.strictEqual(text(hub.querySelector('.node-jobs-note')), 'Sign in to see the Jobs.');
  assert.strictEqual(text(hub.querySelector('.node-jobs-counts')), 'CronJobs 4 \u00b7 Failed Jobs 2');
  assert.ok(!hub.querySelector('table') && !hub.querySelector('.node-jobs-fold'), 'no names, no tables');
  assert.ok(/batch: jobs, cronjobs: get, list/.test(text(more(section, 'east'))), 'a state stays as it is');
  assert.deepStrictEqual(errors, []);
  w.close();
  return 'a reduced block with counts only shows the counts and a line to sign in';
}

async function aNodeThatIsNotReadyShowsWhenItsJobsWereRead() {
  //given
  const stale = row('hub', 'agent', block([cron('a', 'ok')], []));
  stale.status = 'NotReady';
  stale.jobs.at = '2026-11-09T05:07:00Z';
  const fresh = row('east', 'agent', block([cron('a', 'ok')], []));
  const {w, section, errors} = await boot('viewer', {nodes: [stale, fresh]});

  //then
  assert.ok(/^Read at \d\d:\d\d$/.test(text(more(section, 'hub').querySelector('.node-jobs-at'))), 'the held block says when it was read');
  assert.ok(!more(section, 'east').querySelector('.node-jobs-at'), 'a Ready node does not');
  assert.deepStrictEqual(errors, []);
  w.close();
  return 'a held block of a NotReady node says when it was read';
}

async function theNotesSayPartialAndCappedApart() {
  //given
  const both = row('hub', 'agent', block([cron('a', 'ok')], [], {partial: true, capped: true, jobCount: 0}));
  const capped = row('east', 'agent', block([cron('a', 'ok')], [], {capped: true, jobCount: 0}));
  const plain = row('west', 'agent', block([cron('a', 'ok')], [], {jobCount: 0}));
  const {w, section, errors} = await boot('viewer', {nodes: [both, capped, plain]});
  const notes = (n) => [...more(section, n).querySelectorAll('.node-jobs-note')].map(text);

  //then
  assert.deepStrictEqual(notes('hub'), ['Not everything could be read in time; some items may be missing.', 'Showing the most urgent items only.']);
  assert.deepStrictEqual(notes('east'), ['Showing the most urgent items only.']);
  assert.deepStrictEqual(notes('west'), []);
  assert.ok(!/500/.test(text(more(section, 'hub'))), 'the old 500 wording is gone');
  assert.deepStrictEqual(errors, []);
  w.close();
  return 'partial and capped each have their own plain note';
}

async function thePhoneLayoutStacksTheRowsAndTheOldStatusWordsAreNotGlobalKeys() {
  //given
  const css = fs.readFileSync(TEMPLATE, 'utf8');
  const pack = JSON.parse(fs.readFileSync(path.join(__dirname, '..', '..', 'skopax', 'locale', 'de', 'page.json'), 'utf8')).page;

  //then
  assert.ok(/@media \(max-width: 600px\) \{\s*\.node-jobs \{[^}]*sticky/.test(css) && /\.node-jobs \.ctable tr \{ display: grid/.test(css) && /\.node-jobs \.ctable thead \{ display: none/.test(css), 'under 600 px each row is a small grid block');
  assert.ok(!('ok' in pack) && !('missed' in pack) && !('suspended' in pack), 'no bare status words in the pack');
  return 'a phone stacks each Job row and the statuses use their own keys';
}

(async () => {
  for (const t of [aNodeShowsItsCronJobsWithStatusAndItsFailedJobsNewestFirst, theSectionSitsAfterRunsThroughThisNodeForAnAdmin, anEmptyClusterSaysSoAndEveryReadStateHasItsOwnPlainLine, moreThanTenRowsFoldByDefaultAndTheChoiceSurvivesARepaint,
    aViewerSeesTheSectionWithoutAnyAdminCall, everyValueIsEscaped, aSignedOutReaderSeesOnlyCountsAndAPlainLineToSignIn, aNodeThatIsNotReadyShowsWhenItsJobsWereRead, theNotesSayPartialAndCappedApart, thePhoneLayoutStacksTheRowsAndTheOldStatusWordsAreNotGlobalKeys]) {
    console.log('PASS ' + await t());
  }
  process.exit(0);
})().catch((e) => { console.error('FAIL ' + (e && e.stack || e)); process.exit(1); });
