var SLO = null, SLO_SEQ = 0, SLO_PICK = '', SLO_SCROLL = false, SLO_EDIT = null, SLO_FORM = null, SLO_LOCKED = false, SLO_AS_ADMIN = false, SLO_OP = null, SLO_LAST = null, SLO_CONFIRM_MS = 4000;
var SLO_PATH = '/api/admin/slos', SLO_READ = '/api/slos', SLO_ID = /^[a-z][a-z0-9-]{1,40}$/;
var SLO_STATUS = {crit: ['Budget spent', 'k-crit', 0], high: ['Fast burn', 'k-high', 1], warn: ['Slow burn', 'k-warn', 2], unknown: ['Unknown', 'k-cleared', 3], ok: ['On track', 'k-ok', 4], off: ['Off', 'plain', 5]};
var SLO_SPANS = {'5m': '5 min', '30m': '30 min', '1h': '1 h', '6h': '6 h', '3d': '3 d'};
var SLO_ROW_SPANS = ['1h', '6h', '3d'];
var SLO_CAUSES = {query: 'The query failed', series: 'The query gave more than one series', ratio: 'The numbers are out of range', nodata: 'No events in the window', instance: 'The Prometheus instance is missing', time: 'The check ran out of time'};
var SLO_RULE_WORDS = {fast: 'Fast burn', slow: 'Slow burn'};
var SLO_CARD_WORDS = {fast: 'a High card would open', slow: 'a Warning card would open'};

