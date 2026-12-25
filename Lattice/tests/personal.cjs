'use strict';
// Browser integration tests use a temporary database and loopback-only fixtures.
const {chromium}=require('playwright'),{spawn}=require('node:child_process');
const fs=require('node:fs'),os=require('node:os'),path=require('node:path');
const http=require('node:http'),assert=require('node:assert/strict');
const tmp=fs.mkdtempSync(path.join(os.tmpdir(),'lattice-personal-'));
const calls=[],errors=[],mcpCalls=[],streams=new Set();
let summaries=0,flowOne=0,flowTwo=0;
const tool={name:'echo',description:'Local test tool',inputSchema:{type:'object',properties:{}}};
const rpc=m=>!('id' in m)?null:{jsonrpc:'2.0',id:m.id,result:m.method==='initialize'?
 {protocolVersion:'2025-11-25',capabilities:{tools:{}},serverInfo:{name:'fixture',version:'1'}}:
 m.method==='tools/list'?{tools:[tool]}:{content:[{type:'text',text:'OK'}]}};
const server=http.createServer(async(req,res)=>{
 try{
  const json=(status,data)=>{const body=JSON.stringify(data);res.writeHead(status,{'Content-Type':'application/json','Content-Length':Buffer.byteLength(body)});res.end(body)};
  if(req.url==='/fail-mcp')return json(401,{error:'fixture denied'});
  if(req.method==='GET'&&req.url==='/sse'){
   streams.add(res);req.on('close',()=>streams.delete(res));
   res.writeHead(200,{'Content-Type':'text/event-stream','Cache-Control':'no-cache'});
   res.write('event: endpoint\ndata: /messages\n\n');return
  }
  if(req.method==='GET')return json(405,{});
  if(req.method==='DELETE')return json(200,{});
  const chunks=[];for await(const chunk of req)chunks.push(chunk);
  const data=JSON.parse(Buffer.concat(chunks).toString('utf8'));
  if(['/mcp','/messages'].includes(req.url)){
   mcpCalls.push({path:req.url,auth:req.headers.authorization,method:data.method});
   const answer=rpc(data);
   if(req.url==='/messages'){
    if(answer)for(const stream of streams)stream.write('event: message\ndata: '+JSON.stringify(answer)+'\n\n');
    res.writeHead(202);return res.end()
   }
   if(answer)return json(200,answer);
   res.writeHead(202);return res.end()
  }
  assert.equal(req.url,'/v1/chat/completions');
  calls.push(data);
  const system=String(data.messages.find(m=>m.role==='system')?.content||'');
  const user=String(data.messages.filter(m=>m.role==='user').at(-1)?.content||'');
  let text='ANSWER_OK '+ 'a'.repeat(130);
  if(system.startsWith('将对话压缩')){summaries++;text='SUMMARY_OK 保留前文的个人要求和决定'}
  else if(user.includes('FAIL_CHAT'))return json(401,{error:{message:'browser mock failure'}});
  else if(user.includes('FLOW_STAGE_1')){flowOne++;text='FLOW_ONE_RESULT'}
  else if(user.includes('FLOW_STAGE_2')){
   flowTwo++;if(flowTwo===1)return json(500,{error:{message:'flow second stage fixture failure'}});
   text='FLOW_FINAL_RESULT'
  }
  assert.equal(data.max_tokens,512);
  assert.deepEqual(data.stream_options,{include_usage:true});
  res.writeHead(200,{'Content-Type':'text/event-stream; charset=utf-8'});
  const frame=v=>'data: '+JSON.stringify(v)+'\n\n';
  res.write(frame({choices:[{index:0,delta:{role:'assistant',content:text},finish_reason:null}]}));
  res.write(frame({choices:[{index:0,delta:{},finish_reason:'stop'}]}));
  res.end(frame({choices:[],usage:{prompt_tokens:123,completion_tokens:17,total_tokens:140}})+'data: [DONE]\n\n');
 }catch(error){errors.push(error.message);res.writeHead(400);res.end('{}')}
});
const stdio=path.join(tmp,'stdio.py');
fs.writeFileSync(stdio,[
 'import json,sys',
 'for line in sys.stdin:',
 ' m=json.loads(line)',
 ' if "id" not in m: continue',
 ' r=({"protocolVersion":"2025-11-25","capabilities":{"tools":{}},"serverInfo":{"name":"fixture","version":"1"}} if m["method"]=="initialize" else {"tools":[{"name":"echo","inputSchema":{"type":"object","properties":{}}}]})',
 ' print(json.dumps({"jsonrpc":"2.0","id":m["id"],"result":r}),flush=True)'
].join('\n'));
(async()=>{
 let child,browser,page;
 try{
  await new Promise(ok=>server.listen(0,'127.0.0.1',ok));
  const origin='http://127.0.0.1:'+server.address().port;
  const localOnly=[
   'import runpy,sys',
   'def check(event,args):',
   '    if event=="socket.connect" and args[1][0]!="127.0.0.1": raise PermissionError("External socket blocked")',
   '    if event=="socket.getaddrinfo" and args[0] not in ("127.0.0.1","localhost"): raise PermissionError("External DNS blocked")',
   'sys.addaudithook(check)',
   'runpy.run_path("app.py",run_name="__main__")'
  ].join('\n');
  child=spawn('python',['-B','-X','utf8','-u','-c',localOnly,'--desktop','--init-data','--data',path.join(tmp,'data')],{
   cwd:path.resolve(__dirname,'..'),windowsHide:true,
   env:{...process.env,NO_PROXY:'*',HTTP_PROXY:'',HTTPS_PROXY:'',LATTICE_EMBED_BASE_URL:'',LATTICE_EMBED_MODEL:'',LATTICE_EMBED_API_KEY:''}
  });
  child.stderr.pipe(process.stderr);
  const url=String(await new Promise((ok,fail)=>{child.stdout.once('data',ok);child.once('error',fail);child.once('exit',fail)})).trim();
  browser=await chromium.launch({channel:'msedge',headless:true,args:['--disable-background-networking']});
  page=await browser.newPage({viewport:{width:1280,height:860}});
  page.setDefaultTimeout(12000);page.on('pageerror',e=>errors.push(e.message));
  await page.route('**/*',r=>new URL(r.request().url()).origin===new URL(url).origin?r.continue():r.abort());
  await page.goto(url);await page.locator('body[data-ready=true]').waitFor();
  const q=s=>page.locator(s),act=(key,scope=page)=>scope.locator('[data-act="'+key+'"]');
  const field=key=>q('dialog[open] [name="'+key+'"]');
  const api=(action,data={})=>page.evaluate(({action,data})=>api(action,data),{action,data});
  const save=async()=>{const dlg=await q('dialog[open]').last().elementHandle();await q('dialog[open] [type=submit]').last().click();await dlg.waitForElementState('hidden')};
  const closed=()=>q('dialog[open]').waitFor({state:'hidden'});
  const row=()=>q('.settingRow').filter({hasText:'浏览器 MCP 测试'});
  const nav=key=>q('#rail [data-act=nav][data-id="'+key+'"]').click();
  // Verify model capacity fields persist through the actual editor.
  await nav('models');await act('new-model').first().click();
  await field('name').fill('个人功能测试模型');await field('url').fill(origin+'/v1');await field('model').fill('fixture');
  await field('context_tokens').fill('4096');await field('output_tokens').fill('512');await field('stream_usage').check();await save();
  const card=q('.modelCard').filter({hasText:'个人功能测试模型'});await card.waitFor();
  await act('edit-model',card).click();assert.equal(await field('context_tokens').inputValue(),'4096');
  assert.equal(await field('output_tokens').inputValue(),'512');assert.equal(await field('stream_usage').isChecked(),true);
  await page.keyboard.press('Escape');await closed();
  const state=await api('state'),model=state.models.find(m=>m.name==='个人功能测试模型');
  const agent=await api('save_agent',{name:'个人测试助手',model_id:model.id,kb_ids:[],modes:[],tools:[],mcp:[]});
  await page.evaluate(async id=>{await refresh();chosen=id;await navigate('chat')},agent.id);
  await act('chat-preferences').click();await field('text').fill('PREF_BROWSER 请保留我的前文要求');await save();
  await act('chat-preferences').click();assert.match(await field('text').inputValue(),/PREF_BROWSER/);
  await page.keyboard.press('Escape');await closed();
  const send=async text=>{
   await q('#question').fill(text);await q('#send').click();
   await page.waitForFunction(()=>!busy&&current&&!document.querySelector('#pending'))
  };
  for(let i=0;i<10;i++)await send('TURN_'+i+' '+ 'u'.repeat(400));
  assert.ok(summaries>0,'Long history did not trigger SDK summarization');
  const thread=await page.evaluate(()=>current);
  assert.equal((await api('messages',{id:thread})).length,20);
  assert.ok(calls.some(c=>String(c.messages[0].content).includes('PREF_BROWSER')));
  await act('chat-context').click();assert.match(await field('summary').inputValue(),/SUMMARY_OK/);
  await field('summary').fill('用户修订 SUMMARY_EDITED');await save();
  await act('chat-context').click();assert.equal(await field('summary').inputValue(),'用户修订 SUMMARY_EDITED');
  await field('summary').fill('');await save();
  assert.equal((await api('context',{id:thread})).covered_seq,0);
  assert.equal((await api('messages',{id:thread})).length,20);
  await send('AFTER_CLEAR');
  await act('chat-runs').click();await q('dialog[open] details.runIn').first().locator('summary').first().click();
  const runsText=await q('dialog[open]').innerText();assert.match(runsText,/模型报告用量/);
  assert.match(runsText,/输入 123/);assert.match(runsText,/输出 17/);assert.match(runsText,/耗时|秒/);
  await save();
  await q('#question').fill('FAIL_CHAT');await q('#send').click();
  await q('#chatLog .error-line').last().waitFor();await page.waitForFunction(()=>!busy);
  await act('chat-runs',q('#chatLog')).click();
  await q('dialog[open] details.runIn').first().locator('summary').first().click();
  assert.match(await q('dialog[open]').innerText(),/失败/);await save();
  const records=await api('chat_runs',{id:thread});assert.equal(records[0].status,'error');
  console.log('PASS personal preferences, automatic summaries, original history and run usage/error UI');
  // Connection testing requires an explicit confirmation, and must handle events with no callback.
  await nav('models');await q('.settingsTabs [data-id=mcp]').click();await act('new-mcp').click();
  await field('name').fill('浏览器 MCP 测试');await field('transport').selectOption('streamable_http');
  assert.equal(await field('command').isDisabled(),true);
  await field('url').fill(origin+'/mcp');await field('bearer_token').fill('local-private-token');await save();await row().waitFor();
  await act('edit-mcp',row()).click();assert.equal(await field('bearer_token').inputValue(),'');
  assert.match(await field('bearer_token').getAttribute('placeholder'),/已保存/);
  await page.keyboard.press('Escape');await closed();
  const before=mcpCalls.length;await act('test-mcp',row()).click();await page.keyboard.press('Escape');await closed();
  assert.equal(mcpCalls.length,before);
  const testSuccess=async()=>{
   await act('test-mcp',row()).click();await save();
   await q('dialog[open]').filter({hasText:'MCP 连接成功'}).waitFor();
   assert.match(await q('dialog[open]').innerText(),/echo/);await save();
   await row().getByText(/连接成功/).waitFor()
  };
  await testSuccess();assert.ok(mcpCalls.some(c=>c.auth==='Bearer local-private-token'));
  await act('edit-mcp',row()).click();await field('transport').selectOption('sse');await field('url').fill(origin+'/sse');
  await field('bearer_token').fill('sse-private-token');await save();await row().filter({hasText:'sse'}).waitFor();
  await testSuccess();assert.ok(mcpCalls.some(c=>c.path==='/messages'&&c.auth==='Bearer sse-private-token'));
  await act('edit-mcp',row()).click();await field('transport').selectOption('stdio');
  assert.equal(await field('url').isDisabled(),true);await field('command').fill('python');await field('args').fill('-u\n'+stdio);
  await save();await row().filter({hasText:'stdio.py'}).waitFor();await testSuccess();
  await act('edit-mcp',row()).click();await field('transport').selectOption('streamable_http');await field('url').fill(origin+'/fail-mcp');
  await save();await row().filter({hasText:'fail-mcp'}).waitFor();
  await act('test-mcp',row()).click();await save();await row().getByText(/连接失败/).waitFor();
  assert.doesNotMatch(await page.locator('body').innerText(),/local-private-token|sse-private-token/);
  console.log('PASS MCP editor, hidden credentials, confirmation and stdio/HTTP/SSE connection UI');
  // A failed second step must retain the first step and require consent before retrying.
  const script='first = ask("个人测试助手", "FLOW_STAGE_1")\nresult = ask("个人测试助手", "FLOW_STAGE_2 " + first)';
  const flow=await api('save_flow',{name:'检查点浏览器测试',question:'flow input',script});
  await page.evaluate(async id=>{await refresh();await navigate('flows',id)},flow.id);
  await act('run-flow').click();await save();await act('resume-flow').waitFor();
  assert.equal(flowOne,1);assert.equal(flowTwo,1);assert.match(await q('#flowOutput').innerText(),/步骤检查点.*1\/2/s);
  await act('resume-flow').click();const uncertain=field('retry_uncertain');assert.equal(await uncertain.isChecked(),false);
  await q('dialog[open] [type=submit]').click();assert.equal(await q('dialog[open]').count(),1);
  assert.equal(flowTwo,1);await uncertain.check();await save();await q('.finalHead').waitFor();
  assert.match(await q('#flowOutput').innerText(),/FLOW_FINAL_RESULT/);assert.match(await q('#flowOutput').innerText(),/已复用/);
  assert.equal(flowOne,1);assert.equal(flowTwo,2);
  assert.ok(!calls.filter(c=>c.messages.some(m=>String(m.content).includes('FLOW_STAGE_'))).some(c=>String(c.messages[0].content).includes('PREF_BROWSER')));
  assert.deepEqual(errors,[]);
  await page.screenshot({path:path.join(tmp,'personal-pass.png')});
  console.log('PASS checkpoint confirmation, completed output reuse and remaining-step retry');
  console.log('Personal browser tests PASS. Artifacts in '+tmp);
 }catch(error){
  console.error(error);process.exitCode=1;
  if(page){console.error(await page.locator('body').innerText());await page.screenshot({path:path.join(tmp,'personal-error.png')})}
 }finally{
  if(browser)await browser.close();child?.stdin.end();
  for(const stream of streams)stream.end();server.closeAllConnections();server.close()
 }
})();
