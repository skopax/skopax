const guard = require('./skopax-guard-lib');
const kit = require('./skopax-guard-kit');
const assert = require('assert');

const TEMPLATE = process.argv[2];
const CHAT_INTRO = 'Chat with Skopax about prod, a card or what an investigation found. Your chats are private until you share one.';
const BOARD = {name: 'board', hash: '#t=anoms'};

async function aPlantedEnglishSentenceInTheVisibleUiIsCaught() {
  //given
  guard.setTemplate(TEMPLATE);
  const {pack, raw} = kit.packOf('de');
  const page = await guard.boot({lang: 'de', pack, role: 'admin', hash: '#t=anoms'});
  const vocab = guard.vocabulary(raw);
  const clean = guard.english(guard.harvest(page.w), new Set(), vocab);

  //when
  const p = page.doc.createElement('p');
  p.textContent = 'Nothing to see here yet, add your first check';
  page.doc.body.appendChild(p);
  const attr = page.doc.createElement('button');
  attr.setAttribute('title', 'Click to remove this card for good');
  page.doc.body.appendChild(attr);
  const planted = guard.english(guard.harvest(page.w), new Set(), vocab);
  page.close();

  //then
  assert.deepStrictEqual(clean, [], 'the unplanted Board is clean');
  assert.ok(planted.some(([t]) => t.startsWith('Nothing to see here')), 'a planted text is reported');
  assert.ok(planted.some(([t]) => t.startsWith('Click to remove')), 'a planted tooltip is reported');
  console.log('PASS a planted English sentence or tooltip fails the guard');
}

async function aTranslationDroppedFromThePackIsCaught() {
  //given
  guard.setTemplate(TEMPLATE);
  const real = kit.packOf('de');
  const dropped = JSON.parse(JSON.stringify(real.raw));
  delete dropped.page[CHAT_INTRO];
  const pack = Object.assign({}, real.pack);
  delete pack[CHAT_INTRO];

  //when
  const whole = await guard.scanPage('de', {name: 'chat', hash: '#t=chat'}, {pack, raw: real.raw});
  const kept = await guard.scanPage('de', {name: 'chat', hash: '#t=chat'}, real);
  const lost = guard.english(whole.found, whole.base, guard.vocabulary(dropped));
  const fine = guard.english(kept.found, kept.base, guard.vocabulary(real.raw));

  //then
  assert.deepStrictEqual(fine, [], 'with the full pack the Chat page is clean');
  assert.ok(lost.some(([t]) => t.startsWith('Chat with Skopax about prod')), 'without its key the Chat intro is reported');
  console.log('PASS dropping one key from the pack makes the Chat page fail');
}

async function genericUiWordsAreNeverExemptedBySampleData() {
  //given
  const {raw} = kit.packOf('de');
  const vocab = guard.vocabulary(raw);
  const texts = ['Search service', 'Deploy cache', 'Main index', 'Payment lines'];

  //when
  const caught = guard.english(texts, new Set(texts), vocab).map(([t]) => t);
  const sample = guard.english(['checkout-service / payment timeout', 'cloudflare', 'log|checkout-service|ERROR|payment timeout'], new Set(), vocab);

  //then
  assert.deepStrictEqual(caught, texts, 'an untranslated Search service or Deploy cache is reported');
  assert.deepStrictEqual(sample, [], 'only the exact sample entities pass');
  console.log('PASS words like search, service, deploy and cache are not exempt, only the exact sample entities are');
}

async function aNewEnglishWordTheAllowListDoesNotKnowIsCaught() {
  //given
  const {raw} = kit.packOf('tr');
  const vocab = guard.vocabulary(raw);

  //when
  const caught = guard.english(['Frobnicate the widget'], new Set(['Frobnicate the widget']), vocab);
  const allowed = guard.english(['Prometheus 12 ms'], new Set(['Prometheus 12 ms']), vocab);

  //then
  assert.strictEqual(caught.length, 1);
  assert.deepStrictEqual(allowed, [], 'brand names and units are allowed');
  console.log('PASS the allow-list is small and only brand names, units, ids and sample data pass');
}

(async () => {
  await aPlantedEnglishSentenceInTheVisibleUiIsCaught();
  await aTranslationDroppedFromThePackIsCaught();
  await genericUiWordsAreNeverExemptedBySampleData();
  await aNewEnglishWordTheAllowListDoesNotKnowIsCaught();
  process.exit(0);
})().catch((e) => { console.log('FAIL ' + (e && e.stack || e)); process.exit(1); });
