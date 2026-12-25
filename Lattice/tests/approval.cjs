'use strict';
const {chromium}=require('playwright');
const {spawn}=require('node:child_process'),fs=require('node:fs'),path=require('node:path');
const assert=require('node:assert/strict'), http=require('node:http');
const root=path.resolve(__dirname,'../..'),build=process.env.LATTICE_TEST_BUILD||path.join(root,'Lattice-Windows');
const source=process.argv.includes('--source');
const tmp=fs.mkdtempSync(path.join(root,'.work','tool-e2e-'));
console.log(tmp);
const project=path.join(tmp,'测试项目'),target=path.join(project,'记录.txt');
fs.mkdirSync(project);
fs.writeFileSync(target,'原始内容');

const errors=[], replies=['已按要求终止，文件保持原样。','已按允许内容更新文件。','后一轮正常回答，继续讨论下一步。'];
const questions=['第一次写入测试','第二次写入测试','现在继续回答'];
const contents=['拒绝示例','已批准记录'];
let requests=0;
const mock=http.createServer(async(req,res)=>{
 try {
    assert.equal(req.method,'POST');assert.equal(req.url,'/v1/chat/completions');
    let input=''; req.setEncoding('utf8');for await(const chunk of req)input+=chunk;
    const data=JSON.parse(input);
    assert.equal(data.model,'approval-mock');assert.equal(data.stream,true);
    assert.deepEqual(data.tools.map(t=>t.function.name),['write_file']);
    const i=requests++;assert.ok(i<5);
    const turn=Math.floor(i/2), last=data.messages.at(-1);
    console.log('request',i+1,'last role',last.role);
    res.writeHead(200,{'Content-Type':'text/event-stream; charset=utf-8'});
    const send=(delta,reason=null)=>res.write('data: '+JSON.stringify({choices:[{index:0,delta,finish_reason:reason}]})+'\n\n');
    if(i===0||i===2) {
      assert.equal(last.role,'user');assert.ok(last.content.includes(questions[turn]));
      const args=JSON.stringify({path:'记录.txt',content:contents[turn]});
      send({role:'assistant',tool_calls:[{index:0,id:'tool'+turn,type:'function',function:{name:'write_file',arguments:args.slice(0,11)}}]});
      send({tool_calls:[{index:0,function:{arguments:args.slice(11)}}]},'tool_calls');
    } else {
      if(i===4){
         assert.equal(last.role,'user');assert.ok(last.content.includes(questions[turn]));
         for (const text of replies.slice(0,2))assert.ok(data.messages.some(m=>m.role==='assistant'&&m.content===text));
      } else {
         assert.equal(last.role,'tool');assert.equal(last.tool_call_id,'tool'+turn);
         assert.match(last.content,turn===0?/用户拒绝/:/已写入/);
         assert.equal(fs.readFileSync(target,'utf8'),turn===0?'原始内容':contents[1]);
      }
      send({role:'assistant',content:replies[turn].slice(0,2)});
      send({content:replies[turn].slice(2)},'stop');
    }
    res.end('data: [DONE]\n\n');
 } catch(e){console.error(e);errors.push(e.message);res.destroy()}
});
(async()=>{
 let browser,page,child;
 try{
   await new Promise(ok=>mock.listen(0,'127.0.0.1',ok));
   const base='http://127.0.0.1:'+mock.address().port+'/v1';
   const guard=[
    'import sys,runpy',
    'def guard(event,args):',
    '    if event=="socket.connect" and args[1][0]!="127.0.0.1": raise PermissionError("Non-local socket")',
    '    if event=="socket.getaddrinfo" and args[0] not in ("127.0.0.1","localhost"): raise PermissionError("External DNS")',
    'sys.addaudithook(guard)',
    'runpy.run_path("app.py",run_name="__main__")'
   ].join('\n');
   const env={...process.env,HTTP_PROXY:'',HTTPS_PROXY:'',NO_PROXY:'*',LATTICE_EMBED_BASE_URL:'',LATTICE_EMBED_MODEL:'',LATTICE_EMBED_API_KEY:'',TEMP:tmp,TMP:tmp};
   child=spawn(source?'python':path.join(build,'runtime/python.exe'),['-B','-X','utf8','-u','-c',guard,'--desktop','--init-data','--data',path.join(tmp,'data')],{cwd:source?path.join(root,'Lattice'):path.join(build,'app'),windowsHide:true,env});
   child.stderr.pipe(process.stderr);
   const url=(await new Promise((ok,fail)=>{child.stdout.once('data',ok);child.once('exit',fail)})).toString().trim();
   browser=await chromium.launch({channel:'msedge',headless:true,env,args:['--disable-background-networking','--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1']});
   page=await browser.newPage({viewport:{width:1260,height:840},serviceWorkers:'block'});
   page.on('pageerror',e=>errors.push(e.message));
   await page.route('**/*',route=>new URL(route.request().url()).origin===new URL(url).origin?route.continue():route.abort());
   page.setDefaultTimeout(4500);
   await page.goto(url);
   const q=s=>page.locator(s),click=a=>q('[data-act='+a+']').first().click(),nav=k=>q('#rail [data-act=nav][data-id='+k+']').click();
   const save=()=>q('dialog[open] button[type=submit]').click();
   const fill=(name,value)=>q('dialog[open] [name='+name+']').fill(value);
   await q('[data-ready=true]').waitFor();
   await nav('models');await click('new-model');await fill('name','本机接口');
   await fill('url',base);await fill('model','approval-mock');await save();
   await q('.card').filter({hasText:'本机接口'}).waitFor();
   await nav('agents');await click('new-agent');await fill('name','写入审批测试');
   await q('dialog [name=model_id]').selectOption({label:'本机接口'});
   await q('dialog [name=tools][value=write]').check();await save();
   await q('.card').filter({hasText:'写入审批测试'}).locator('[data-act=ask-agent]').click();
   await click('project');await fill('project',project);await save();
   await q('#folderName').filter({hasText:'测试项目'}).waitFor();
   for(let i=0;i<3;i++){
     await q('#question').fill(questions[i]);await q('#question').press('Enter');
     if(i<2){
       const preview=q('dialog[open] .scriptPreview');
       await preview.waitFor();
       assert.match(await preview.innerText(),/记录\.txt/);assert.ok((await preview.innerText()).includes(contents[i]));
       assert.equal(fs.readFileSync(target,'utf8'),'原始内容');
       await page.screenshot({path:path.join(tmp,'approval-'+i+'.png')});
       if(i===0)await q('dialog[open] .dialogfoot [data-close]').click();else await save();
     }
     await q('.assistantReply .markdown').nth(i).filter({hasText:replies[i]}).waitFor();
     await q('#question:enabled').waitFor();
     assert.equal(fs.readFileSync(target,'utf8'),i===0?'原始内容':contents[1]);
     assert.deepEqual(fs.readdirSync(project),['记录.txt']);
     assert.equal(await q('#folderName').innerText(),'测试项目');
     console.log('verified',i+1,replies[i]);
   }
   await page.screenshot({path:path.join(tmp,'success.png')});
   assert.deepEqual(errors,[]);assert.equal(requests,5);
   assert.match(await q('.assistantReply').nth(0).innerText(),/未授权/);
   assert.match(await q('.assistantReply').nth(1).innerText(),/完成/);
   console.log('PASS: OpenAI mock, project, denial, approval, conversation history.');
 }catch(e){
   console.error(e);process.exitCode=1;
   if(page){console.error(await page.locator('body').innerText());await page.screenshot({path:path.join(tmp,'error.png')})}
 }finally{
   child?.stdin.end();if(browser)await browser.close();mock.close();
 }
})();
