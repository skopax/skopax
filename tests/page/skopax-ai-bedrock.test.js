const assert = require('assert');
const {masks, inlineMask} = require('./mask');
const {boot, settings, bedrock, bedrockTest, bedrockLast, nameOf, typeIn, wait, iso, GROUPS, MODELS} = require('./skopax-ai-kit');

const TEMPLATE = process.argv[2];
const MARKER = 'sk-leak-' + 'b'.repeat(32);
const KEY_ID = 'AKIDEXAMPLE' + '1'.repeat(10);
const SECRET = 'typed-secret-' + 's'.repeat(24);
const TOKEN = 'typed-token-' + 't'.repeat(24);
const NOT_ENABLED = 'Amazon Bedrock refused the request for claude-opus-5-5: check the model id and that the model is enabled in eu-central-1';

const NOTE = 'The credentials are saved sealed and never shown again. Leave the three fields empty to keep the saved ones; a session token alone replaces only the token. Temporary credentials expire, so give the keys of an IAM user.';
const PRICE_NOTE = 'Prices come from your AWS price list and are entered by you. Leave the prices empty to charge the model like the dearest known one; cache prices are optional and default to the Anthropic multipliers of the input price.';
const HEADING = 'Models: Skopax name, Bedrock model id, prices in USD per million tokens (input, output, cache read, cache write)';
const LABELS = ['Model 1 Bedrock id', 'Model 1 cache read price, USD per million tokens', 'Model 1 cache write price, USD per million tokens'];

const at = iso(30);
const one = () => bedrock('eu', {lastTest: Object.assign(bedrockLast(), {at})});
const two = () => bedrock('west', {credentials: {set: true, token: true}, region: 'us-west-2', company: 'Amazon Bedrock (us-west-2)', models: []});
const three = () => [one(), two(), bedrock('bare', {credentials: {set: false, token: false}})];

const card = (doc, name) => doc.querySelector('#ai .brk-card[data-bedrock="' + name + '"]');
const addForm = (doc) => doc.querySelector('#ai .brk-add .brk-card');
const q = (c, s) => c.querySelector(s);
const models = (c) => [...c.querySelectorAll('.brk-model')].map((m) => ['.brk-m-name', '.brk-m-bid', '.brk-m-in', '.brk-m-out', '.brk-m-cr', '.brk-m-cw'].map((s) => q(m, s).value));
const puts = (calls) => calls.filter((c) => c[0] === 'PUT' && c[1].indexOf('/api/admin/ai-bedrock/') === 0).map((c) => [c[1], c[2]]);

