const fs = require('fs');
const path = require('path');

const iso = (min) => new Date(Date.now() - min * 60000).toISOString();
const CATALOG = JSON.parse(fs.readFileSync(path.join(__dirname, 'skopax-guard-catalog.json'), 'utf8'));
const aiKit = require('./skopax-ai-kit');
const LOCALES = path.join(__dirname, '..', '..', 'skopax', 'locale');

const KEY1 = 'log|checkout-service|ERROR|payment timeout';
const KEY2 = 'prom|shop-api|latency|p95';
const KEY3 = 'log|search-service|ERROR|index lag';
const KEY4 = 'cf-status|cloudflare/CDN/Cache';

function packOf(lang) {
  const raw = JSON.parse(fs.readFileSync(path.join(LOCALES, lang, 'page.json'), 'utf8'));
  const extra = {'@rules': raw.rules, '@months': raw.months, '@days': raw.days, '@tails': raw.tails, '@th': raw.headers};
  const pack = Object.assign({}, raw.page);
  Object.keys(extra).forEach((k) => { if (extra[k] && (Array.isArray(extra[k]) ? extra[k].length : Object.keys(extra[k]).length)) pack[k] = extra[k]; });
  return {pack, raw};
}

function state(variant) {
  const card = (key, num, sev, svc, label, extra) => Object.assign({key, num, sev, status: 'open', svc, label, src: 'logs', sig: 'log', now: 40, d1: 5, d7: 4, firstSeen: iso(300), lastSeen: iso(2), ns: 'prod', unit: '',
    suspects: ['Open the door'], recommend: 'Investigate the deploy', triage: 'dived', triagedBy: 'pod'}, extra || {});
  return {rev: 1, updatedAt: iso(0), sweptIso: iso(1), nextIso: new Date(Date.now() + 3600000).toISOString(), sweptAt: '21:04', nextRun: '22:04', serverPasses: {prom: {at: iso(7)}}, sources: {prom: 'ok', logs: 'down'},
    summary: {level: 'crit', headline: '1 critical open', points: [], at: iso(1)},
    anomalies: variant === 'userdata' ? [card('log|admin|ERROR|Open', 101, 'warn', 'admin', 'Open', {suspects: ['Open'], recommend: 'Open', note: {at: iso(20), text: 'admin'}, tags: [{id: 'open', at: iso(30), by: 'alice@example.com'}, {id: 'developer', at: iso(30), by: 'alice@example.com'}]}), card('log|Operators|ERROR|Operators', 102, 'warn', 'Operators', 'Operators', {recommend: 'Operators'})] : [card(KEY1, 101, 'crit', 'checkout-service', 'timeout lines'), card(KEY2, 102, 'high', 'shop-api', 'p95 latency', {src: 'prom', sig: 'latency'}),
      card(KEY3, 103, 'warn', 'search-service', 'timeout lines'), card(KEY4, 104, 'warn', 'cloudflare', 'zone-a', {status: 'cleared', clearedAt: iso(5), src: 'cf'})],
    services: variant === 'userdata' ? [{name: 'admin', ns: 'Operators \u00b7 Open', status: 'warn', pods: 3, ready: 3, restarts: 1, cpu: 0.4, mem: 0.5}] : [{name: 'checkout-service', ns: 'prod', status: 'warn', pods: 3, ready: 3, restarts: 1, cpu: 0.4, mem: 0.5}],
    plugins: [
      {id: 'prometheus', name: 'Prometheus', tab: 'integrations', icon: false, instances: [{name: 'prod', primary: true, state: 'error', text: 'error: HTTP 401'}]},
      {id: 'elasticsearch', name: 'Elasticsearch', tab: 'integrations', icon: false, instances: [{name: 'main', primary: true, state: 'ok', text: 'Healthy'}]}],
    history: [], logTop: [], routes: [], cloudflare: {checks: [], edge: [], certs: []}, pmm: [], deploys: []};
}

