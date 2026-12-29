'use strict';
async function copyText(text){
 try{await navigator.clipboard.writeText(text);toast('已复制到剪贴板')}
 catch{await dialog({title:'请选中后复制',ok:'完成',cancel:'',html:`<textarea class="input" rows="7" readonly>${esc(text)}</textarea>`,setup:el=>setTimeout(()=>$('textarea',el).select(),10)})}
}
async function findThread(){
 const id=await dialog({title:'查找最近对话',ok:'打开',html:`<input autofocus class="input" placeholder="按对话标题或 Agent 名称查找"><div id="threadOptions" class="agentOptions"></div>`,
 setup:el=>{
  const field=$('input',el),list=$('#threadOptions',el);
  field.oninput=()=>{
   const q=field.value.toLowerCase().trim();
   list.innerHTML=S.threads.filter(t=>(t.title+' '+t.agent_name).toLowerCase().includes(q)).map(t=>`<button type="submit" class="agentOption" data-thread="${t.id}">${ico('MessageSquareText')}<span class="grow elide">${esc(t.title)}</span><span class="hint elide">${esc(t.agent_name)}</span></button>`).join('')||'<p class="muted">没有找到相关对话</p>';
   list.onclick=e=>{el.choice=e.target.closest('[data-thread]')?.dataset.thread}
  };field.oninput()
 },save:(_,el)=>el.choice||$('[data-thread]',el)?.dataset.thread});
 if(id)await navigate('chat',id)
}
async function handleAction(b){
 const {act,id}=b.dataset;
 if(act==='rail'){rail.classList.toggle('small');drawRail();return}
 if(act==='cancel'){
  if(busy?.id)await api('cancel',{id:busy.id});
  return
 }
 if(act==='source')return showSource(b.dataset.kb,id,Number(b.dataset.start),Number(b.dataset.end),b.dataset.page,Number(b.dataset.version));
 if(act==='copy-answer')return copyText(messages[Number(id)].text);
 if(busy){if(b.closest('#rail,.chat-top,.composeTools'))toast('当前任务运行中，请等待完成或先停止');return}
 switch(act){
  case 'nav':return navigate(id);
  case 'thread':return navigate('chat',id);
  case 'search-threads':return findThread();
  case 'new-chat':return navigate('chat');
  case 'new-agent':return createAgent();
  case 'edit-agent':return createAgent('',lookup(S.agents,id));
  case 'ask-agent':chosen=id;return navigate('chat');
  case 'bind-agent':return navigate('channels',{target_type:'agent',agent_id:id});
  case 'copy-name':return copyText(lookup(S.agents,id)?.name||'');
  case 'copy-path':return copyText(S.data_dir);
  case 'tasks':return showTasks();
  case 'remote-refresh':return showRemote();
  case 'task-budget':return editTaskBudget();
  case 'file-changes':return showFileChanges();
  case 'retry-chat':return retryChat(id);
  case 'chat-context':return editChatContext();
  case 'chat-preferences':return editPreferences();
  case 'chat-runs':return showChatRuns(id||current);
  case 'del-agent':case 'del-model':case 'del-thread':return removeItem(act.slice(4),id);
  case 'new-model':return modelEditor();
  case 'refresh-data':return showData();
  case 'backup-data':return backupData();
  case 'restore-data':return restoreData(id);
  case 'discover-models':return discoverModels();
  case 'edit-model':return modelEditor(id);
  case 'toggle-model':return toggleModel(id);
  case 'test-model-card':return testModelCard(id);
  case 'set-default-model':return setDefaultModel(id);
  case 'new-mcp':return mcpEditor();
  case 'edit-mcp':return mcpEditor(id);
  case 'test-mcp':return testMcp(id);
  case 'bind-mcp':return bindMcpAgent(id);
  case 'toggle-mcp':case 'remove-mcp':return changeMcp(id,act==='remove-mcp');
  case 'import-mcp-zip':return importMcpZip();
  case 'skill-project':return navigate('skills');
  case 'refresh-skills':return showSkills();
  case 'new-skill':return skillEditor();
  case 'edit-skill':return skillEditor(id);
  case 'toggle-skill':case 'remove-skill':return changeSkill(id,act==='remove-skill');
  case 'new-flow':return newFlow();
  case 'model-info':return navigate('models');
  case 'pick-agent':return pickAgent();
  case 'project':return setProject();
  case 'kb-open':return navigate('knowledge',id);
  case 'suggest':{
   const q=$('#question');q.value=b.textContent.trim();q.oninput();q.focus();$('#chatForm').requestSubmit();return
  }
 }
}
function showLauncher(){
 const command='python -m pip install -r requirements.txt\npython app.py';
 rail.hidden=true;
 main.className='launcher';
 main.innerHTML=`<section class="card">
   <div class="row"><img src="logo.svg" width="30" height="30" alt=""><strong>智枢智能工作台</strong></div>
   <h1>请先启动网页端服务</h1>
   <p>你打开了界面文件 index.html。浏览器无法通过这个文件启动本地服务。</p>
   <p>安装 Python 3.12 或更高版本后，在 <strong>Lattice</strong> 应用目录打开 PowerShell，执行下面的命令。</p>
   <pre class="notice"><code id="launcherCommand"></code></pre>
   <button type="button" class="btn primary" id="copyLauncherCommand">复制启动命令</button>
   <p>服务启动后，用浏览器打开终端输出的完整 <strong>http://127.0.0.1:端口/#令牌</strong> 地址，保留令牌。</p>
   <small class="muted">保持终端运行，按 Ctrl+C 停止服务。网页端无需桌面打包。</small>
 </section>`;
 $('#launcherCommand').textContent=command;
 $('#copyLauncherCommand').onclick=()=>copyText(command)
}
if(filePreview){
 showLauncher()
}else{
document.addEventListener('click',e=>{
 const b=e.target.closest('button[data-act]');if(b&&!b.disabled)handleAction(b).catch(err=>toast(err.message||'操作失败'))
});
document.addEventListener('keydown',e=>{
 if(document.querySelector('dialog[open]')||!e.ctrlKey||e.isComposing)return;
 const k=e.key.toLowerCase();
 if(k==='n'){e.preventDefault();navigate('chat').catch(e=>toast(e.message))}
 if(k==='s'&&view==='flows'){e.preventDefault();$('[data-act=save-flow]')?.click()}
 if(k==='k'){e.preventDefault();if(!busy)findThread().catch(e=>toast(e.message))}
});
(async()=>{
 try{
  await refresh();
  if(!await recoverTask())await navigate('chat');
  document.body.dataset.ready='true';
  // 首次使用且模型未配置时引导配置；可跳过先用本地摘录演示，本次会话不再打扰
  openSetupWizard(false).catch(()=>{});
 }
 catch(e){
  const msg=friendlyError(e).message;
  main.innerHTML=empty('CircleAlert','智枢没能启动',msg,
   '<button type="button" class="btn primary" onclick="location.reload()">刷新重试</button>');
 }
})();
}
