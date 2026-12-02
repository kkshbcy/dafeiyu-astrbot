import { createServer } from 'node:net';
import { mkdir, chmod, writeFile, mkdtemp, rm, unlink, lstat } from 'node:fs/promises';
import { join, resolve, dirname } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { DatabaseSync } from 'node:sqlite';
import { Acp } from './acp.mjs';
import { createFixedPersona, replyPolicyPatch } from './fixed-persona.mjs';
import { explicitPublicQuery, promptHeader } from './public-search.mjs';
import { compactBinding, compactContext } from './qq-context.mjs';

const here=dirname(fileURLToPath(import.meta.url));
const maxFrame=22*1024*1024;
export async function start({state,socket,command,args,deadline=160000,fixedPersona,publicSearch=false}) {
  const cwd=join(state,'workspace');
  await mkdir(cwd,{recursive:true,mode:0o700});
  await mkdir(dirname(socket),{recursive:true,mode:0o700});
  if (publicSearch) {
    const patch = join(state, 'public-search.patch.json');
    await writeFile(patch, JSON.stringify([{insert: [{id: 'dafeiyu-public-search',
      name: join(here, 'public-search.mjs')}]}]), {mode: 0o600});
    args = [...args, '--patch', patch];
  }
  try {
    const st=await lstat(socket);
    if (!st.isSocket()) throw new Error('Socket path holds a different file');
    await unlink(socket);
  } catch (e) { if(e.code!=='ENOENT') throw e; }
  const db=new DatabaseSync(join(state,'bindings.sqlite3'));
  db.exec('PRAGMA journal_mode=WAL; CREATE TABLE IF NOT EXISTS bindings(k TEXT PRIMARY KEY,s TEXT NOT NULL);');
  const lookup=db.prepare('SELECT s FROM bindings WHERE k=?');
  const bind=db.prepare('INSERT INTO bindings(k,s) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET s=excluded.s');
  db.exec('CREATE TABLE IF NOT EXISTS qq_context(s TEXT PRIMARY KEY, message_id INTEGER NOT NULL);');
  const cursor=db.prepare('SELECT message_id FROM qq_context WHERE s=?');
  const saveCursor=db.prepare('INSERT INTO qq_context VALUES(?,?) ON CONFLICT(s) DO UPDATE SET message_id=MAX(message_id,excluded.message_id)');
  let active=0;
  const busy=new Map();
  function connection(extraArgs=[]) {
    let client, startup;
    return {
      async connect() {
        if (startup) return startup;
        if (client && !client.dead) return client;
        const next=new Acp(command,[...args,...extraArgs],cwd);
        client=next;
        startup=(async()=>{
          try {
            const hello=await next.request('initialize',{protocolVersion:1,clientCapabilities:{},clientInfo:{name:'dafeiyu-astrbot',version:'1'}},35000);
            if(hello?.protocolVersion!==1) throw new Error('ACP version');
            return next;
          } catch(e) {next.stop();throw e;}
        })().finally(()=>{startup=null;});
        return startup;
      },
      stop() {client?.stop();}
    };
  }
  const standard=connection();
  const persona=createFixedPersona(fixedPersona,state,connection);
  async function turn(input,signal) {
    if (!Array.isArray(input.system)||!Array.isArray(input.recent)||!Array.isArray(input.history)||
        !Array.isArray(input.tools)||!Array.isArray(input.images)||
        (input.binding!==null && !/^[a-f0-9]{64}$/.test(input.binding))) throw new Error('invalid chat request');
    if (input.tools.some(t=>!t||!/^[a-zA-Z0-9_-]{1,48}$/.test(t.name)) || (!input.binding && input.tools.length))
      throw new Error('invalid session tools');
    const previous=busy.get(input.binding);
    let release;
    const queued=new Promise(r=>{release=r;});
    if(input.binding) busy.set(input.binding,queued);
    let acp,id,path,cancel,personaTurn,failed=false,admitted=false,opened=false;
    const compact = publicSearch && input.binding && input.qqCompact && typeof input.qqCompact === 'object';
    const key = compact ? compactBinding(input.binding) : input.binding;
    try {
      if(previous) await previous;
      signal.throwIfAborted();
      if(active>=4) throw new Error('DSH busy');
      active++; admitted=true;
      personaTurn=input.binding ? await persona?.acquire(input.binding,input.system) : null;
      acp=personaTurn?.client ?? await standard.connect();
      signal.throwIfAborted();
      const servers=[];
      if(input.tools.length){
        path=await mkdtemp(join(state,'toolset-'));
        const catalog=join(path,'catalog.json');
        await writeFile(catalog,JSON.stringify(input.tools),{mode:0o600});
        servers.push({name:'astrbot',command:process.execPath,args:[join(here,'proposals.mjs'),catalog],env:[]});
      }
      const sessionArgs={cwd,mcpServers:servers};
      id=key ? lookup.get(key)?.s : undefined;
      let resume=Boolean(id);
      if(resume) {
        try { await acp.request('session/resume',{sessionId:id,...sessionArgs}); }
        catch(error) { if(!error.sessionMissing)throw error; resume=false; }
      }
      if(!resume) {
        id=(await acp.request('session/new',sessionArgs))?.sessionId;
        if(typeof id!=='string'||!id) throw new Error('DSH session unavailable');
      }
      opened=true;
      signal.throwIfAborted();
      const texts=[],proposals=new Map(),finished=new Set();
      acp.turns.set(id,update=>{
        if(update.sessionUpdate==='agent_message_chunk' && update.content?.type==='text') texts.push(update.content.text);
        if(update.sessionUpdate==='tool_call'){
          const tool=input.tools.find(t=>'mcp__astrbot__'+t.name===update.title);
          if(tool && typeof update.rawInput==='object' && update.rawInput!==null && !Array.isArray(update.rawInput))
            proposals.set(update.toolCallId,{id:update.toolCallId,name:tool.name,args:update.rawInput});
        }
        if(update.sessionUpdate==='tool_call_update' && update.status==='completed')finished.add(update.toolCallId);
      });
      cancel=()=>acp.send({method:'session/cancel',params:{sessionId:id}});
      signal.addEventListener('abort',cancel,{once:true});
      const envelope={instructions:personaTurn?.instructions ?? input.system,conversation:resume?input.recent:input.history};
      if (compact && input.qqCompact.question && (!input.qqCompact.followup || !resume)) {
        envelope.compact = compactContext(input.qqCompact, resume, cursor.get(id));
        envelope.compact.followup = input.qqCompact.followup === true;
        envelope.conversation = envelope.compact.followup ? input.recent : [];
      } else {
        const publicQuery = publicSearch && input.binding && !compact && explicitPublicQuery(input.qqDirect?.text);
        if (publicQuery) envelope.publicQuery = publicQuery;
      }
      const text = promptHeader + '\n' + JSON.stringify(envelope);
      const result=await acp.request('session/prompt',{sessionId:id,prompt:[{type:'text',text},...input.images]},deadline);
      if(result?.stopReason!=='end_turn') throw new Error('DSH turn incomplete');
      signal.throwIfAborted();
      const call=[...proposals.values()].find(item=>finished.has(item.id));
      if(proposals.size&&!call)throw new Error('tool proposal failed');
      const answer=texts.join('').trim();
      if(!call&&!answer)throw new Error('empty DSH reply');
      if(key && !resume)bind.run(key,id);
      if (compact && (!input.qqCompact.followup || envelope.compact) &&
          Number.isSafeInteger(input.qqCompact.message)) {
        saveCursor.run(id, input.qqCompact.message);
      }
      return call?{ok:true,call}:{ok:true,text:answer};
    }catch(e){failed=true;throw e;}
    finally{
      if(cancel)signal.removeEventListener('abort',cancel);
      if(opened&&acp){
        acp.turns.delete(id);
        if(failed)acp.send({method:'session/cancel',params:{sessionId:id}});
        try{await acp.request('session/close',{sessionId:id},8000);}catch{acp.stop();}
      }
      try {
        if(path)await rm(path,{recursive:true,force:true});
      } finally {
        personaTurn?.release();
        if(admitted)active--;
        release();
        if(input.binding&&busy.get(input.binding)===queued)busy.delete(input.binding);
      }
    }
  }
  const server=createServer(conn=>{
    const controller=new AbortController(), chunks=[];
    let bytes=0,receiving=true;
    conn.on('error',()=>controller.abort());
    conn.on('close',()=>controller.abort());
    conn.setTimeout(200000,()=>conn.destroy());
    conn.on('data',async chunk=>{
      if(!receiving)return;
      bytes+=chunk.length;
      if(bytes>maxFrame){conn.destroy();return;}
      chunks.push(chunk);
      if(!chunk.includes(10))return;
      receiving=false;
      try{const request=JSON.parse(Buffer.concat(chunks).toString('utf8'));const result=await turn(request,controller.signal);
        if(!conn.destroyed)conn.end(JSON.stringify(result)+'\n');
      }catch(e){
        const message=/^(DSH |ACP |tool proposal failed|empty DSH reply|invalid )/.test(e.message)?e.message.slice(0,80):'DSH unavailable';
        if(!conn.destroyed)conn.end(JSON.stringify({ok:false,error:message})+'\n');
      }
    });
  });
  await standard.connect();
  await new Promise((res,rej)=>{server.once('error',rej);server.listen(socket,res);});
  await chmod(socket,0o600);
  return {close:async()=>{standard.stop();persona?.close();await new Promise(r=>server.close(r));db.close();}};
}
if(process.argv[1] && pathToFileURL(resolve(process.argv[1])).href===import.meta.url){
  const state=process.env.DAFEIYU_DSH_STATE,socket=process.env.DAFEIYU_DSH_SOCKET,command=process.env.DAFEIYU_DSH_BIN;
  if(!state||!socket||!command||!process.env.DAFEIYU_DSH_PATCH)throw new Error('Incomplete DSH service configuration');
  const database=process.env.DAFEIYU_DSH_PERSONA_DB,id=process.env.DAFEIYU_DSH_PERSONA_ID;
  const fixedPersona=database&&id ? {database,id} : undefined;
  const args = ['--profile', 'acp', '--patch', process.env.DAFEIYU_DSH_PATCH, '--patch', replyPolicyPatch];
  start({state,socket,command,args,fixedPersona,publicSearch:true})
    .then(()=>console.log('Official DSH ACP ready on private socket')).catch(()=>{console.error('Official DSH ACP startup failed');process.exit(1);});
}