const PARTS = ['cacheRead', 'input', 'cacheWrite5m', 'cacheWrite1h', 'output', 'webSearch'];
function money(parts) { const m = Object.assign({cacheRead: 0, input: 0, cacheWrite5m: 0, cacheWrite1h: 0, output: 0, webSearch: 0}, parts); m.total = PARTS.reduce((a, p) => a + m[p], 0); return m; }
function zero() { return {pod: 0, page: 0, slack: 0, chat: 0, assess: 0, gate: 0, smalltalk: 0, pagescan: 0, selfreview: 0, threadsummary: 0, mcp: 0, guard: 0}; }

function costsBody(days) {
  const today = new Date().toISOString().slice(0, 10);
  const keys = days === 1 ? [...Array(24).keys()].map((h) => today + 'T' + String(h).padStart(2, '0')) : [...Array(days).keys()].reverse().map((n) => new Date(Date.now() - n * 86400000).toISOString().slice(0, 10));
  const last = keys.length - 1;
  const perBucket = keys.map((t) => Object.assign({t}, zero(), {total: 0}));
  const cache = keys.map((t) => ({t, hit: {pod: null, page: null, slack: null, assess: null, gate: null, smalltalk: null}, writeUsd: zero()}));
  Object.assign(perBucket[last], {pod: 1.5, assess: 0.6, total: 2.1});
  cache[last].hit.pod = 0.95;
  cache[last].writeUsd.pod = 0.3;
  return {days, from: keys[0].slice(0, 10), to: today, bucket: days === 1 ? 'hour' : 'day', guardOn: false,
    today: {day: today, spent: 3.4, cap: 20}, total: {usd: 2.7503, advisorUsd: 0, calls: 6, runs: 4, cacheHit: 0.93}, avg: {slackAsk: 0.25, podRun: 1.5}, perBucket, cache,
    sources: [
      {source: 'pod', calls: 2, runs: 1, usd: money({cacheRead: 0.6, input: 0.05, output: 0.35}), cacheHit: 0.95, avgRun: 1.5, models: {'claude-opus-5-5': 2}, advisor: null},
      {source: 'slack', calls: 1, runs: 1, usd: money({input: 0.05, cacheWrite1h: 0.2}), cacheHit: 0, avgRun: 0.25, models: {'claude-sonnet-5-5': 1}},
      {source: 'assess', calls: 1, runs: 1, usd: money({output: 0.6}), cacheHit: null, avgRun: 0.6, models: {'claude-opus-5-5': 1}},
      {source: 'smalltalk', calls: 0, runs: 0, usd: money({}), cacheHit: null, avgRun: null, models: {}}],
    models: [{model: 'claude-opus-5-5', calls: 4, usd: 2.5}, {model: 'claude-sonnet-5-5', calls: 1, usd: 0.25}],
    topCards: [{key: KEY1, runs: 3, usd: 1.9503}, {key: KEY4, runs: 1, usd: 0.2}],
    topAskers: [{by: 'dora.lane', runs: 1, calls: 1, usd: 0.4}, {by: 'adam.baker@example.com', runs: 1, calls: 2, usd: 0.2503}],
    runs: [
      {id: 'r1', at: iso(30), source: 'pod', by: 'pod', trigger: 'cards', outcome: 'done', what: KEY1, keys: [KEY1], model: 'claude-opus-5-5', effort: 'medium', calls: 2, toolCalls: 2, seconds: 95, usd: money({cacheRead: 0.6, output: 0.35}), cacheHit: 0.95},
      {id: 'r4', at: iso(60), source: 'assess', by: 'server', trigger: 'assess', outcome: 'failed', what: '2 deploys, 1 flagged', keys: [], model: 'claude-opus-5-5', effort: 'medium', calls: 1, toolCalls: 1, seconds: 180, usd: money({output: 0.6}), cacheHit: null}]};
}

