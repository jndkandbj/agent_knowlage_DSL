'use strict';
let messages=[],chatModelChoice='',chatModelAgent='',chatWasThread=false,chatAttachmentOwner='',pendingAttachments=[];
const chatAttachmentLimit=12*1024*1024,chatAttachmentSingleLimit=8*1024*1024,chatAttachmentCount=8;
const chatAttachmentExtensions=new Set('png jpg jpeg gif webp txt text md markdown mdx csv tsv json jsonl ndjson log yaml yml xml html htm rst py js ts css sql ini toml go rs java c h cpp vue pdf docx pptx xlsx'.split(' '));
const chatAttachmentMimes={png:'image/png',jpg:'image/jpeg',jpeg:'image/jpeg',gif:'image/gif',webp:'image/webp',pdf:'application/pdf',docx:'application/vnd.openxmlformats-officedocument.wordprocessingml.document',pptx:'application/vnd.openxmlformats-officedocument.presentationml.presentation',xlsx:'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'};
function attachmentSize(file){return Math.max(1,Math.round(file.data.length*.75))}
function attachmentIcon(file){return file.mime_type?.startsWith('image/')?'Files':'FileText'}
function attachmentExtension(name){const match=String(name||'').toLowerCase().match(/\.([a-z0-9]+)$/);return match?.[1]||''}
function attachmentMime(file){return file.type||chatAttachmentMimes[attachmentExtension(file.name)]||''}
function attachmentIsImage(file){return (file.mime_type||file.type||'').startsWith('image/')}
function attachmentMarkup(file,pending=false,index=0){
 const remove=pending?`<button type="button" class="attachment-remove" data-remove-attachment="${index}" aria-label="移除 ${esc(file.name)}">${ico('X',13)}</button>`:'';
 const preview=attachmentIsImage(file)&&file.data?`<img src="data:${esc(file.mime_type)};base64,${file.data}" alt="${esc(file.name)}">`:ico(attachmentIcon(file),16);
 return `<span class="attachment-chip">${preview}<span class="attachment-name" title="${esc(file.name)}">${esc(file.name)}</span>${remove}</span>`
}
function attachmentListMarkup(files,pending=false){return files?.length?`<div class="attachment-list${pending?' pending-attachments':''}">${files.map((f,i)=>attachmentMarkup(f,pending,i)).join('')}</div>`:''}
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
 log.innerHTML=messages.map((m,i)=>m.role==='user'?`<div class="userText"><span>${esc(m.text)}</span>${attachmentListMarkup(m.attachments)}${m.status&&m.status!=='done'?`<small>${esc(chatRunStates[m.status]||m.status)}</small>`:''}</div>`:
 `<article class="assistantReply"><div class="replyHead">${avatar(a,true)}<strong>${esc(a.name)}</strong>${ib('copy-answer','Copy','复制回答',i)}</div>
 ${(m.tools||[]).filter(t=>t.status!=='running').map(toolLine).join('')}<div class="markdown">${md(m.text)}</div>${m.status&&m.status!=='done'?`<div class="error-line">${esc(chatRunStates[m.status]||m.status)} ${esc(m.error||'')}</div>${btn('chat-runs','History','查看运行记录','tiny',current)}${['error','cancelled','interrupted'].includes(m.status)?btn('retry-chat','RotateCcw','重试原提问及附件','tiny',m.run_id):''}`:''}${showRefs(m.sources)}</article>`).join('');
 const scroll=$('.chat-scroll');
 scroll.scrollTop=scroll.scrollHeight;
 if(newAnswer)$$('.userText',log).at(-1)?.scrollIntoView({block:'start'})
}
function pickAgent(){
 const draft=$('#question')?.value||'';
 const options=S.agents.map(a=>`<button type="button" class="agentOption" data-choose="${a.id}">${avatar(a)}<span class="grow"><strong>${esc(a.name)}${a.system?' · 系统':''}</strong>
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
 const attachmentOwner=t?.id||'new:'+(lookup(S.agents,chosen)?.id||S.agents[0]?.id||'');
 if(chatAttachmentOwner!==attachmentOwner){pendingAttachments=[];chatAttachmentOwner=attachmentOwner}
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
 const suggestions=agent.system?(agent.example_questions||[]):demo?['星桥项目何时开始内测？','检索服务的验收标准是什么？','星桥项目依赖哪些服务？']:[];
 const knowledge=agent.kb_ids.map((k,i)=>`<button class="binding" data-act="kb-open" data-id="${k}">${ico('BookOpen',15)} <span class="elide">${esc(names[i])}</span>${ico('ArrowUpRight',13)}</button>`).join('');
 main.innerHTML=`<header class="top chat-top"><button class="agentSwitch" data-act="pick-agent">${avatar(agent,true)}<b class="elide">${esc(agent.name)}</b>${ico('ChevronDown',15)}</button>
 <span class="trail elide">${esc(t?.title||'新对话')}</span><div class="chat-actions">${ib('tasks','Activity','任务')}${ib('task-budget','SlidersHorizontal','任务总预算')}${project?ib('file-changes','History','文件修改记录'):''}${ib('chat-preferences','BookOpenText','个人偏好')}${t?ib('chat-context','FileText','对话摘要')+ib('chat-runs','History','运行记录',t.id):''}${a&&!a.system?ib('edit-agent','SlidersHorizontal','编辑当前 Agent',a.id):''}${ib('new-chat','SquarePen','新建对话')}</div></header>
 <div class="chat-body ${t?'':'fresh'}"><div class="chat-scroll"><div id="chatLog" class="chat-width"></div></div>
 ${t?'':`<section class="welcome chat-width"><div class="welcomeIcon">${ico(agent.kb_ids.length?'BookOpenText':'Sparkles',32)}</div>
 <h1>${newTitle}</h1>
<div class="boundlist">${knowledge?`${knowledge}<span class="chat-model-summary">${ico('Cpu',14)}<span id="chatModelSummary">${esc(model.name)}</span></span>`:`<span class="muted">${esc(agent.name)} · <span id="chatModelSummary">${esc(model.name)}</span></span>`}</div></section>`}
 ${archive?'<div class="notice chat-width">此对话的 Agent 或模型配置已变更。历史内容仍可查看，请新建对话继续。</div>':`
 <div class="dock chat-width">
 <form id="chatForm">
 <textarea id="question" rows="2" aria-label="提问" placeholder="向${esc(agent.name)}提问，Shift + Enter 换行"></textarea>
 <input id="attachmentInput" type="file" multiple hidden accept=".png,.jpg,.jpeg,.gif,.webp,.txt,.text,.md,.markdown,.mdx,.csv,.tsv,.json,.jsonl,.ndjson,.log,.yaml,.yml,.xml,.html,.htm,.rst,.py,.js,.ts,.css,.sql,.ini,.toml,.go,.rs,.java,.c,.h,.cpp,.vue,.pdf,.docx,.pptx,.xlsx">
 <div id="attachmentPreview">${attachmentListMarkup(pendingAttachments,true)}</div>
 <div class="attachment-help">PNG、JPG、GIF、WebP、文本及 PDF/DOCX/PPTX/XLSX · 单个最多 8 MiB，每条最多 8 个、合计 12 MiB</div>
 <div class="composeTools">
 <button type="button" id="addAttachment" class="minor-action attach-button" aria-label="添加文件或图片" title="上传文件或图片">${ico('Paperclip',17)}<span>添加文件</span></button>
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
 const attachmentInput=$('#attachmentInput');
 let attachmentReadBusy=false;
 const renderPendingAttachments=()=>{
  const preview=$('#attachmentPreview');
  if(preview)preview.innerHTML=attachmentListMarkup(pendingAttachments,true)
 };
 const setAttachmentControls=disabled=>{
  const add=$('#addAttachment');
  const input=$('#attachmentInput');
  if(add)add.disabled=disabled;
  if(input)input.disabled=disabled;
  $$('.attachment-remove').forEach(button=>button.disabled=disabled);
 };
 const readAttachment=file=>new Promise((resolve,reject)=>{
  const reader=new FileReader();reader.onerror=()=>reject(Error('读取文件失败，请重新选择'));
  reader.onload=()=>{const value=String(reader.result||''),comma=value.indexOf(',');if(comma<0)return reject(Error('无法读取文件内容'));resolve({name:file.name,mime_type:attachmentMime(file),data:value.slice(comma+1),size:file.size})};
  reader.readAsDataURL(file)
 });
 const addAttachments=async files=>{
  if(attachmentReadBusy){toast('附件仍在读取，请稍候');return}
  const selected=Array.from(files||[]);if(!selected.length)return;
  const remaining=chatAttachmentCount-pendingAttachments.length;if(remaining<=0){toast('每条消息最多添加 8 个文件或图片');return}
  if(selected.length>remaining)toast('已达到每条消息 8 个附件的上限，多余文件未添加');
  const accepted=selected.slice(0,remaining);
  let total=pendingAttachments.reduce((sum,f)=>sum+(f.size||attachmentSize(f)),0);
  for(const file of accepted){
   const extension=attachmentExtension(file.name);
   if(!extension||!chatAttachmentExtensions.has(extension)){toast(`暂不支持 ${file.name}，请上传文本、PDF、DOCX、PPTX、XLSX 或 PNG/JPG/GIF/WebP`);return}
   if(!file.size){toast(`附件 ${file.name} 为空`);return}
   if(file.size>chatAttachmentSingleLimit){toast(`附件 ${file.name} 超过 8 MiB`);return}
   if(total+file.size>chatAttachmentLimit){toast('附件总大小不能超过 12 MiB');return}
   total+=file.size;
  }
  attachmentReadBusy=true;setAttachmentControls(true);
  try{
   const staged=[];
   for(const file of accepted)staged.push(await readAttachment(file));
   pendingAttachments.push(...staged);renderPendingAttachments();
  }catch(err){toast(err.message||'读取附件失败')}
  finally{attachmentReadBusy=false;setAttachmentControls(Boolean(busy))}
 };
 $('#addAttachment').onclick=()=>attachmentInput.click();
 attachmentInput.onchange=async()=>{await addAttachments(attachmentInput.files);attachmentInput.value=''};
 $('#attachmentPreview').onclick=e=>{const b=e.target.closest('[data-remove-attachment]');if(!b||attachmentReadBusy||busy)return;pendingAttachments.splice(Number(b.dataset.removeAttachment),1);renderPendingAttachments()};
 $('#chatForm').addEventListener('paste',e=>{const files=Array.from(e.clipboardData?.items||[]).filter(x=>x.kind==='file').map(x=>x.getAsFile()).filter(Boolean);if(files.length){e.preventDefault();addAttachments(files)}});
 $('#chatForm').addEventListener('dragover',e=>{e.preventDefault();$('#chatForm').classList.add('drag-over')});
 $('#chatForm').addEventListener('dragleave',e=>{if(!e.relatedTarget||!$('#chatForm').contains(e.relatedTarget))$('#chatForm').classList.remove('drag-over')});
 $('#chatForm').addEventListener('drop',e=>{e.preventDefault();$('#chatForm').classList.remove('drag-over');addAttachments(e.dataTransfer?.files)});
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
  e.preventDefault();const question=q.value.trim();if(attachmentReadBusy){toast('附件仍在读取，请稍候再发送');return}if((!question&&!pendingAttachments.length)||busy)return;
 const outgoingAttachments=pendingAttachments.slice();
 const data={agent_id:chosen,question,attachments:outgoingAttachments.map(({name,mime_type,data})=>({name,mime_type,data})),thread_id:current,project,model_id:chatModelChoice};
  if(!current)data.model_id=chatModelChoice;
  if(modelSelect)modelSelect.disabled=true;
  q.value='';q.oninput();q.disabled=true;setAttachmentControls(true);
  $('#send').hidden=true;$('#stop').hidden=false;
  $('.chat-body').classList.remove('fresh');$('.welcome')?.remove();$('.sugg')?.remove();
  const log=$('#chatLog'),area=$('.chat-scroll');
  log.insertAdjacentHTML('beforeend',`<div class="userText"><span>${esc(question)}</span>${attachmentListMarkup(outgoingAttachments)}</div><article class="assistantReply"><div class="replyHead">${avatar(agent,true)}<strong>${esc(agent.name)}</strong><span id="progress" class="hint">处理中…</span></div><div id="toolsLog"></div><div class="markdown" id="pending"></div><div id="citations"></div></article>`);
  area.scrollTop=area.scrollHeight;
  let output='',liveThread=current;
  try{
   const result=await runJob('chat',data,(kind,v)=>{
    const stick=area.scrollHeight-area.scrollTop-area.clientHeight<110;
    if(kind==='delta'){output+=v;$('#pending').innerHTML=md(output)}
    if(kind==='chat_run'){liveThread=v.thread_id;current=liveThread}
    if(kind==='budget')$('#progress').textContent=`请求 ${v.calls} 次 · 工具 ${v.tool_calls} 次 · 预算计量 ${v.charged_tokens}`;
    if(kind==='context')$('#progress').textContent=v.status==='summarizing'?'正在压缩较早对话…':`历史 ${v.history_messages} 条${v.has_summary?' · 含摘要':''}`;
    if(kind==='mcp')$('#progress').textContent='MCP · '+({connecting:'连接中…',connected:'已连接',closed:'已关闭',error:'连接异常',cleanup_error:'关闭连接超时'}[v.status]||v.status);
    if(kind==='tool')$('#toolsLog').insertAdjacentHTML('beforeend',toolLine(v));
    if(kind==='delegation_start')$('#toolsLog').insertAdjacentHTML('beforeend',`<div class="logline">派活 → 临时子智能体「${esc(v.task_name||v.child_name||'子任务')}」：${esc(String(v.prompt||'').slice(0,80))}</div>`);
    if(kind==='delegation_end')$('#toolsLog').insertAdjacentHTML('beforeend',`<div class="logline">临时子智能体「${esc(v.task_name||v.child_name||'子任务')}」 ${v.status==='done'?'完成':'未完成（'+esc(v.status||'')+'）'}${v.elapsed_ms?' · '+(v.elapsed_ms/1000).toFixed(1)+' 秒':''}</div>`);
    if(kind==='sources'&&v.length)$('#citations').innerHTML=showRefs(v);
    if(stick)area.scrollTop=area.scrollHeight
   });
   pendingAttachments=[];current=result.thread_id;await refresh();if(view==='chat'&&current===result.thread_id)await showChat(true)
  }catch(err){
   $('#progress').textContent='';$('#pending').insertAdjacentHTML('beforeend',`<div class="error-line">${esc(err.message)}</div>`);
   if(liveThread){await refresh();$('#pending').insertAdjacentHTML('beforeend',btn('chat-runs','History','查看本次运行记录','tiny',liveThread))}
   $$('#progress,#pending,#toolsLog,#citations',log).forEach(el=>el.removeAttribute('id'));
   if(modelSelect)modelSelect.disabled=false;
   q.disabled=false;q.value=question;q.oninput();setAttachmentControls(false);$('#send').hidden=false;$('#stop').hidden=true;
   area.scrollTop=area.scrollHeight;q.focus();
   if(liveThread){current=liveThread;await showChat()}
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

async function editPreferences(){
 const value=await api('preferences',{});
 await dialog({title:'个人偏好',html:`<p>保存在本机，应用于浏览器里的对话。请勿填写密钥。外部消息渠道和工作流不会自动使用这些偏好。</p><label class="field">偏好与长期要求<textarea class="input" name="text" rows="10" maxlength="6000">${esc(value.text||'')}</textarea></label>`,save:f=>api('preferences',{text:f.get('text')})})
}
async function editChatContext(){
 if(!current)return;
 const id=current,value=await api('context',{id});
 await dialog({title:'对话摘要',width:700,html:`<p>上下文接近预算时，会额外请求当前模型压缩较早对话。原始聊天记录保留。图片摘要无法保留完整视觉细节。</p><p class="caption">摘要版本 ${Number(value.version||0)} · 已覆盖消息序号 ${Number(value.covered_seq||0)}。清空后下轮会重新读取历史并按需摘要。</p><label class="field">可编辑摘要<textarea class="input" name="summary" rows="12" maxlength="12000">${esc(value.summary||'')}</textarea></label>`,save:f=>api('save_context',{id,version:value.version||0,summary:f.get('summary')})})
}
const chatRunStates={running:'运行中',done:'完成',error:'失败',cancelled:'已停止',interrupted:'意外中断'};
function runUsageMarkup(events){
 const rows=events.filter(([k])=>k==='usage').map(([,v])=>v);
 const count=v=>v==null?'未知':Number(v).toLocaleString();
 return rows.length?`<details class="runIn" open><summary>模型报告用量 · ${rows.length} 次请求</summary><p class="caption">未报告的用量显示为未知。上下文预算使用估算值，二者可能不同。摘要会产生额外请求。</p>${rows.map(v=>`<div class="logline">${esc(v.provider||'')} · ${v.purpose==='summary'?'摘要':'回答'} · 输入 ${count(v.input_tokens)} · 输出 ${count(v.output_tokens)} · 合计 ${count(v.total_tokens)}</div>`).join('')}</details>`:'<p class="caption">没有模型报告用量。</p>'
}
async function showChatRuns(id){
 const rows=await api('chat_runs',{id});
 await dialog({title:'对话运行记录',width:830,ok:'关闭',cancel:'',html:rows.map(r=>{
  const events=r.events||[],elapsed=r.elapsed_ms??(r.ended?r.ended-r.started:null);
  const details=events.filter(([k])=>k!=='usage').map(([k,v])=>k==='tool'?toolLine(v):`<div class="logline">${esc(k)} · ${esc(JSON.stringify(v))}</div>`).join('');
  return `<details class="runIn"><summary>${esc(chatRunStates[r.status]||r.status)} · ${esc(new Date(r.started).toLocaleString())} · ${elapsed==null?'耗时未知':(elapsed/1000).toFixed(2)+' 秒'}</summary><p class="caption">运行 ${esc(r.id)}</p>${r.budget?`<pre>${esc(JSON.stringify(r.budget,null,2))}</pre>`:''}${r.error?`<div class="error-line">${esc(r.error)}</div>`:''}${runUsageMarkup(events)}<details class="runIn"><summary>工具与运行事件</summary>${details||'<p>无事件</p>'}</details>${r.partial?`<details class="runIn"><summary>已生成文本</summary><div class="plain">${esc(r.partial)}</div></details>`:''}</details>`
 }).join('')||empty('History','暂无记录','运行对话后会在此保存耗时、错误和模型报告用量。')})
}
async function setProject(){
 if(current){toast('当前对话的项目已固定，请新建对话切换项目');return}
 const result=await dialog({title:'项目目录',html:`${input('本机绝对路径','project',project,'D:\\Projects\\demo')}
 ${bridge?'<button class="btn" type="button" id="browse">浏览文件夹</button>':''}<div class="notice">清空路径即可关闭本次会话的全部项目工具。启用项目后，模型能按 Agent 权限读取内容。终端命令具有当前系统账户权限。</div>`,
 setup:bindFolderPicker,save:f=>({path:f.get('project').trim()})});
 if(result){project=result.path;$('#folderName').textContent=project.split(/[\\/]/).pop()||'选择项目';$('#folderName').parentNode.title=project}
}

async function editTaskBudget(){
 const value=await api('task_budget');
 await dialog({title:'整项任务预算',html:`<p>应用于下一项对话或工作流。摘要、子 Agent 和工作流共享同一份预算。用尽后停止后续执行，保留已完成结果，不会自动重放操作。</p>${input('最长运行秒数','timeout_seconds',value.timeout_seconds,'','number')}${input('最多模型请求次数','max_calls',value.max_calls,'','number')}${input('最多工具调用次数','max_tool_calls',value.max_tool_calls,'','number')}${input('任务 token 预算','max_tokens',value.max_tokens,'','number')}<p class="caption">请求前按保守输入估算和输出预留检查额度。服务商未报告用量时按预留计量，实际费用以服务商账单为准。</p>`,save:f=>api('task_budget',{limits:Object.fromEntries([...f].map(([k,v])=>[k,Number(v)]))})})
}
async function showFileChanges(){
 const rows=await api('file_changes',{project});
 const selected=await dialog({title:'文件修改记录',width:760,ok:'关闭',cancel:'',html:`<p>仅记录本应用文件工具产生的修改。终端命令、MCP 和外部操作不在撤销范围。文件后来有变化时会拒绝撤销。</p>${rows.map(r=>`<div class="row"><span class="grow">${esc(r.path)} · ${esc(r.status)}<br><small>${esc(r.id)}</small></span>${r.status==='done'?`<button type="submit" class="btn tiny" data-undo="${esc(r.id)}">预览撤销</button>`:''}</div>`).join('')||'<p>没有文件修改记录</p>'}`,setup:el=>{$$('[data-undo]',el).forEach(b=>b.onclick=()=>{el.choice=b.dataset.undo})},save:(_,el)=>el.choice||false});
 if(selected){await runJob('undo_file_change',{project,change_id:selected});toast('文件修改已撤销')}
}
async function retryChat(run_id){
 if(!await confirmBox('重试原提问','将连同原附件重新调用模型。请先核对上次已完成的文件、命令和外部操作，避免重复执行。'))return;
 const request_id=uid();savedTask({action:'chat',request_id});
 try{const task=await api('chat',{thread_id:current,agent_id:chosen,project,retry_run_id:run_id,question:'',request_id});savedTask({id:task.id,action:'chat'});await recoverTask({...task,kind:'chat',thread_id:current})}
 catch(e){toast(e.message)}
}
