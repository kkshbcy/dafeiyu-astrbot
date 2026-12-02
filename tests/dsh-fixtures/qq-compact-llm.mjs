import {LlmAdapter} from '@deepseek-ai/dsh-llm';
class Offline extends LlmAdapter {
  providerInfo(provider){return {id:provider,name:'Offline'};}
  async listModels(provider){return [{provider,id:'fixture',name:'Fixture',inputModalities:['text']}];}
  async resolveModel(provider,model){return {provider,id:model,name:model,inputModalities:['text'],context:{contextWindow:32768}};}
  async * stream(options){
    const frame=options.messages.findLast(m=>m.role==='user' && m.source?.kind==='user');
    let text;
    const q=options.messages[0];
    if(q?.source?.kind==='dafeiyu-lookup-intent'){
      const data=JSON.parse(q.content[0].text);
      const raw=data.question;
      if (raw==='语义调用迟迟没响应') {
        await new Promise((_,reject)=>options.signal.addEventListener('abort',()=>reject(options.signal.reason),{once:true}));
      }
      const query=raw==='查一下独立公开资料' ? '独立公开资料' : raw.startsWith('无限服盗贼') ? '无限服 盗贼 装备 五人本'
        : raw.startsWith('有公开的测试故障') ? '模拟接口失败' : null;
      if(data.recent.length>4 || options.maxTokens>150 || !String(options.system).includes('公开')) throw Error('invalid semantic request');
      text=JSON.stringify({query});
    }else{
      const noteIndex=options.messages.findLastIndex(m=>m.source?.kind==='dafeiyu-qq-context');
      const userIndex=options.messages.findLastIndex(m=>m.source?.kind==='user');
      text=JSON.stringify({session:options.sessionId,direct:frame?.content[0]?.text,
        context: noteIndex===userIndex-1 ? options.messages[noteIndex]?.content[0]?.text : ''});
    }
    yield {type:'block-start',index:0,blockType:'text'};
    yield {type:'text-delta',index:0,text};
    yield {type:'block-end',index:0,block:{type:'text',text}};
    yield {type:'finish',reason:{kind:'stop'}};
  }
}
export const name='offline-public-search';
export const inject=['llm','deepseekAccount'];
export function apply(ctx) {
  ctx.llm.registerAdapter(['dafeiyu-fixture'],new Offline());
  ctx.deepseekAccount.resolveToken=async (url)=> {if (url!=='https://api.deepseek.com/v1/tools/search') throw Error('unexpected endpoint');return 'FAT_ONLY_TOKEN';};
  globalThis.fetch=async (url,opts)=>{
    if (url!=='https://api.deepseek.com/v1/tools/search') throw Error('unexpected HTTP');
    const body=JSON.parse(opts.body);
    if (opts.headers['x-dsh-auth-token']!=='FAT_ONLY_TOKEN' || body.ori_question!==undefined ||
        !['无限服 盗贼 装备 五人本','模拟接口失败','独立公开资料'].includes(body.query)) throw Error('bad query');
    if(body.query==='模拟接口失败') return new Response('{}',{status:503});
    return new Response(JSON.stringify({results:[{url:'https://example.org/result',title:'FAT_SOURCE_EXACT',snippet:body.query,date:null}]}));
  };
}
