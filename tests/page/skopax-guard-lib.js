const pageHtml = require('./skopax-page');
const kit = require('./skopax-guard-kit');
const {JSDOM, VirtualConsole} = require('jsdom');

const wait = (ms) => new Promise((r) => setTimeout(r, ms));
let TEMPLATE = null;

const BRAND_AND_PRODUCT_NAMES = ['skopax', 'slack', 'jira', 'teams', 'kubernetes', 'prometheus', 'elasticsearch', 'loki', 'grafana', 'cloudflare', 'datadog', 'langfuse', 'claude', 'opus', 'sonnet', 'haiku', 'anthropic', 'openai', 'mcp', 'esql', 'kube', 'argo', 'vertex', 'bedrock', 'github', 'gitlab', 'kafka', 'ingress', 'deepseek', 'fable', 'mythos', 'gpt', 'astra', 'sol', 'terra', 'luna', 'idp'];
const UNITS_PROTOCOLS_AND_KEYBOARD = ['ctrl', 'gmt', 'ms', 'usd', 'cpu', 'tz', 'utc', 'cron', 'http', 'https', 'url', 'api', 'json', 'html', 'ssl', 'tls', 'sso', 'oidc', 'dns', 'ids', 'uuid', 'pod', 'pods', 'com'];
const LITERAL_OPTION_VALUES_AND_CODE = ['auto', 'post', 'basic', 'warn', 'abc', 'cdn', 'log', 'bot'];
const SAMPLE_PEOPLE_WORDS = ['alice', 'olga', 'nina', 'dora', 'adam', 'example', 'vic', 'baker', 'lane', 'white'];
const SAMPLE_ENTITIES = [/log\|[\w|\/.-]+/g, /cf-status\|[\w|\/.-]+/g, /prom\|[\w|\/.-]+/g, /\b(?:checkout-service|shop-api|search-service|cloudflare|skopax-abc)\b/g, /\bpayment timeout\b/g, /\bp95 latency\b/g, /\bindex lag\b/g, /\btimeout lines\b/g, /\bopus-5-5|sonnet-5-5\b/g, /^(?:prod|staging|main|cache)$/g, /^prod(?= \u00b7 )/g, /\bdeploy-bot\b/g, /\bzone-a\b/g];
const ALLOWED = new Set([].concat(BRAND_AND_PRODUCT_NAMES, UNITS_PROTOCOLS_AND_KEYBOARD, LITERAL_OPTION_VALUES_AND_CODE, SAMPLE_PEOPLE_WORDS));
const SAMPLE_TEXTS_AND_PLUGIN_PROVIDED_TEXT = new Set([
  'Open the door', 'Investigate the deploy', 'Payment gateway timeouts after the 0 deploy.', 'Why did checkout fail at 0?', 'Is search slow?', 'Why did checkout fail?',
  'A deploy at 0 shipped a bad timeout.', 'Errors, latency, restarts, alerts and image changes read from Prometheus.', 'New and growing error log patterns, read from Elasticsearch with ES|QL.',
  'New and growing error log patterns per service, read from Grafana Loki.', 'Base URL of the Prometheus API.', 'Address people open for graph links. Defaults to the URL.', 'Pulse',
  'List cards like the Board.', 'list_cards', 'take_card', '\u203a skopax \u203a Authenticate:', 'Take a card: it goes In progress with you as owner.', 'Took card 0', 'Investigated card 0',
  'Card 0 was assigned to you', 'alice assigned checkout-service to you', 'cf-status|cloudflare/CDN/Cache', 'log|checkout-service|ERROR|payment timeout', 'WARN', 'ERROR',
]);
const shape = (t) => t.replace(/\d+(?:[.,:]\d+)*/g, '0');