async function aBedrockCardShowsItsFields() {
  //given
  const {dom, w, doc, errors} = await boot(TEMPLATE, {bedrock: three()});
  const bare = await boot(TEMPLATE);

  //when
  const eu = card(doc, 'eu'), west = card(doc, 'west'), none = card(doc, 'bare');
  const controls = [...doc.querySelectorAll('#ai .brk input, #ai .brk button, #ai .brk summary')];

  //then
  assert.deepStrictEqual([...doc.querySelectorAll('#ai .brk-card[data-bedrock]')].map((c) => c.dataset.bedrock), ['eu', 'west', 'bare']);
  assert.strictEqual(doc.querySelectorAll('#ai .ai-providers > li').length, 2, 'the Anthropic and OpenAI key cards stay as they are');
  assert.ok(doc.querySelector('#ai .ai-providers').compareDocumentPosition(eu) & 4, 'the Bedrock cards follow them');
  assert.strictEqual(doc.querySelectorAll('#ai .aic-card[data-conn], #ai .aiv-card[data-vertex]').length, 0, 'and are neither compatible nor Vertex connections');
  assert.strictEqual(q(eu, 'h3').textContent, 'eu');
  assert.strictEqual(eu.getAttribute('aria-labelledby'), q(eu, 'h3').id);
  assert.strictEqual(q(eu, '.brk-region').value, 'eu-central-1');
  assert.strictEqual(q(west, '.brk-region').value, 'us-west-2');
  assert.deepStrictEqual([eu, west, none].map((c) => q(c, '.brk-credtag').textContent), ['credentials set', 'credentials and token set', 'no credentials']);
  assert.deepStrictEqual([eu, west, none].map((c) => q(c, '.brk-co-v') ? q(c, '.brk-co-v').textContent : ''), ['Amazon Bedrock (eu-central-1)', 'Amazon Bedrock (us-west-2)', 'Amazon Bedrock (eu-central-1)']);
  assert.deepStrictEqual([...eu.querySelectorAll('.ai-field > label')].map((l) => l.textContent), ['Region', 'New access key ID', 'New secret access key', 'New session token (optional)']);
  assert.deepStrictEqual([...none.querySelectorAll('.ai-field > label')].map((l) => l.textContent), ['Region', 'Access key ID', 'Secret access key', 'Session token (optional)']);
  assert.deepStrictEqual(models(eu), [['claude-opus-5-5', 'eu.anthropic.claude-opus-5-5-v1:0', '5', '25', '', '']]);
  assert.deepStrictEqual(models(west), [['', '', '', '', '', '']], 'a connection with no model shows one empty row');
  assert.deepStrictEqual([...eu.querySelectorAll('.brk-m-ref')].map((r) => r.textContent), ['eu/claude-opus-5-5'], 'with the reference a use picks: the connection name and the model');
  assert.ok(/entered by you/.test(q(eu, '.brk-price-note').textContent) && /sealed and never shown again/.test(q(eu, '.brk-note').textContent));
  assert.strictEqual(q(eu, '.aic-last-v').textContent, '\u2713 Answers, uses tools \u00b7 ' + w.dayhm(at));
  assert.strictEqual(q(west, '.aic-last-v').textContent, 'Not tested yet');
  assert.deepStrictEqual([...q(eu, '.aiv-res').children].map((li) => li.textContent), ['claude-opus-5-5 \u2713 Answers, uses tools']);
  assert.ok(q(eu, '.brk-save') && q(eu, '.brk-test') && q(eu, '.brk-del'));
  assert.strictEqual(doc.querySelector('#ai .brk-add summary').textContent, 'Add Amazon Bedrock connection');
  assert.deepStrictEqual(controls.filter((c) => !nameOf(doc, c)).map((c) => c.outerHTML.slice(0, 80)), [], 'every Bedrock control has a name');
  assert.deepStrictEqual([...q(eu, '.brk-model').querySelectorAll('input')].map((i) => i.getAttribute('aria-label')), ['Model 1 name', 'Model 1 Bedrock id', 'Model 1 input price, USD per million tokens',
    'Model 1 output price, USD per million tokens', 'Model 1 cache read price, USD per million tokens', 'Model 1 cache write price, USD per million tokens']);
  assert.strictEqual(bare.doc.querySelectorAll('#ai .brk, #ai .brk-card').length, 0, 'a server without Bedrock gets no Bedrock section');
  assert.deepStrictEqual(errors.concat(bare.errors), []);
  dom.window.close();
  bare.dom.window.close();
  return 'each Bedrock connection has a card with region, the three credential fields, models with Bedrock ids and the four prices, notes, last test and actions, after the key cards';
}

