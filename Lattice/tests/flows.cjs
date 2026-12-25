'use strict';
// Exercise the library with a temporary desktop workspace and the built-in offline Agents.
const assert=require('node:assert/strict');
const {spawn}=require('node:child_process');
const fs=require('node:fs'), path=require('node:path');
const {chromium}=require('playwright');
const root=path.resolve(__dirname,'../..'), build=process.env.LATTICE_TEST_BUILD||path.join(root,'Lattice-Windows');
const source=process.argv.includes('--source'), tmp=fs.mkdtempSync(path.join(root,'.work','flows-'));
const child=spawn(source?'python':path.join(build,'runtime/python.exe'),
 ['-B','-X','utf8','-u','app.py','--desktop','--init-data','--data',tmp],{
  cwd:source?path.join(root,'Lattice'):path.join(build,'app'),windowsHide:true,
  env:{...process.env,LATTICE_EMBED_BASE_URL:'',LATTICE_EMBED_MODEL:'',LATTICE_EMBED_API_KEY:''}
 });
child.stderr.pipe(process.stderr);
(async()=>{
 let browser,page;
 try{
  const url=String(await new Promise((ok,fail)=>{
   child.stdout.once('data',ok);child.once('error',fail);child.once('exit',fail)
  })).trim();
  browser=await chromium.launch({channel:'msedge',headless:true});
  page=await browser.newPage({viewport:{width:1360,height:840}});
  page.setDefaultTimeout(8500);
  const errors=[];
  page.on('pageerror',e=>errors.push(e.message));
  await page.route('**/*',route=>new URL(route.request().url()).origin===new URL(url).origin?route.continue():route.abort());
  const q=s=>page.locator(s), act=(a,scope=page)=>scope.locator('[data-act="'+a+'"]');
  const row=name=>q('.flowRow').filter({has:page.getByText(name,{exact:true})});
  const fill=(k,v)=>q('dialog[open] [name='+k+']').fill(v);
  const confirm=()=>q('dialog[open] button[type=submit]').click();
  const home=()=>act('flow-home').click();
  const scope=k=>q('[data-flow-scope='+k+']').click();
  const more=async(name,key)=>{await act('more-flow',row(name)).click();await act(key,q('#flowMenu')).click()};
  const count=async n=>page.waitForFunction(expected=>document.querySelectorAll('.flowRow').length===expected&&document.querySelector('#flowRows'),n);
  const original='资料查询与验收核对', name='技术要求复核', copy='技术要求复核 · 第二版';
  await page.goto(url);await q('[data-ready=true]').waitFor();await q('[data-id=flows]').click();
  await count(1);assert.match(await row(original).innerText(),/资料助手.*验收专员/);
  await act('new-flow').click();await fill('name',name);await fill('folder','研发');
  await fill('description','核对上线条件');await fill('tags','交付，内测,交付');
  await q('dialog [name=favorite]').check();await confirm();
  await q('#script').fill('result = ');await q('#script').press('End');
  await act('insert-agent').click();await q('dialog [name=agent]').selectOption({label:'资料助手'});
  await q('dialog [name=stable]').check();await confirm();
  await page.waitForFunction(()=>document.querySelector('#script')?.value.includes('ask('));
  const script=await q('#script').inputValue();assert.match(script,/^result = ask\("[a-f0-9]+", question\)$/);
  await q('#flowQ').fill('星桥项目何时内测？');await act('save-flow').click();
  await q('#saveState').filter({hasText:'已保存'}).waitFor();await home();await count(2);
  await scope('favorite');await count(1);await q('#flowSearch').fill('资料助手');await count(1);
  await q('#flowFolder').selectOption('研发');await q('#flowStatus').selectOption('none');
  await act('open-flow',row(name)).click();await q('#script').fill('result = "未保存"');await home();
  await q('dialog[open] [data-close]').first().click();
  assert.match(await q('#script').inputValue(),/未保存/);
  await home();await confirm();await count(1);
  assert.equal(await q('#flowSearch').inputValue(),'资料助手');
  assert.equal(await q('#flowFolder').inputValue(),'研发');
  await q('#flowStatus').selectOption('');await q('#flowSearch').fill('内测');
  await act('quick-run-flow',row(name)).click();await q('dialog[open] .scriptPreview').waitFor();
  await page.keyboard.press('Escape');await home();await count(1);
  assert.match(await row(name).innerText(),/未运行/);
  await act('quick-run-flow',row(name)).click();await confirm();await q('.finalHead').waitFor();await home();
  await row(name).filter({hasText:'已完成'}).waitFor();
  await act('recent-flow',row(name)).click();await act('view-run').click();
  await q('.finalHead').waitFor();assert.match(await q('#flowOutput').innerText(),/6 月 18 日/);
  await home();await more(name,'edit-flow');await fill('description','发布前检查');await confirm();
  await row(name).filter({hasText:'发布前检查'}).waitFor();
  await more(name,'copy-flow');await fill('name',copy);await confirm();await q('#script').waitFor();
  assert.equal(await q('#script').inputValue(),script);assert.equal(await q('#flowQ').inputValue(),'星桥项目何时内测？');
  await home();await count(2);assert.match(await row(copy).innerText(),/未运行/);
  await q('#flowFolder').selectOption('');await count(3);await q('#flowSort').selectOption('run');
  assert.match(await q('.flowRow').first().innerText(),/已完成/);
  await q('#flowStatus').selectOption('done');await count(1);
  await q('#flowSearch').fill('未找到的工作流');await act('reset-flow').click();await count(3);
  await q('#flowSearch').fill('交付');await count(2);await q('#flowAll').check();
  await act('move-flows').click();await fill('folder','交付中心');await confirm();
  await row(copy).filter({hasText:'交付中心'}).waitFor();await q('#flowFolder').selectOption('交付中心');
  await count(2);await q('#flowAll').check();await act('archive-flows').click();await confirm();
  await count(0);await scope('archived');await count(2);
  await q('#flowAll').check();await act('archive-flows').click();await confirm();
  await count(0);await scope('all');await count(2);
  await more(name,'runs-flow');await q('.runRow').waitFor();await home();
  await q('#flowSearch').fill('');await q('#flowFolder').selectOption('');await count(3);
  assert.match(await row(original).innerText(),/未分组/);
  await act('favorite-flow',row(copy)).click();await row(copy).locator('[aria-pressed=true]').waitFor();
  await more(copy,'archive-flow');await count(2);await scope('archived');await count(1);
  await more(copy,'archive-flow');await count(0);await scope('all');await count(3);
  await page.setViewportSize({width:965,height:620});
  assert.ok(await q('.page').evaluate(el=>el.scrollWidth<=el.clientWidth));
  await more(copy,'delete-flow');await confirm();await count(2);
  await page.reload();await q('[data-ready=true]').waitFor();await q('[data-id=flows]').click();await count(2);
  await scope('favorite');await count(1);assert.match(await row(name).innerText(),/交付中心/);
  assert.match(await row(name).innerText(),/已完成/);
  assert.deepEqual(errors,[]);
  console.log('Workflow library, filters, stable Agent IDs, history, duplication and batch management PASS');
 }catch(error){
  if(page)await page.screenshot({path:path.join(root,'.work','flows-error.png')});
  console.error(error);process.exitCode=1
 }finally{if(browser)await browser.close();child.stdin.end()}
})();
