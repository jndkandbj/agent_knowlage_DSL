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
  case 'del-agent':case 'del-model':case 'del-thread':return removeItem(act.slice(4),id);
  case 'new-model':return modelEditor();
  case 'discover-models':return discoverModels();
  case 'edit-model':return modelEditor(id);
  case 'toggle-model':return toggleModel(id);
  case 'new-mcp':return mcpEditor();
  case 'edit-mcp':return mcpEditor(id);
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
 const packaged=/\/app\/web\/index\.html$/i.test(location.pathname);
 const exe=new URL(packaged?'../../Lattice.exe':'../../Lattice-Windows/Lattice.exe',location.href);
 const path=(exe.hostname?'\\\\'+exe.hostname:'')+decodeURIComponent(exe.pathname).replace(/^\/(?=[A-Za-z]:)/,'').replaceAll('/','\\');
 rail.hidden=true;
 main.className='launcher';
 main.innerHTML=`<section class="card">
   <div class="row"><img src="logo.svg" width="30" height="30" alt=""><strong>Lattice 智能工作台</strong></div>
   <h1>请双击 Lattice.exe 启动</h1>
   <p>你打开了界面文件 index.html。浏览器无法通过这个文件启动本地服务。</p>
   <p>在文件资源管理器中打开 <strong>Lattice-Windows</strong> 文件夹，双击 <strong>Lattice.exe</strong>。也可以将下面的路径粘贴到资源管理器地址栏，按回车启动。</p>
   <code class="notice" id="launcherPath"></code>
   <button type="button" class="btn primary" id="copyLauncherPath">复制程序路径</button>
   <small class="muted">找不到程序？请先完整解压 Lattice-Windows-x64.zip。</small>
 </section>`;
 $('#launcherPath').textContent=path;
 $('#copyLauncherPath').onclick=()=>copyText(path)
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
 try{await refresh();await navigate('chat');document.body.dataset.ready='true'}
 catch(e){main.innerHTML=empty('CircleAlert','启动失败',e.message)}
})();
}
