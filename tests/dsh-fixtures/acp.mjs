import { createInterface } from 'node:readline';
import { spawnSync } from 'node:child_process';
import { appendFileSync, readFileSync, writeFileSync, existsSync } from 'node:fs';
import { randomUUID } from 'node:crypto';
const sessions=new Map();
const store='fixture-persistence.json';
const load=()=>existsSync(store)?JSON.parse(readFileSync(store,'utf8')):{};
const patchPath=process.argv[2]==='--patch' && process.argv[3];
const reviewOnly=patchPath && patchPath.endsWith('/fact-review.patch.yml');
const fixedCard=patchPath && !reviewOnly ? JSON.parse(readFileSync(patchPath,'utf8'))[0].config.personaSuffix : null;
const emit=(value)=>process.stdout.write(JSON.stringify({jsonrpc:'2.0',...value})+'\n');
for await(const line of createInterface({input:process.stdin})){
  const {id,method,params}=JSON.parse(line);
  if(id===undefined)continue;
  if(method==='initialize'){emit({id,result:{protocolVersion:1}});continue;}
  if(method==='session/new'||method==='session/resume'){
    const sid=params.sessionId||randomUUID();
    const durable=load();
    if(method==='session/resume' && !Object.hasOwn(durable,sid)){
      emit({id,error:{code:-32602,message:'session is not resumable: '+sid}});continue;
    }
    durable[sid]??=[];
    sessions.set(sid,params.mcpServers);
    emit({id,result:{sessionId:sid}});continue;
  }
  if(method==='session/close'){sessions.delete(params.sessionId);emit({id,result:{}});continue;}
  if(method!=='session/prompt'){emit({id,error:{code:-32601}});continue;}
  const sid=params.sessionId;
  const env=JSON.parse(params.prompt[0].text.split('\n').slice(1).join('\n'));
  const update=update=>emit({method:'session/update',params:{sessionId:sid,update}});
  const finish=text=>{
    update({sessionUpdate:'agent_message_chunk',content:{type:'text',text}});
    emit({id,result:{stopReason:'end_turn'}});
  };
  if(reviewOnly){
    if(sessions.get(sid)?.length) throw Error('review has business tools');
    if('speaker' in env.question) throw Error('sender identifier reached the model');
    if(!env.answer){
      const mode=env.question.text.includes('好玩')?'chat':env.question.text.includes('不联网')?'offline':'verify';
      finish(JSON.stringify({mode}));
    }else{
      const source=env.sources.find(s=>s.body.includes('格罗姆高') || s.body.includes('领航员'));
      // Fixed oracle for this offline source set. Extra claims invalidate the full answer.
      const claims=env.answer.replace('假引文','').split('。').filter(Boolean);
      const supported=Boolean(source) && claims.length>0 && claims.every(x=>
        (x==='从格罗姆高营地往西，到近海潜水找入口' && source.body.includes('格罗姆高')) ||
        (x==='在港口找领航员' && source.body.includes('港口找领航员')));
      finish(JSON.stringify({supported,evidence:[{id:source?.id,quote:env.answer.includes('假引文')?'并不存在于资料内的原话':source?.body}]}));
    }
    continue;
  }
  const durable=load();
  (durable[sid]??=[]).push(...env.conversation);
  writeFileSync(store,JSON.stringify(durable));
  const scenario=existsSync('research-scenario')?readFileSync('research-scenario','utf8'):env.instructions[0];
  if(['retry','old','empty','failed','extra','quest','fabricated','fetch','chat','version','offline'].includes(scenario)){
    durable[sid].push({scenario});
    writeFileSync(store,JSON.stringify(durable));
    const retry=env.instructions.some(x=>x.includes('草稿未通过'));
    const checking=env.instructions.some(x=>x.includes('公开事实查证'));
    appendFileSync('research-events',scenario+':'+(retry?'retry':'first')+'\n');
    if(scenario==='chat'){finish('我喜欢这种副本。');continue;}
    if(!checking || (scenario==='retry' && !retry)){finish('悲伤沼泽，需要钥匙');continue;}
    if(sessions.get(sid).length) throw Error('research should not propose app actions');
    const url='https://guides.example/guide';
    const body=scenario==='old'?'经典旧版沉没的神庙在悲伤沼泽。':
      scenario==='version'?'星潮新版本的通行证在港口找领航员领取。':'无限服沉没之城，格罗姆高营地以西的近海，潜水可找到入口。';
    const submitted=JSON.parse(env.conversation.at(-1).content);
    if('speaker' in submitted) throw Error('sender identifier reached research');
    appendFileSync('research-inputs',JSON.stringify(submitted)+'\n');
    const tool=scenario==='fetch'?'web_fetch':'web_search';
    const rendered=tool==='web_fetch'?'Fetched '+url+' (HTTP 200)\n\nExternal content\n\n'+body:
      scenario==='empty'?'No results found.':'External content\n\nSources:\n- [攻略]('+url+') — '+body+'\n\nCite the relevant URLs above.';
    update({sessionUpdate:'tool_call',toolCallId:'web1',title:tool,rawInput:{query:'test'}});
    update({sessionUpdate:'tool_call_update',toolCallId:'web1',status:scenario==='failed'?'failed':'completed',content:[{type:'content',content:{type:'text',text:rendered}}]});
    const answer=scenario==='version'?'在港口找领航员。':'从格罗姆高营地往西，到近海潜水找入口。';
    finish(answer+({extra:'务必先拿钥匙。',quest:'还需完成入城试炼。',fabricated:'假引文'}[scenario]??''));
    continue;
  }
  if(env.conversation.at(-1).content==='fail'){emit({id,result:{stopReason:'cancelled'}});continue;}
  const selected=sessions.get(sid)?.[0];
  if(selected){
    const input=JSON.stringify({jsonrpc:'2.0',id:1,method:'tools/list',params:{}})+'\n';
    const response=spawnSync(selected.command,selected.args,{input,encoding:'utf8'});
    const name=JSON.parse(response.stdout).result.tools[0].name;
    const proposed=spawnSync(selected.command,selected.args,{encoding:'utf8',input:JSON.stringify(
      {jsonrpc:'2.0',id:2,method:'tools/call',params:{name,arguments:{prompt:'云'}}})+'\n'});
    if(!JSON.parse(proposed.stdout).result.content[0].text.includes('尚未执行'))throw Error('invalid receipt');
    update({sessionUpdate:'tool_call',toolCallId:'tool-1',title:'mcp__astrbot__'+name,rawInput:{prompt:'云'}});
    update({sessionUpdate:'tool_call_update',toolCallId:'tool-1',status:'completed'});
  }
  update({sessionUpdate:'agent_thought_chunk',content:{type:'text',text:'private reasoning'}});
  update({sessionUpdate:'agent_message_chunk',content:{type:'text',text:JSON.stringify({sid,env,fixedCard,knowsFirst:durable[sid].some(m=>m.content==='第一天')})}});
  emit({id,result:{stopReason:'end_turn'}});
}
