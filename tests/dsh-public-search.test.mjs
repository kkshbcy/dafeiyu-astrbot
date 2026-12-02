import {test} from 'node:test';
import assert from 'node:assert/strict';
import {explicitPublicQuery, installSearch, promptHeader} from '../deploy/dsh-companion/public-search.mjs';
import {compactBinding, compactContext} from '../deploy/dsh-companion/qq-context.mjs';

test('compact room keeps its own session and transmits only history beyond the last checkpoint', () => {
  const history = [
    {id: 1, role: 'user', text: '上一轮已经送达'},
    {id: 2, role: 'bot', text: '原会话已经记录机器人的回复'},
    {id: 3, role: 'user', text: '新增群友发言'},
  ];
  const turn = {history, question: {text: '那后来呢', reference: '引用一直可用'}};
  assert.deepEqual(compactContext(turn, true, {message_id: 1}).history, [history[2]]);
  assert.deepEqual(compactContext(turn, false, {message_id: 100}).history, history);
  assert.equal(compactContext(turn, true, {message_id: 3}).question.reference, '引用一直可用');
  assert.notEqual(compactBinding('group'), 'group');
  assert.notEqual(compactBinding('group'), compactBinding('another'));
});

test('only affirmative explicit search requests produce standalone public queries', () => {
  assert.equal(explicitPublicQuery('查一下无限服盗贼的毕业装备，限定拍卖和五人本'),
    '无限服盗贼的毕业装备，限定拍卖和五人本');
  assert.equal(explicitPublicQuery('能不能帮我搜一下这周发售的游戏'), '这周发售的游戏');
  for (const text of ['为什么你没去搜索', '不用联网，查一下柯南', '查一下他的住址',
    '查一下我的预约', '查一下群里公告', '查一下 @小明 的地址',
    '搜索 https://example.org/detail', '查一下上次我们聊的那个', '看看这张图']) {
    assert.equal(explicitPublicQuery(text), undefined, text);
  }
});

test('search runs before the model and neither reruns nor forwards conversation history', async () => {
  let handler;
  const context = {on(name, fn) { assert.equal(name, 'agent/pre-step'); handler = fn; }};
  const requests = [];
  const source = {url: 'https://example.org/gear', title: '装备表', snippet: '五人本掉落'};
  installSearch(context, {async search(request) {
    requests.push(request);
    return {sources: [source]};
  }});
  const envelope = {instructions: ['ROLE'], conversation: [{content: '另一条群历史'}],
    publicQuery: '盗贼毕业装备 五人本 拍卖'};
  const block = {type: 'text', text: promptHeader + '\n' + JSON.stringify(envelope)};
  const original = {kind: 'enter', messages: [{source: {kind: 'user'}, content: [block]}]};
  const payload = {signal: new AbortController().signal};
  const prepared = await handler(payload, async () => original);
  const injected = JSON.parse(prepared.messages[0].content[0].text.split('\n').at(-1));
  assert.deepEqual(injected.publicSearchResult, {status: 'ok', sources: [source]});
  assert.deepEqual(injected.conversation, envelope.conversation);
  assert.equal(injected.publicQuery, undefined);
  assert.strictEqual(await handler(payload, async () => prepared), prepared);
  assert.deepEqual(requests, [{query: envelope.publicQuery, maxResults: 5}]);
});

test('a search failure is visible in the same turn and leaves generation available', async () => {
  let handler;
  installSearch({on(_name, fn) { handler = fn; }}, {async search() { throw Error('internal'); }});
  const original = {kind: 'enter', messages: [{source: {kind: 'user'}, content: [
    {type: 'text', text: promptHeader + '\n' + JSON.stringify({instructions: [], publicQuery: '公开主题'})},
  ]}]};
  const step = await handler({signal: new AbortController().signal}, async () => original);
  assert.equal(step.kind, 'enter');
  const output = step.messages[0].content[0].text;
  assert.match(output, /"publicSearchResult":\{"status":"unavailable"\}/);
  assert.doesNotMatch(output, /internal/);
});
