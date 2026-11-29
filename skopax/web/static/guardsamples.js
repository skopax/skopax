var GSM_KEY = 'guard.keep-samples-days', GSM_PATH = '/api/admin/guard-samples', GSM_LIMIT = 1000, GSM_PREVIEW = 120;
var GSM_DAYS = [1, 7, 30], GSM_KINDS = [['', 'Both'], ['question', 'Question checks'], ['answer', 'Answer checks']];
var GSM_HEADS = ['When', 'Kind', 'Model', 'Mode', 'Verdict', 'Category', 'Masked', 'Question'];
var GSM_INTRO = 'Guard samples are what the guard saw on each check: the question and, for answers, the answer and the tool data digest. They are kept only while Keep guard samples (days) is above 0, and private chats are never kept. Every load and every delete is recorded in the activity log.';
var GSM_OFF = 'Keeping samples is off. Set Keep guard samples (days) in the Models card above to a number above 0 to start keeping them.';
var GSM_MORE = 'There may be more: only the newest 1000 samples are loaded. Pick fewer days or one kind to see the rest.';
var GSM = gsmFresh(), GSM_SEQ = 0;
function gsmFresh() { return {days: 7, kind: '', rows: [], state: 'idle', busy: '', open: {}, deleted: null, err: ''}; }
function gsmStr(v) { return v == null ? '' : typeof v === 'string' ? v : typeof v === 'object' ? JSON.stringify(v) : String(v); }
function gsmCount(key, n) { return tx(key).replace('{n}', function () { return String(n); }); }
function gsmCut(s) {
  if (s.length <= GSM_PREVIEW) return s;
  var head = s.slice(0, GSM_PREVIEW), last = head.charCodeAt(head.length - 1);
  return (last >= 0xD800 && last <= 0xDBFF ? head.slice(0, -1) : head) + '\u2026';
}
function gsmKeepDays() {
  var item = typeof adminItems === 'function' ? adminItems().filter(function (i) { return i.key === GSM_KEY; })[0] : null, n = item ? Number(item.value) : NaN;
  return isFinite(n) ? n : null;
}
function gsmClear() {
  GSM_SEQ++;
  GSM = gsmFresh();
  gsmPaint();
}
function gsmSelect(id, label, options, value, on) {
  var wrap = el('div', 'gsm-f'), lab = accText('label', null, tx(label)), sel = el('select', 'adm-in');
  sel.id = id;
  lab.setAttribute('for', id);
  options.forEach(function (o) {
    var opt = accText('option', null, o[1]);
    opt.value = o[0];
    sel.appendChild(opt);
  });
  sel.value = value;
  sel.addEventListener('change', function () { on(sel.value); });
  wrap.appendChild(lab);
  wrap.appendChild(sel);
  return wrap;
}
function gsmButton(id, cls, label, on) {
  var b = accText('button', 'btn ' + cls + ' small', tx(label));
  b.type = 'button';
  b.id = id;
  b.addEventListener('click', function () { on(b); });
  return b;
}
function gsmSection() {
  var s = el('section', 'gsm'), h = el('h4', 'gsm-h'), body = el('div', 'gsm-body'), ctl = el('div', 'gsm-ctl');
  s.id = 'gsm';
  h.id = 'gsm-h';
  h.appendChild(document.createTextNode(tx('Guard samples')));
  s.setAttribute('aria-labelledby', h.id);
  s.appendChild(h);
  body.appendChild(accText('p', 'adm-help gsm-intro', tx(GSM_INTRO)));
  ctl.appendChild(gsmSelect('gsm-days', 'Days', GSM_DAYS.map(function (d) { return [String(d), String(d)]; }), String(GSM.days), function (v) { GSM.days = GSM_DAYS.indexOf(Number(v)) >= 0 ? Number(v) : 7; }));
  ctl.appendChild(gsmSelect('gsm-kind', 'Kind', GSM_KINDS.map(function (k) { return [k[0], tx(k[1])]; }), GSM.kind, function (v) { GSM.kind = v === 'question' || v === 'answer' ? v : ''; }));
  ctl.appendChild(gsmButton('gsm-load', 'pri', 'Load samples', gsmLoad));
  ctl.appendChild(gsmButton('gsm-dl', 'sec', 'Download (JSON Lines)', gsmSave));
  ctl.appendChild(gsmButton('gsm-del', 'sec', 'Delete all samples', gsmDelete));
  body.appendChild(ctl);
  var msg = accText('p', 'adm-msg gsm-msg');
  msg.setAttribute('role', 'status');
  body.appendChild(msg);
  var err = accText('p', 'adm-msg bad gsm-err');
  err.setAttribute('role', 'status');
  body.appendChild(err);
  body.appendChild(el('div', 'gsm-out'));
  s.appendChild(body);
  return s;
}
function gsmPlace(box) {
  var s = gsmSection(), row = box.querySelector('.adm-row[data-key="' + GSM_KEY + '"]'), card = row ? row.closest('.adm-card') : null;
  if (card && card.parentNode) card.parentNode.insertBefore(s, card.nextSibling);
  else box.appendChild(s);
  gsmPaint();
}
function gsmSaid() {
  if (GSM.busy) return {text: tx(GSM.busy === 'delete' ? 'Deleting\u2026' : 'Loading\u2026'), bad: false};
  if (GSM.state === 'denied') return {text: tx('Admins only: log in with the ' + ADMIN_ROLE + ' role.'), bad: true};
  if (GSM.state === 'failed') return {text: tx('The samples could not be loaded.'), bad: true};
  if (GSM.state === 'deleted' && GSM.deleted === null) return {text: tx('The samples were deleted.'), bad: false};
  if (GSM.state === 'deleted') return {text: gsmCount(GSM.deleted === 1 ? '{n} sample deleted' : '{n} samples deleted', GSM.deleted), bad: false};
  if (GSM.state !== 'loaded') return {text: '', bad: false};
  if (GSM.rows.length) return {text: gsmCount(GSM.rows.length === 1 ? '{n} sample loaded' : '{n} samples loaded', GSM.rows.length), bad: false};
  return {text: tx(gsmKeepDays() === 0 ? GSM_OFF : 'No samples were kept in this period.'), bad: false};
}
function gsmPaint() {
  var s = document.getElementById('gsm');
  if (!s) return;
  var has = GSM.state === 'loaded' && GSM.rows.length > 0, said = gsmSaid(), msg = s.querySelector('.gsm-msg'), err = s.querySelector('.gsm-err'), out = s.querySelector('.gsm-out');
  document.getElementById('gsm-load').disabled = !!GSM.busy;
  document.getElementById('gsm-dl').disabled = !!GSM.busy || !has;
  document.getElementById('gsm-del').disabled = !!GSM.busy;
  msg.textContent = said.text;
  msg.className = 'adm-msg gsm-msg' + (said.bad ? ' bad' : '');
  err.textContent = GSM.err;
  err.hidden = !GSM.err;
  out.textContent = '';
  if (!has) return;
  if (GSM.rows.length >= GSM_LIMIT) out.appendChild(accText('p', 'adm-help gsm-more', tx(GSM_MORE)));
  out.appendChild(gsmTable());
}
function gsmTable() {
  var wrap = el('div', 'gsm-scroll'), table = el('table', 'gsm-t'), head = document.createElement('thead'), hr = document.createElement('tr'), body = document.createElement('tbody');
  table.setAttribute('aria-labelledby', 'gsm-h');
  GSM_HEADS.forEach(function (t) {
    var th = accText('th', null, tx(t, 'th'));
    th.setAttribute('scope', 'col');
    hr.appendChild(th);
  });
  head.appendChild(hr);
  table.appendChild(head);
  GSM.rows.forEach(function (r, n) {
    var tr = gsmRow(r, n);
    body.appendChild(tr);
    if (GSM.open[n]) body.appendChild(gsmDetail(r));
  });
  table.appendChild(body);
  wrap.appendChild(table);
  return wrap;
}
function gsmKind(r) { return r.kind === 'answer' ? tx('Answer') : r.kind === 'question' ? tx('Question') : gsmStr(r.kind); }
function gsmRow(r, n) {
  var tr = el('tr', 'gsm-row'), when = accText('td', 'gsm-when'), open = accText('button', 'gsm-open', dayhm(gsmStr(r.at)) || gsmStr(r.at));
  tr.setAttribute('data-no-tx', '');
  open.type = 'button';
  open.setAttribute('aria-expanded', GSM.open[n] ? 'true' : 'false');
  open.addEventListener('click', function () { gsmToggle(tr, r, n, open); });
  when.appendChild(open);
  tr.appendChild(when);
  [gsmKind(r), gsmStr(r.model), gsmStr(r.mode), gsmStr(r.verdict), gsmStr(r.category), gsmStr(r.masked)].forEach(function (v, i) { tr.appendChild(accText('td', i === 5 ? 'num' : null, v)); });
  tr.appendChild(accText('td', 'gsm-q', gsmCut(gsmStr(r.question))));
  return tr;
}
function gsmBlock(label, value) {
  var box = el('div', 'gsm-part'), pre = accText('pre', 'gsm-block', value);
  box.appendChild(accText('p', 'gsm-k', tx(label)));
  if (!value) {
    pre.textContent = tx('(empty)');
    pre.className += ' gsm-empty';
  }
  box.appendChild(pre);
  return box;
}
function gsmDetail(r) {
  var tr = el('tr', 'gsm-detail'), td = accText('td'), parts = [['Question', gsmStr(r.question)]];
  tr.setAttribute('data-no-tx', '');
  td.colSpan = GSM_HEADS.length;
  if (r.kind === 'answer') parts.push(['Answer', gsmStr(r.answer)], ['Tool data digest', gsmStr(r.digest)], ['Context', gsmStr(r.context)]);
  parts.forEach(function (p) { td.appendChild(gsmBlock(p[0], p[1])); });
  tr.appendChild(td);
  return tr;
}
function gsmToggle(tr, r, n, button) {
  var next = tr.nextElementSibling, shown = next && next.classList.contains('gsm-detail');
  if (shown) {
    next.remove();
    delete GSM.open[n];
  } else {
    tr.parentNode.insertBefore(gsmDetail(r), next);
    GSM.open[n] = true;
  }
  button.setAttribute('aria-expanded', shown ? 'false' : 'true');
}
async function gsmLoad() {
  if (GSM.busy) return;
  var seq = ++GSM_SEQ, path = GSM_PATH + '?days=' + GSM.days + (GSM.kind ? '&kind=' + GSM.kind : '') + '&limit=' + GSM_LIMIT, body;
  GSM.busy = 'load';
  GSM.err = '';
  gsmPaint();
  try { body = await adminApi('GET', path); } catch (e) {
    if (seq !== GSM_SEQ) return;
    gsmStop(adminDenied(e) ? 'denied' : 'failed');
    return;
  }
  if (seq !== GSM_SEQ) return;
  if (!Array.isArray(body)) { gsmStop('failed'); return; }
  GSM.rows = body.filter(function (r) { return r && typeof r === 'object' && !Array.isArray(r); });
  GSM.open = {};
  GSM.busy = '';
  GSM.state = 'loaded';
  gsmPaint();
}
function gsmStop(state) {
  GSM.busy = '';
  GSM.rows = [];
  GSM.open = {};
  GSM.state = state;
  gsmPaint();
}
function gsmFileName() {
  var d = new Date(), z = function (n) { return String(n).padStart(2, '0'); };
  return 'guard-samples-' + d.getFullYear() + '-' + z(d.getMonth() + 1) + '-' + z(d.getDate()) + '.jsonl';
}
function gsmSave() {
  if (GSM.busy || GSM.state !== 'loaded' || !GSM.rows.length) return;
  var url = URL.createObjectURL(new Blob([GSM.rows.map(function (r) { return JSON.stringify(r).replace(/\u2028/g, '\\u2028').replace(/\u2029/g, '\\u2029'); }).join('\n') + '\n'], {type: 'application/x-ndjson;charset=utf-8'}));
  var a = document.createElement('a');
  a.href = url;
  a.download = gsmFileName();
  a.hidden = true;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(function () { URL.revokeObjectURL(url); }, 0);
}
async function gsmDelete(btn) {
  var ask = window.__skopaxConfirm;
  if (GSM.busy || typeof ask !== 'function') return;
  var ok = await ask(tx('Delete all guard samples?'), tx('This removes every kept guard sample for everyone and cannot be undone.'), tx('Delete all samples')), done;
  if (!ok) { if (btn.isConnected) btn.focus(); return; }
  var seq = ++GSM_SEQ;
  GSM.busy = 'delete';
  GSM.err = '';
  gsmPaint();
  try { done = await adminApi('DELETE', GSM_PATH); } catch (e) {
    if (seq !== GSM_SEQ) return;
    if (adminDenied(e)) { gsmStop('denied'); return; }
    GSM.busy = '';
    GSM.err = tx('The samples could not be deleted. Nothing was removed.');
    gsmPaint();
    return;
  }
  if (seq !== GSM_SEQ) return;
  GSM.deleted = done && Number.isInteger(done.deleted) && done.deleted >= 0 ? done.deleted : null;
  gsmStop('deleted');
}
