// Run offline with the pinned DSH runtime at /runtime, the bridge mounted at
// /bridge, and the fixture and config in dsh-fixtures mounted as
// /runtime/fat-fixture.mjs and /runtime/fat-config.json.
import {start} from '/bridge/server.mjs';
import {createConnection} from 'node:net';
import {DatabaseSync} from 'node:sqlite';
import assert from 'node:assert/strict';
const socket='/fat/run/chat.sock';
const binding='f'.repeat(64);
const groupRow=(id,text,role='user')=>({id,speaker:'群友',role,text});
function ask(text, {id,rows=[], compact=true, followup=false, reference, media=false}={}){
  const recent=followup?[{role:'tool',content:'工具结果'}]:[{role:'user',content:'LEGACY_HEAVY '+text}];
  const qqCompact={...(media ? {} : {question:{text,speaker:'当前发言人',reference}}),history:rows,
    message:id,memory:['可用的固定记忆'],followup};
  const payload={binding,system:['ROLE_FAT'],history:recent,recent,images:[],tools:[],event:'offline',
    ...(compact?{qqCompact,qqDirect:{text}}:{})};
  return new Promise((resolve,reject)=>{
    const conn=createConnection(socket), parts=[];
    conn.on('connect',()=>conn.write(JSON.stringify(payload)+'\n'));
    conn.on('data',c=>parts.push(c)); conn.on('error',reject);
    conn.on('end',()=>resolve(JSON.parse(Buffer.concat(parts).toString())));
  });
}
const opts={state:'/fat/state',socket,command:'/runtime/node_modules/.bin/dsh',
  args:['--profile','acp','--patch','/bridge/cordis.patch.yml','--patch','/runtime/fat-config.json'],
  publicSearch:true,deadline:30000};
let app=await start(opts);
await new Promise(resolve=>setTimeout(resolve,350));
async function get(text, options){
  const raw=await ask(text,options);
  assert(raw.ok,raw.error);
  return JSON.parse(raw.text);
}
try {
  const old=await get('原来的大型会话', {compact:false});
  assert.match(old.direct,/LEGACY_HEAVY/);
  const wanted='无限服盗贼团本前毕业装有哪些？';
  const a=await get(wanted, {id:12,rows:[groupRow(10,'第一次送出的群上下文')]});
  assert.equal(a.direct,wanted);
  assert.match(a.context,/FAT_SOURCE_EXACT/);
  assert.match(a.context,/第一次送出的群上下文/);
  assert.doesNotMatch(JSON.stringify(a),/LEGACY_HEAVY/);
  const b=await get('哈哈有意思', {id:15,rows:[groupRow(10,'第一次送出的群上下文'),groupRow(13,'鲸鱼旧回复','bot'),groupRow(14,'新增发言')],reference:'引用原文'});
  assert.equal(b.direct,'哈哈有意思');
  assert.match(b.context,/新增发言/);
  assert.match(b.context,/引用原文/);
  assert.doesNotMatch(b.context,/第一次送出的群上下文|鲸鱼旧回复|FAT_SOURCE_EXACT/);
  const db=new DatabaseSync('/fat/state/bindings.sqlite3',{readOnly:true});
  assert.equal(db.prepare('SELECT count(*) n FROM bindings').get().n,2);
  assert.equal(db.prepare('SELECT message_id FROM qq_context').get().message_id,15);
  db.close();
  await app.close();
  app=await start(opts);
  await new Promise(resolve=>setTimeout(resolve,350));
  const c=await get('下次继续聊', {id:18,rows:[groupRow(14,'新增发言'),groupRow(17,'重启后才有的新消息')]});
  assert.match(c.context,/重启后才有的新消息/);
  assert.doesNotMatch(c.context,/新增发言/);
  const off=await get('别联网，这个版本怎么改的？', {id:19});
  assert.doesNotMatch(off.context,/FAT_SOURCE_EXACT/);
  const failed=await get('有公开的测试故障记录吗？', {id:20});
  assert.match(failed.context,/"status":"unavailable"/);
  const explicit=await get('查一下独立公开资料', {id:21});
  assert.match(explicit.context,/FAT_SOURCE_EXACT/);
  const media=await get('请看链接 https://example.org', {id:25,media:true});
  assert.equal(media.session,a.session);
  const afterMedia=await get('再聊上一条', {id:27,rows:[groupRow(23,'附件之前已看'),groupRow(26,'附件之后才说')]});
  assert.match(afterMedia.context,/附件之后才说/);
  assert.doesNotMatch(afterMedia.context,/附件之前已看/);
  const secret=await get('查一下群友小王住在上海哪个小区', {id:28});
  assert.doesNotMatch(secret.context,/FAT_SOURCE_EXACT/);
  const t0=performance.now();
  const slow=await get('语义调用迟迟没响应', {id:29});
  assert.equal(slow.direct,'语义调用迟迟没响应');
  assert.ok(performance.now()-t0<9000);
  const change=new DatabaseSync('/fat/state/bindings.sqlite3');
  change.prepare('UPDATE bindings SET s=? WHERE s=?').run('00000000-0000-4000-8000-000000000000',a.session);
  change.close();
  const tool=await get('原任务继续', {id:30,followup:true});
  assert.equal(tool.direct,'原任务继续');
  assert.match(tool.context,/工具结果/);
  assert.doesNotMatch(tool.context,/FAT_SOURCE_EXACT/);
  const afterRecovery=await get('下一轮消息', {id:32,rows:[groupRow(29,'恢复前已处理'),groupRow(31,'恢复后新消息')]});
  assert.match(afterRecovery.context,/恢复后新消息/);
  assert.doesNotMatch(afterRecovery.context,/恢复前已处理/);
  const legacy=await get('老会话依旧可续', {compact:false});
  assert.match(legacy.direct,/LEGACY_HEAVY/);
  console.log('Native ACP passes raw QQ user message separately, discovers implicit search intent, persists incremental history, and isolates the old session');
}finally{await app?.close();}