async function addingAConnectionSendsOnlyTypedValues() {
  //given
  const {dom, w, doc, errors, calls} = await boot(TEMPLATE, {bedrock: three()});

  //when
  doc.querySelector('#ai .brk-add summary').click();
  q(addForm(doc), '.brk-save').click();
  await wait(40);
  const empty = q(addForm(doc), '.brk-msg').textContent;
  typeIn(w, q(addForm(doc), '.brk-n'), 'EU');
  q(addForm(doc), '.brk-save').click();
  await wait(40);
  const taken = q(addForm(doc), '.brk-msg').textContent;
  typeIn(w, q(addForm(doc), '.brk-n'), 'fresh');
  q(addForm(doc), '.brk-save').click();
  await wait(40);
  const noRegion = q(addForm(doc), '.brk-msg').textContent;
  typeIn(w, q(addForm(doc), '.brk-region'), ' ap-southeast-2 ');
  q(addForm(doc), '.brk-save').click();
  await wait(40);
  const noKeys = q(addForm(doc), '.brk-msg').textContent;
  typeIn(w, q(addForm(doc), '.brk-id-in'), ' ' + KEY_ID + ' ');
  typeIn(w, q(addForm(doc), '.brk-secret-in'), SECRET);
  typeIn(w, q(addForm(doc), '.brk-token-in'), TOKEN);
  typeIn(w, q(addForm(doc), '.brk-m-name'), 'claude-sonnet-5-5');
  typeIn(w, q(addForm(doc), '.brk-m-bid'), ' eu.anthropic.claude-sonnet-5-5-v1:0 ');
  typeIn(w, q(addForm(doc), '.brk-m-in'), '3');
  typeIn(w, q(addForm(doc), '.brk-m-out'), '15');
  typeIn(w, q(addForm(doc), '.brk-m-cw'), '3.75');
  q(addForm(doc), '.brk-save').click();
  await wait(150);
  const added = card(doc, 'fresh');
  const said = [added && q(added, '.brk-msg').textContent, doc.activeElement === (added && q(added, '.brk-save')), q(addForm(doc), '.brk-n').value];
  const eu = card(doc, 'eu');
  typeIn(w, q(eu, '.brk-region'), 'eu-west-1');
  q(eu, '.brk-save').click();
  await wait(150);
  const kept = [card(doc, 'eu') !== eu, q(card(doc, 'eu'), '.brk-msg').textContent];
  typeIn(w, q(card(doc, 'west'), '.brk-token-in'), TOKEN);
  q(card(doc, 'west'), '.brk-save').click();
  await wait(150);

  //then
  const sent = puts(calls);
  assert.strictEqual(empty, 'Enter a name');
  assert.strictEqual(taken, 'That name is already used by another connection: pick another one');
  assert.strictEqual(noRegion, 'Enter a region such as eu-central-1');
  assert.strictEqual(noKeys, 'Enter the access key ID and the secret access key', 'a new connection needs the key pair before anything is sent');
  assert.deepStrictEqual(sent[0], ['/api/admin/ai-bedrock/fresh', {region: 'ap-southeast-2', credentials: {keyId: KEY_ID, secret: SECRET, token: TOKEN},
    models: [{id: 'claude-sonnet-5-5', bedrockId: 'eu.anthropic.claude-sonnet-5-5-v1:0', input: 3, output: 15, cacheWrite: 3.75}]}], 'a new connection sends what was typed and no price that was left empty');
  assert.deepStrictEqual(sent[1], ['/api/admin/ai-bedrock/eu', {region: 'eu-west-1', models: [{id: 'claude-opus-5-5', bedrockId: 'eu.anthropic.claude-opus-5-5-v1:0', input: 5, output: 25}]}],
    'saving a card without typed credentials sends none, so the saved ones are kept');
  assert.deepStrictEqual(sent[2], ['/api/admin/ai-bedrock/west', {region: 'us-west-2', credentials: {token: TOKEN}, models: []}], 'a token typed alone is sent alone');
  assert.strictEqual(sent.length, 3);
  assert.deepStrictEqual(said, ['Saved', true, ''], 'the new connection gets its card with Saved and the focus on its Save, and the Add form starts empty again');
  assert.deepStrictEqual(kept, [true, 'Saved']);
  assert.ok(['.brk-id-in', '.brk-secret-in', '.brk-token-in'].every((s) => q(card(doc, 'fresh'), s).value === ''), 'the credential fields are empty again');
  assert.ok(doc.body.innerHTML.indexOf('typed-secret') < 0 && doc.body.innerHTML.indexOf('typed-token') < 0 && doc.body.innerHTML.indexOf(KEY_ID) < 0, 'and the typed credentials are kept nowhere in the page');
  assert.deepStrictEqual(errors, []);
  dom.window.close();
  return 'Save sends the region, only the typed credentials and the models with only the typed prices; a missing name, region or key pair and a name in use are refused before sending';
}

