var BRKTX = null, BRK_TESTING = {}, BRK_REFRESH_SEQ = 0, BRK_REFRESH = null;
var BRK_NOTE = 'The credentials are saved sealed and never shown again. Leave the three fields empty to keep the saved ones; a session token alone replaces only the token. Temporary credentials expire, so give the keys of an IAM user.';
var BRK_PRICE_NOTE = 'Prices come from your AWS price list and are entered by you. Leave the prices empty to charge the model like the dearest known one; cache prices are optional and default to the Anthropic multipliers of the input price.';
function brkConn(c) {
  var cr = c.credentials && typeof c.credentials === 'object' ? c.credentials : {};
  return {name: c.name, region: aiuText(c.region), set: cr.set === true, token: cr.token === true, company: aiuText(c.company),
    models: (Array.isArray(c.models) ? c.models : []).filter(function (m) { return m && typeof m.id === 'string'; }).map(function (m) {
      return {id: m.id, bedrockId: aiuText(m.bedrockId), input: aiuNum(m.input), output: aiuNum(m.output), cacheRead: aiuNum(m.cacheRead), cacheWrite: aiuNum(m.cacheWrite)};
    }),
    lastTest: aicLast(c.lastTest)};
}
function brkOf(r) {
  if (r && r.failed) return {failed: true, code: r.code};
  if (!r || !Array.isArray(r.items)) return null;
  return {connections: r.items.filter(function (c) { return c && typeof c.name === 'string' && c.name; }).map(brkConn)};
}
function brkFind(name) { return BRKTX && BRKTX.connections ? BRKTX.connections.filter(function (c) { return c.name === name; })[0] || null : null; }
function brkCardEl(name) { return [].filter.call(document.querySelectorAll('#ai .brk-card[data-bedrock]'), function (k) { return k.dataset.bedrock === name; })[0] || null; }
function brkSay(card, text, bad) {
  var msg = card && card.querySelector('.brk-msg');
  if (!msg) return;
  msg.textContent = text || '';
  msg.className = 'adm-msg aic-msg brk-msg' + (bad ? ' bad' : text ? ' ok' : '');
}
function brkNewLi() {
  var add = accText('li', 'ai-provider brk-add-li'), fold = el('details', 'brk-add');
  fold.appendChild(accText('summary', 'brk-add-s', 'Add Amazon Bedrock connection'));
  fold.appendChild(brkCard(null));
  add.appendChild(fold);
  return add;
}
function brkConnLi(c) {
  var li = accText('li', 'ai-provider');
  li.appendChild(brkCard(c));
  return li;
}
function brkPaint(box) {
  if (!BRKTX) return;
  var wrap = el('div', 'brk');
  if (BRKTX.failed) {
    if (BRKTX.code !== 404) {
      wrap.appendChild(accText('p', 'adm-msg bad brk-failed', 'The Amazon Bedrock connections did not load; open the tab again.'));
      box.appendChild(wrap);
    }
    return;
  }
  var list = accText('ul', 'aic-list brk-list');
  BRKTX.connections.forEach(function (c) { list.appendChild(brkConnLi(c)); });
  list.appendChild(brkNewLi());
  wrap.appendChild(list);
  box.appendChild(wrap);
}
function brkRefresh() {
  var seq = ++BRK_REFRESH_SEQ;
  BRK_REFRESH = brkRead(seq);
  return BRK_REFRESH;
}
async function brkRead(seq) {
  var r = await Promise.all([adminApi('GET', '/api/admin/ai-bedrock').catch(adminNone), adminApi('GET', '/api/admin/settings').catch(adminNone), adminApi('GET', '/api/admin/ai-uses').catch(adminNone)]);
  if (seq !== BRK_REFRESH_SEQ) return BRK_REFRESH;
  var fresh = brkOf(r[0]);
  if (fresh && !fresh.failed) BRKTX = fresh;
  if (r[1]) ADMIN = r[1];
  if (r[2] !== null) AIUSES = aiuOf(r[2]);
  adminPaintAll('+connections');
}
function brkSecretInput(id, cls, label, again, held, card) {
  var input = aicInput(cls + ' brk-key-in', id, '');
  input.type = 'password';
  input.maxLength = 4096;
  input.setAttribute('autocomplete', 'new-password');
  input.setAttribute('data-1p-ignore', '');
  input.setAttribute('data-lpignore', 'true');
  input.setAttribute('data-bwignore', '');
  input.setAttribute('data-form-type', 'other');
  aicField(card, held ? again : label, input);
  return input;
}
function brkNumber(list) {
  [].forEach.call(list.querySelectorAll('.brk-model'), function (li, n) {
    var at = String(n + 1);
    li.querySelector('.brk-m-name').setAttribute('aria-label', 'Model ' + at + ' name');
    li.querySelector('.brk-m-bid').setAttribute('aria-label', 'Model ' + at + ' Bedrock id');
    li.querySelector('.brk-m-in').setAttribute('aria-label', 'Model ' + at + ' input price, USD per million tokens');
    li.querySelector('.brk-m-out').setAttribute('aria-label', 'Model ' + at + ' output price, USD per million tokens');
    li.querySelector('.brk-m-cr').setAttribute('aria-label', 'Model ' + at + ' cache read price, USD per million tokens');
    li.querySelector('.brk-m-cw').setAttribute('aria-label', 'Model ' + at + ' cache write price, USD per million tokens');
    li.querySelector('.brk-m-x').setAttribute('aria-label', 'Remove model ' + at);
  });
}
function brkBlank() { return {id: '', bedrockId: '', input: null, output: null, cacheRead: null, cacheWrite: null}; }
function brkModel(m, list, conn) {
  var li = accText('li', 'aic-model brk-model');
  li.appendChild(aicInput('brk-m-name', '', m.id));
  li.appendChild(aicInput('brk-m-bid', '', m.bedrockId));
  li.appendChild(aicPrice('brk-m-in', m.input));
  li.appendChild(aicPrice('brk-m-out', m.output));
  li.appendChild(aicPrice('brk-m-cr', m.cacheRead));
  li.appendChild(aicPrice('brk-m-cw', m.cacheWrite));
  if (m.id && conn) li.appendChild(accText('code', 'aic-m-ref brk-m-ref', conn + '/' + m.id));
  var x = accText('button', 'btn sec small brk-m-x', 'Remove');
  x.type = 'button';
  x.addEventListener('click', function () {
    var next = li.nextElementSibling || li.previousElementSibling;
    li.remove();
    brkNumber(list);
    var to = next ? next.querySelector('.brk-m-name') : list.parentNode.querySelector('.brk-m-add');
    if (to) to.focus();
  });
  li.appendChild(x);
  return li;
}
function brkBody(card) {
  var cr = {}, pairs = [['keyId', '.brk-id-in'], ['secret', '.brk-secret-in'], ['token', '.brk-token-in']];
  pairs.forEach(function (p) {
    var input = card.querySelector(p[1]);
    if (input && input.value.trim()) cr[p[0]] = input.value.trim();
  });
  var body = {region: card.querySelector('.brk-region').value.trim(), models: []};
  if (Object.keys(cr).length) body.credentials = cr;
  card.querySelectorAll('.brk-model').forEach(function (li) {
    var id = li.querySelector('.brk-m-name').value.trim(), bid = li.querySelector('.brk-m-bid').value.trim();
    if (!id && !bid) return;
    var m = {id: id, bedrockId: bid};
    [['input', '.brk-m-in'], ['output', '.brk-m-out'], ['cacheRead', '.brk-m-cr'], ['cacheWrite', '.brk-m-cw']].forEach(function (f) {
      var v = li.querySelector(f[1]).value.trim();
      if (v !== '') m[f[0]] = Number(v);
    });
    body.models.push(m);
  });
  return body;
}
function brkTag(c) {
  if (!c.set) return ['no credentials', 'k-warn'];
  return c.token ? ['credentials and token set', 'k-ok'] : ['credentials set', 'k-ok'];
}
function brkCard(c) {
  var id = 'brk-' + (++AIC_SEQ), card = accText('section', 'ai-key brk-card' + (c ? '' : ' brk-new'));
  if (c) card.dataset.bedrock = c.name;
  card.setAttribute('aria-labelledby', id + '-h');
  var head = accText('div', 'ai-head'), h = accText('h3', null, c ? c.name : 'New Amazon Bedrock connection');
  h.id = id + '-h';
  head.appendChild(h);
  if (c) {
    var tag = brkTag(c);
    head.appendChild(accText('span', 'tag brk-credtag ' + tag[1], tag[0]));
  }
  card.appendChild(head);
  if (c) {
    var co = accText('p', 'ai-state aic-co');
    co.appendChild(accText('span', null, 'Data goes to'));
    co.appendChild(document.createTextNode(' '));
    co.appendChild(accText('b', 'brk-co-v', c.company));
    card.appendChild(co);
    card.appendChild(aicLastLine(c));
  }
  var nameIn = null;
  if (!c) {
    nameIn = aicInput('brk-n', id + '-n', '');
    nameIn.maxLength = 20;
    nameIn.placeholder = 'bedrock-eu';
    aicField(card, 'Name', nameIn);
  }
  var region = aicInput('brk-region', id + '-region', c ? c.region : '');
  region.maxLength = 40;
  region.placeholder = 'eu-central-1';
  aicField(card, 'Region', region);
  var held = !!c && c.set;
  var keyId = brkSecretInput(id + '-id', 'brk-id-in', 'Access key ID', 'New access key ID', held, card);
  var secret = brkSecretInput(id + '-secret', 'brk-secret-in', 'Secret access key', 'New secret access key', held, card);
  var token = brkSecretInput(id + '-token', 'brk-token-in', 'Session token (optional)', 'New session token (optional)', held, card);
  card.appendChild(accText('p', 'adm-help brk-note', BRK_NOTE));
  var mbox = accText('div', 'aic-models-box brk-models-box'), mh = accText('span', 'aic-mh brk-mh', 'Models: Skopax name, Bedrock model id, prices in USD per million tokens (input, output, cache read, cache write)'), list = accText('ul', 'aic-models');
  mh.id = id + '-mh';
  mbox.setAttribute('role', 'group');
  mbox.setAttribute('aria-labelledby', mh.id);
  mbox.appendChild(mh);
  (c && c.models.length ? c.models : [brkBlank()]).forEach(function (m) { list.appendChild(brkModel(m, list, c && c.name)); });
  brkNumber(list);
  mbox.appendChild(list);
  var more = accText('button', 'btn sec small brk-m-add', 'Add model');
  more.type = 'button';
  more.addEventListener('click', function () {
    var li = brkModel(brkBlank(), list, c && c.name);
    list.appendChild(li);
    brkNumber(list);
    li.querySelector('.brk-m-name').focus();
  });
  mbox.appendChild(more);
  mbox.appendChild(accText('p', 'adm-help brk-price-note', BRK_PRICE_NOTE));
  card.appendChild(mbox);
  var acts = accText('div', 'adm-acts ai-acts aic-acts');
  var saveB = accText('button', 'btn small brk-save', 'Save'), testB = accText('button', 'btn sec small brk-test', 'Test connection'), delB = null;
  saveB.type = testB.type = 'button';
  acts.appendChild(saveB);
  acts.appendChild(testB);
  if (c) {
    delB = accText('button', 'btn sec small ai-remove brk-del', 'Delete');
    delB.type = 'button';
    acts.appendChild(delB);
  }
  var msg = accText('span', 'adm-msg aic-msg brk-msg');
  msg.setAttribute('role', 'status');
  acts.appendChild(msg);
  card.appendChild(acts);
  var results = aivResults(c && c.lastTest ? c.lastTest.models : []);
  card.appendChild(results);
  var say = function (text, bad) { brkSay(card, text, bad); };
  var ready = function (adding) {
    var name = c ? c.name : nameIn.value.trim();
    if (!name) { say('Enter a name', true); nameIn.focus(); return ''; }
    if (adding && BRKTX && BRKTX.connections && BRKTX.connections.some(function (x) { return x.name.toLowerCase() === name.toLowerCase(); })) {
      say('That name is already used by another connection: pick another one', true);
      nameIn.focus();
      return '';
    }
    if (!region.value.trim()) { say('Enter a region such as eu-central-1', true); region.focus(); return ''; }
    if (!held && (!keyId.value.trim() || !secret.value.trim())) { say('Enter the access key ID and the secret access key', true); (keyId.value.trim() ? secret : keyId).focus(); return ''; }
    return name;
  };
  var path = function (name) { return '/api/admin/ai-bedrock/' + encodeURIComponent(name); };
  var wipe = function () { [keyId, secret, token].forEach(function (x) { x.value = ''; }); };
  var testKey = c ? c.name : id;
  testB.disabled = !!BRK_TESTING[testKey];
  saveB.addEventListener('click', async function () {
    var name = ready(!c);
    if (!name) return;
    saveB.disabled = true;
    say('Saving\u2026');
    try {
      await adminApi('PUT', path(name), brkBody(card));
    } catch (e) {
      wipe();
      say(e && e.detail ? e.detail : 'Not saved, try again', true);
      saveB.disabled = false;
      return;
    }
    adminNotices();
    await brkRefresh();
    var conn = brkFind(name), li = card.closest('li');
    if (!conn || !li || !li.isConnected) { say('Saved'); saveB.disabled = false; return; }
    var fresh = brkConnLi(conn);
    if (c) li.replaceWith(fresh);
    else {
      li.parentNode.insertBefore(fresh, li);
      li.replaceWith(brkNewLi());
    }
    brkSay(fresh.firstChild, 'Saved');
    fresh.querySelector('.brk-save').focus();
  });
  testB.addEventListener('click', async function () {
    if (BRK_TESTING[testKey]) return;
    var name = ready(false);
    if (!name) return;
    BRK_TESTING[testKey] = true;
    testB.disabled = true;
    say('Testing\u2026');
    try {
      var r = await adminApi('POST', path(name) + '/test', brkBody(card));
      var ok = aicResult(msg, r || {}, ' \u00b7 ' + Number((r && r.ms) || 0) + ' ms');
      msg.className = 'adm-msg aic-msg brk-msg ' + (ok ? 'ok' : 'bad');
      results.replaceWith(results = aivResults(aivTested(r && r.models)));
    } catch (e) {
      say(e && e.detail ? e.detail : 'The test could not run', true);
    }
    BRK_TESTING[testKey] = false;
    testB.disabled = false;
    var live = c ? brkCardEl(c.name) : document.querySelector('#ai .brk-new');
    if (live) live.querySelector('.brk-test').disabled = false;
    var seen = await adminApi('GET', '/api/admin/ai-bedrock').catch(adminNone), fresh = brkOf(seen);
    if (fresh && !fresh.failed) {
      BRKTX = fresh;
      var conn = c && brkFind(c.name), at = live && live.querySelector('.aic-last');
      if (conn && at) at.replaceWith(aicLastLine(conn));
    }
    if (await aiuReload()) renderAiRows();
  });
  if (delB) delB.addEventListener('click', async function () {
    var ask = window.__skopaxConfirm;
    if (typeof ask !== 'function') return;
    var ok = await ask('Delete this Amazon Bedrock connection?', 'Its credentials and models are deleted. A use set to one of its models is held until another model is picked.', 'Delete connection');
    if (!ok) { if (delB.isConnected) delB.focus(); return; }
    delB.disabled = true;
    say('Deleting\u2026');
    try {
      await adminApi('DELETE', path(c.name));
    } catch (e) {
      delB.disabled = false;
      say(e && e.detail ? e.detail : 'Not deleted, try again', true);
      return;
    }
    adminNotices();
    await brkRefresh();
    var li = card.closest('li'), next = li && (li.nextElementSibling || li.previousElementSibling);
    if (li) li.remove();
    var to = next && (next.querySelector('.brk-card[data-bedrock] .brk-region') || next.querySelector('summary'));
    if (to) to.focus();
  });
  return card;
}
