'use strict';
// Run from source with node tests/settings.cjs. Only temporary data is used.
const {chromium}=require('playwright'),{spawn,spawnSync}=require('node:child_process');
const fs=require('node:fs'),os=require('node:os'),path=require('node:path'),assert=require('node:assert/strict');
const tmp=fs.mkdtempSync(path.join(os.tmpdir(),'lattice-settings-'));
const project=path.join(tmp,'示例项目'),file=path.join(project,'.agents','skills','review','SKILL.md');
fs.mkdirSync(project);
function makeZip(target,entries){
 const code='import sys,zipfile; z=zipfile.ZipFile(sys.argv[1],"w"); '+
  Object.entries(entries).map(([name,content])=>`z.writestr(${JSON.stringify(name)},${JSON.stringify(content)})`).join('; ')+'; z.close()';
 const result=spawnSync('python',['-c',code,target],{encoding:'utf8'});
 if(result.status!==0)throw Error(result.stderr||'无法创建 ZIP 测试文件')
}
const child=spawn('python',['-B','-X','utf8','-u','app.py','--desktop','--data',path.join(tmp,'data')],{
 cwd:path.resolve(__dirname,'..'),windowsHide:true,env:{...process.env,LATTICE_EMBED_MODEL:'',LATTICE_EMBED_BASE_URL:'',LATTICE_EMBED_API_KEY:''}
});
child.stderr.pipe(process.stderr);
(async()=>{
 let browser,page;
 const errors=[];
 try{
  const url=String(await new Promise((ok,fail)=>{child.stdout.once('data',ok);child.once('exit',fail)})).trim();
  browser=await chromium.launch({channel:'msedge',headless:true});
  page=await browser.newPage({viewport:{width:1200,height:780}});
  page.setDefaultTimeout(5000);
  page.on('pageerror',e=>errors.push(e.message));
  await page.route('**/*',r=>new URL(r.request().url()).origin===new URL(url).origin?r.continue():r.abort());
  await page.goto(url);
  const q=s=>page.locator(s),click=act=>q('[data-act="'+act+'"]').click();
  const nav=id=>q('#rail [data-id="'+id+'"]').click(),tab=id=>q('.settingsTabs [data-id="'+id+'"]').click();
  const field=name=>q('dialog[open] [name="'+name+'"]');
  const save=async()=>{
   const d=await q('dialog[open]').last().elementHandle();
   await q('dialog[open] [type=submit]').last().click();await d.waitForElementState('hidden')
  };
  const shot=async name=>{
   if(process.env.LATTICE_SETTINGS_SHOTS)await page.screenshot({path:path.join(process.env.LATTICE_SETTINGS_SHOTS,name+'.png')})
  };
  await q('body[data-ready=true]').waitFor();
  assert.equal(await q('#rail .railfoot button').innerText(),'设置');
  await nav('models');await q('.modelCard').waitFor();await shot('models');
  await click('new-model');await field('name').fill('本地测试');await field('url').fill('http://127.0.0.1:1');
  await field('model').fill('mock');await save();
  await q('.modelCard').filter({hasText:'本地测试'}).waitFor();
  await tab('mcp');await click('new-mcp');
  await field('name').fill('工具箱');await field('command').fill('node.exe');
  await field('args').fill('C:\\Project Tools\\server.js\n--example');await save();
  await click('edit-mcp');assert.equal(await field('args').inputValue(),'C:\\Project Tools\\server.js\n--example');
  await field('name').fill('项目工具箱');await save();
  await q('.settingRow').filter({hasText:'项目工具箱'}).waitFor();
  await nav('agents');await click('new-agent');await field('name').fill('评审助手');
  await field('model_id').selectOption({label:'本地测试'});
  await q('[name=tools][value=mcp]').check();await field('mcp_ids').check();
  await q('[name=tools][value=skills]').check();await save();
  await q('.card').filter({hasText:'评审助手'}).waitFor();
  await nav('models');await tab('mcp');await q('.settingUsers [data-act=edit-agent]').waitFor();
  await click('toggle-mcp');await q('[role=switch][aria-checked=false]').waitFor();await shot('mcp');
  await click('remove-mcp');await q('dialog').filter({hasText:'服务仍在使用'}).waitFor();await save();
  await q('.settingUsers [data-act=edit-agent]').click();assert.ok(await field('mcp_ids').isChecked());
  await q('[name=tools][value=mcp]').uncheck();await save();await page.getByText('未绑定 Agent').waitFor();
  await click('bind-mcp');await save();assert.ok(await field('mcp_ids').isChecked());
  await q('dialog .dialogfoot [data-close]').click();
  await click('remove-mcp');await save();await page.getByText('还没有 MCP 服务').waitFor();
  const mcpZip=path.join(tmp,'demo-mcp.zip');
  makeZip(mcpZip,{'demo-mcp/server.py':'print("stdio")','demo-mcp/README.md':'Install dependencies manually.'});
  const mcpPicker=page.waitForEvent('filechooser');await click('import-mcp-zip');await (await mcpPicker).setFiles(mcpZip);
  await field('name').waitFor();assert.equal(await field('command').inputValue(),'python');
  assert.equal(await field('args').inputValue(),'server.py');await save();
  await q('.settingRow').filter({hasText:'demo-mcp'}).waitFor();
  const managed=await page.evaluate(()=>api('state'));
  const importedMcp=managed.mcp_servers.find(item=>item.name==='demo-mcp');
  assert.ok(fs.existsSync(path.join(importedMcp.cwd,'server.py')));
  assert.equal(fs.readFileSync(path.join(importedMcp.cwd,'README.md'),'utf8'),'Install dependencies manually.');
  await click('remove-mcp');await save();
  await tab('skills');
  const skillZip=path.join(tmp,'review-package.zip');
  makeZip(skillZip,{'review-package/SKILL.md':'# Packaged review\nRead the checklist first.','review-package/references/checklist.md':'Check facts and cite sources.'});
  await click('new-skill');
  const skillPicker=page.waitForEvent('filechooser');await q('#importSkillZip').click();await (await skillPicker).setFiles(skillZip);
  await q('.settingRow').filter({hasText:'review-package'}).waitFor();
  assert.equal(fs.readFileSync(path.join(tmp,'data','skills','review-package','references','checklist.md'),'utf8'),'Check facts and cite sources.');
  await click('remove-skill');await save();
  await click('skill-project');await field('project').fill(project);await save();
  await click('new-skill');
  await q('dialog [type=file]').setInputFiles({name:'review.md',mimeType:'text/markdown',buffer:Buffer.from('# 检查清单')});
  await q('dialog [name=name][type=text]').waitFor();
  await q('#previewSkill').click();await q('.skillPreview h1').waitFor();await save();
  await q('.settingRow').waitFor();assert.equal(fs.readFileSync(file,'utf8'),'# 检查清单');
  await click('edit-skill');await field('content').fill('核对测试记录');await save();
  assert.equal(fs.readFileSync(file,'utf8'),'核对测试记录');
  await click('toggle-skill');await q('[role=switch][aria-checked=false]').waitFor();await shot('skills');
  await click('refresh-skills');await q('[role=switch][aria-checked=false]').waitFor();
  await click('toggle-skill');await q('[role=switch][aria-checked=true]').waitFor();
  await page.setViewportSize({width:430,height:760});await shot('narrow');
  assert.ok(await q('.settingsPage').evaluate(el=>el.scrollWidth<=el.clientWidth));
  await q('.settingsFilter input').fill('xyz');await page.getByText('没有匹配的结果').waitFor();
  await q('.settingsFilter input').fill('review');await click('remove-skill');await save();
  await page.getByText('项目中还没有 Skill').waitFor();assert.ok(!fs.existsSync(file));
  assert.deepEqual(errors,[]);
  console.log('PASS: settings navigation, MCP bindings and ZIP import, Skill ZIP and Markdown import, preview, search and narrow layout')
 }catch(e){
  console.error(e,errors);process.exitCode=1;
  if(page)console.error(await page.locator('body').innerText())
 }finally{
  child.stdin.end();if(browser)await browser.close()
 }
})();