async function aRefusedSaveShowsTheDetailAndClearsTheCredentials() {
  //given
  const {dom, w, doc, errors, srv} = await boot(TEMPLATE, {bedrock: three()});
  const eu = card(doc, 'eu');
  srv.refuse = 'Give the access key ID and the secret access key of an IAM user';

  //when
  typeIn(w, q(eu, '.brk-region'), 'us-east-1');
  typeIn(w, q(eu, '.brk-id-in'), KEY_ID);
  typeIn(w, q(eu, '.brk-secret-in'), SECRET);
  q(eu, '.brk-save').click();
  await wait(120);
  const now = card(doc, 'eu');

  //then
  assert.strictEqual(now, eu, 'the card is not drawn again');
  assert.strictEqual(q(now, '.brk-msg').textContent, srv.refuse);
  assert.ok(q(now, '.brk-msg').classList.contains('bad'));
  assert.strictEqual(q(now, '.brk-region').value, 'us-east-1', 'the typed value stays for fixing');
  assert.deepStrictEqual(['.brk-id-in', '.brk-secret-in', '.brk-token-in'].map((s) => q(now, s).value), ['', '', ''], 'but the typed credentials are cleared from the fields');
  assert.ok(!q(now, '.brk-save').disabled, 'Save can be tried again');
  assert.deepStrictEqual(errors, []);
  dom.window.close();
  return 'a refused save shows the server detail on its card, keeps the region and clears the credentials';
}

async function testShowsThePlainResult() {
  //given
  const {dom, w, doc, errors, calls, srv} = await boot(TEMPLATE, {bedrock: three()});
  let release;
  srv.bhold = new Promise((r) => { release = r; });
  const eu = card(doc, 'eu');
  const msg = () => q(card(doc, 'eu'), '.brk-msg');

  //when
  q(eu, '.brk-test').click();
  await wait(10);
  const during = [q(eu, '.brk-test').disabled, msg().textContent];
  q(eu, '.brk-test').click();
  srv.bhold = null;
  release();
  await wait(80);
  const passed = [msg().textContent, msg().classList.contains('bad')];
  srv.btest = bedrockTest({ok: false, summary: NOT_ENABLED, models: [{id: 'claude-opus-5-5', ok: false, summary: NOT_ENABLED}, {id: 'claude-haiku-5-5', ok: true, summary: 'Answers, uses tools'}], ms: 812});
  srv.blast = Object.assign(bedrockLast(srv.btest), {at: iso(0)});
  q(card(doc, 'eu'), '.brk-test').click();
  await wait(80);
  const failed = [msg().textContent, msg().classList.contains('bad'), q(card(doc, 'eu'), '.aic-last-v').textContent, [...q(card(doc, 'eu'), '.aiv-res').children].map((li) => [li.textContent, li.className])];
  srv.btest = bedrockTest({tools: false, summary: 'Answers', ms: 200});
  q(card(doc, 'eu'), '.brk-test').click();
  await wait(80);
  const noTool = [msg().textContent, msg().classList.contains('bad')];

  //then
  const tests = calls.filter((c) => c[1] === '/api/admin/ai-bedrock/eu/test');
  assert.deepStrictEqual(during, [true, 'Testing\u2026'], 'the button waits while the test runs');
  assert.strictEqual(tests.length, 3, 'a click while a test runs sends nothing');
  assert.deepStrictEqual([tests[0][0], tests[0][2]], ['POST', {region: 'eu-central-1', models: [{id: 'claude-opus-5-5', bedrockId: 'eu.anthropic.claude-opus-5-5-v1:0', input: 5, output: 25}]}], 'the test sends the values on the card');
  assert.deepStrictEqual(passed, ['\u2713 Answers, uses tools \u00b7 300 ms', false]);
  assert.deepStrictEqual(failed.slice(0, 2), [NOT_ENABLED + ' \u00b7 812 ms', true], 'a failed check reads in plain words, with no check mark');
  assert.strictEqual(failed[2], NOT_ENABLED + ' \u00b7 ' + w.dayhm(srv.blast.at), 'and the Last test line follows');
  assert.deepStrictEqual(failed[3], [['claude-opus-5-5 ' + NOT_ENABLED, 'aiv-res-m bad'], ['claude-haiku-5-5 \u2713 Answers, uses tools', 'aiv-res-m ok']], 'each model has its own result on the card');
  assert.deepStrictEqual(noTool, ['Answers \u00b7 200 ms \u00b7 Not fit for investigations: the model did not call the tool', true]);
  assert.deepStrictEqual(errors, []);
  dom.window.close();
  return 'Test connection sends the card values, waits while it runs, shows the plain result with the time and refreshes the Last test line';
}

