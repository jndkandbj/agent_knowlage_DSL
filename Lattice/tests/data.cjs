'use strict';
// Exercise manual backup and confirmed restoration against a disposable profile.
const {chromium}=require('playwright');
const {spawn}=require('node:child_process');
const fs=require('node:fs');
const os=require('node:os');
const path=require('node:path');
const assert=require('node:assert/strict');

const tmp=fs.mkdtempSync(path.join(os.tmpdir(),'lattice-data-'));
const data=path.join(tmp,'data');
const child=spawn('python',['-B','-X','utf8','-u','app.py','--desktop','--init-data','--data',data],{
 cwd:path.resolve(__dirname,'..'),windowsHide:true,
 env:{...process.env,LATTICE_EMBED_BASE_URL:'',LATTICE_EMBED_MODEL:'',LATTICE_EMBED_API_KEY:''}
});
child.stderr.pipe(process.stderr);

(async()=>{
 let browser,page;
 try{
  const url=String(await new Promise((resolve,reject)=>{
   child.stdout.once('data',resolve);child.once('error',reject);
   child.once('exit',code=>reject(new Error('Lattice exited before startup: '+code)));
  })).trim();
  browser=await chromium.launch({channel:'msedge',headless:true});
  page=await browser.newPage({viewport:{width:1280,height:850}});
  page.setDefaultTimeout(10000);
  const errors=[];page.on('pageerror',error=>errors.push(error.message));
  await page.route('**/*',route=>new URL(route.request().url()).origin===new URL(url).origin?route.continue():route.abort());
  await page.goto(url);await page.locator('body[data-ready=true]').waitFor();
  const q=selector=>page.locator(selector);
  const api=(action,data={})=>page.evaluate(({action,data})=>api(action,data),{action,data});
  await q('#rail [data-act=nav][data-id=models]').click();
  await q('.settingsTabs [data-id=data]').click();
  await q('#dataStatus').waitFor();
  assert.equal(await q('#dataStatus').locator('code').first().innerText(),data);

  await api('preferences',{text:'BACKUP_BASELINE'});
  const [backupResponse]=await Promise.all([
   page.waitForResponse(response=>response.url().endsWith('/api/data')&&response.request().postDataJSON()?.op==='backup'),
   q('[data-act=backup-data]').click()
  ]);
  assert.equal(backupResponse.status(),200,await backupResponse.text());
  await q('.settingRow').filter({hasText:'手动备份'}).waitFor();
  const first=await api('data');
  const backup=first.backups.find(item=>item.reason==='manual');
  assert.ok(backup,'Manual backup was not listed');
  await api('preferences',{text:'AFTER_BACKUP'});

  const restoreButton=q('.settingRow').filter({hasText:backup.id}).locator('[data-act=restore-data]');
  await restoreButton.click();
  const confirmation=q('dialog[open] [name=confirmation]');
  await confirmation.waitFor();
  await q('dialog[open] [data-close]').first().click();
  await page.waitForFunction(()=>!document.querySelector('dialog[open]'));
  assert.equal((await api('preferences',{})).text,'AFTER_BACKUP','Cancel changed the current data');

  await restoreButton.click();
  await q('dialog[open] [name=confirmation]').fill('恢复');
  await q('dialog[open] [type=submit]').click();
  await page.waitForFunction(()=>!document.querySelector('dialog[open]'));
  assert.equal((await api('preferences',{})).text,'BACKUP_BASELINE','Restored data did not match the snapshot');
  const restored=await api('data');
  assert.ok(restored.backups.some(item=>item.reason==='before-restore'),'Pre-restore safety snapshot is missing');
  assert.equal(restored.recovered,false);

  await page.setViewportSize({width:390,height:844});
  await q('#dataStatus').waitFor();
  const width=await page.evaluate(()=>({viewport:document.documentElement.clientWidth,content:document.documentElement.scrollWidth}));
  assert.ok(width.content<=width.viewport+1,'Backup page overflows at narrow width: '+JSON.stringify(width));
  assert.deepEqual(errors,[]);
  console.log('PASS data path, manual backup, cancelled restore, confirmed restore, safety snapshot and narrow layout');
 }catch(error){
  console.error(error);process.exitCode=1;
  if(page){console.error(await page.locator('body').innerText());await page.screenshot({path:path.join(tmp,'data-error.png')})}
 }finally{
  if(browser)await browser.close();
  child.stdin.end();
  const timeout=setTimeout(()=>child.kill(),5000);timeout.unref();
 }
})();
