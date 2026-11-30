import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createConnection } from 'node:net';
import { mkdtemp, readFile, rm, stat, unlink, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { DatabaseSync } from 'node:sqlite';
import { createHash } from 'node:crypto';
import { start } from '../deploy/dsh-companion/server.mjs';
import { updateSelfieConversation, updateShareConversation } from '../deploy/dsh-companion/share-conversation.mjs';
import { updateAnswerPersona, updatePrivateAnswerStyle } from '../deploy/dsh-companion/answer-depth.mjs';

test('answer depth follows the question across private config layouts and preserves personal boundaries', () => {
  const role = '鲸鱼娘\n- **重度爱操心但尊重边界**：问几点先报时间，聊正事先把关键条件讲清，对方想听再展开。对方想讲讲时先听。\n其它段落';
  const updated = updateAnswerPersona(role);
  assert.match(updated, /理由/);
  assert.ok(updated.endsWith('对方想讲讲时先听。\n其它段落'));
  assert.equal(updateAnswerPersona(updated), updated);
  assert.throws(() => updateAnswerPersona('另一张角色卡'));
  for (const config of [
    {reply_style_prompt:'旧设置', other:7},
    {basic_config:{reply_style_prompt:'旧设置', keep:4}, other:7},
    {basic_config:{reply_style_prompt:'旧设置', keep:4}, reply_style_prompt:'旧设置', other:7},
  ]) {
    const changed = updatePrivateAnswerStyle(config);
    const style = changed.reply_style_prompt ?? changed.basic_config.reply_style_prompt;
    assert.match(style, /为什么/);
    assert.doesNotMatch(style, /至多三句|1~2/);
    assert.equal(changed.other, 7);
    assert.deepEqual(Object.keys(changed), Object.keys(config));
    if (changed.basic_config) assert.equal(changed.basic_config.keep, 4);
    if (changed.basic_config && changed.reply_style_prompt) assert.equal(changed.basic_config.reply_style_prompt, style);
    assert.deepEqual(updatePrivateAnswerStyle(changed), changed);
  }
  assert.throws(() => updatePrivateAnswerStyle({other:7}));
});

test('sharing edits preserve the rest of the selected card and are repeatable', () => {
  const card = ['鲸鱼娘', '- **说自己的看法**：旧约定', '私聊与群聊', '- **一起看 B 站**：旧约定', ''].join('\r\n');
  const updated = updateShareConversation(card);
  const lines = updated.split('\r\n');
  assert.deepEqual([lines[0], lines[2], lines[4]], ['鲸鱼娘', '私聊与群聊', '']);
  assert.equal(lines.length, 5);
  assert.notEqual(updated, card);
  assert.equal(updateShareConversation(updated), updated);
  assert.throws(() => updateShareConversation(card + card));
  assert.throws(() => updateShareConversation('另一张卡'));
});

const fixture=fileURLToPath(new URL('./dsh-fixtures/acp.mjs',import.meta.url));
test('自拍意愿的更新只作用于当前角色卡的照片段落', () => {
  const card = '鲸鱼娘\r\n- **给不给看心情**：旧的照片习惯\r\n- **形象与看图**：保留本人设定\r\n';
  const updated = updateSelfieConversation(card);
  assert.match(updated, /缘由/);
  assert.match(updated, /这次想不想/);
  assert.match(updated, /仍然不想/);
  assert.deepEqual(updated.split('\r\n').filter((_, i) => i !== 1), ['鲸鱼娘', '- **形象与看图**：保留本人设定', '']);
  assert.equal(updateSelfieConversation(updated), updated);
  assert.throws(() => updateSelfieConversation('别的角色'));
  assert.throws(() => updateSelfieConversation(card + card));
});
const base={binding:'a'.repeat(64),system:['心境 A'],history:[{role:'user',content:'第一天'}],
            recent:[{role:'user',content:'接着说'}],images:[],tools:[],event:'m1'};
function ask(socket,input){
  return new Promise((resolve,reject)=>{
    const s=createConnection(socket),parts=[];
    s.on('connect',()=>s.write(JSON.stringify(input)+'\n'));s.on('data',c=>parts.push(c));
    s.on('end',()=>{try{resolve(JSON.parse(Buffer.concat(parts)))}catch(e){reject(e)}});s.on('error',reject);
  });
}
test('one official-protocol connection, isolated durable and auxiliary turns, scoped tools',async()=>{
  const dir=await mkdtemp(join(tmpdir(),'dfy-')),socket=join(dir,'s');
  const options={socket,state:dir,command:process.execPath,args:[fixture],deadline:2500};
  let app=await start(options);
  try{
    assert.equal((await stat(socket)).mode&0o777,0o600);
    const first=JSON.parse((await ask(socket,base)).text);
    assert.deepEqual(first.env.conversation,base.history);
    const answers=await Promise.all([1,2,3].map(i=>ask(socket,{...base,system:['今日心境'+i]})));
    assert(answers.every(a=>a.ok&&!a.text.includes('private reasoning')));
    answers.forEach((a,i)=>{const parsed=JSON.parse(a.text);assert.equal(parsed.sid,first.sid);
      assert.equal(parsed.env.instructions[0],'今日心境'+(i+1));assert.deepEqual(parsed.env.conversation,base.recent);});
    const group=JSON.parse((await ask(socket,{...base,binding:'b'.repeat(64)})).text);
    assert.notEqual(group.sid,first.sid);
    const aux=JSON.parse((await ask(socket,{...base,binding:null})).text);
    assert.notEqual(aux.sid,first.sid);
    const tools=[{name:'generate_image',description:'画图',parameters:{type:'object',properties:{prompt:{type:'string'}}}}];
    assert.equal((await ask(socket,{...base,binding:null,tools})).ok,false);
    const tool=await ask(socket,{...base,tools});assert.deepEqual(tool.call,{id:'tool-1',name:'generate_image',args:{prompt:'云'}});
    const fail=await ask(socket,{...base,recent:[{role:'user',content:'fail'}]});assert.equal(fail.ok,false);
    await app.close();app=await start(options);
    const reopened=JSON.parse((await ask(socket,base)).text);assert.equal(reopened.sid,first.sid);
    assert(reopened.knowsFirst);
    await app.close();await unlink(join(dir,'workspace','fixture-persistence.json'));app=await start(options);
    const rebuilt=JSON.parse((await ask(socket,base)).text);
    assert.notEqual(rebuilt.sid,first.sid);assert.deepEqual(rebuilt.env.conversation,base.history);assert(rebuilt.knowsFirst);
    const invalid=await ask(socket,{...base,binding:'/tmp/foreign'});assert.equal(invalid.ok,false);
  }finally{await app.close();await rm(dir,{recursive:true,force:true});}
});

test('fixed persona follows AstrBot edits while existing conversations and auxiliary prompts stay isolated',async()=>{
  const state=await mkdtemp(join(tmpdir(),'dfy-persona-')),socket=join(state,'s');
  const database=join(state,'astrbot.db');
  const db=new DatabaseSync(database);
  db.exec(`
    CREATE TABLE personas (persona_id TEXT PRIMARY KEY, system_prompt TEXT);
    CREATE TABLE conversations (platform_id TEXT, user_id TEXT, conversation_id TEXT, persona_id TEXT);
    CREATE TABLE preferences (scope TEXT, scope_id TEXT, key TEXT, value TEXT)
  `);
  await writeFile(join(state,'cmd_config.json'),JSON.stringify({
    agent_runner:{runner_type:'local',config:{persona:{persona_id:'whale'}}},
    platform:[{id:'qq',enable:true,type:'aiocqhttp'},{id:'wx',enable:true,type:'wechat_native'}]
  }));
  const addConversation=db.prepare('INSERT INTO conversations VALUES (?, ?, ?, ?)');
  const bindingFor=(scope,cid)=>createHash('sha256').update(`[${JSON.stringify(scope)}, ${JSON.stringify(cid)}]`).digest('hex');
  const scope='qq:GroupMessage:101',otherScope='qq:FriendMessage:102';
  addConversation.run('qq',scope,'group',null);
  addConversation.run('qq',otherScope,'other','other-persona');
  addConversation.run('wx','wx:FriendMessage:103','wechat',null);
  const chat={...base,binding:bindingFor(scope,'group')};
  const card='鲸鱼娘｜说话干脆，偶尔幽默。';
  const edited='鲸鱼娘｜说话温和，偶尔幽默。';
  const setCard=db.prepare('INSERT OR REPLACE INTO personas VALUES (?, ?)');
  setCard.run('whale',card);
  const common={socket,state,command:process.execPath,args:[fixture],deadline:2500};
  const options={...common,fixedPersona:{database,id:'whale'}};
  let app=await start(common);
  const run=async(input)=>{
    const reply=await ask(socket,input);
    assert.equal(reply.ok,true,reply.error);
    return JSON.parse(reply.text);
  };
  try{
    const old=await run({...chat,system:[card]});
    await app.close();
    app=await start(options);
    const turns=await Promise.all([1,2].map(i=>run({...chat,system:[`群规则\n\n${card}\n\n心境 ${i}`]})));
    for (const [index,turn] of turns.entries()){
      assert.equal(turn.sid,old.sid);
      assert.equal(turn.fixedCard,card);
      assert.deepEqual(turn.env.instructions,[`群规则\n\n心境 ${index+1}`]);
      assert.deepEqual(turn.env.conversation,base.recent);
      assert(turn.knowsFirst);
    }
    const aux=await run({...base,binding:null,system:[card,'只描述图片']});
    assert.equal(aux.fixedCard,null);
    assert.deepEqual(aux.env.instructions,[card,'只描述图片']);
    const unrelated=await run({...chat,binding:bindingFor(otherScope,'other'),system:[card,'其他角色']});
    assert.equal(unrelated.fixedCard,null);
    assert.deepEqual(unrelated.env.instructions,[card,'其他角色']);
    assert.notEqual(unrelated.sid,old.sid);
    const wx=await run({...chat,binding:bindingFor('wx:FriendMessage:103','wechat'),system:[card]});
    assert.equal(wx.fixedCard,null);
    const quoted=await run({...chat,system:[`引述「${card}」`,'其他背景']});
    assert.equal(quoted.fixedCard,null);
    assert.deepEqual(quoted.env.instructions,[`引述「${card}」`,'其他背景']);
    setCard.run('whale',edited);
    const next=await run({...chat,system:[edited,'新近记忆']});
    assert.equal(next.sid,old.sid);
    assert.equal(next.fixedCard,edited);
    assert.deepEqual(next.env.instructions,['新近记忆']);
    await app.close();
    app=await start(options);
    const reopened=await run({...chat,system:[edited]});
    assert.equal(reopened.sid,old.sid);
    assert.equal(reopened.fixedCard,edited);
    assert.deepEqual(reopened.env.instructions,[]);
    db.prepare('DELETE FROM personas').run();
    const fallback=await run({...chat,system:[edited,'继续聊']});
    assert.equal(fallback.sid,old.sid);
    assert.equal(fallback.fixedCard,null);
    assert.deepEqual(fallback.env.instructions,[edited,'继续聊']);
  }finally{db.close();await app.close();await rm(state,{recursive:true,force:true});}
});

test('directed QQ facts are released only after same-turn web evidence supports the answer',async()=>{
  const dir=await mkdtemp(join(tmpdir(),'dfy-research-')), socket=join(dir,'s');
  const app=await start({socket,state:dir,command:process.execPath,args:[fixture],deadline:12000});
  const route='从格罗姆高营地往西，到近海潜水找入口。';
  const question='魔兽无限服沉没之城入口在哪';
  try{
    for(const [scenario,q,expected,retries] of [
      ['retry',question,route,1],['old',question,'没查准',1],['empty',question,'没查准',1],
      ['failed',question,'没查准',1],['extra',question,'没查准',1],['fabricated',question,'没查准',1],
      ['quest',question,'没查准',1],
      ['fetch',question,route,0],['chat','你觉得这个副本好玩吗','我喜欢',0],
      ['version','新版本星潮的通行证怎么获得','在港口找领航员。',0],
      ['offline','不联网，魔兽无限服沉没之城入口在哪','没查准',0],
    ]){
      const binding=createHash('sha256').update(scenario).digest('hex');
      await writeFile(join(dir,'workspace','research-scenario'),scenario);
      const input={...base,binding,system:[scenario],qqDirect:{text:q},history:[{role:'user',content:q}],recent:[{role:'user',content:q}]};
      const result=await ask(socket,input);
      assert.equal(result.ok,true,scenario);
      assert.ok(result.text.includes(expected),scenario+': '+result.text);
      assert.ok(!/悲伤沼泽|钥匙/.test(result.text),scenario);
      const lines=(await readFile(join(dir,'workspace','research-events'),'utf8')).trim().split('\n');
      assert.equal(lines.filter(x=>x===scenario+':retry').length,retries,scenario);
    }
  }finally{await app.close();await rm(dir,{recursive:true,force:true});}
});

test('only a released reply follows the bound conversation across a bridge restart', async()=>{
  const dir=await mkdtemp(join(tmpdir(),'dfy-fact-history-')),socket=join(dir,'s');
  const options={socket,state:dir,command:process.execPath,args:[fixture],deadline:5000};
  const scenario=join(dir,'workspace','research-scenario');
  let app=await start(options);
  try{
    const first=JSON.parse((await ask(socket,base)).text);
    await writeFile(scenario,'retry');
    const facts={...base,qqDirect:{text:'无限服沉没之城入口在哪',speaker:'test-actor'}};
    const response=await ask(socket,facts), released=response.text;
    assert.match(released,/格罗姆高/);
    await writeFile(scenario,'normal');
    const unsent=JSON.parse((await ask(socket,base)).text);
    assert.ok(!JSON.stringify(unsent.env).includes(released));
    assert.equal((await ask(socket,{binding:'c'.repeat(64),ackFact:response.factReceipt})).ok,false);
    assert.equal((await ask(socket,{binding:base.binding,ackFact:response.factReceipt})).ok,true);
    await app.close();
    app=await start(options);
    await writeFile(scenario,'normal');
    const unrelated=JSON.parse((await ask(socket,{...base,binding:'c'.repeat(64)})).text);
    assert.ok(!JSON.stringify(unrelated.env).includes(released));
    const next=JSON.parse((await ask(socket,base)).text);
    assert.equal(next.sid,first.sid);
    assert.deepEqual(next.env.conversation.slice(0,2),[{role:'user',content:facts.qqDirect.text},{role:'assistant',content:released}]);
    assert.doesNotMatch(JSON.stringify(next.env),/悲伤沼泽|钥匙/);
    const again=JSON.parse((await ask(socket,base)).text);
    assert.deepEqual(again.env.conversation,base.recent);
  }finally{await app.close();await rm(dir,{recursive:true,force:true});}
});

test('quoted subjects survive two follow-ups by the same group speaker only', async()=>{
  const dir=await mkdtemp(join(tmpdir(),'dfy-fact-topic-')),socket=join(dir,'s');
  const app=await start({socket,state:dir,command:process.execPath,args:[fixture],deadline:5000});
  try{
    await writeFile(join(dir,'workspace','research-scenario'),'version');
    for(const direct of [
      {speaker:'actor-one',text:'那它怎么拿？',reference:'星潮新版通行证'},
      {speaker:'actor-one',text:'那前置呢？'}, {speaker:'actor-one',text:'那要几级？'},
      {speaker:'actor-two',text:'那前置呢？'},
    ]){
      const reply=await ask(socket,{...base,qqDirect:direct});
      assert.equal(reply.ok,true);
      assert.equal((await ask(socket,{binding:base.binding,ackFact:reply.factReceipt})).ok,true);
    }
    const inputs=(await readFile(join(dir,'workspace','research-inputs'),'utf8')).trim().split('\n').map(x=>JSON.parse(x));
    assert.equal(inputs[0].reference,'星潮新版通行证');
    for(const i of [1,2]) assert.match(inputs[i].previousTopic,/星潮新版通行证/);
    assert.equal(inputs[3].previousTopic,undefined);
  }finally{await app.close();await rm(dir,{recursive:true,force:true});}
});
