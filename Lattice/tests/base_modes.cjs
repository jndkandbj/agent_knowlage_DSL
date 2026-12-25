'use strict';
// Browser test with a real, temporary local knowledge database. No service credentials.
const {chromium}=require('playwright'), {spawn}=require('node:child_process');
const fs=require('node:fs'),path=require('node:path'), assert=require('node:assert/strict');
const root=path.resolve(__dirname,'../..'),build=process.env.LATTICE_TEST_BUILD||path.join(root,'Lattice-Windows');
const tmp=fs.mkdtempSync(path.join(root,'.work','modes-')),source=process.argv.includes('--source');
const child=spawn(source?'python':path.join(build,'runtime/python.exe'),['-B','-X','utf8','-u','app.py','--desktop','--init-data','--data',tmp],
  {cwd:source?path.join(root,'Lattice'):path.join(build,'app'),windowsHide:true,env:{...process.env,LATTICE_EMBED_BASE_URL:'',LATTICE_EMBED_MODEL:'',LATTICE_EMBED_API_KEY:''}});
child.stderr.pipe(process.stderr);
(async()=>{
 let browser,page;
 try {
  const url=(await new Promise((ok,fail)=>{child.stdout.once('data',ok);child.once('exit',fail)})).toString().trim();
  browser=await chromium.launch({channel:'msedge',headless:true});
  page=await browser.newPage({viewport:{width:1140,height:790}});
  const errors=[],uploads=[];
  page.on('pageerror',e=>errors.push(e.message));
  let fakeModels=false;
  await page.route('**/*',async route=>{
   const req=route.request(),target=new URL(req.url());
   if(target.origin!==new URL(url).origin)return route.abort();
   if(target.pathname==='/api/state' && fakeModels){
    const r=await route.fetch(),data=await r.json();
    data.data.models.push(...['vllm','asr'].map(type=>({name:'模拟 '+type,type,id:type,url:'https://example.invalid/'+type})));
    data.data.embeddings=true;
    data.data.reranker='rerank';
    return route.fulfill({json:data});
   }
   if(target.pathname==='/api/kb'&&req.postDataJSON().fn==='import_file'){
    uploads.push(req.postDataJSON().args);
    return route.fulfill({json:{data:true}});
   }
   return route.continue();
  });
  page.setDefaultTimeout(6500);
  await page.goto(url);
  const q=s=>page.locator(s),act=k=>q('[data-k-act='+k+']'),tab=k=>q('.kb-tab[data-k-id='+k+']').click();
  const check=m=>q('.kb-dialog [name=modes][value='+m+']');
  const save=()=>q('dialog[open] button[type=submit]').click();
  const confirm=async()=>{await save();await q('dialog[open]').waitFor({state:'hidden'})};
  const tags=()=>q('.kb-head .kb-modes .kb-tag').allInnerTexts();
  const screenshot=name=>page.screenshot({path:path.join(tmp,name+'.png')});
  console.log(tmp);
  await q('[data-ready=true]').waitFor();
  await q('[data-act=nav][data-id=knowledge]').click();
  await act('new').first().click();
  await q('dialog [name=name]').fill('技术知识库');
  assert.equal(await q('dialog [name=modes]:checked').count(),3);
  await screenshot('new');
  const all=['rag','wiki','graph'],names=['RAG','Wiki','知识图谱'];
  for(const m of all)await check(m).uncheck();
  await save();
  await q('.kb-error').filter({hasText:'至少选择'}).waitFor();
  await check('wiki').check();await confirm();
  assert.deepEqual(await tags(),['Wiki']);
  await act('paste').click();
  await q('dialog [name=title]').fill('零部件');
  await q('dialog [name=text]').fill('# 连接器\n连接器 -> 使用 -> 端子');
  await confirm();
  await tab('wiki');await act('edit').click();
  await q('.kb-editor').fill('连接器 77521');
  await act('save').click();await act('history').waitFor();
  for(let mask=1;mask<8;mask++){
   const matches=(_,idx)=>!!(mask&(1<<idx));
   await act('modes').click();
   await act('all-modes').click();
   assert.equal(await q('dialog [name=modes]:checked').count(),3);
   for(const m of all.filter((x,i)=>!matches(x,i)))await check(m).uncheck();
   await confirm();
   assert.deepEqual(await tags(),names.filter(matches));
   assert.equal(await q('.kb-tab[data-k-id=wiki]').count(),Number(!!(mask&2)));
   assert.equal(await q('.kb-tab[data-k-id=graph]').count(),Number(!!(mask&4)));
   assert.equal(await q('.kb-columns>span').count(),all.filter(matches).length+3);
   await tab('search');
   assert.deepEqual(await q('.kb-options input:checked').evaluateAll(items=>items.map(item=>item.value)),all.filter(matches));
   await q('.kb-search input[type=search]').fill('连接器');
   await q('.kb-search [type=submit]').click();
   await act('ref').first().waitFor();
   assert.deepEqual(new Set(await q('.kb-results .kb-tag').allInnerTexts()),new Set(names.filter(matches)));
  }
  await tab('wiki');await q('.kb-markdown').filter({hasText:'77521'}).waitFor();
  await act('back').click();
  const card=q('.kb-tile').filter({hasText:'技术知识库'});
  await card.locator('[data-k-act=modes]').click();
  await check('rag').uncheck();
  fakeModels=true;
  await confirm();
  assert.deepEqual(await card.locator('.kb-modes .kb-tag').allInnerTexts(),names.slice(1));
  await screenshot('cards');
  await card.locator('[data-k-act=open]').click();
  await act('paste').waitFor();
  assert.equal(await act('reindex').count(),0);
  await act('modes').click();await check('rag').check();
  assert.match(await q('.kb-mode-warning:visible').innerText(),/已有文档/);
  await q('dialog header [data-k-act=close]').click();
  await tab('search');assert.match(await q('.kb-search form').innerText(),/重排序/);
  assert.doesNotMatch(await q('.kb-search form').innerText(),/向量/);
  await tab('docs');
  const file=(name,mimeType)=>({name,mimeType,buffer:Buffer.from('test')});
  await q('.kb-docs input[type=file]').setInputFiles([file('示例.PNG','image/png'),file('片段.ogg','audio/ogg')]);
  const media=q('dialog [name=media_model]');
  assert.equal(await media.inputValue(),'vllm');
  assert.match(await q('.kb-media-url').innerText(),/example.invalid\/vllm/);
  await screenshot('image');
  await q('dialog header [data-k-act=close]').click();
  await q('.kb-media-url').filter({hasText:'/asr'}).waitFor();
  assert.equal(await media.inputValue(),'asr');
  assert.equal(uploads.length,0);
  await confirm();
  await q('.toast').filter({hasText:'已跳过'}).waitFor();
  assert.equal(uploads.length,1);
  assert.equal(uploads[0][1],'片段.ogg');
  assert.equal(uploads[0][3],'asr');
  assert.deepEqual(errors,[]);
  console.log('PASS: all 7 modes, indexing, retained Wiki, model notices, media confirmation and cancellation');
 }catch(err){
  console.error(err);process.exitCode=1;
  if(page){console.error(await page.locator('body').innerText());await page.screenshot({path:path.join(tmp,'error.png')})}
 }finally{child.stdin.end();if(browser)await browser.close()}
})();