const RUN = (id, usd, outcome, mins, over) => Object.assign({id, mode: 'live', trigger: 'cards', keys: [KEY1], startedAt: iso(mins), endedAt: iso(mins - 2), outcome, toolCalls: 6, usd, model: 'claude-sonnet-5-5', recap: 'Payment gateway timeouts after the 14:02 deploy.'}, over || {});
const RUNS = [RUN('run-3', 0.42, 'done', 40), RUN('run-2', 0.31, 'done', 120, {trigger: 'slack', ask: {text: 'payment timeout', by: 'nina.white', source: 'slack'}}), RUN('run-1', 0.12, 'failed', 300, {recap: ''}), RUN('run-0', 0, 'running', 3, {endedAt: null, recap: ''})];

function board(variant) {
  const run = {id: 'run-live', trigger: 'cards', keys: [KEY1], startedAt: iso(26), pod: 'skopax-abc', room: 'investigator-room-0', toolCalls: 4, lastTool: 'esql', usd: 0.33, model: 'claude-sonnet-5-5'};
  const nokey = variant === 'nokey', stopped = variant === 'stopped';
  return {at: iso(0), mode: nokey ? 'shadow' : 'live', enabled: true, halted: stopped ? {by: 'alice@example.com', at: iso(9)} : null, problem: nokey ? 'key' : null,
    rooms: [{id: 'investigator-room-0', name: 'Room 1', takes: 'questions, Investigate clicks and deploy assessments', pod: 'skopax-abc', run}, {id: 'investigator', name: 'Cards', takes: 'new and escalated cards', run: null}],
    unplaced: [], waiting: [], recent: RUNS.map((r) => Object.assign({}, r)),
    limits: {slackAsks: 1, slackAskCap: 10, gateCalls: 3, gateCap: 60, spentToday: 2.8, cap: 25, askers: [], perPersonCap: 4, pageAsks: 1, pageAskCap: 6}};
}

function tool(name, extra) {
  return Object.assign({name, kind: 'read', calls: 0, runs: 0, errors: 0, errorRate: null, truncated: 0, p50Ms: null, p95Ms: null, maxMs: null, lastAt: null, byTrigger: {}, recentErrors: []}, extra || {});
}
function toolUsage() {
  return {days: 7, since: iso(7 * 1440), runs: 5, runsWithTools: 4, calls: 7, errors: 1, toolsUsed: 2, toolsDefined: 3, tools: [
    tool('kube', {calls: 5, runs: 3, errors: 1, errorRate: 0.2, p50Ms: 60, p95Ms: 15000, maxMs: 15000, lastAt: iso(10), byTrigger: {cards: 5}, description: 'Read-only Kubernetes API'}),
    tool('esql', {calls: 2, runs: 2, errorRate: 0, p50Ms: 9, p95Ms: 9, maxMs: 9, lastAt: iso(20), byTrigger: {slack: 2}}),
    tool('argo')], langfuse: null};
}