async function deleteAsksFirstWithTheHeldWording() {
  //given
  const {dom, w, doc, errors, calls} = await boot(TEMPLATE, {bedrock: three()});
  const del = () => q(card(doc, 'eu'), '.brk-del');

  //when
  typeIn(w, q(card(doc, 'west'), '.brk-region'), 'us-east-2');
  del().click();
  await wait(20);
  const asked = [doc.getElementById('cf-wrap').hidden, doc.getElementById('cf-title').textContent, doc.getElementById('cf-yes').textContent, doc.getElementById('cf-text').textContent];
  doc.getElementById('cf-no').click();
  await wait(20);
  const back = doc.activeElement === del();
  const kept = calls.filter((c) => c[0] === 'DELETE').length;
  del().click();
  await wait(20);
  doc.getElementById('cf-yes').click();
  await wait(150);

  //then
  assert.deepStrictEqual(asked.slice(0, 3), [false, 'Delete this Amazon Bedrock connection?', 'Delete connection']);
  assert.ok(asked[3].indexOf('A use set to one of its models is held until another model is picked.') >= 0);
  assert.strictEqual(kept, 0, 'Cancel sends nothing');
  assert.ok(back, 'and the focus goes back to Delete');
  assert.deepStrictEqual(calls.filter((c) => c[0] === 'DELETE').map((c) => c[1]), ['/api/admin/ai-bedrock/eu']);
  assert.ok(!card(doc, 'eu') && card(doc, 'west'), 'the card is gone');
  assert.strictEqual(q(card(doc, 'west'), '.brk-region').value, 'us-east-2', 'the other cards keep what was typed');
  assert.deepStrictEqual(errors, []);
  dom.window.close();
  return 'Delete asks in the confirm dialog with the held wording, Cancel keeps the connection, and confirming sends DELETE and removes only that card';
}

async function savedCredentialsAreNeverShown() {
  //given
  const leaky = bedrock('eu', {credentials: {set: true, token: true, keyId: MARKER, secret: MARKER}, keyId: MARKER, secret: MARKER, token: MARKER});
  const {dom, w, doc, errors} = await boot(TEMPLATE, {bedrock: [leaky]});
  const fields = () => [q(card(doc, 'eu'), '.brk-id-in'), q(card(doc, 'eu'), '.brk-secret-in'), q(card(doc, 'eu'), '.brk-token-in'), q(addForm(doc), '.brk-id-in'), q(addForm(doc), '.brk-secret-in'), q(addForm(doc), '.brk-token-in')];
  const leaked = () => [...doc.querySelectorAll('input, textarea')].some((i) => i.value.indexOf(MARKER) >= 0) || doc.body.innerHTML.indexOf(MARKER) >= 0;

  //then
  assert.ok(fields().every((i) => i.value === ''), 'every credential field is empty');
  assert.ok(!leaked(), 'nothing from a response reaches the page');
  fields().forEach((i) => {
    assert.deepStrictEqual([i.type, i.getAttribute('autocomplete'), i.getAttribute('spellcheck'), i.getAttribute('autocapitalize'), i.getAttribute('autocorrect')], ['password', 'new-password', 'false', 'off', 'off']);
    assert.deepStrictEqual(['data-1p-ignore', 'data-lpignore', 'data-bwignore', 'data-form-type'].map((a) => i.getAttribute(a)), ['', 'true', '', 'other']);
    assert.deepStrictEqual(masks(doc, i), [{onScreen: true, value: 'disc'}], 'one page rule masks it');
    assert.strictEqual(inlineMask(i), null);
  });

  //when
  typeIn(w, fields()[0], KEY_ID);
  typeIn(w, fields()[1], SECRET);
  q(card(doc, 'eu'), '.brk-save').click();
  await wait(150);

  //then
  assert.ok(q(card(doc, 'eu'), '.brk-id-in').value === '' && !leaked() && doc.body.innerHTML.indexOf('typed-secret') < 0, 'after Save neither a saved nor the typed secret is in the page');
  assert.deepStrictEqual(errors, []);
  dom.window.close();
  return 'saved credentials are never written into the page; the three fields are empty masked fields with the password-manager opt-outs';
}

