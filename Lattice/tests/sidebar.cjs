// Offline sidebar regression. Run node Lattice/tests/sidebar.cjs with Playwright installed.
const {chromium}=require('playwright');
const assert=require('node:assert/strict');
const path=require('node:path');
const web=path.resolve(__dirname,'../web');
const state={
 agents:[{id:'a',name:'测试助手 Demo',model_id:'m',kb_ids:[],tools:[],modes:[],revision:'r'}],
 models:[{id:'m',name:'Test',type:'chat'}],bases:[],flows:[],
 threads:[{id:'t',agent_id:'a',agent_name:'测试助手 Demo',title:'历史对话',model_id:'m',revision:'r',project:'example'}]
};
(async()=>{
 const browser=await chromium.launch({channel:process.platform==='win32'?'msedge':undefined,headless:true});
 try{
  const page=await browser.newPage({viewport:{width:682,height:889}});
  page.setDefaultTimeout(3500);
  const errors=[];
  page.on('pageerror',e=>errors.push(e.message));
  await page.route('**/*',route=>{
   const {origin,pathname}=new URL(route.request().url());
   if(origin!=='https://lattice.test')return route.abort();
   const data={'/api/state':state,'/api/tasks':[],'/api/messages':[]}[pathname];
   if(data)return route.fulfill({json:{data}});
   const file=pathname==='/'?'index.html':pathname.slice(1);
   if(!/^[\w-]+\.(js|css|html|svg)$/.test(file))return route.abort();
   return route.fulfill({path:path.join(web,file)});
  });
  await page.goto('https://lattice.test/');
  await page.locator('body[data-ready=true]').waitFor();
  const toggle=page.locator('#rail [data-act=rail]');
  const history=page.locator('#rail [data-act=thread]');
  async function check(compact){
   await page.locator(compact?'#rail.small':'#rail:not(.small)').waitFor();
   const bounds=await page.locator('#rail').evaluate(rail=>{
    const button=rail.querySelector('[data-act=rail]');
    const rect=button.getBoundingClientRect(),edge=rail.getBoundingClientRect().right;
    const x=rect.x+rect.width/2,y=rect.y+rect.height/2;
    const brand=rail.querySelector('.brand'),header=document.querySelector('.chat-top');
    return {edge,center:x,right:rect.right,hit:button.contains(document.elementFromPoint(x,y)),
     brandOverflow:brand.scrollWidth-brand.clientWidth,headerOverflow:header.scrollWidth-header.clientWidth};
   });
   assert.ok(bounds.right<=bounds.edge && bounds.hit,JSON.stringify(bounds));
   if(compact)assert.ok(Math.abs(bounds.center-bounds.edge/2)<=1);
   assert.equal(bounds.brandOverflow,0);
   assert.equal(bounds.headerOverflow,0);
   assert.equal(await history.isVisible(),!compact);
  }
  for(const width of [682,881,880,1280,390]){
   const compact=width<=880;
   await page.setViewportSize({width,height:889});
   await check(compact);
   await toggle.click();
   await check(!compact);
   await toggle.click();
   await check(compact);
   console.log(width+'px sidebar toggle OK');
  }
  await page.setViewportSize({width:682,height:889});
  await check(true);
  await page.locator('#rail [data-act=tasks]').click();
  await page.locator('dialog[open]').waitFor();
  await page.keyboard.press('Escape');
  await toggle.click();
  await history.click();
  await page.locator('.chat-top .trail').filter({hasText:'历史对话'}).waitFor();
  await check(false);
  await page.locator('.chat-top [data-act=new-chat]').click({trial:true});
  await toggle.click();
  await check(true);
  await page.setViewportSize({width:390,height:889});
  await check(true);
  await toggle.click();
  await check(false);
  await page.locator('.chat-top [data-act=new-chat]').click();
  await page.locator('.chat-top .trail').filter({hasText:'新对话'}).waitFor();
  assert.deepEqual(errors,[]);
  console.log('Tasks and recent conversation OK');
 }finally{await browser.close()}
})().catch(e=>{console.error(e);process.exitCode=1});
