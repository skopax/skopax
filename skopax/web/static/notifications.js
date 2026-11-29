var NT_POLL_MS = 30000, NT_PAGE = 20, NT_CAP = 9;
var NT_LABELS = {
  assigned: 'Assigned to you', unassigned: 'No longer assigned to you', progress: 'In progress', resolved: 'Resolved', reopened: 'Reopened', ticket: 'Jira ticket linked',
  severity: 'Severity changed', merged: 'Merged into another card', ungrouped: 'Taken out of its group', muted: 'Muted', known: 'Marked as known noise', unmuted: 'Unmuted',
  auto: 'Auto-resolved', fired: 'Fired again', escalated: 'Got worse', stopped: 'Stopped firing', run: 'Investigation finished', slack: 'Posted to Slack',
  thread: 'Slack thread update', reminder: 'Reminder sent', answer: 'Chat answer ready', closing: 'Closes soon', held: 'Answer held for review'
};
var NT_TONE = {
  assigned: 'k-warn', unassigned: 'plain', progress: 'k-info', resolved: 'k-good', reopened: 'k-warn', ticket: 'k-info', severity: 'k-warn', merged: 'plain', ungrouped: 'plain',
  muted: 'k-muted', known: 'k-muted', unmuted: 'plain', auto: 'k-good', fired: 'k-crit', escalated: 'k-crit', stopped: 'k-cleared', run: 'k-act', slack: 'k-act', thread: 'k-act',
  reminder: 'k-warn', answer: 'k-act', closing: 'k-good', held: 'k-warn'
};
var NT = {on: false, ready: false, tab: false, mark: false, items: [], unread: 0, more: false, busy: false};