async function bedrockModelsAppearInWhoDoesWhat() {
  //given
  const ref = 'eu/claude-opus-5-5';
  const groups = Object.assign({}, GROUPS, {bedrock: [ref]});
  const items = settings().map((i) => i.key === 'investigate.slack-model' ? Object.assign({}, i, {value: ref, choices: MODELS.concat([ref]), choiceGroups: groups}) : i);
  const rows = [{use: 'slack', label: 'Slack answers', setting: 'investigate.slack-model', model: ref, provider: 'bedrock:eu', company: 'Amazon Bedrock (eu-central-1)', price: {input: 5, output: 25}, avgCost7d: null, problem: null, fit: 'ok', advisor: null}];
  const {dom, doc, errors} = await boot(TEMPLATE, {hash: '#t=settings/ai-models', bedrock: three(), items, rows});

  //when
  const row = doc.querySelector('#ai-rows .aiu-row[data-use="slack"]');

  //then
  assert.strictEqual(row.querySelector('.aiu-prov').textContent, 'Amazon Bedrock', 'the row names its provider');
  assert.ok(row.querySelector('.aiu-co').textContent.indexOf('Amazon Bedrock (eu-central-1)') >= 0, 'and the company its data goes to');
  assert.deepStrictEqual(errors, []);
  dom.window.close();
  return 'a use on a Bedrock model is tagged Amazon Bedrock with the company the data goes to';
}

async function theSectionHandlesAFailedRead() {
  //given
  const down = await boot(TEMPLATE, {bedrock: three(), bedrockFail: 500});
  const gone = await boot(TEMPLATE, {bedrockFail: 404});

  //then
  assert.strictEqual(down.doc.querySelector('#ai .brk-failed').textContent, 'The Amazon Bedrock connections did not load; open the tab again.');
  assert.strictEqual(down.doc.querySelectorAll('#ai .brk-card').length, 0);
  assert.strictEqual(gone.doc.querySelectorAll('#ai .brk-failed, #ai .brk-card').length, 0, 'a server without the route says nothing');
  assert.deepStrictEqual(down.errors.concat(gone.errors), []);
  [down, gone].forEach((b) => b.dom.window.close());
  return 'a failed read says so and a server without the route shows nothing';
}

