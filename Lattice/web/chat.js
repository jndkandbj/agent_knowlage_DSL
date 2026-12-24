'use strict';
let messages=[],chatModelChoice='',chatModelAgent='',chatWasThread=false;
function chatModelTip(model,retrieval){
 return retrieval?`已启用${retrieval}服务，检索时可能发送问题或片段。<button data-act="nav" data-id="models">查看设置</button>`:
  model.id==='local'?'本地摘录仅展示相关原文。<button data-act="nav" data-id="models">配置模型</button> 后可生成回答。':esc(model.model)+' · 请核对重要信息和引用来源。'
}
function showRefs(hits){
 if(!hits?.length)return '';
 return `<details class="refs"><summary>${ico('BookOpen',15)} 检索来源 · ${hits.length} 条 ${ico('ChevronDown',14)}</summary>
 ${hits.map((h,i)=>`<button type="button" class="ref" data-act="source" data-kb="${esc(h.kb_id)}" data-id="${esc(h.doc_id)}" data-start="${h.start??''}" data-end="${h.end??''}" data-page="${esc(h.page_id)}" data-version="${esc(h.version)}">
 <span class="row">${tag('',modeNames[h.mode]+(h.version?' v'+h.version:''),'mint')}<strong class="elide">[${i+1}] ${esc(h.title)}</strong><span class="spacer"></span>${ico('ArrowUpRight',15)}</span>
 <span class="ref-body">${esc(h.text.slice(0,200))}</span></button>`).join('')}</details>`
}
function toolLine(t){
 return `<div class="logline">${ico('SquareTerminal',15)} ${esc(t.name)} · ${esc(({running:'运行中',done:'完成',error:'失败',denied:'未授权'})[t.status]||'')} <span class="elide">${esc(t.summary)}</span></div>`
}
function renderMessages(a,newAnswer){
 const log=$('#chatLog');
 log.innerHTML=messages.map((m,i)=>m.role==='user'?`<div class="userText">${esc(m.text)}</div>`:
 `<article class="assistantReply"><div class="replyHead">${avatar(a,true)}<strong>${esc(a.name)}</strong>${ib('copy-answer','Copy','复制回答',i)}</div>
 ${(m.tools||[]).filter(t=>t.status!=='running').map(toolLine).join('')}<div class="markdown">${md(m.text)}</div>${showRefs(m.sources)}</article>`).join('');
 const scroll=$('.chat-scroll');
 scroll.scrollTop=scroll.scrollHeight;
 if(newAnswer)$$('.userText',log).at(-1)?.scrollIntoView({block:'start'})
}
function pickAgent(){
 const draft=$('#question')?.value||'';
 const options=S.agents.map(a=>`<button type="button" class="agentOption" data-choose="${a.id}">${avatar(a)}<span class="grow"><strong>${esc(a.name)}</strong>
 <span class="subline elide">${esc(modelBy(a.model_id).name)} · ${esc(a.kb_ids.map(k=>lookup(S.bases,k)?.name).join('、')||'无知识库')}</span></span>${a.id===chosen?ico('Check'):''}</button>`).join('');
 dialog({title:'选择 Agent',html:`<div class="agentOptions">${options}</div>`,ok:'新建 Agent',setup:el=>{
  $$('[data-choose]',el).forEach(b=>b.onclick=async()=>{
   el.close();if(chosen===b.dataset.choose&&!current)return;
   chosen=b.dataset.choose;project='';await navigate('chat');if($('#question'))$('#question').value=draft
  })
 }}).then(v=>{if(v)createAgent()})
}
async function showChat(newAnswer=false){
 const t=lookup(S.threads,current);
 const history=t?await api('messages',{id:t.id}):[];
 if(view!=='chat'||(t&&t.id!==current))return;
 if(t)chosen=t.agent_id;
 else if(!lookup(S.agents,chosen))chosen=S.agents[0]?.id||'';
 project=t?.project||'';
 const a=lookup(S.agents,chosen);
 if(!a&&!t){page('新对话','选择一个专用助手开始提问。','',empty('Bot','还没有 Agent','先为助手选择模型和知识库。',btn('new-agent','Plus','新建 Agent','primary')));return}
 const agent=a||{name:t.agent_name,kb_ids:[],tools:[],modes:[],color:'blue'};
 const chatModels=S.models.filter(m=>m.type==='chat');
 const allowed=m=>m.id!=='local'||(agent.kb_ids.length>0&&!agent.tools.length);
 if(!t&&(chatWasThread||chatModelAgent!==chosen||!chatModels.some(m=>m.id===chatModelChoice&&allowed(m))))chatModelChoice=agent.model_id;
 chatModelAgent=chosen;chatWasThread=Boolean(t);
 const model=modelBy(t?.model_id||chatModelChoice||agent.model_id);
 const methods=agentModes(agent);
 const retrieval=agent.kb_ids.length&&[S.embeddings&&methods.includes('rag')?'向量':'',S.reranker?'重排序':''].filter(Boolean).join('、');
 const archive=t&&(!a||!lookup(S.models,t.model_id||agent.model_id)||t.revision!==a.revision+(model.revision||''));
 const names=agent.kb_ids.map(k=>lookup(S.bases,k)?.name);
 const demo=names.includes('星桥 · 项目手册（示例）');
 const newTitle=agent.kb_ids.length?'想了解资料里的什么内容？':'今天想完成什么任务？';
 const suggestions=demo?['星桥项目何时开始内测？','检索服务的验收标准是什么？','星桥项目依赖哪些服务？']:[];
 const knowledge=agent.kb_ids.map((k,i)=>`<button class="binding" data-act="kb-open" data-id="${k}">${ico('BookOpen',15)} <span class="elide">${esc(names[i])}</span>${ico('ArrowUpRight',13)}</button>`).join('');
 main.innerHTML=`<header class="top chat-top"><button class="agentSwitch" data-act="pick-agent">${avatar(agent,true)}<b class="elide">${esc(agent.name)}</b>${ico('ChevronDown',15)}</button>
 <span class="trail elide">${esc(t?.title||'新对话')}</span><div class="spacer"></div>${a?ib('edit-agent','SlidersHorizontal','编辑当前 Agent',a.id):''}${ib('new-chat','SquarePen','新建对话')}</header>
 <div class="chat-body ${t?'':'fresh'}"><div class="chat-scroll"><div id="chatLog" class="chat-width"></div></div>
 ${t?'':`<section class="welcome chat-width"><div class="welcomeIcon">${ico(agent.kb_ids.length?'BookOpenText':'Sparkles',32)}</div>
 <h1>${newTitle}</h1>
<div class="boundlist">${knowledge?`${knowledge}<span class="chat-model-summary">${ico('Cpu',14)}<span id="chatModelSummary">${esc(model.name)}</span></span>`:`<span class="muted">${esc(agent.name)} · <span id="chatModelSummary">${esc(model.name)}</span></span>`}</div></section>`}
 ${archive?'<div class="notice chat-width">此对话的 Agent 或模型配置已变更。历史内容仍可查看，请新建对话继续。</div>':`
 <div class="dock chat-width">
 <form id="chatForm">
 <textarea id="question" rows="2" maxlength="32768" aria-label="提问" placeholder="向${esc(agent.name)}提问，Shift + Enter 换行"></textarea>
 <div class="composeTools">
 <button type="button" class="minor-action" data-act="pick-agent">${ico('Bot',16)}<span class="elide">${esc(agent.name)}</span>${ico('ChevronDown',14)}</button>
 ${agent.tools.length?`<button type="button" data-act="project" class="minor-action" title="${esc(project)}">${ico('FolderOpen',16)}<span id="folderName" class="elide">${esc(project.split(/[\\/]/).pop()||'选择项目')}</span></button>`:''}
 <span class="spacer"></span>${t?`<button type="button" data-act="model-info" class="minor-action" title="此对话固定使用 ${esc(model.name)}，新建对话可选择其他模型">${ico('Cpu',15)}<span class="elide">${esc(model.name)}</span>${ico('LockKeyhole',12)}</button>`:
 `<label class="minor-action chatModelPick" title="选择本次新对话使用的模型">${ico('Cpu',15)}<select id="chatModel" aria-label="新对话模型">${chatModels.map(m=>`<option value="${esc(m.id)}" ${model.id===m.id?'selected':''} ${allowed(m)?'':'disabled'}>${esc(m.name)}${allowed(m)?'':'（需绑定知识库且关闭项目工具）'}</option>`).join('')}</select></label>`}
 <button type="submit" id="send" aria-label="发送" title="发送">${ico('ArrowUp',21)}</button>
 <button type="button" id="stop" data-act="cancel" title="停止" hidden>${ico('Square',16)}</button></div></form>
 ${t?`<div class="boundlist footBinds">${knowledge}</div>`:
 `<div class="sugg">${suggestions.map(s=>`<button type="button" data-act="suggest">${esc(s)}${ico('ArrowUpRight',14)}</button>`).join('')}</div>`}
 <div class="chat-tip">${chatModelTip(model,retrieval)}</div></div>`}</div>`;
 messages=history;
 if(t)renderMessages(agent,newAnswer);
 const q=$('#question');if(!q)return;
 const modelSelect=$('#chatModel');
 if(modelSelect)modelSelect.onchange=()=>{
  if(busy){modelSelect.value=chatModelChoice;return}
  chatModelChoice=modelSelect.value;
  const selected=modelBy(chatModelChoice);
  $('.chat-tip').innerHTML=chatModelTip(selected,retrieval);
  const summary=$('#chatModelSummary');if(summary)summary.textContent=selected.name;
  modelSelect.title=selected.name+' · '+selected.model
 };
 q.oninput=()=>{q.style.height='auto';q.style.height=Math.min(192,Math.max(68,q.scrollHeight))+'px'};
 q.onkeydown=e=>{if(e.key==='Enter'&&!e.shiftKey&&!e.isComposing&&e.keyCode!==229){e.preventDefault();if(!busy)$('#chatForm').requestSubmit()}};
 $('#chatForm').onsubmit=async e=>{
  e.preventDefault();const question=q.value.trim();if(!question||busy)return;
 const data={agent_id:chosen,question,thread_id:current,project,model_id:chatModelChoice};
  if(!current)data.model_id=chatModelChoice;
  if(modelSelect)modelSelect.disabled=true;
  q.value='';q.oninput();q.disabled=true;
  $('#send').hidden=true;$('#stop').hidden=false;
  $('.chat-body').classList.remove('fresh');$('.welcome')?.remove();$('.sugg')?.remove();
  const log=$('#chatLog'),area=$('.chat-scroll');
  log.insertAdjacentHTML('beforeend',`<div class="userText">${esc(question)}</div><article class="assistantReply"><div class="replyHead">${avatar(agent,true)}<strong>${esc(agent.name)}</strong><span id="progress" class="hint">处理中…</span></div><div id="toolsLog"></div><div class="markdown" id="pending"></div><div id="citations"></div></article>`);
  area.scrollTop=area.scrollHeight;
  let output='';
  try{
   const result=await runJob('chat',data,(kind,v)=>{
    const stick=area.scrollHeight-area.scrollTop-area.clientHeight<110;
    if(kind==='delta'){output+=v;$('#pending').innerHTML=md(output)}
    if(kind==='tool')$('#toolsLog').insertAdjacentHTML('beforeend',toolLine(v));
    if(kind==='sources'&&v.length)$('#citations').innerHTML=showRefs(v);
    if(stick)area.scrollTop=area.scrollHeight
   });
   current=result.thread_id;await refresh();if(view==='chat'&&current===result.thread_id)await showChat(true)
  }catch(err){
   $('#progress').textContent='';$('#pending').insertAdjacentHTML('beforeend',`<div class="error-line">${esc(err.message)}</div>`);
   $$('#progress,#pending,#toolsLog,#citations',log).forEach(el=>el.removeAttribute('id'));
   if(modelSelect)modelSelect.disabled=false;
   q.disabled=false;q.value=question;q.oninput();$('#send').hidden=false;$('#stop').hidden=true;
   area.scrollTop=area.scrollHeight;q.focus()
  }
 };
 q.focus()
}
function bindFolderPicker(el){
 if(!bridge)return;
 const handler=e=>{$('[name=project]',el).value=e.data};
 bridge.addEventListener('message',handler);
 el.onclose=()=>bridge.removeEventListener('message',handler);
 $('#browse',el).onclick=()=>bridge.postMessage('folder')
}
async function setProject(){
 if(current){toast('当前对话的项目已固定，请新建对话切换项目');return}
 const result=await dialog({title:'项目目录',html:`${input('本机绝对路径','project',project,'D:\\Projects\\demo')}
 ${bridge?'<button class="btn" type="button" id="browse">浏览文件夹</button>':''}<div class="notice">清空路径即可关闭本次会话的全部项目工具。启用项目后，模型能按 Agent 权限读取内容。终端命令具有当前系统账户权限。</div>`,
 setup:bindFolderPicker,save:f=>({path:f.get('project').trim()})});
 if(result){project=result.path;$('#folderName').textContent=project.split(/[\\/]/).pop()||'选择项目';$('#folderName').parentNode.title=project}
}
