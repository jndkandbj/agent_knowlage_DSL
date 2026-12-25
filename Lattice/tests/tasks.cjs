// Browser regression with temporary data, a temporary project and a loopback model.
const {chromium}=require('playwright'),{spawn}=require('node:child_process');
const fs=require('node:fs'),os=require('node:os'),path=require('node:path');
const http=require('node:http'),assert=require('node:assert/strict');
const tmp=fs.mkdtempSync(path.join(os.tmpdir(),'lattice-tasks-'));
const project=path.join(tmp,'project');fs.mkdirSync(project);
fs.writeFileSync(path.join(project,'note.md'),'head\nversion one\ntail\n');
const requests=[],errors=[],timers=new Set();let failed=false;
const server=http.createServer(async(req,res)=>{
 try{
  const chunks=[];for await(const chunk of req)chunks.push(chunk);
  const body=JSON.parse(Buffer.concat(chunks).toString('utf8'));requests.push(body);
  const user=JSON.stringify(body.messages.filter(m=>m.role==='user').at(-1)?.content||'');
  if(user.includes('FAIL_ONCE')&&!failed){
   failed=true;res.writeHead(500,{'Content-Type':'application/json'});
   return res.end(JSON.stringify({error:{message:'isolated fixture failure'}}))
  }
  const tool=user.includes('EDIT_TASK')&&!body.messages.some(m=>m.role==='tool');
  res.writeHead(200,{'Content-Type':'text/event-stream'});
  const frame=x=>res.write('data: '+JSON.stringify(x)+'\n\n');
  if(tool)frame({choices:[{index:0,delta:{tool_calls:[{index:0,id:'edit',type:'function',
   function:{name:'edit_file',arguments:JSON.stringify({path:'note.md',old_text:'version one',new_text:'version two'})}}]},finish_reason:null}]});
  else frame({choices:[{index:0,delta:{content:'ANSWER_START '},finish_reason:null}]});
  const finish=()=>{
   if(!tool)frame({choices:[{index:0,delta:{content:'ANSWER_DONE'},finish_reason:null}]});
   frame({choices:[{index:0,delta:{},finish_reason:tool?'tool_calls':'stop'}]});
   frame({choices:[],usage:{prompt_tokens:80,completion_tokens:20,total_tokens:100}});
   res.end('data: [DONE]\n\n')
  };
  if(user.includes('RELOAD_TASK')||user.includes('CANCEL_TASK')){
   const timer=setTimeout(()=>{timers.delete(timer);finish()},3500);timers.add(timer)
  }else finish()
 }catch(e){errors.push(e.message);res.destroy()}
});
(async()=>{
 let child,browser,page;
 try{
  await new Promise(ok=>server.listen(0,'127.0.0.1',ok));
  const guard=[
   'import runpy,sys',
   'def check(event,args):',
   '    if event=="socket.connect" and args[1][0]!="127.0.0.1": raise PermissionError("External socket blocked")',
   '    if event=="socket.getaddrinfo" and args[0] not in ("127.0.0.1","localhost"): raise PermissionError("External DNS blocked")',
   'sys.addaudithook(check)',
   'runpy.run_path("app.py",run_name="__main__")'
  ].join('\n');
  child=spawn(process.env.LATTICE_TEST_PYTHON||'python',['-B','-X','utf8','-u','-c',guard,
   '--desktop','--init-data','--data',path.join(tmp,'data')],{
   cwd:path.resolve(__dirname,'..'),windowsHide:true,
   env:{...process.env,NO_PROXY:'*',HTTP_PROXY:'',HTTPS_PROXY:'',LATTICE_AGENTS_TRACING:'',
    LATTICE_EMBED_BASE_URL:'',LATTICE_EMBED_MODEL:'',LATTICE_EMBED_API_KEY:''}
  });
  child.stderr.pipe(process.stderr);
  const url=String(await new Promise((ok,fail)=>{
   child.stdout.once('data',ok);child.once('error',fail);
   child.once('exit',code=>fail(Error('Application exited '+code)))
  })).trim();
  browser=await chromium.launch({channel:'msedge',headless:true,args:['--disable-background-networking']});
  page=await browser.newPage({viewport:{width:1280,height:860}});
  page.setDefaultTimeout(15000);page.on('pageerror',e=>errors.push(e.message));
  await page.route('**/*',r=>new URL(r.request().url()).origin===new URL(url).origin?r.continue():r.abort());
  await page.goto(url);await page.locator('body[data-ready=true]').waitFor();
  const q=s=>page.locator(s),act=key=>q('[data-act="'+key+'"]');
  const api=(action,data={})=>page.evaluate(({action,data})=>api(action,data),{action,data});
  const submit=()=>q('dialog[open] .dialogfoot [type=submit]').click();
  const idle=()=>page.waitForFunction(()=>!busy&&view==='chat'&&current&&document.querySelector('#question')&&!document.querySelector('#pending'));
  const send=async text=>{await q('#question').fill(text);await q('#send').click()};
  const model=await api('save_model',{name:'任务测试模型',provider:'openai',model:'fixture',
   url:'http://127.0.0.1:'+server.address().port+'/v1',api_key:'',context_tokens:32768,output_tokens:512});
  const agent=await api('save_agent',{name:'任务测试助手',model_id:model.id,kb_ids:[],modes:[],
   tools:['read','write'],mcp:[]});
  await page.evaluate(async id=>{await refresh();chosen=id;await navigate('chat')},agent.id);
  await act('task-budget').click();
  await q('dialog[open] [name=max_calls]').fill('8');await submit();
  assert.equal((await api('task_budget')).max_calls,8);
  await act('project').click();await q('dialog[open] [name=project]').fill(project);await submit();
  await q('#attachmentInput').setInputFiles({name:'keep.txt',mimeType:'text/plain',buffer:Buffer.from('ORIGINAL_ATTACHMENT')});
  await q('#attachmentPreview .attachment-chip').waitFor();
  await send('FAIL_ONCE original question');await idle();await act('retry-chat').waitFor();
  let thread=await page.evaluate(()=>current);
  let messages=await api('messages',{id:thread});
  assert.equal(messages[0].status,'error');
  assert.equal(messages[0].attachments[0].text,'ORIGINAL_ATTACHMENT');
  await act('retry-chat').click();await submit();
  await page.waitForFunction(async id=>(await api('messages',{id})).some(m=>m.role==='assistant'&&m.status==='done'),thread);
  await idle();
  messages=await api('messages',{id:thread});
  assert.equal(messages.length,4);assert.equal(messages[2].text,'FAIL_ONCE original question');
  assert.equal(messages[2].attachments[0].text,'ORIGINAL_ATTACHMENT');
  assert.equal(messages[3].status,'done');
  console.log('PASS failed prompt and attachment persist and retry from the UI');
  await send('RELOAD_TASK');
  await q('#pending').filter({hasText:'ANSWER_START'}).waitFor();
  await page.reload();await q('#recoverText').filter({hasText:'ANSWER_START'}).waitFor();
  await idle();assert.match(await q('#chatLog').innerText(),/ANSWER_DONE/);
  assert.equal(requests.filter(r=>JSON.stringify(r.messages.at(-1).content).includes('RELOAD_TASK')).length,1);
  await send('CANCEL_TASK');await q('#pending').filter({hasText:'ANSWER_START'}).waitFor();
  await q('#stop').click();await idle();
  messages=await api('messages',{id:thread});
  assert.equal(messages.at(-2).status,'cancelled');assert.equal(messages.at(-1).status,'cancelled');
  console.log('PASS reload reconnects without a second request and cancellation is durable');
  await send('EDIT_TASK');await q('dialog[open] pre').filter({hasText:'version two'}).waitFor();
  await page.reload();await q('dialog[open] pre').filter({hasText:'version two'}).waitFor();
  assert.equal(fs.readFileSync(path.join(project,'note.md'),'utf8'),'head\nversion one\ntail\n');
  await submit();await idle();
  assert.equal(fs.readFileSync(path.join(project,'note.md'),'utf8'),'head\nversion two\ntail\n');
  await act('file-changes').click();await q('dialog[open] [data-undo]').click();
  await q('dialog[open] pre').filter({hasText:'撤销文件修改'}).waitFor();await submit();await idle();
  assert.equal(fs.readFileSync(path.join(project,'note.md'),'utf8'),'head\nversion one\ntail\n');
  console.log('PASS pending approval survives reload, precise edit and previewed undo');
  await act('task-budget').click();await q('dialog[open] [name=max_tokens]').fill('1');await submit();
  await q('dialog[open]').waitFor({state:'hidden'});
  assert.equal((await api('task_budget')).max_tokens,1);
  const count=requests.length;await send('BUDGET_STOP');
  await page.waitForFunction(async id=>(await api('messages',{id})).some(m=>m.text==='BUDGET_STOP'&&m.status==='error'),thread);
  await idle();
  assert.equal(requests.length,count);assert.match(await q('#chatLog').innerText(),/预算/);
  assert.deepEqual(errors,[]);
  await page.screenshot({path:path.join(tmp,'tasks-pass.png')});
  console.log('PASS budget editor prevents over-budget model requests');
  console.log('Task browser tests PASS. Artifacts in '+tmp);
 }catch(error){
  console.error(error);process.exitCode=1;
  if(page){console.error(await page.locator('body').innerText());await page.screenshot({path:path.join(tmp,'tasks-error.png')})}
 }finally{
  if(browser)await browser.close();
  if(child){child.stdin.end();await new Promise(ok=>{if(child.exitCode!==null)return ok();child.once('exit',ok);setTimeout(ok,10000).unref()})}
  for(const timer of timers)clearTimeout(timer);
  server.closeAllConnections();server.close()
 }
})();