async function theCardIsTranslated() {
  //given
  const want = {
    de: ['Amazon-Bedrock-Verbindung hinzuf\u00fcgen', 'Region', 'Neue Zugriffsschl\u00fcssel-ID', 'Neuer geheimer Zugriffsschl\u00fcssel', 'Neues Sitzungstoken (optional)'],
    es: ['A\u00f1adir conexi\u00f3n de Amazon Bedrock', 'Regi\u00f3n', 'Nuevo ID de clave de acceso', 'Nueva clave de acceso secreta', 'Nuevo token de sesi\u00f3n (opcional)'],
    fr: ['Ajouter une connexion Amazon Bedrock', 'R\u00e9gion', 'Nouvel ID de cl\u00e9 d\u2019acc\u00e8s', 'Nouvelle cl\u00e9 d\u2019acc\u00e8s secr\u00e8te', 'Nouveau jeton de session (facultatif)'],
    tr: ['Amazon Bedrock ba\u011flant\u0131s\u0131 ekle', 'B\u00f6lge', 'Yeni eri\u015fim anahtar\u0131 kimli\u011fi', 'Yeni gizli eri\u015fim anahtar\u0131', 'Yeni oturum belirteci (iste\u011fe ba\u011fl\u0131)']
  };

  //when / then
  for (const lang of Object.keys(want)) {
    const {dom, doc, errors} = await boot(TEMPLATE, {lang, bedrock: three()});
    const eu = card(doc, 'eu');
    assert.strictEqual(doc.querySelector('#ai .brk-add summary').textContent, want[lang][0], lang + ' summary');
    assert.deepStrictEqual([...eu.querySelectorAll('.ai-field > label')].map((l) => l.textContent), want[lang].slice(1), lang + ' labels');
    [[q(eu, '.brk-test'), 'Test connection'], [q(eu, '.brk-save'), 'Save'], [q(eu, '.brk-del'), 'Delete'], [q(eu, '.brk-note'), NOTE], [q(eu, '.brk-price-note'), PRICE_NOTE], [q(eu, '.brk-mh'), HEADING],
      [q(eu, '.brk-credtag'), 'credentials set'], [q(card(doc, 'bare'), '.brk-credtag'), 'no credentials'], [q(card(doc, 'west'), '.brk-credtag'), 'credentials and token set']]
      .forEach(([node, english]) => assert.notStrictEqual(node.textContent, english, lang + ' ' + english));
    ['.brk-m-bid', '.brk-m-cr', '.brk-m-cw'].forEach((sel, n) => assert.notStrictEqual(q(eu, sel).getAttribute('aria-label'), LABELS[n], lang + ' ' + sel));
    assert.deepStrictEqual(errors, []);
    dom.window.close();
  }
  return 'the Bedrock card, its notes, labels, tags and Add summary are translated into de, es, fr and tr';
}

async function aServerRefusalIsShownInTheChosenLanguage() {
  //given
  const {dom, w, doc, errors, srv} = await boot(TEMPLATE, {lang: 'de', bedrock: three()});
  srv.refuse = 'Give an AWS region such as us-east-1 or eu-central-1.';
  const eu = card(doc, 'eu');

  //when
  typeIn(w, q(eu, '.brk-region'), 'moon');
  q(eu, '.brk-save').click();
  await wait(150);

  //then
  assert.ok(q(card(doc, 'eu'), '.brk-msg').textContent.indexOf('AWS-Region') >= 0, 'the refusal reads in German: ' + q(card(doc, 'eu'), '.brk-msg').textContent);
  assert.notStrictEqual(q(card(doc, 'eu'), '.brk-msg').textContent, srv.refuse);
  assert.deepStrictEqual(errors, []);
  dom.window.close();
  return 'a server refusal without placeholders reads in the chosen language';
}

(async () => {
  console.log('PASS ' + await aBedrockCardShowsItsFields());
  console.log('PASS ' + await addingAConnectionSendsOnlyTypedValues());
  console.log('PASS ' + await aRefusedSaveShowsTheDetailAndClearsTheCredentials());
  console.log('PASS ' + await testShowsThePlainResult());
  console.log('PASS ' + await deleteAsksFirstWithTheHeldWording());
  console.log('PASS ' + await savedCredentialsAreNeverShown());
  console.log('PASS ' + await bedrockModelsAppearInWhoDoesWhat());
  console.log('PASS ' + await theSectionHandlesAFailedRead());
  console.log('PASS ' + await theCardIsTranslated());
  console.log('PASS ' + await aServerRefusalIsShownInTheChosenLanguage());
})().catch((e) => { console.error('FAIL', e.message); console.error(e); process.exit(1); });
