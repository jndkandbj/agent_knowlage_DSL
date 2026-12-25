'use strict';
// Run after packaging with node Lattice/tests/models.cjs or use --source for development.
// Only temporary databases and local model services are used.
const {chromium}=require('playwright'), {spawn}=require('node:child_process');
const http=require('node:http'), fs=require('node:fs'), path=require('node:path'), assert=require('node:assert/strict');
const root=path.resolve(__dirname,'../..'), build=process.env.LATTICE_TEST_BUILD||path.join(root,'Lattice-Windows');
const tmp=fs.mkdtempSync(path.join(root,'.work','models-')), source=process.argv.includes('--source');
const names={chat:'本地助手',embedding:'文档向量',rerank:'检索重排序',vllm:'图片文字识别',asr:'录音转写'};
const calls=[], errors=[], rankings=[], chats=[];
const query='会议记录';
const server=http.createServer(async (req,res)=>{
 try {
  assert.equal(req.method,'POST');
  assert.equal(req.headers.authorization,'Bearer mock-local-only');
  assert.equal(req.headers['user-agent'],'Lattice/0.6');
  const chunks=[];
  for await (const chunk of req) chunks.push(chunk);
  const raw=Buffer.concat(chunks);
  const json=data=>{res.writeHead(200,{'Content-Type':'application/json'});res.end(JSON.stringify(data))};
  if(req.url==='/v1/audio/transcriptions'){
   assert.match(req.headers['content-type'],/multipart\/form-data/);
   assert.ok(raw.includes('mock-asr'));assert.ok(raw.includes('WAVE'));
   calls.push('asr');
   return json({text:'会议记录中的分机为 9215。'});
  }
  const data=JSON.parse(raw.toString('utf8'));
  const type=data.model.replace(/^mock-/,'');
  calls.push(type);
  if(type==='disabled-chat'){
   assert.equal(req.url,'/v1/chat/completions');
   res.writeHead(401,{'Content-Type':'application/json'});
   return res.end(JSON.stringify({code:'API_KEY_DISABLED',message:'disabled mock-local-only'}));
  }
  if(type==='embedding'){
   assert.equal(req.url,'/v1/embeddings');
   const inputs=Array.isArray(data.input)?data.input:[data.input];
   return json({data:inputs.map((_,index)=>({index,embedding:[0.2,0.3,0.7,0.1]}))});
  }
  if(type==='rerank'){
   assert.equal(req.url,'/v1/rerank');assert.ok(data.documents.length>=2);
   rankings.push(data);
   return json({results:data.documents.map((_,i)=>({index:data.documents.length-1-i,relevance_score:1/(i+1)}))});
  }
  assert.equal(req.url,'/v1/chat/completions');
  if(type==='vllm'){
   assert.ok(data.messages.some(m=>Array.isArray(m.content)&&m.content.some(v=>v.type==='image_url')));
  }else{assert.equal(type,'chat');chats.push(data.messages)}
  const message={role:'assistant',content:type==='vllm'?'会议记录中的项目编号为 5391。':'OK'};
  if(!data.stream)return json({choices:[{index:0,message,finish_reason:'stop'}]});
  res.writeHead(200,{'Content-Type':'text/event-stream; charset=utf-8'});
  res.write('data: '+JSON.stringify({choices:[{index:0,delta:message,finish_reason:null}]})+'\n\n');
  res.end('data: '+JSON.stringify({choices:[{index:0,delta:{},finish_reason:'stop'}]})+'\n\ndata: [DONE]\n\n');
 }catch(err){errors.push(err.message);console.error(err);res.writeHead(400);res.end('{}')}
});
(async()=>{
 let browser,page,child;
 try {
  await new Promise(ok=>server.listen(0,'127.0.0.1',ok));
  const endpoint='http://127.0.0.1:'+server.address().port+'/v1';
  const env={...process.env,NO_PROXY:'*',HTTP_PROXY:'',HTTPS_PROXY:'',LATTICE_EMBED_BASE_URL:'',LATTICE_EMBED_MODEL:'',LATTICE_EMBED_API_KEY:''};
  const localOnly=[
   'import runpy,sys',
   'def check(event,args):',
   '    if event=="socket.connect" and args[1][0]!="127.0.0.1": raise PermissionError("External socket blocked")',
   '    if event=="socket.getaddrinfo" and args[0] not in ("127.0.0.1","localhost"): raise PermissionError("External DNS blocked")',
   'sys.addaudithook(check)',
   'runpy.run_path("app.py",run_name="__main__")'
  ].join('\n');
  child=spawn(source?'python':path.join(build,'runtime/python.exe'),
   ['-B','-X','utf8','-u','-c',localOnly,'--desktop','--init-data','--data',tmp],
   {cwd:source?path.join(root,'Lattice'):path.join(build,'app'),windowsHide:true,env});
  child.stderr.pipe(process.stderr);
  console.log('Screenshots in',tmp);
  const url=(await new Promise((ok,fail)=>{child.stdout.once('data',ok);child.once('exit',fail)})).toString().trim();
  browser=await chromium.launch({channel:'msedge',headless:true,args:['--disable-background-networking']});
  page=await browser.newPage({viewport:{width:1280,height:860}});
  page.on('pageerror',e=>errors.push(e.message));
  await page.route('**/*',route=>new URL(route.request().url()).origin===new URL(url).origin?route.continue():route.abort());
  page.setDefaultTimeout(7500);
  await page.goto(url);
  const q=s=>page.locator(s),nav=k=>q('#rail [data-act=nav][data-id='+k+']').click();
  const cat=k=>q('[data-category='+k+']'),card=k=>q('.modelCard').filter({hasText:names[k]});
  const field=k=>q('dialog[open] [name='+k+']');
  const shot=name=>page.screenshot({path:path.join(tmp,name+'.png')});
  const save=async()=>{
   const dlg=await q('dialog[open]').elementHandle();
   await q('dialog[open] [type=submit]').click();
   await dlg.waitForElementState('hidden');
  };
  const toggle=async (type,on)=>{
   await cat(type).click();
   await card(type).locator('[data-act=toggle-model]').click();
   const state=page.waitForResponse(r=>new URL(r.url()).pathname==='/api/state');
   await save();
   const {data}=await (await state).json();
   const active=type==='embedding'?data.embeddings:data.reranker;
   assert.equal(Boolean(active),on);
   if(type==='embedding')await q('.notice').filter({hasText:on?'mock-embedding':'BM25'}).first().waitFor();
  };
  await q('[data-ready=true]').waitFor();
  await nav('models');await cat('all').click();
  await shot('first');
  const total=await q('.modelCard').count();
  // Changing protocols should select a compatible endpoint and discard incompatible draft fields.
  await q('[data-act=new-model]').first().click();
  await field('vendor').selectOption('anthropic');
  assert.equal(await field('provider').inputValue(),'anthropic');
  assert.match(await field('url').inputValue(),/api\.anthropic\.com/);
  await field('api_key').fill('mock-discard');await field('model').fill('mock-draft');
  await field('type').selectOption('rerank');
  assert.equal(await field('api_key').inputValue(),'');
  assert.equal(await field('model').inputValue(),'');
  assert.equal(await field('provider').inputValue(),'openai');
  await field('vendor').selectOption('cohere');
  assert.match(await field('url').inputValue(),/api\.cohere\.com/);
  await page.keyboard.press('Escape');
  assert.equal(calls.length,0);
  const counts={};
  for(const type of Object.keys(names)){
   await cat(type).click();
   counts[type]=await q('.modelCard').count();
   if(type==='chat')await cat('all').click();
   await q('[data-act=new-model]').first().click();
   assert.equal(await field('type').inputValue(),type);
   await field('name').fill(names[type]);await field('url').fill(endpoint);
   await field('model').fill('mock-'+type);await field('api_key').fill('mock-local-only');
   const before=calls.length;
   await q('dialog[open] [data-act=test-model]').click();
   await q('#probeResult').filter({hasText:'成功'}).waitFor();
   assert.ok(calls.slice(before).includes(type),'Probe did not reach '+type+' service');
   if(type==='embedding'||type==='vllm')await shot('add-'+type);
   await save();await card(type).waitFor();
   assert.equal(await q('.modelCard').count(),type==='chat'?total+1:counts[type]+1);
   assert.match(await cat(type).innerText(),new RegExp(String(counts[type]+1)));
  }
  console.log('All five connection tests passed');
  await cat('all').click();
  assert.equal(await q('.modelCard').count(),total+5);
  assert.doesNotMatch(await q('#main').innerText(),/mock-local-only/);
  await shot('all');
  await card('chat').locator('[data-act=edit-model]').click();
  assert.ok(await field('type').isDisabled());
  assert.equal(await field('api_key').inputValue(),'');
  await field('url').fill(endpoint+'/changed');
  const beforeEdit=calls.length;
  await q('dialog[open] [data-act=test-model]').click();
  await q('#probeResult.failed').filter({hasText:'密钥'}).waitFor();
  assert.equal(calls.length,beforeEdit);
  await field('url').fill(endpoint);
  await q('dialog[open] [data-act=test-model]').click();
  await q('#probeResult.success').waitFor();
  assert.equal(calls.length,beforeEdit+1);
  // A rejected upstream key should explain the problem without exposing its value.
  await field('model').fill('mock-disabled-chat');
  await q('dialog[open] [data-act=test-model]').click();
  await q('#probeResult.failed').filter({hasText:'密钥已停用'}).waitFor();
  const disabledError=await q('#probeResult').innerText();
  assert.match(disabledError,/API_KEY_DISABLED/);
  assert.doesNotMatch(disabledError,/mock-local-only/);
  assert.doesNotMatch(await q('dialog[open]').innerText(),/mock-local-only/);
  assert.equal(calls.length,beforeEdit+2);
  assert.equal(calls.at(-1),'disabled-chat');
  await field('model').fill('mock-chat');
  await q('dialog[open] [data-act=test-model]').click();
  await q('#probeResult.success').waitFor();
  assert.equal(calls.length,beforeEdit+3);
  await page.keyboard.press('Escape');
  await q('#modelSearch').fill('录音');
  await card('asr').waitFor();
  await card('chat').waitFor({state:'hidden'});
  assert.equal(await q('.modelCard').count(),1);
  await q('#modelSearch').fill('');
  await card('chat').waitFor();
  await toggle('embedding',true);await shot('embedding');
  await toggle('rerank',true);await shot('rerank');
  await cat('all').click();
  await page.setViewportSize({width:965,height:620});await shot('small');
  await page.setViewportSize({width:1280,height:860});
  // Exercise all saved configurations through a real knowledge import and Agent turn.
  await nav('knowledge');
  await q('[data-k-act=new]').first().click();await field('name').fill('会议档案');
  for(const key of ['wiki','graph'])await q('dialog[open] [name=modes][value='+key+']').uncheck();
  await save();
  const start=calls.length;
  await q('.kb-docs input[type=file]').setInputFiles([
   {name:'白板.png',mimeType:'image/png',buffer:Buffer.from('89504e470d0a1a0a','hex')},
   {name:'现场录音.wav',mimeType:'audio/wav',buffer:Buffer.from('RIFF0000WAVE')}
  ]);
  for(const type of ['vllm','asr']){
   await q('.kb-media-url').filter({hasText:'mock-'+type}).waitFor();
   assert.equal(await field('media_model').locator('option:checked').innerText(),names[type]);
   assert.match(await q('dialog[open]').innerText(),/向量/);
   assert.ok(!calls.slice(start).includes(type),'Media service called before confirmation');
   await save();
  }
  await q('.kb-docname').nth(1).waitFor();
  assert.deepEqual(calls.slice(start),['vllm','embedding','asr','embedding']);
  await q('.kb-tab[data-k-id=search]').click();
  await q('.kb-search input[type=search]').fill(query);
  await q('.kb-search [type=submit]').click();
  await q('.kb-result').nth(1).waitFor();
  assert.equal(rankings.at(-1).query,query);
  assert.deepEqual(await q('.kb-result p').allTextContents(),rankings.at(-1).documents.slice().reverse());
  assert.match(await q('.kb-results').innerText(),/初始检索得分/);
  await shot('media-search');
  await q('[data-k-act=agent]').click();await field('name').fill('会议助手');
  await field('model_id').selectOption({label:names.chat});await save();
  await q('#question').fill(query);await q('#question').press('Enter');
  await q('.assistantReply .markdown').filter({hasText:'OK'}).waitFor();
  await q('#question:enabled').waitFor();
  assert.deepEqual(calls.slice(-3),['embedding','rerank','chat']);
  const context=chats.at(-1).at(-1).content;
  assert.match(context,/9215/);assert.match(context,/5391/);assert.doesNotMatch(context,/星桥/);
  console.log('Confirmed media import, embedding, rerank and scoped Agent context passed');
  await nav('models');
  await toggle('rerank',false);await toggle('embedding',false);
  await nav('knowledge');
  for(const [name,mode] of [['内部说明','wiki'],['技术关系','graph']]){
   await q('[data-k-act=new]').first().click();await field('name').fill(name);
   for(const key of ['wiki','graph','rag'])if(key!==mode)await q('dialog[open] [name=modes][value='+key+']').uncheck();
   await save();await q('[data-k-act=back]').click();
  }
  await nav('agents');await q('[data-act=new-agent]').first().click();
  const options=await field('model_id').locator('option').allTextContents();
  assert.ok(options.includes(names.chat));
  for(const key of ['embedding','rerank','vllm','asr'])assert.ok(!options.includes(names[key]));
  const kb=name=>q('dialog[open] label').filter({hasText:name}).locator('input[name=kb_ids]');
  const checked=async keys=>{
   const active=q('dialog[open] [name=modes]:visible');
   assert.deepEqual(new Set(await active.evaluateAll(inputs=>inputs.map(i=>i.value))),new Set(keys));
   assert.equal(await active.evaluateAll(inputs=>inputs.every(i=>i.checked)),true);
  };
  await kb('内部说明').check();await checked(['wiki']);
  await kb('技术关系').check();await checked(['wiki','graph']);await shot('agent');
  assert.ok(await field('follow_modes').isChecked());
  await q('dialog[open] [name=modes][value=graph]').uncheck();
  assert.ok(!(await field('follow_modes').isChecked()));
  await field('follow_modes').check();await checked(['wiki','graph']);
  await kb('内部说明').uncheck();await checked(['graph']);
  await field('name').fill('关系助手');await save();
  const agentCard=q('.card').filter({hasText:'关系助手'});
  await agentCard.waitFor();
  assert.match(await agentCard.innerText(),/知识图谱/);
  assert.doesNotMatch(await agentCard.innerText(),/Wiki|RAG/);
  await nav('knowledge');
  await q('.kb-tile').filter({hasText:'技术关系'}).locator('[data-k-act=modes]').click();
  await q('dialog[open] [name=modes][value=wiki]').check();
  await save();
  await nav('agents');await agentCard.locator('[data-act=edit-agent]').click();
  assert.ok(await field('follow_modes').isChecked());
  await checked(['wiki','graph']);
  await q('dialog[open] [name=modes][value=wiki]').uncheck();await save();
  await agentCard.locator('[data-act=edit-agent]').click();
  assert.ok(!(await field('follow_modes').isChecked()));
  assert.ok(!(await q('dialog[open] [name=modes][value=wiki]').isChecked()));
  assert.ok(await q('dialog[open] [name=modes][value=graph]').isChecked());
  assert.deepEqual(errors,[]);
  console.log('PASS: category defaults, counts, search, model toggles, chat-only agents and bound retrieval modes');
 }catch(err){
  console.error(err);process.exitCode=1;
  if(page){console.error(await page.locator('body').innerText());await page.screenshot({path:path.join(tmp,'error.png')})}
 }finally{child?.stdin.end();if(browser)await browser.close();server.close()}
})();
