import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import {createJiti} from 'jiti';
const jiti=createJiti(import.meta.url,{moduleCache:false});
const modules={};
for(const name of ['harness','verification-gate','safety-guard','design-plan','autonomous-loop','tk-handoff','compact-tool-renderer','web-tools/index']) modules[name]=await jiti.import('../extensions/'+name+'.ts');

function host(){
 const hooks={},commands={},tools={},messages=[],statuses=[];
 const ctx={cwd:os.tmpdir(),hasUI:true,sessionManager:{getBranch:()=>[],getEntries:()=>[]},ui:{notify(){},setStatus(...a){statuses.push(a);},setWorkingMessage(){},setWidget(){},confirm:async()=>false,select:async()=>undefined}};
 const api={on(n,fn){(hooks[n]??=[]).push(fn);},registerCommand(n,c){commands[n]=c;},registerTool(t){tools[t.name]=t;},registerToolRenderer(fn){api.renderer=fn;},appendEntry(){},sendUserMessage(p){messages.push(p);},sendMessage(p){messages.push(p);}};
 return {api,ctx,commands,tools,messages,statuses,async emit(n,e){let result;for(const f of hooks[n]??[])result=await f(e,ctx)??result;return result;}};
}
test('all eight extensions load and register',()=>{
 for(const [name,m]of Object.entries(modules)){const h=host();m.default(h.api);assert.ok(Object.keys(h.commands).length||Object.keys(h.tools).length||h.api.renderer||name==='safety-guard');}
});
test('safety allows read-only command and blocks destructive / secret access',async()=>{
 const h=host();modules['safety-guard'].default(h.api,()=>undefined);
 assert.equal(await h.emit('tool_call',{toolName:'bash',input:{command:'git status'}}),undefined);
 assert.equal((await h.emit('tool_call',{toolName:'bash',input:{command:'rm -rf /'}})).block,true);
 assert.equal((await h.emit('tool_call',{toolName:'write',input:{path:'.env'}})).block,true);
});
test('unattended mode does not bypass lockfile confirmation',async()=>{
 const previous=process.env.PI_UNATTENDED;process.env.PI_UNATTENDED='1';
 try{const h=host();modules['safety-guard'].default(h.api,()=>undefined);
 let asked=0;h.ctx.ui.confirm=async()=>{asked++;return false;};
 assert.equal((await h.emit('tool_call',{toolName:'edit',input:{path:'pnpm-lock.yaml'}})).block,true);assert.equal(asked,1);
 h.ctx.ui.confirm=async()=>true;assert.equal(await h.emit('tool_call',{toolName:'edit',input:{path:'pnpm-lock.yaml'}}),undefined);
 h.ctx.hasUI=false;assert.equal((await h.emit('tool_call',{toolName:'edit',input:{path:'pnpm-lock.yaml'}})).block,true);
 }finally{if(previous===undefined)delete process.env.PI_UNATTENDED;else process.env.PI_UNATTENDED=previous;}
});
test('design plan permits documents and blocks code until disabled',async()=>{
 const h=host();modules['design-plan'].default(h.api);await h.commands['design-plan'].handler('on',h.ctx);
 assert.equal((await h.emit('tool_call',{toolName:'write',input:{path:'src/app.ts'}})).block,true);
 assert.equal(await h.emit('tool_call',{toolName:'write',input:{path:'docs/design.md'}}),undefined);
 await h.commands['design-plan'].handler('off',h.ctx);
 assert.equal(await h.emit('tool_call',{toolName:'write',input:{path:'src/app.ts'}}),undefined);
});
test('verification gate tracks edits and resets explicitly',async()=>{
 const h=host();modules['verification-gate'].default(h.api);
 await h.emit('tool_result',{toolName:'write',input:{path:'src/app.py'},isError:false});
 assert.ok(h.statuses.some(x=>String(x[1]).includes('unverified')));
 await h.commands.verify.handler('reset',h.ctx);
 assert.equal(h.statuses.at(-1)[1],undefined);
});
test('autonomy loop clamps budget and can converge',async()=>{
 const h=host();modules['autonomous-loop'].default(h.api,()=>0);
 const r=await h.tools.autonomy_control.execute('id',{mode:'loop',minutes:1000,max_rounds:100},undefined,undefined,h.ctx);
 assert.equal(r.details.minutes,240);assert.equal(r.details.maxRounds,8);
 const stop=await h.tools.autonomy_control.execute('id',{mode:'converged'},undefined,undefined,h.ctx);
 assert.equal(stop.details.active,false);assert.equal(process.env.PI_UNATTENDED,'0');
 delete process.env.PI_UNATTENDED;
});
test('harness cross-project history is opt-in',()=>{
 const home=fs.mkdtempSync(path.join(os.tmpdir(),'harness-history-')),cwd=path.join(home,'project');
 const helper=modules.harness.__test;
 const local=helper.piSessionDirForCwd(cwd,home),other=path.join(home,'.pi/agent/sessions/--other-project--');
 for(const [dir,content]of [[local,'LOCAL_EVIDENCE'],[other,'OTHER_PROJECT_EVIDENCE']]){fs.mkdirSync(dir,{recursive:true});fs.writeFileSync(path.join(dir,'recent.jsonl'),JSON.stringify({type:'message',message:{role:'user',content}})+'\n');}
 const prev=process.env.PI_HARNESS_CROSS_PROJECT;delete process.env.PI_HARNESS_CROSS_PROJECT;
 try{let text=helper.collectRecentWorkspaceSessionsExcerpt(cwd,undefined,home);assert.match(text,/LOCAL_EVIDENCE/);assert.doesNotMatch(text,/OTHER_PROJECT_EVIDENCE/);
 process.env.PI_HARNESS_CROSS_PROJECT='1';text=helper.collectRecentWorkspaceSessionsExcerpt(cwd,undefined,home);assert.match(text,/OTHER_PROJECT_EVIDENCE/);
 }finally{if(prev===undefined)delete process.env.PI_HARNESS_CROSS_PROJECT;else process.env.PI_HARNESS_CROSS_PROJECT=prev;}
});
test('tk command queues a selected task using injected runner',async()=>{
 const h=host(),id='01ARZ3NDEKTSV4RRFFQ69G5FAV';modules['tk-handoff'].default(h.api,()=>id+' in_progress Test task');
 await h.commands.tk.handler(id,h.ctx);assert.ok(h.messages.some(m=>String(m).includes(id)));
});
test('renderer preserves image recognition',()=>{
 const r=modules['compact-tool-renderer'].__test;assert.equal(r.isImagePath('photo.png'),true);assert.equal(r.isImagePath('notes.md'),false);assert.equal(r.hasImageContent({content:[{type:'image'}]}),true);
});
test('web fetch refuses local and credential-bearing URLs without network',async()=>{
 const h=host();modules['web-tools/index'].default(h.api);
 for(const url of ['file:///tmp/a','http://127.0.0.1/private','https://user:pass@example.com']){
 const result=await h.tools.web_fetch.execute('id',{url},undefined);assert.equal(result.isError,true);
 }
});
test('short fetched page does not trigger third-party fallback by default',async()=>{
 const original=globalThis.fetch,previous=process.env.PI_WEB_JINA_FALLBACK;
 const calls=[];delete process.env.PI_WEB_JINA_FALLBACK;
 globalThis.fetch=async url=>{calls.push(String(url));return new Response('<html><body><p>Short page.</p></body></html>',{headers:{'content-type':'text/html'}});};
 try{
  const h=host();modules['web-tools/index'].default(h.api);
  const r=await h.tools.web_fetch.execute('id',{url:'https://93.184.216.34/page'},undefined);
  assert.notEqual(r.isError,true);assert.equal(calls.length,1);assert.equal(calls[0],'https://93.184.216.34/page');
 }finally{globalThis.fetch=original;if(previous===undefined)delete process.env.PI_WEB_JINA_FALLBACK;else process.env.PI_WEB_JINA_FALLBACK=previous;}
});