const WORD = /[\p{L}]+(?:['\u2019][\p{L}]+)*/gu;
const BRAND_PHRASES = /OpenID Connect/g;
const maskSample = (t) => SAMPLE_ENTITIES.reduce((x, re) => x.replace(re, ' '), String(t));
const wordsOf = (s) => (maskSample(String(s)).replace(BRAND_PHRASES, ' ').match(WORD) || []).map((w) => w.toLowerCase()).filter((w) => w.length >= 3);

function vocabulary(raw) {
  const known = new Set(), identity = new Set(), keys = new Set();
  const take = (set, s) => wordsOf(s).forEach((w) => set.add(w));
  Object.entries(raw.page).forEach(([k, v]) => { take(known, v); take(keys, k); if (k === v) take(identity, k); });
  raw.rules.forEach((r) => { take(known, r[1]); take(keys, r[0].replace(/\\./g, ' ').replace(/[\^$()\[\]{}|?*+\\]/g, ' ')); });
  raw.tails.forEach((r) => { take(known, r[1]); take(keys, r[0]); });
  [raw.months, raw.days, raw.headers].forEach((m) => Object.entries(m || {}).forEach(([k, v]) => { take(known, v); if (k === v) take(identity, k); }));
  const englishOnly = new Set([...keys].filter((w) => !known.has(w)));
  return {known, identity, englishOnly};
}

const ATTRS = ['title', 'placeholder', 'aria-label', 'data-tip'];

function harvest(w) {
  const doc = w.document, out = [];
  doc.querySelectorAll('details').forEach((d) => d.setAttribute('open', ''));
  const skip = w.I18N_SKIP;
  const hidden = (el) => !!(el.closest && el.closest('[hidden]'));
  const walk = (node) => {
    if (node.nodeType === 3) {
      const up = node.parentNode;
      if (!up || (up.closest && up.closest(skip)) || hidden(up)) return;
      const t = node.nodeValue.replace(/\s+/g, ' ').trim();
      if (t) out.push(t);
      return;
    }
    if (node.nodeType !== 1 || (node.matches && node.matches(skip)) || hidden(node)) return;
    if (node.tagName === 'SVG' || node.tagName === 'svg') return;
    ATTRS.forEach((a) => { const v = node.getAttribute(a); if (v && v.trim()) out.push(v.replace(/\s+/g, ' ').trim()); });
    for (let c = node.firstChild; c; c = c.nextSibling) walk(c);
  };
  walk(doc.body);
  return out;
}

async function boot(opts) {
  const {lang, pack, role, hash, view, variant} = opts;
  const errors = [], seen404 = [];
  const vc = new VirtualConsole();
  vc.on('jsdomError', (e) => errors.push(String(e.message || e).slice(0, 200)));
  const html = pageHtml(TEMPLATE, {view: view || 'list'}).replace('/*__SKOPAX_DATA__*/', JSON.stringify(kit.state(variant)).replace(/<\//g, '<\\/'));
  const dom = new JSDOM(html, {
    url: 'https://skopax.example.com/' + (hash || ''), runScripts: 'dangerously', pretendToBeVisual: true, virtualConsole: vc,
    beforeParse(w) {
      if (pack) { w.SKOPAX_I18N = {[lang]: pack}; w.document.cookie = 'skopax_lang=' + lang + '; path=/'; }
      else w.document.cookie = 'skopax_lang=en; path=/';
      w.scrollTo = () => {};
      w.Element.prototype.scrollIntoView = function () {};
      w.matchMedia = w.matchMedia || (() => ({matches: false, addEventListener() {}, removeEventListener() {}, addListener() {}, removeListener() {}}));
      w.fetch = async (p, opt) => {
        const path = String(p);
        const method = (opt && opt.method) || 'GET';
        const got = kit.route(path, method, opt && opt.body ? JSON.parse(opt.body) : null, role || 'admin', variant);
        if (got === 404 || got === undefined) { seen404.push(path); return {ok: false, status: 404, json: async () => ({}), text: async () => ''}; }
        if (typeof got === 'number') return {ok: false, status: got, json: async () => ({detail: got === 403 ? 'Admins only' : 'Log in first'}), text: async () => ''};
        if (got === 404 || got === undefined) { seen404.push(path); return {ok: false, status: 404, json: async () => ({}), text: async () => ''}; }
        return {ok: true, status: 200, json: async () => JSON.parse(JSON.stringify(got)), text: async () => JSON.stringify(got)};
      };
    },
  });
  await wait(opts.settle || 700);
  return {w: dom.window, doc: dom.window.document, errors, seen404, close: () => dom.window.close()};
}

const clickText = (text) => async (w) => { const b = [...w.document.querySelectorAll('button')].find((x) => x.textContent.trim() === text); if (b) b.click(); await wait(400); };
const click = (sel) => async (w) => { const e = w.document.querySelector(sel); if (e) e.click(); await wait(400); };
const PAGES = [
  {name: 'board', hash: '#t=anoms'},
  {name: 'board-cards', hash: '#t=anoms', view: 'cards'},
  {name: 'drawer', hash: '#c=101'},
  {name: 'drawer-viewer', hash: '#c=101', role: 'viewer'},
  {name: 'drawer-assign', hash: '#c=101', after: click('.asg-btn')},
  {name: 'drawer-resolve', hash: '#c=101', after: clickText('Resolve')},
  {name: 'drawer-more', hash: '#c=101', after: click('.card-more')},
  {name: 'drawer-severity', hash: '#c=101', after: click('.sev-act')},
  {name: 'drawer-note', hash: '#c=101', after: clickText('Take with a note')},
  {name: 'drawer-jira', hash: '#c=101', after: click('.jira-btn')},
  {name: 'drawer-link-ticket', hash: '#c=101', after: clickText('Link ticket')},
  {name: 'drawer-group', hash: '#c=101', after: clickText('Group')},
  {name: 'drawer-ask', hash: '#c=101', after: clickText('Ask AI')},
  {name: 'ask-dialog', hash: '#t=reqs', after: click('#req-ask')},
  {name: 'user-menu', hash: '#t=anoms', after: click('#user-btn')},
  {name: 'workspace-menu', hash: '#t=anoms', after: click('#inst-btn')},
  {name: 'search', hash: '#t=anoms', after: click('#search-btn')},
  {name: 'bell', hash: '#t=anoms', after: click('#top-bell')},
  {name: 'filter-status', hash: '#t=anoms', after: click('#fb-b-status')},
  {name: 'board-more-group', hash: '#t=anoms', after: click('#side-more')},
  {name: 'requests', hash: '#t=reqs'},
  {name: 'requests-anon', hash: '#t=reqs', role: 'anon'},
  {name: 'chat', hash: '#t=chat'},
  {name: 'chat-anon', hash: '#t=chat', role: 'anon'},
  {name: 'investigator', hash: '#t=inv'},
  {name: 'investigator-nokey', hash: '#t=inv', variant: 'nokey'},
  {name: 'investigator-stopped', hash: '#t=inv', variant: 'stopped'},
  {name: 'investigator-anon', hash: '#t=inv', role: 'anon'},
  {name: 'investigator-menu', hash: '#t=inv', after: click('#inv-btn')},
  {name: 'history', hash: '#t=acts'},
  {name: 'costs', hash: '#t=costs'},
  {name: 'costs-anon', hash: '#t=costs', role: 'anon'},
  {name: 'tools', hash: '#t=tools'},
  {name: 'services', hash: '#t=svcs'},
  {name: 'notifications', hash: '#t=slack'},
  {name: 'notifications-anon', hash: '#t=slack', role: 'anon'},
  {name: 'mcp', hash: '#t=mcp'},
  {name: 'integrations', hash: '#t=settings/integrations'},
  {name: 'integration-panel', hash: '#t=settings/integrations', after: click('#integrations .int-tile[data-id="prometheus"] .int-open')},
  {name: 'integration-add', hash: '#t=settings/integrations', after: async (w) => { await click('#integrations .int-tile[data-id="prometheus"] .int-open')(w); await click('#int-panel .int-add')(w); }},
  {name: 'integration-add-pick', hash: '#t=settings/integrations', after: click('#int-add-btn')},
];

async function scan(lang, spec) {
  const en = await boot({lang, pack: null, role: spec.role, hash: spec.hash, view: spec.view, variant: spec.variant});
  if (spec.after) await spec.after(en.w);
  const base = new Set(harvest(en.w));
  en.close();
  const {pack, raw} = kit.packOf(lang);
  const loc = await boot({lang, pack, role: spec.role, hash: spec.hash, view: spec.view, variant: spec.variant});
  if (spec.after) await spec.after(loc.w);
  const found = harvest(loc.w);
  const errors = loc.errors, missed = loc.seen404;
  loc.close();
  return {found, base, errors, raw, missed};
}

function english(found, base, vocab) {
  const bad = [];
  new Set(found).forEach((t) => {
    if (SAMPLE_TEXTS_AND_PLUGIN_PROVIDED_TEXT.has(shape(t))) return;
    const same = base.has(t);
    const hit = wordsOf(t).filter((w) => !ALLOWED.has(w) && (vocab.englishOnly.has(w) || !vocab.known.has(w) || (same && !vocab.identity.has(w))));
    if (hit.length) bad.push([t, hit]);
  });
  return bad;
}


const LOGIN_TEXTS = ['Log in to Skopax', 'Email', 'Password', 'Log in', 'Sign in with SSO', 'or', 'Wrong email or password.', 'Too many attempts. Try again in a few minutes.', 'The login could not be completed.',
  'This login link expired or was opened in another browser. Start the login again.', 'The login was cancelled or failed.', 'The login did not match this browser. Start the login again.',
  'The sign-in settings changed during the login. Start the login again.', 'Single sign-on is not set up in Skopax yet.', 'Log in again', 'Back to the page', 'Log out of Skopax', 'Log out'];

async function scanLogin(lang, pack, raw) {
  const t = await boot({lang, pack, role: 'anon', hash: '#t=anoms'});
  const said = LOGIN_TEXTS.map((x) => t.w.tx(x));
  t.close();
  return english(said, new Set(LOGIN_TEXTS), vocabulary(raw));
}

async function scanPage(lang, spec, packOverride) {
  const shared = {role: spec.role, hash: spec.hash, view: spec.view, variant: spec.variant};
  const {pack, raw} = packOverride || kit.packOf(lang);
  const [en, loc] = await Promise.all([boot(Object.assign({lang, pack: null}, shared)), boot(Object.assign({lang, pack}, shared))]);
  if (spec.after) await Promise.all([spec.after(en.w), spec.after(loc.w)]);
  const base = new Set(harvest(en.w));
  const found = harvest(loc.w);
  const errors = loc.errors;
  en.close(); loc.close();
  return {found, base, errors, vocab: vocabulary(raw)};
}

async function scanAll(lang, template, onPage) {
  TEMPLATE = template;
  const first = await boot({lang, pack: null, role: 'admin', hash: '#t=settings/ai-overview'});
  const ids = Object.keys(first.w.SET_PAGES || {});
  first.close();
  const specs = PAGES.concat(ids.map((id) => ({name: 'settings/' + id, hash: '#t=settings/' + id})));
  const failures = [];
  const queue = specs.slice();
  const worker = async () => {
    while (queue.length) {
      const spec = queue.shift();
      const r = await scanPage(lang, spec);
      const bad = english(r.found, r.base, r.vocab);
      if (onPage) onPage(spec.name, r.found.length, bad.length);
      bad.forEach(([text, hit]) => failures.push({page: spec.name, text, hit}));
      r.errors.forEach((e) => failures.push({page: spec.name, text: 'script error: ' + e, hit: []}));
    }
  };
  await Promise.all([worker(), worker(), worker()]);
  const {pack, raw} = kit.packOf(lang);
  const login = await scanLogin(lang, pack, raw);
  login.forEach(([text, hit]) => failures.push({page: 'login', text, hit}));
  return {failures, pages: specs.length + 1};
}

module.exports = {boot, harvest, english, vocabulary, scanAll, scanPage, PAGES, setTemplate: (t) => { TEMPLATE = t; }, wordsOf};