async function ntApi(method, path, body) {
  var sent = fetch(path, {method: method, credentials: 'same-origin', headers: Object.assign({'Accept': 'application/json'}, body ? {'Content-Type': 'application/json'} : {}), body: body ? JSON.stringify(body) : undefined});
  var r = await (method === 'GET' ? sent : workTrack(sent));
  if (!r.ok) throw {code: r.status};
  return r.json();
}
function ntShow(on) {
  NT.on = on;
  var sec = document.getElementById('nt-sec');
  if (sec) sec.hidden = !on;
  var none = document.getElementById('nt-none');
  if (none) none.hidden = on;
  if (!on) ntBadge(0);
}
function ntBadge(n) {
  NT.unread = n;
  var b = document.getElementById('nt-badge');
  if (b) {
    b.firstChild.textContent = n > NT_CAP ? NT_CAP + '+' : String(n);
    b.hidden = !n;
  }
  var all = document.getElementById('nt-read-all');
  if (all) {
    all.disabled = !!NT.readingAll || (!n && !NT.items.some(function (x) { return x.fresh; }));
    if (all.disabled) all.title = tx('Nothing unread to mark'); else all.removeAttribute('title');
  }
  if (typeof sideMarkFolds === 'function') sideMarkFolds();
  var tb = document.getElementById('top-bell-badge'), bell = document.getElementById('top-bell');
  if (tb) {
    tb.firstChild.textContent = n > NT_CAP ? NT_CAP + '+' : String(n);
    tb.hidden = !n;
  }
  if (bell) bell.setAttribute('aria-label', n ? 'Notifications, ' + n + ' unread' : 'Notifications');
}
async function ntCount() {
  try {
    var r = await ntApi('GET', '/api/notifications/count');
    var was = NT.on, changed = r.unread !== NT.unread;
    ntShow(true);
    ntBadge(r.unread || 0);
    if (NT.tab && (!was || changed)) ntLoad(false);
  } catch (e) {
    if (e && (e.code === 401 || e.code === 403)) ntShow(false);
  }
}
var NT_HELD_RUN = /^run:([A-Za-z0-9_-]{1,80})$/;
function ntHeldRun(n) {
  var m = n.kind === 'held' ? NT_HELD_RUN.exec(String(n.key || '')) : null;
  return m ? m[1] : null;
}
function ntLink(n) {
  if (ntHeldRun(n)) return '#t=acts';
  if (n.link) return n.link;
  return n.key ? '#a=' + encodeURIComponent(n.key) : '';
}
function ntItem(n) {
  var li = document.createElement('li');
  var b = document.createElement('button');
  var fresh = !n.read || n.fresh;
  b.type = 'button';
  b.className = 'nt-item' + (fresh ? ' unread' : '');
  b.dataset.id = n.id;
  var what = (n.num ? '#' + n.num + ' ' : '') + (n.title || '');
  b.innerHTML = '<span class="nt-dot" aria-hidden="true"></span><span class="nt-body"><span class="nt-head"><span class="tag ' + (NT_TONE[n.kind] || 'plain') + '">' + esc(NT_LABELS[n.kind] || n.kind) + '</span>' +
    (fresh ? '<span class="sr">Unread</span>' : '') + (n.mail && n.mail.state === 'refused' ? '<span class="tag k-warn nt-mail" title="' + esc(n.mail.why ? 'The mail server refused this email: ' + String(n.mail.why) : 'The mail server refused this email') + '">Email not sent</span>' : '') + '<span class="nt-when">' + esc(ago(n.t)) + '</span></span>' +
    (what ? '<span class="nt-what" data-no-tx>' + esc(what) + '</span>' : '') + (n.note ? '<span class="nt-note"' + (n.kind === 'auto' ? '' : ' data-no-tx') + '>' + esc(n.note) + '</span>' : '') +
    '<span class="nt-by" data-no-tx>' + esc(isInvestigatorBy(n.by) ? investigatorName() : n.by || '') + '</span></span>';
  b.addEventListener('click', function () { ntGo(n); });
  li.appendChild(b);
  return li;
}
function ntRender() {
  var list = document.getElementById('nt-list');
  if (!list) return;
  list.innerHTML = '';
  if (!NT.items.length) {
    var empty = document.createElement('li');
    empty.className = 'nt-empty muted';
    empty.textContent = 'Nothing yet. Cards assigned to you and what happens on them show up here.';
    list.appendChild(empty);
  }
  NT.items.forEach(function (n) { list.appendChild(ntItem(n)); });
  document.getElementById('nt-more').hidden = !NT.more;
}
async function ntLoad(more) {
  if (NT.busy) return;
  NT.busy = true;
  try {
    var last = more && NT.items.length ? NT.items[NT.items.length - 1].id : '';
    var r = await ntApi('GET', '/api/notifications?limit=' + NT_PAGE + (last ? '&before=' + encodeURIComponent(last) : ''));
    var fresh = {};
    NT.items.forEach(function (n) { if (n.fresh) fresh[n.id] = true; });
    r.items.forEach(function (n) { n.fresh = !!fresh[n.id] && !!n.read; });
    NT.items = more ? NT.items.concat(r.items) : r.items;
    NT.more = r.items.length === NT_PAGE;
    ntBadge(r.unread || 0);
    ntRender();
    if (NT.mark && NT.tab) {
      NT.mark = false;
      var ids = r.items.filter(function (n) { return !n.read; }).map(function (n) { return n.id; });
      if (ids.length) ntRead(ids, true);
    }
  } catch (e) {
    if (e && (e.code === 401 || e.code === 403)) ntShow(false);
  } finally {
    NT.busy = false;
  }
}
async function ntRead(ids, keep) {
  try {
    var r = await ntApi('POST', '/api/notifications/read', ids ? {ids: ids} : {all: true});
    NT.items.forEach(function (n) {
      if (ids && ids.indexOf(n.id) < 0) return;
      n.fresh = !!keep && (!n.read || !!n.fresh);
      n.read = true;
    });
    ntBadge(r.unread || 0);
    ntRender();
  } catch (e) {
    if (e && (e.code === 401 || e.code === 403)) ntShow(false);
  }
}
async function ntGo(n) {
  var to = ntLink(n), run = ntHeldRun(n);
  if (run && typeof POD_OPEN !== 'undefined') POD_OPEN[run] = 1;
  if (!n.read) await ntRead([n.id]);
  if (to.charAt(0) === '#') location.hash = to.slice(1);
  else if (to) location.href = to;
}
var NT_MAIL = {doc: null, timer: null};
function ntMailNote(text) {
  var n = document.getElementById('pf-mail-note');
  if (!n) return;
  clearTimeout(NT_MAIL.timer);
  n.textContent = text;
  n.className = 'acct-note' + (text ? ' bad' : '');
  if (text) NT_MAIL.timer = setTimeout(function () { ntMailNote(''); }, 6000);
}
function ntMailRender() {
  var sec = document.getElementById('pf-mail'), d = NT_MAIL.doc;
  if (!sec) return;
  sec.hidden = !d;
  if (!d) return;
  var on = document.getElementById('pf-mail-on'), row = document.getElementById('pf-mail-kinds'), box = row.querySelector('.pf-kinds');
  on.checked = !!(d.on && d.ready);
  on.disabled = !d.ready;
  on.onchange = function () { ntMailSave({on: on.checked, kinds: d.kinds && d.kinds.length ? d.kinds : d.all}); };
  document.getElementById('pf-mail-to').textContent = d.email || '';
  document.getElementById('pf-mail-none').hidden = !!d.ready;
  row.hidden = !on.checked;
  box.textContent = '';
  (d.all || []).forEach(function (k) {
    var label = document.createElement('label'), box1 = document.createElement('input'), text = document.createElement('span');
    box1.type = 'checkbox';
    box1.value = k;
    box1.checked = (d.kinds || []).indexOf(k) >= 0;
    box1.disabled = !d.ready;
    box1.onchange = function () {
      var picked = [].slice.call(box.querySelectorAll('input:checked')).map(function (c) { return c.value; });
      ntMailSave({on: true, kinds: picked});
    };
    text.textContent = NT_LABELS[k] || k;
    label.appendChild(box1);
    label.appendChild(text);
    box.appendChild(label);
  });
}
async function ntMailSave(next) {
  ntMailNote('');
  try {
    NT_MAIL.doc = await ntApi('PUT', '/api/me/notice-mail', next);
  } catch (e) {
    ntMailNote('Not saved, try again');
  }
  ntMailRender();
}
async function ntMail(on) {
  NT_MAIL.doc = null;
  if (on) {
    try { NT_MAIL.doc = await ntApi('GET', '/api/me/notice-mail'); } catch (e) { NT_MAIL.doc = null; }
  }
  ntMailRender();
}
function ntMailAgain() {
  if (NT.signed) ntMail(true);
}
function ntBellShow() {
  var bell = document.getElementById('top-bell');
  if (bell) bell.hidden = NT.signed !== true;
}
function ntSignedIn(on) {
  NT.signed = !!on;
  ntBellShow();
  ntMail(!!on);
  if (!NT.ready) return;
  if (on) ntCount(); else ntShow(false);
}
function ntTab(on) {
  var was = NT.tab;
  NT.tab = on;
  if (!on) {
    NT.mark = false;
    NT.items.forEach(function (n) { n.fresh = false; });
    return;
  }
  if (was) return;
  NT.mark = true;
  if (NT.on) ntLoad(false);
}
(function () {
  var end = document.querySelector('#tab-slack .end'), all = document.getElementById('nt-read-all');
  if (!end || !all) return;
  var badge = el('span', 'b-num');
  badge.id = 'nt-badge';
  badge.hidden = true;
  badge.appendChild(document.createTextNode('0'));
  badge.appendChild(el('span', 'sr')).textContent = ' unread';
  end.appendChild(badge);
  all.addEventListener('click', async function () {
    if (NT.readingAll) return;
    NT.readingAll = true;
    all.disabled = true;
    try { await ntRead(null); } finally { NT.readingAll = false; ntBadge(NT.unread); }
  });
  document.getElementById('nt-more').addEventListener('click', function () { ntLoad(true); });
  var bell = document.getElementById('top-bell');
  if (bell) {
    bell.innerHTML = navIcon('bell');
    var tb = el('span', 'b-num');
    tb.id = 'top-bell-badge';
    tb.hidden = true;
    tb.appendChild(document.createTextNode('0'));
    tb.appendChild(el('span', 'sr')).textContent = ' unread';
    bell.appendChild(tb);
    ntBellShow();
    bell.addEventListener('click', function () {
      pickTab('slack');
      var head = document.getElementById('crumb-page');
      if (head) { head.tabIndex = -1; head.focus(); }
    });
  }
  NT.ready = true;
  setInterval(function () { if (!document.hidden && NT.on) ntCount(); }, NT_POLL_MS);
  document.addEventListener('visibilitychange', function () { if (!document.hidden && NT.on) ntCount(); });
  window.__ntCount = ntCount;
})();