const FIELDS = [
  {key: 'url', label: 'URL', kind: 'url', required: true, default: '', help: 'Base URL of the Prometheus API.', choices: [], low: null, high: null, showIf: null, ui: true},
  {key: 'ui-url', label: 'UI URL', kind: 'url', required: false, default: '', help: 'Address people open for graph links. Defaults to the URL.', choices: [], low: null, high: null, showIf: null, ui: true},
];
const inst = (name, over) => Object.assign({name, primary: false, enabled: true, source: 'admin', problem: null, values: {url: 'http://' + name + ':9090'}, secrets: {}, owned: [], offChecks: []}, over || {});
function plugin(id, name, cat, desc, instances, health) {
  return {id, name, version: '0.1.0', category: cat, description: desc, edition: 'community', icon: false, state: 'ok', reason: null, enabled: true, fields: FIELDS, checks: [{id: 'pulse', label: 'Pulse', period: 900, offset: 0, ran: ['prod']}], instances,
    health: health || {state: instances.length ? 'ok' : 'off', text: instances.length ? 'Healthy' : 'Not set up yet', at: iso(3), instances: instances.map((i) => ({name: i.name, state: i.enabled ? 'ok' : 'off', text: i.enabled ? 'Healthy' : 'Off \u00b7 set up, paused', at: iso(3)}))}};
}
function plugins(variant) {
  if (variant === 'userdata') return [plugin('prometheus', 'Open', 'metrics', 'Metrics.', [inst('Operators', {primary: true}), inst('admin', {enabled: false})])];
  return [
    plugin('prometheus', 'Prometheus', 'metrics', 'Errors, latency, restarts, alerts and image changes read from Prometheus.', [inst('prod', {primary: true}), inst('staging', {enabled: false}), inst('cache', {enabled: false, problem: 'The name cache is reserved: a built-in setting, another plug-in, a check id or a word like no-data uses it; pick another name. A plug-in loaded after this instance was made took the name; rename it (add a new instance and delete this one)'})]),
    plugin('elasticsearch', 'Elasticsearch', 'logs', 'New and growing error log patterns, read from Elasticsearch with ES|QL.', [inst('main', {primary: true})],
      {state: 'error', text: 'error: HTTP 401', at: iso(3), instances: [{name: 'main', state: 'error', text: 'error: HTTP 401', at: iso(3)}]}),
    plugin('loki', 'Loki', 'logs', 'New and growing error log patterns per service, read from Grafana Loki.', [inst('main', {primary: true, offChecks: ['pulse']})],
      {state: 'off', text: 'Off \u00b7 no check chosen', at: null, instances: [{name: 'main', state: 'off', text: 'Off \u00b7 no check chosen', at: null}]}),
  ];
}

function me(role, variant) {
  const base = {loginEnabled: true, chat: true, features: {chat: true, investigator: true}, featureOff: {}, teams: [], tags: [], slack: false, jira: false, chatMax: 2000, tags: variant === 'userdata' ? [{id: 'open', label: 'Open'}, {id: 'developer', label: 'Developer'}] : []};
  if (role === 'anon') return Object.assign(base, {user: null, userRole: null, operator: false, admin: false});
  if (role === 'viewer') return Object.assign(base, {user: 'vic@example.com', userRole: 'viewer', operator: false, admin: false});
  if (role === 'operator') return Object.assign(base, {user: 'olga@example.com', userRole: 'operator', operator: true, admin: false});
  return Object.assign(base, {user: 'alice@example.com', userRole: 'admin', operator: true, admin: true});
}

const MCP = {enabled: true, url: 'https://skopax.example.com/mcp', clientId: 'skopax-mcp', waitSeconds: 45, diveCap: 6, tools: [
  {name: 'list_cards', title: 'List cards', what: 'List cards like the Board.', readOnly: true}, {name: 'take_card', title: 'Take card', what: 'Take a card: it goes In progress with you as owner.', readOnly: false}]};

const ACTIVITY = [
  {id: 'a1', at: iso(20), kind: 'action', by: 'alice@example.com', text: 'Took card 101'},
  {id: 'a2', at: iso(50), kind: 'investigator', by: 'investigator', text: 'Investigated card 102'}];

function sso() {
  const v = (value, source, from) => ({value, source, from: from || null});
  const values = {issuer: v('https://idp.example.com', 'config', 'environment'), 'client-id': v('skopax', 'admin'), scope: v('openid email profile', 'default'), claims: v('id-token', 'default'), 'client-auth': v('auto', 'default'),
    'require-verified-email': v('false', 'default'), 'authorize-url': v('', 'default'), 'token-url': v('', 'default'), 'jwks-url': v('', 'default'), 'roles-claim': v('roles', 'default'),
    'role-map': v('[{"value":"ops-admins","role":"admin"}]', 'admin'), 'default-role': v('viewer', 'default'), 'new-accounts': v('anyone', 'default'), 'allowed-domains': v('', 'default')};
  const bases = {};
  Object.keys(values).forEach((k) => { bases[k] = 'default'; });
  return {enabled: false, active: false, problem: null, redirectUri: 'https://skopax.example.com/authorized', provider: {ok: true, since: null, error: null}, values, bases,
    switch: {value: 'false', source: 'default', from: null, base: 'default', baseValue: false}, secretNote: null, secret: {set: false, from: null, unreadable: false, updatedBy: null, updatedAt: null}, roleMapInUse: [], mcpBase: 'https://skopax.example.com'};
}