function sloEl(tag, cls, text) {
  var e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text != null) e.textContent = String(text);
  return e;
}
function sloBox() { return document.getElementById('slos'); }
function sloAdmin() { return typeof ADMIN_OK !== 'undefined' && ADMIN_OK === true; }
function sloList(x) { return Array.isArray(x) ? x : []; }
function sloNum(v, digits) {
  var n = Number(v);
  return v == null || !isFinite(n) ? '\u2013' : String(Number(n.toFixed(digits)));
}
function sloKnown(v) { return typeof v === 'number' && isFinite(v); }
function sloStatus(d) { return SLO_STATUS[d.status] ? d.status : 'unknown'; }
function sloLimit(name, fallback) { var l = SLO && SLO.limits; return l && typeof l[name] === 'number' ? l[name] : fallback; }
function sloRules() { var c = SLO && SLO.choices; return c && c.rules && typeof c.rules === 'object' ? c.rules : {}; }
function sloPath() { return SLO_PICK ? 'slos/' + SLO_PICK : 'slos'; }
function sloWant(sub) {
  SLO_PICK = SLO_ID.test(String(sub || '')) ? String(sub) : '';
  SLO_SCROLL = !!SLO_PICK;
}
function sloOrder(a, b) {
  var sa = SLO_STATUS[sloStatus(a)][2], sb = SLO_STATUS[sloStatus(b)][2];
  if (sa !== sb) return sa - sb;
  var la = sloKnown(a.budgetLeft) ? a.budgetLeft : Infinity, lb = sloKnown(b.budgetLeft) ? b.budgetLeft : Infinity;
  if (la !== lb) return la < lb ? -1 : 1;
  var na = String(a.name || ''), nb = String(b.name || '');
  return na < nb ? -1 : na > nb ? 1 : 0;
}
function sloRows() { return sloList(SLO && SLO.items).filter(function (d) { return d && typeof d.id === 'string'; }).sort(sloOrder); }
function sloCount() {
  var count = document.getElementById('count-slos'), tab = document.getElementById('tab-slos');
  var rows = SLO && !SLO_LOCKED ? sloRows() : [];
  if (count) count.textContent = SLO && !SLO_LOCKED ? rows.filter(function (d) { return sloStatus(d) === 'ok'; }).length + '/' + rows.length : '\u2013';
  if (!tab) return;
  var st = rows.map(sloStatus), k = st.indexOf('crit') >= 0 ? 'k-crit' : st.indexOf('high') >= 0 ? 'k-high' : st.indexOf('warn') >= 0 ? 'k-warn' : '';
  ['k-crit', 'k-high', 'k-warn', 'hot'].forEach(function (c) { tab.classList.remove(c); });
  if (k) { tab.classList.add(k); tab.classList.add('hot'); }
  tab.title = k ? rows.filter(function (d) { return ['crit', 'high', 'warn'].indexOf(sloStatus(d)) >= 0; }).length + ' burning' : '';
  if (typeof sideMarkFolds === 'function') sideMarkFolds();
}
function sloLocked(code) {
  var box = sloBox();
  SLO_LOCKED = true;
  SLO = null;
  sloAddClear();
  box.textContent = '';
  box.appendChild(sloEl('p', 'panel-note slos-locked', code === 401 ? 'Log in to see SLOs.' : 'SLOs are not open to this account.'));
  sloCount();
}
function sloFailed() {
  var box = sloBox();
  SLO = null;
  sloAddClear();
  box.textContent = '';
  box.appendChild(sloEl('p', 'muted', 'SLOs are not available right now.'));
  sloCount();
}
async function sloGet(path) {
  var r = await fetch(path, {credentials: 'same-origin', headers: {'Accept': 'application/json'}});
  if (!r.ok) throw {code: r.status};
  return r.json();
}
function setSloAccess(on) {
  on = !!on;
  if (on === SLO_OP) return;
  SLO_OP = on;
  SLO_LAST = null;
  if (on) { loadSlos(undefined, curTab !== 'slos'); return; }
  SLO = null;
  SLO_EDIT = null;
  SLO_FORM = null;
  SLO_SEQ++;
  if (curTab === 'slos') sloLocked(401);
  sloCount();
}
async function loadSlos(said, quiet) {
  var box = sloBox();
  if (!box || SLO_OP === null) return;
  if (SLO_OP === false) { if (curTab === 'slos') sloLocked(401); return; }
  var seq = ++SLO_SEQ, asAdmin = sloAdmin(), get = quiet ? sloGet : function (path) { return adminApi('GET', path); };
  SLO_LAST = asAdmin;
  if (!quiet) box.classList.add('loading');
  try {
    var r;
    try {
      r = await get(asAdmin ? SLO_PATH : SLO_READ);
    } catch (e) {
      if (!asAdmin || !adminDenied(e)) throw e;
      asAdmin = false;
      SLO_LAST = false;
      r = await get(SLO_READ);
    }
    if (seq !== SLO_SEQ) return;
    box.classList.remove('loading');
    if (!r || !Array.isArray(r.items)) { if (!quiet) sloFailed(); return; }
    SLO_LOCKED = false;
    SLO = r;
    SLO_AS_ADMIN = asAdmin;
    if (SLO_PICK && !sloRows().some(function (d) { return d.id === SLO_PICK; })) { SLO_PICK = ''; SLO_SCROLL = false; }
    sloRender(said);
    sloCount();
    if (curTab === 'slos') markTab();
  } catch (e) {
    if (seq !== SLO_SEQ) return;
    box.classList.remove('loading');
    if (quiet) return;
    if (adminDenied(e)) { sloLocked(e.code); return; }
    sloFailed();
  }
}
function sloSummary(rows) {
  var on = rows.filter(function (d) { return sloStatus(d) === 'ok'; }).length;
  var burning = rows.filter(function (d) { var s = sloStatus(d); return s === 'crit' || s === 'high' || s === 'warn'; }).length;
  var unknown = rows.filter(function (d) { return sloStatus(d) === 'unknown'; }).length;
  var p = sloEl('p', 'slo-sum');
  [on + ' of ' + rows.length + ' on track', burning + ' burning', unknown + ' unknown'].forEach(function (t, i) {
    if (i) p.appendChild(sloEl('span', '', ' \u00b7 '));
    p.appendChild(sloEl('span', '', t));
  });
  return p;
}
function sloAddClear() {
  [].forEach.call(document.querySelectorAll('#panel-slos .slo-add'), function (b) { b.remove(); });
}
function sloRender(said) {
  var box = sloBox();
  if (!box || !SLO) return;
  box.textContent = '';
  var rows = sloRows(), top = sloEl('div', 'slo-top');
  top.appendChild(rows.length ? sloSummary(rows) : sloEl('p', 'muted', sloAdmin() && SLO_AS_ADMIN ? 'No SLOs yet: + Add SLO sets one up.' : 'No SLOs yet.'));
  sloAddClear();
  if (SLO_AS_ADMIN && sloAdmin()) {
    var add = sloEl('button', 'btn page-add slo-add' + (SLO_EDIT ? ' sec' : ''), '+ Add SLO');
    add.type = 'button';
    add.disabled = rows.length >= sloLimit('slos', 50);
    add.addEventListener('click', function () { sloEdit({}); });
    (document.querySelector('#panel-slos .slos-head') || top).appendChild(add);
  }
  box.appendChild(top);
  var msg = sloEl('p', 'adm-msg ok slo-msg', said || '');
  msg.setAttribute('role', 'status');
  box.appendChild(msg);
  if (SLO_EDIT && SLO_AS_ADMIN && sloAdmin()) {
    SLO_FORM = SLO_FORM || sloForm(SLO_EDIT);
    box.appendChild(SLO_FORM);
  }
  if (!rows.length) return;
  var ul = sloEl('ul', 'slo-list');
  rows.forEach(function (d) { ul.appendChild(sloRow(d)); });
  box.appendChild(ul);
  box.appendChild(sloRulesNote());
  if (SLO_PICK && SLO_SCROLL) {
    SLO_SCROLL = false;
    var picked = document.getElementById('slo-' + SLO_PICK);
    if (picked) picked.scrollIntoView({block: 'nearest'});
  }
}
function sloRulesNote() {
  var r = sloRules(), f = r.fast, s = r.slow;
  var span = function (v) { var m = /^(\d+)(m|h)$/.exec(String(v)); return m ? m[1] + (m[2] === 'h' ? ' h' : ' min') : String(v); };
  if (!f || !s) return sloEl('p', 'muted slo-rules', 'A burn rate of 1 uses up the error budget exactly over the window.');
  return sloEl('p', 'muted slo-rules', 'A burn rate of 1 uses up the error budget exactly over the window. Fast burn (' + sloNum(f.limit, 2) + 'x over ' + span(f.long) + ' and ' + span(f.short) + ') makes a High card, slow burn (' +
    sloNum(s.limit, 2) + 'x over ' + span(s.long) + ' and ' + span(s.short) + ') a Warning card.');
}
function sloPick(id) {
  SLO_PICK = id;
  SLO_SCROLL = false;
  sloRows().forEach(function (d) {
    var li = document.getElementById('slo-' + d.id);
    if (!li) return;
    if (d.id === id) li.setAttribute('aria-current', 'true'); else li.removeAttribute('aria-current');
  });
  if (curTab === 'slos') markTab();
  var row = document.getElementById('slo-' + id);
  if (row) row.scrollIntoView({block: 'nearest'});
}
function sloLeftText(d) {
  if (!sloKnown(d.budgetLeft)) return 'Not measured';
  if (d.budgetLeft > 0) return sloNum(d.budgetLeft * 100, 1) + ' % left';
  if (d.budgetLeft === 0) return 'Budget used up';
  return 'Over budget by ' + sloNum(-d.budgetLeft * 100, 0) + ' %';
}
function sloBarClass(st) { return SLO_STATUS[st][1] === 'plain' ? 'k-cleared' : SLO_STATUS[st][1]; }
function sloBar(d, st) {
  var known = sloKnown(d.budgetLeft), share = known ? Math.max(0, Math.min(1, d.budgetLeft)) : 0;
  var bar = sloEl('span', 'cmeter slo-bar ' + sloBarClass(st));
  bar.setAttribute('role', 'meter');
  bar.setAttribute('aria-label', 'Error budget left');
  bar.setAttribute('aria-valuemin', '0');
  bar.setAttribute('aria-valuemax', '100');
  if (known) bar.setAttribute('aria-valuenow', String(Math.round(share * 100)));
  else bar.setAttribute('aria-valuetext', 'Not measured');
  var fill = document.createElement('span');
  fill.style.width = Number((share * 100).toFixed(1)) + '%';
  bar.appendChild(fill);
  return bar;
}
function sloBurns(d, spans) {
  var wrap = sloEl('div', 'slo-burns'), burns = d.burns && typeof d.burns === 'object' ? d.burns : {}, rules = sloRules();
  spans.forEach(function (name) {
    var v = burns[name], item = sloEl('span', 'slo-burn'), hot = Object.keys(rules).some(function (k) { return rules[k] && rules[k].long === name && sloKnown(v) && v >= rules[k].limit; });
    item.dataset.span = name;
    if (hot) item.classList.add('hot');
    item.appendChild(sloEl('span', '', SLO_SPANS[name]));
    item.appendChild(document.createTextNode(' '));
    item.appendChild(sloEl('b', '', sloKnown(v) ? sloNum(v, 2) + 'x' : '\u2013'));
    wrap.appendChild(item);
  });
  return wrap;
}
function sloChart(d) {
  var pts = sloList(d.points).filter(function (p) { return Array.isArray(p) && sloKnown(p[0]) && (p[1] === null || sloKnown(p[1])); });
  var known = pts.filter(function (p) { return p[1] !== null; });
  if (!known.length) return sloEl('span', 'slo-nochart', 'No history yet');
  var end = Date.now() / 1000, start = end - (Number(d.window) || 30) * 86400, low = Math.min(0, Math.min.apply(null, known.map(function (p) { return p[1]; })));
  var x = function (t) { return Math.max(0, Math.min(100, (t - start) / (end - start) * 100)); };
  var y = function (v) { return Math.max(0, Math.min(100, (1 - v) / (1 - low) * 100)); };
  var runs = [], cur = [];
  pts.forEach(function (p) {
    if (p[1] === null) { if (cur.length) runs.push(cur); cur = []; return; }
    cur.push(x(p[0]).toFixed(2) + ',' + y(p[1]).toFixed(2));
  });
  if (cur.length) runs.push(cur);
  var ns = 'http://www.w3.org/2000/svg', svg = document.createElementNS(ns, 'svg');
  svg.setAttribute('class', 'slo-chart');
  svg.setAttribute('viewBox', '0 0 100 100');
  svg.setAttribute('preserveAspectRatio', 'none');
  svg.setAttribute('role', 'img');
  var last = known[known.length - 1][1];
  svg.setAttribute('aria-label', 'Error budget left over the last ' + (Number(d.window) || 30) + ' days: from ' + sloNum(known[0][1] * 100, 0) + ' % to ' + sloNum(Math.abs(last) * 100, 0) + ' %' + (last < 0 ? ' over budget' : ''));
  if (low < 0) {
    var zero = document.createElementNS(ns, 'line');
    zero.setAttribute('class', 'slo-zero');
    zero.setAttribute('x1', '0');
    zero.setAttribute('x2', '100');
    zero.setAttribute('y1', y(0).toFixed(2));
    zero.setAttribute('y2', y(0).toFixed(2));
    zero.setAttribute('vector-effect', 'non-scaling-stroke');
    svg.appendChild(zero);
  }
  runs.forEach(function (run) {
    var line = document.createElementNS(ns, 'polyline');
    line.setAttribute('class', 'slo-ln');
    line.setAttribute('vector-effect', 'non-scaling-stroke');
    line.setAttribute('points', (run.length === 1 ? run.concat(run) : run).join(' '));
    svg.appendChild(line);
  });
  return svg;
}
function sloRow(d) {
  var st = sloStatus(d), li = sloEl('li', 'slo-row');
  li.id = 'slo-' + d.id;
  li.dataset.id = d.id;
  li.dataset.status = st;
  if (SLO_PICK === d.id) li.setAttribute('aria-current', 'true');
  var who = sloEl('div', 'slo-who'), name = sloEl('span', 'slo-name'), a = sloEl('a', '', d.name);
  a.href = '#t=slos/' + encodeURIComponent(d.id);
  a.addEventListener('click', function (e) {
    if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button) return;
    e.preventDefault();
    sloPick(d.id);
  });
  name.appendChild(a);
  who.appendChild(name);
  who.appendChild(sloEl('span', 'slo-svc', d.service));
  who.appendChild(sloEl('span', 'tag slo-status ' + SLO_STATUS[st][1], SLO_STATUS[st][0]));
  if (st === 'unknown' && d.state === 'ok') who.appendChild(sloEl('span', 'slo-reason', 'Some burn rates are not measured'));
  else if (st === 'unknown' && (d.reason || SLO_CAUSES[d.cause])) who.appendChild(sloEl('span', 'slo-reason', d.reason || SLO_CAUSES[d.cause]));
  if (sloKnown(d.budgetLeft) && d.card) who.appendChild(sloEl('span', 'slo-card', 'Card open'));
  if (SLO_AS_ADMIN && sloAdmin()) {
    var edit = sloEl('button', 'btn sec small slo-edit', 'Edit');
    edit.type = 'button';
    edit.setAttribute('aria-label', tx('Edit') + ' ' + String(d.name));
    edit.addEventListener('click', function () { sloEdit(d); });
    who.appendChild(edit);
  }
  li.appendChild(who);
  var att = sloEl('div', 'slo-whole');
  att.appendChild(sloEl('span', 'slo-att', sloKnown(d.attainment) ? sloNum(d.attainment, 3) + ' % of ' + sloNum(d.target, 4) + ' %' : '\u2013'));
  att.appendChild(sloEl('div', 'slo-window', sloNum(d.window, 0) + ' days'));
  var meter = sloEl('div', 'slo-meter');
  meter.appendChild(sloBar(d, st));
  meter.appendChild(sloEl('span', 'slo-left', sloLeftText(d)));
  if (sloKnown(d.budgetMinutes) && sloKnown(d.budgetLeft) && d.budgetLeft > 0) meter.appendChild(sloEl('span', 'slo-mins', sloNum(d.budgetMinutes, 1) + ' min of full outage left'));
  att.appendChild(meter);
  li.appendChild(att);
  li.appendChild(sloBurns(d, SLO_ROW_SPANS));
  var chart = sloChart(d);
  li.appendChild(chart);
  return li;
}

