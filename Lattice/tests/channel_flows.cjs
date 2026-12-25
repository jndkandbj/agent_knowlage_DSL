'use strict';
// Exercise the real channel settings service offline. No channel is started or authorized.
const {chromium}=require('playwright'), {spawn}=require('node:child_process');
const path=require('node:path'), fs=require('node:fs'), assert=require('node:assert/strict');
const root=path.resolve(__dirname,'../..'), build=process.env.LATTICE_TEST_BUILD||path.join(root,'Lattice-Windows');
const source=process.argv.includes('--source'), tmp=fs.mkdtempSync(path.join(root,'.work','channel-flows-'));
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
  page=await browser.newPage({viewport:{width:1310,height:900}});
  page.setDefaultTimeout(8000);
  const errors=[],saved=[];
  page.on('pageerror',e=>errors.push(e.message));
  await page.route('**/*',route=>{
    const req=route.request(), uri=new URL(req.url());
    if(uri.origin!==new URL(url).origin)return route.abort();
    if(uri.pathname==='/api/channels'&&req.postDataJSON()?.action==='save')saved.push(req.postDataJSON());
    return route.continue();
  });
  const q=s=>page.locator(s),nav=id=>q('[data-act=nav][data-id='+id+']').click();
  const channel=id=>q('[data-ch-kind='+id+']'),click=act=>q('[data-ch-act='+act+']').click();
  const target=id=>q('[name=target_type][value='+id+']'),select=id=>q('[name='+id+'_id]');
  const confirm=()=>q('dialog[open] button[type=submit]').click(),preview=()=>q('dialog[open] .scriptPreview');
  const shot=name=>page.screenshot({path:path.join(root,'.work','Lattice-channel-'+name+'.png')});
  const waitBound=async(kind,type)=>channel(kind).filter({hasText:'未启动 · '+type}).waitFor();
  const submit=async kind=>{
    await click('save');await preview().waitFor();
    assert.match(await preview().textContent(),/ask\("资料助手"/);
    assert.match(await q('dialog[open]').innerText(),/当前 Windows 用户权限/);
    await confirm();await waitBound(kind,'工作流');
    assert.equal(saved.at(-1).target_type,'flow');
    assert.equal(saved.at(-1).confirmed,true);
    assert.ok(!('agent_id' in saved.at(-1)));
  };
  await page.goto(url);await q('[data-ready=true]').waitFor();
  await nav('agents');await q('[data-act=bind-agent]').first().click();
  assert.match(await q('.ch-intent').innerText(),/正在为「资料助手」设置消息渠道/);
  assert.equal(await select('agent').locator('option:checked').textContent(),'资料助手');
  await channel('feishu').click();
  assert.equal(await select('agent').locator('option:checked').textContent(),'资料助手');
  await nav('flows');await q('[data-act=open-flow]').first().click();await q('[data-act=bind-flow]').click();
  assert.match(await q('.ch-intent').innerText(),/正在为「资料查询与验收核对」设置消息渠道/);
  assert.equal(await target('flow').isChecked(),true);
  assert.match(await select('flow').locator('option:checked').textContent(),/资料查询与验收核对/);
  await nav('channels');
  await select('agent').selectOption({label:'资料助手'});await click('save');await waitBound('ilink','智能体');
  assert.ok(!('flow_id' in saved[0]));assert.equal(saved[0].target_type,'agent');
  assert.match(await q('.ch-kbs').innerText(),/星桥/);
  await target('flow').check();await select('flow').selectOption({index:1});
  assert.match(await q('.ch-flow-info').innerText(),/资料助手.*验收专员/);
  await click('preview');await preview().waitFor();
  const script=await preview().textContent();
  await confirm();await q('dialog[open]').waitFor({state:'detached'});
  await click('save');await preview().waitFor();
  assert.equal(await preview().textContent(),script);
  assert.match(await q('dialog[open]').innerText(),/仅限扫码本人/);
  await shot('review');await page.keyboard.press('Escape');await q('dialog[open]').waitFor({state:'detached'});
  assert.equal(saved.length,1);
  await submit('ilink');assert.equal(saved.at(-1).script,script);assert.deepEqual(saved.at(-1).allowed,[]);
  await page.reload();await q('[data-ready=true]').waitFor();await nav('channels');await select('flow').waitFor();
  assert.equal(await select('flow').inputValue(),saved.at(-1).flow_id);
  for(const kind of ['feishu','wechat']){
    await channel(kind).click();await target('flow').check();
    await select('flow').selectOption({index:1});await q('[name=allowed]').fill('user1，user2');
    await q('[name=token]').fill('offline-placeholder');
    if(kind==='feishu'){
      await q('[name=app_id]').fill('test-application');await q('[name=app_secret]').fill('test-only');
    }
    await submit(kind);assert.deepEqual(saved.at(-1).allowed,['user1','user2']);
    assert.equal(await q('[name=token]').inputValue(),'');
    if(kind==='feishu'){
      await target('agent').check();await select('agent').selectOption({label:'资料助手'});
      await click('save');await waitBound(kind,'智能体');
      assert.equal(saved.at(-1).token,'');assert.equal(saved.at(-1).app_secret,'');
      assert.equal(await q('[name=allowed]').inputValue(),'user1\nuser2');
    }
  }
  await channel('ilink').click();await page.mouse.move(0,0);await shot('flow');
  await nav('flows');await q('[data-act=open-flow]').click();
  await q('#script').fill(script+'\n# 新版本');
  await q('[data-act=save-flow]').click();await q('#saveState').filter({hasText:'已保存'}).waitFor();
  await q('[data-act=flow-home]:enabled').waitFor();await nav('channels');
  await q('.ch-review').waitFor();await channel('wechat').click();
  assert.ok(await q('[data-ch-act=start]').isDisabled());await q('.ch-review').waitFor();
  await submit('wechat');assert.match(saved.at(-1).script,/新版本/);
  assert.ok(await q('[data-ch-act=start]').isEnabled());
  await page.setViewportSize({width:965,height:620});
  assert.ok(await q('.ch-view').evaluate(el=>el.scrollWidth<=el.clientWidth));
  await click('clear');await confirm();await q('[data-ch-act=clear]').waitFor({state:'detached'});
  assert.deepEqual(errors,[]);
  console.log('Agent and workflow entry prefill, channel binding, workflow preview, confirmation, saved credentials, script changes and Agent fallback PASS');
 }catch(e){
  if(page)await page.screenshot({path:path.join(tmp,'error.png')});
  console.error(tmp,e);process.exitCode=1;
 }finally{if(browser)await browser.close();child.stdin.end()}
})();