function slos() {
  return {items: [], sources: ['main'], limits: {slos: 50, name: 80, service: 80, query: 2000, periodSeconds: 300, querySeconds: 20}, choices: {window: [7, 28, 30], placeholder: '{window}',
    rules: {fast: {severity: 'high', limit: 14.4, long: '1h', short: '5m'}, slow: {severity: 'warn', limit: 6, long: '6h', short: '30m'}}}};
}

function route(full, method, body, role, variant) {
  const p = full.split('?')[0];
  const admin = role === 'admin';
  if (p === '/api/me') return me(role, variant);
  if (p === '/api/rev') return {rev: 1};
  if (p === '/api/state') return state(variant);
  if (p === '/api/server') return {investigate: {mode: variant === 'nokey' ? 'shadow' : 'live', enabled: true, stopped: variant === 'stopped' ? {by: 'alice@example.com', at: iso(9)} : null, spentToday: 2.8, cap: 25, lastRun: iso(26), problem: variant === 'nokey' ? 'key' : null}, plugins: [], tz: 'UTC', version: '0.8.11', product: 'Skopax', displayName: 'Skopax', reach: null, passes: {}};
  if (p === '/api/investigator/status') return board(variant);
  if (p === '/api/investigator/usage') return {since: iso(1000), runs: 3, usd: 0.85, turns: 12, usage: {input_tokens: 12000, output_tokens: 4000}, cacheShare: 0.6, models: {'claude-sonnet-5-5': 12}, outcomes: {done: 3}, tools: [], keys: [], slowest: []};
  if (p === '/api/investigations') return RUNS;
  if (p.startsWith('/api/investigations/')) return Object.assign({}, RUNS[0], {answer: '', steps: []});
  if (p === '/api/card-runs') return {[KEY1]: {latest: RUNS[0], n: 3, usd: 0.85}};
  if (p === '/api/requests') return variant === 'userdata' ? [{id: 'q9', type: 'ask', source: 'page', status: 'done', text: 'Open', requestedBy: 'alice@example.com', requestedAt: iso(20), cards: [], run: null}] : [
    {id: 'q1', type: 'ask', source: 'slack', status: 'done', text: 'Why did checkout fail at 14:02?', requestedBy: 'nina.white', requestedAt: iso(90), cards: [], run: {id: 'run-2', outcome: 'done', usd: 0.31, toolCalls: 5, recap: 'A deploy at 14:01 shipped a bad timeout.'}},
    {id: 'q2', type: 'ask', source: 'page', status: 'processing', text: 'Is search slow?', requestedBy: 'alice@example.com', requestedAt: iso(2), cards: [], run: null}];
  if (p === '/api/actions') return [];
  if (p === '/api/activity') return ACTIVITY;
  if (p === '/api/notifications/count') return role === 'anon' ? 401 : {unread: 2};
  if (p === '/api/notifications') return role === 'anon' ? 401 : [{id: 'n1', at: iso(30), kind: 'assigned', title: 'Card 101 was assigned to you', text: 'alice assigned checkout-service to you', read: false, key: KEY1}];
  if (p === '/api/costs') return role === 'anon' ? 401 : costsBody(Number((/days=(\d+)/.exec(full) || [])[1]) || 7);
  if (p.startsWith('/api/tool-usage')) return toolUsage();
  if (p === '/api/mcp/info') return MCP;
  if (p === '/api/deploy-reports' || p === '/api/deploys') return [];
  if (p === '/api/slos') return Object.assign(slos(), {readOnly: true, at: iso(0)});
  if (p.startsWith('/api/admin/')) {
    if (!admin) return 403;
    if (p === '/api/admin/plugins') return {edition: 'community', secretsKey: 'generated', plugins: plugins(variant)};
    if (p === '/api/admin/notices') return {items: []};
    if (p.startsWith('/api/admin/history')) return [];
    if (p === '/api/admin/features') return {edition: 'community', items: CATALOG.features};
    if (p === '/api/admin/anthropic-key' || p === '/api/admin/openai-key') return {using: 'admin', admin: true, config: false, updatedBy: 'alice@example.com', updatedAt: iso(30), note: null};
    if (p === '/api/admin/ai-uses') return {uses: aiKit.uses(aiKit.settings(), {}, {})};
    if (p === '/api/admin/ai-connections') return {items: [aiKit.connection('deepseek')], allowPrivate: false};
    if (p === '/api/admin/sso') return sso();
    if (p === '/api/admin/users') return variant === 'userdata' ? [{email: 'operators@example.com', name: 'Operators', role: 'admin', source: 'local', disabled: false, createdAt: iso(50), ssoLink: null}, {email: 'open@example.com', name: 'Open', role: 'viewer', source: 'local', disabled: false, createdAt: iso(40), ssoLink: null}] : [{email: 'alice@example.com', name: 'Alice', role: 'admin', source: 'local', disabled: false, createdAt: iso(50), ssoLink: null}, {email: 'vic@example.com', name: 'Vic', role: 'viewer', source: 'local', disabled: false, createdAt: iso(40), ssoLink: null}];
    if (p === '/api/admin/tokens') return [{id: 't1', name: 'ci', role: 'viewer', createdBy: 'alice@example.com', createdAt: iso(300), lastUsed: iso(10), prefix: 'sk_abc'}];
    if (p === '/api/admin/small-talk') return {enabled: true, rules: 'Answer in one short line.', custom: false, usedThisHour: 2, hourlyCap: 20, updatedBy: null, updatedAt: null};
    if (p === '/api/admin/slos') return slos();
    if (p === '/api/admin/jira-auto') return {on: true, project: 'OPS', problem: null, since: iso(600), createdHour: 1, createdToday: 4, cap: 10, lastError: null, backlog: 3};
    if (p === '/api/admin/tags') return variant === 'userdata' ? {tags: [{id: 'open', label: 'Open', responsibles: [{email: 'operators@example.com', name: 'Operators', slack: null}], autoAssign: true, autoReady: true, color: null}], canEdit: true, users: [{email: 'operators@example.com', name: 'Operators', disabled: false}], reportAt: '10:00', emailScopeMissing: false} : {tags: [{id: 'dev', label: 'Developer', responsibles: [{email: 'alice@example.com', name: 'Alice', slack: null}], autoAssign: true, autoReady: true, color: null},
      {id: 'infra', label: 'Infrastructure', responsibles: [], autoAssign: false, autoReady: false, color: 2}], canEdit: true, users: [{email: 'alice@example.com', name: 'Alice', disabled: false}], reportAt: '10:00', emailScopeMissing: false};
    if (p === '/api/admin/settings') return {items: variant === 'userdata' ? CATALOG.settings.concat([{key: 'tags.open.rules', group: 'Card tags', label: 'Open', help: 'Cards tagged Open by rule.', kind: 'text', live: true, value: '', base: '', default: '', source: 'default', by: null, at: null, card: 'Tag rules', order: 900}]) : CATALOG.settings, rev: 3, refreshSeconds: 15, instance: {name: 'prod', label: '', from: '', icon: {mode: 'none', company: null, upload: null, max: 1000}}};
    return 404;
  }
  return 404;
}

module.exports = {iso, state, route, packOf, CATALOG, KEY1, KEY2, KEY3, KEY4, me};