function sloField(f, label, control, help, wide) {
  var wrap = sloEl('label', 'pqc-f slo-f' + (wide ? ' wide' : ''));
  wrap.appendChild(sloEl('span', '', label));
  wrap.appendChild(control);
  if (help) wrap.appendChild(sloEl('p', 'adm-help', help));
  f.appendChild(wrap);
  return wrap;
}
function sloInput(name, value, max) {
  var i = sloEl('input');
  i.type = 'text';
  i.name = name;
  i.value = value == null ? '' : String(value);
  if (max) i.maxLength = max;
  return i;
}
function sloSelect(name, options, value) {
  var s = sloEl('select');
  s.name = name;
  options.forEach(function (o) {
    var opt = sloEl('option', '', o[1]);
    opt.value = o[0];
    s.appendChild(opt);
  });
  s.value = value;
  if (s.selectedIndex < 0 && s.options.length) s.selectedIndex = 0;
  return s;
}
function sloQuery(name, value) {
  var q = sloEl('textarea', 'pqc-q');
  q.name = name;
  q.rows = 3;
  q.maxLength = sloLimit('query', 2000);
  q.value = value || '';
  q.spellcheck = false;
  return q;
}
function sloButton(cls, text, main) {
  var b = sloEl('button', 'btn ' + (main ? '' : 'sec ') + 'small ' + cls, text);
  b.type = 'button';
  return b;
}
function sloEdit(d) {
  SLO_EDIT = d;
  SLO_FORM = null;
  sloRender();
  var f = sloBox().querySelector('.slo-form [name="name"]');
  if (f) f.focus();
}
function sloForm(d) {
  var fresh = !d.id, f = sloEl('form', 'pqc-form slo-form');
  f.noValidate = true;
  f.setAttribute('aria-label', fresh ? 'New SLO' : tx('Edit SLO') + ' ' + String(d.name || ''));
  f.addEventListener('submit', function (e) { e.preventDefault(); });
  f.addEventListener('keydown', function (e) { if (e.key === 'Escape') { e.preventDefault(); sloEdit(null); } });
  sloField(f, 'Name', sloInput('name', d.name, sloLimit('name', 80)), 'Shown on the page and on the card.');
  if (fresh) sloField(f, 'Id', sloInput('id', '', 41), 'Optional: lowercase letters, digits and dashes; made from the name when empty. It never changes, so an open card survives a rename.');
  sloField(f, 'Service', sloInput('service', d.service, sloLimit('service', 80)), 'The service the SLO is about; its card is filed under it.');
  var names = sloList(SLO && SLO.sources).slice();
  if (d.instance && names.indexOf(d.instance) < 0) names.push(d.instance);
  sloField(f, 'Prometheus instance', sloSelect('instance', names.map(function (n) { return [n, n]; }), d.instance || ''), 'The Prometheus instance set up under Integrations.');
  var shape = sloSelect('shape', [['events', 'Good and total events'], ['ratio', 'One ratio']], d.ratio ? 'ratio' : 'events');
  sloField(f, 'Query shape', shape);
  var hold = (SLO && SLO.choices && SLO.choices.placeholder) || '{window}';
  var hint = sloEl('p', 'adm-help slo-hint pqc-f wide');
  hint.appendChild(sloEl('span', '', 'Each query is asked once for every time span the SLO reads. Write the span as the placeholder shown here:'));
  hint.appendChild(document.createTextNode(' '));
  hint.appendChild(sloEl('code', '', hold));
  hint.appendChild(document.createTextNode(' '));
  hint.appendChild(sloEl('span', '', 'For example:'));
  hint.appendChild(document.createTextNode(' '));
  hint.appendChild(sloEl('code', '', 'sum(increase(http_requests_total{code!~"5.."}[' + hold + ']))'));
  f.appendChild(hint);
  var good = sloField(f, 'Good events query', sloQuery('good', d.good), 'An instant query that gives the number of good events in the span.', true);
  var total = sloField(f, 'Total events query', sloQuery('total', d.total), 'The same query for all events.', true);
  var ratio = sloField(f, 'Ratio query', sloQuery('ratio', d.ratio), 'An instant query that gives the share of good events in the span, from 0 to 1.', true);
  var showShape = function () {
    var one = shape.value === 'ratio';
    good.hidden = one;
    total.hidden = one;
    ratio.hidden = !one;
  };
  shape.addEventListener('change', showShape);
  showShape();
  var th = sloInput('target', d.target == null ? '' : d.target, 12);
  th.inputMode = 'decimal';
  sloField(f, 'Target (%)', th, 'The share of good events to keep, above 0 and below 100, such as 99.9.');
  sloField(f, 'Window (days)', sloSelect('window', sloList(SLO && SLO.choices && SLO.choices.window).map(function (w) { return [String(w), String(w)]; }), String(d.window || 30)), 'The period the error budget is counted over.');
  sloField(f, 'Alerts', sloSelect('alerts', [['on', 'On: burn cards'], ['off', 'Off: no cards']], d.alerts === false ? 'off' : 'on'), 'A fast burn opens a High card and a slow burn a Warning card; the card closes when the burn falls.');
  sloField(f, 'State', sloSelect('enabled', [['on', 'On'], ['off', 'Off: clears its card']], d.enabled === false ? 'off' : 'on'));
  var acts = sloEl('div', 'pqc-acts'), msg = sloEl('span', 'adm-msg'), out = sloEl('div', 'pqc-preview slo-preview');
  msg.setAttribute('role', 'status');
  out.setAttribute('aria-live', 'polite');
  var preview = sloButton('slo-preview-btn', 'Preview'), saveB = sloButton('slo-save', 'Save', true), cancel = sloButton('slo-cancel', 'Cancel');
  preview.addEventListener('click', function () { sloPreview(f, preview, out); });
  saveB.addEventListener('click', function () { sloSave(f, d, saveB, msg); });
  cancel.addEventListener('click', function () { sloEdit(null); });
  [preview, saveB, cancel].forEach(function (b) { acts.appendChild(b); });
  if (!fresh) {
    var del = sloButton('slo-delete', 'Delete');
    del.addEventListener('click', function () { sloDelete(d, del, msg); });
    acts.appendChild(del);
  }
  acts.appendChild(msg);
  f.appendChild(acts);
  f.appendChild(out);
  return f;
}
function sloValue(f) {
  var v = function (name) { var e = f.querySelector('[name="' + name + '"]'); return e ? e.value : ''; };
  var ratio = v('shape') === 'ratio';
  var body = {name: v('name').trim(), enabled: v('enabled') !== 'off', alerts: v('alerts') !== 'off', service: v('service').trim(), instance: v('instance'), good: ratio ? '' : v('good').trim(),
    total: ratio ? '' : v('total').trim(), ratio: ratio ? v('ratio').trim() : '', target: v('target').trim(), window: Number(v('window')) || 30};
  if (f.querySelector('[name="id"]') && v('id').trim()) body.id = v('id').trim();
  return body;
}
function sloShow(out, r) {
  out.textContent = '';
  if (!r || !r.ok) {
    var bad = sloEl('p', 'adm-msg bad slo-sum');
    bad.appendChild(sloEl('span', '', 'The SLO would be unknown:'));
    bad.appendChild(document.createTextNode(' '));
    bad.appendChild(sloEl('span', 'slo-prev-reason', String(r && r.reason || 'no answer')));
    out.appendChild(bad);
    return;
  }
  var d = {burns: r.burns, budgetLeft: r.budgetLeft, budgetMinutes: r.budgetMinutes};
  out.appendChild(sloEl('p', 'slo-att', 'Attainment ' + sloNum(r.attainment, 3) + ' %'));
  var left = sloEl('p', 'slo-prev-left');
  left.appendChild(sloEl('span', 'slo-left', sloLeftText(d)));
  if (sloKnown(r.budgetMinutes) && r.budgetLeft > 0) {
    left.appendChild(sloEl('span', '', ' \u00b7 '));
    left.appendChild(sloEl('span', 'slo-mins', sloNum(r.budgetMinutes, 1) + ' min of full outage left'));
  }
  out.appendChild(left);
  out.appendChild(sloBurns(d, ['5m', '30m', '1h', '6h', '3d']));
  var verdict = r.rule ? SLO_RULE_WORDS[r.rule] + ': ' + SLO_CARD_WORDS[r.rule] : r.held ? 'A burn window has no data, so an open card would stay as it is' : 'No burn alert';
  out.appendChild(sloEl('p', 'slo-prev-verdict', verdict));
  out.appendChild(sloEl('p', 'muted', 'Nothing is saved.'));
}
async function sloPreview(f, b, out) {
  b.disabled = true;
  out.textContent = '';
  out.appendChild(sloEl('p', 'muted slo-sum', 'Running the queries\u2026'));
  try {
    sloShow(out, await adminApi('POST', SLO_PATH + '/preview', sloValue(f)));
  } catch (e) {
    out.textContent = '';
    out.appendChild(sloEl('p', 'adm-msg bad slo-sum', (e && e.detail) || 'The preview did not run.'));
  } finally {
    b.disabled = false;
  }
}
async function sloSave(f, d, b, msg) {
  b.disabled = true;
  msg.className = 'adm-msg';
  msg.textContent = 'Saving\u2026';
  try {
    if (d.id) await adminApi('PUT', SLO_PATH + '/' + encodeURIComponent(d.id), sloValue(f));
    else await adminApi('POST', SLO_PATH, sloValue(f));
    SLO_EDIT = null;
    SLO_FORM = null;
    await loadSlos('Saved');
  } catch (e) {
    msg.className = 'adm-msg bad';
    msg.textContent = (e && e.detail) || 'Not saved.';
    b.disabled = false;
  }
}
async function sloDelete(d, b, msg) {
  if (!b.dataset.confirm) {
    b.dataset.confirm = '1';
    b.textContent = 'Delete for good?';
    setTimeout(function () { delete b.dataset.confirm; b.textContent = 'Delete'; }, SLO_CONFIRM_MS);
    return;
  }
  b.disabled = true;
  try {
    await adminApi('DELETE', SLO_PATH + '/' + encodeURIComponent(d.id));
    SLO_EDIT = null;
    SLO_FORM = null;
    await loadSlos('Deleted; its card is cleared');
  } catch (e) {
    msg.className = 'adm-msg bad';
    msg.textContent = (e && e.detail) || 'Not deleted.';
    b.disabled = false;
  }
}
document.addEventListener('skopax:admin', function (e) {
  var on = !!(e.detail && e.detail.on);
  if (SLO_OP !== true || on === SLO_LAST) return;
  SLO_EDIT = null;
  SLO_FORM = null;
  loadSlos(undefined, curTab !== 'slos');
});
