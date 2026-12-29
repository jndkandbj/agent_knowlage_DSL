'use strict';
const uid=()=>crypto.randomUUID?crypto.randomUUID():'xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx'.replace(/[xy]/g,c=>{const r=Math.random()*16|0;return(c=='x'?r:(r&0x3|0x8)).toString(16)});
const $=(s,el=document)=>el.querySelector(s), $$=(s,el=document)=>[...el.querySelectorAll(s)];
const main=$('#main'), rail=$('#rail');
const filePreview=location.protocol==='file:';
const token=filePreview?'':location.hash.slice(1)||sessionStorage.getItem('key');
if(!filePreview){
 if(token)sessionStorage.setItem('key',token);
 history.replaceState(null,'','/');
}
let S={agents:[],models:[],threads:[],bases:[],flows:[]},view='chat',current='',chosen='',busy=null,project='',unsaved=null;
const bridge=window.chrome?.webview;
const narrowWindow=matchMedia('(max-width: 880px)');
rail.classList.toggle('small',narrowWindow.matches);
narrowWindow.addEventListener('change',ev=>{rail.classList.toggle('small',ev.matches);drawRail()});
function esc(v){return String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))}
function ico(n,size=17){
 const svg=(icons[n]||icons.Dot).map(([tag,attrs])=>`<${tag} ${Object.entries(attrs).map(([k,v])=>k+'="'+esc(v)+'"').join(' ')} />`).join('');
 return `<svg class="icon" aria-hidden="true" width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">${svg}</svg>`
}
function md(s){
 return DOMPurify.sanitize(marked.parse(String(s||''),{breaks:true}),{
   ALLOWED_TAGS:'p br strong em del ul ol li hr table thead tbody th tr td code pre blockquote h1 h2 h3 h4 h5 h6 b i details summary'.split(' '),ALLOWED_ATTR:[],ALLOW_DATA_ATTR:false,ALLOW_ARIA_ATTR:false
 })
}
const btn=(act,icon,text,cl='',id='')=>`<button type="button" class="btn ${cl}" data-act="${act}" data-id="${esc(id)}">${icon?ico(icon,16):''}${esc(text)}</button>`;
const ib=(act,icon,title,id='',cl='')=>`<button type="button" class="ib ${cl}" data-act="${act}" data-id="${esc(id)}" title="${esc(title)}" aria-label="${esc(title)}">${ico(icon)}</button>`;
const tag=(icon,label,cl='')=>`<span class="tag ${cl}">${icon?ico(icon,14):''}<span class="elide">${esc(label)}</span></span>`;
const avatar=(a,small=false)=>`<span class="avatar ${esc(a?.color||'green')} ${small?'mini':''}">${ico('Bot',small?18:24)}</span>`;
const lookup=(list,id)=>list.find(x=>x.id===id);
const modelBy=id=>lookup(S.models,id)||S.models[0];
const modeNames={wiki:'Wiki',rag:'RAG',graph:'知识图谱'};
const toolsNames={read:'读取与搜索',write:'写入文件',shell:'PowerShell',git:'Git 状态与差异',skills:'Skills',mcp:'MCP'};
const projectToolsNames=Object.fromEntries(Object.entries(toolsNames).filter(([id])=>['read','write','shell','git'].includes(id)));
const sleep=ms=>new Promise(ok=>setTimeout(ok,ms));
function toast(text){
 const el=document.createElement('div');el.className='toast';el.textContent=text;
 $('#notices').replaceChildren(el);setTimeout(()=>el.remove(),text.length>42?6500:3200)
}
async function api(action,data={}){
 let r;
 try{r=await fetch('/api/'+action,{method:'POST',headers:{'X-Lattice-Token':token,'Content-Type':'application/json'},body:JSON.stringify(data)})}
 catch(e){throw friendlyError(e,action)}
 let o=null;try{o=await r.json()}catch{/* 非 JSON 响应按状态码翻译 */}
 if(!r.ok){
  const err=new Error(o?.error||('服务请求失败（'+r.status+'）'));err.status=r.status;
  throw friendlyError(err,action)
 }
 return o.data
}
async function refresh(){S=await api('state');if(!lookup(S.agents,chosen))chosen=S.agents[0]?.id||'';drawRail()}
function drawRail(){
 const nav=[['chat','SquarePen','新对话'],['agents','Bot','Agent 管理'],['knowledge','Library','知识库'],['flows','Workflow','工作流'],['channels','MessagesSquare','消息渠道'],['remote','Monitor','远程控制'],['showcase','Sparkles','演示中心']];
 const active=['mcp','skills','data'].includes(view)?'models':view;
 const item=([key,icon,label])=>`<button class="navbtn ${active===key&&!(key==='chat'&&current)?'active':''}" data-act="nav" data-id="${key}" title="${label}">${ico(icon,18)}<span>${label}</span>${key==='chat'?'<kbd>Ctrl N</kbd>':''}</button>`;
 const compact=rail.classList.contains('small');
 const tasks=ib('tasks','Activity','运行中的任务','',compact?'navbtn':'');
 const toggle=ib('rail',compact?'PanelLeftOpen':'PanelLeftClose',compact?'展开侧栏':'收起侧栏');
 rail.innerHTML=`<div class="brand"><img alt="" src="logo.svg"><span>智枢</span>${compact?'':tasks}${toggle}</div>
 <nav>${nav.map(item).join('')}${compact?tasks:''}</nav>
 <div class="historyHead">最近对话${ib('search-threads','Search','查找对话')}</div>
 <div class="history">${S.threads.map(t=>`<div class="hitem ${t.id===current&&view==='chat'?'current':''}"><button class="open elide" data-act="thread" data-id="${t.id}" title="${esc(t.agent_name+' · '+t.title)}">${esc(t.title)}</button>${ib('del-thread','Trash2','删除对话',t.id,'danger')}</div>`).join('')||'<div class="hist-empty">对话会保存在本机</div>'}</div>
 <div class="railfoot">${item(['models','Settings2','设置'])}<div class="navbtn" title="资料保存在当前 Windows 账户">${ico('HardDrive',17)}<span>本地工作区</span><small>v0.8</small></div></div>`
}
function dialog({title,html,ok='保存',save,width=550,setup,style='primary',cancel='取消'}){
 return new Promise(resolve=>{
  const el=document.createElement('dialog');el.className='l-dialog';el.style.width=`min(${width}px,94vw)`;
  el.innerHTML=`<form><div class="dialoghead"><h2 class="grow">${esc(title)}</h2><button type="button" class="ib" data-close aria-label="关闭">${ico('X')}</button></div><div class="dialogbody">${html}<div class="error-line" role="alert"></div></div><div class="dialogfoot">${cancel?`<button type="button" class="btn" data-close>${esc(cancel)}</button>`:''}<button type="submit" class="btn ${style}">${esc(ok)}</button></div></form>`;
  document.body.append(el);
  const form=$('form',el),submit=$('[type=submit]',el);
  let value=false;
  el.addEventListener('close',()=>{el.remove();resolve(value)},{once:true});
  $$('[data-close]',el).forEach(b=>b.onclick=()=>el.close());
  form.onsubmit=async ev=>{ev.preventDefault();submit.disabled=true;
   try{if(save)value=await save(new FormData(form),el);else value=true;el.close()}
   catch(e){$('.error-line',el).textContent=e.message;$('.error-line',el).scrollIntoView({block:'nearest'})}
   finally{submit.disabled=false}
  };
  setup?.(el);el.showModal()
 })
}
const confirmBox=(title,message)=>dialog({title,html:`<p>${esc(message)}</p>`,ok:'确认',width:445});
const input=(title,k,v='',hint='',type='text',required=false)=>`<label class="field">${title}<input class="input" type="${type}" name="${k}" value="${esc(v)}" ${required?'required':''} placeholder="${esc(hint)}" autocomplete="off"></label>`;
const opts=(list,id)=>list.map(a=>`<option value="${esc(a.id)}" ${id===a.id?'selected':''}>${esc(a.name)}</option>`).join('');
const checks=(list,key,ids)=>`<div class="checks">${Object.entries(list).map(([k,v])=>`<label><input name="${key}" type="checkbox" value="${esc(k)}" ${ids.includes(k)?'checked':''}>${esc(v)}</label>`).join('')}</div>`;
const empty=(icon,title,body,action='')=>`<div class="empty">${ico(icon,36)}<h3>${esc(title)}</h3><span>${esc(body)}</span>${action}</div>`;
function page(title,sub,actions,content){
 main.innerHTML=`<section class="page"><div class="page-inner"><div class="pageHead"><div class="grow"><h1>${title}</h1><p>${sub}</p></div>${actions}</div>${content}</div></section>`
}
async function navigate(next,id=''){
 if(busy){toast('任务运行中，请等待完成或先停止');return}
 if(unsaved?.()&&!await confirmBox('离开当前页面','存在尚未保存的修改，确定放弃吗？'))return;
 unsaved=null;view=next;current=next==='chat'?id:'';drawRail();main.replaceChildren();
 if(next==='chat')await showChat();
 if(next==='agents')showAgents();
 if(next==='models')showModels();
 if(next==='mcp')showMcp();
 if(next==='skills')await showSkills();
 if(next==='data')await showData();
 if(next==='flows')await showFlows(id);
 if(next==='knowledge')await showKnowledge(id);
 if(next==='channels')await showChannels(id);
 if(next==='remote')await showRemote();
 if(next==='showcase')await showShowcase()
}
function availableModes(ids){
 const modes=new Set(S.bases.filter(b=>ids.includes(b.id)).flatMap(b=>b.modes));
 return Object.keys(modeNames).filter(k=>modes.has(k))
}
function agentModes(a){return availableModes(a.kb_ids).filter(m=>a.modes.includes(m))}
function showAgents(){
 page('Agent 管理','为每个助手指定模型、知识库和可用工具。',btn('new-agent','Plus','新建 Agent','primary'),
 `<div class="cards">${S.agents.map(a=>`<article class="card">
 <div class="agentline">${avatar(a)}<div class="grow"><h3 class="elide">${esc(a.name)}${a.system?' · 系统':''}</h3><div class="subline elide">${esc(modelBy(a.model_id).name)}${a.system?(a.local_mode?' · 本地模式（未配置在线模型，不派活）':' · 系统默认 · 可临时派子智能体'):''}</div></div>${a.system?'':ib('edit-agent','Pencil','编辑 Agent',a.id)}</div>
 <p class="desc">${esc(a.prompt||'通用助手')}</p>
 <div class="tags">${a.kb_ids.map(k=>tag('BookOpen',lookup(S.bases,k)?.name,'mint')).join('')||tag('BookOpen','未绑定知识库')}</div>
 <div class="tags">${a.kb_ids.length?agentModes(a).map(m=>tag('',modeNames[m])).join('')||tag('CircleAlert','请重新选择检索方式'):''}${(a.mcp_ids?.length||0)+(a.mcp?.length||0)?tag('Cable',(a.mcp_ids?.length||0)+(a.mcp?.length||0)+' 个 MCP'):''}${a.skill_ids?.length?tag('BookOpenText',a.skill_ids.length+' 个 Skill'):''}${a.system?tag('Bot',a.local_mode?'本地模式不派活':'可临时派子智能体'):a.child_agent_ids?.length?tag('Bot',a.child_agent_ids.length+' 个子 Agent'):''}${a.flow_ids?.length?tag('Workflow',a.flow_ids.length+' 个工作流'):''}${a.tools.length?tag('Wrench',a.tools.length+' 项项目工具'):''}</div>
 <div class="cardActions">${btn('ask-agent','MessageSquareText','开始对话','tiny',a.id)}${a.system?'':ib('bind-agent','MessagesSquare','绑定消息渠道',a.id)}<span class="spacer"></span>${ib('copy-name','Copy','复制 Agent 名称',a.id)}${a.system?'':ib('del-agent','Trash2','删除 Agent',a.id,'danger')}</div></article>`).join('')}</div>
 ${S.agents.length?'':empty('Bot','还没有 Agent','先创建一个助手，再绑定你的知识库。')}`)
}
async function createAgent(kb='',agent=null,bindMcp=''){
 const chatModels=S.models.filter(m=>m.type==='chat');
 const generativeModels=chatModels.filter(m=>m.id!=='local');
 const a=agent?{...agent}:{name:'',color:'green',model_id:chatModels[1]?.id||'local',kb_ids:kb?[kb]:[],modes:Object.keys(modeNames),follow_modes:true,tools:[],mcp:[],mcp_ids:[],skill_ids:[],child_agent_ids:[],flow_ids:[]};
 if(bindMcp){
  a.tools=[...new Set([...a.tools,'mcp'])];
  a.mcp_ids=[...(a.mcp_ids||[]),bindMcp]
 }
 const result=await dialog({title:agent?'编辑 Agent':'新建 Agent',width:615,ok:agent?'保存修改':'创建 Agent',
 html:`<div class="splitrow"><div class="grow">${input('名称','name',a.name,'例如：研发问答助手','text',true)}</div><label class="field">标识颜色<select class="input" name="color">${opts(['松绿','琥珀','湖蓝','浅紫'].map((name,i)=>({name,id:['green','amber','blue','violet'][i]})),a.color)}</select></label></div>
 <label class="field">回答模型<select class="input" name="model_id">${opts(chatModels,a.model_id)}</select><div class="row"><small id="modelHint" class="grow"></small><button type="button" class="btn tiny" data-agent-add-model ${generativeModels.length?'hidden':''}>添加模型</button></div></label>
 <label class="field">角色指令<textarea class="input" rows="3" name="prompt" placeholder="回答范围、输出格式和语气">${esc(a.prompt)}</textarea></label>
 <label class="field">业务规则（JSON，可选）<textarea class="input" rows="4" name="rules_json" placeholder='{"approval_total_limit":50000,"require_delivery":true}'>${esc(a.rules&&Object.keys(a.rules).length?JSON.stringify(a.rules,null,2):'')}</textarea><small>这个专用智能体自己的业务阈值/开关，判定读配置不写死代码；改动记审计。留空表示无规则。</small></label>
 <div class="field">绑定知识库${S.bases.length?checks(Object.fromEntries(S.bases.map(k=>[k.id,k.name])),'kb_ids',a.kb_ids):'<small>请先在知识库中创建资料库。</small>'}<small>每次提问自动检索勾选的资料库。修改配置后需新开对话。</small></div>
 <div id="agentRetrieval" class="field"><div class="row">检索方式<span class="spacer"></span><label class="caption"><input type="checkbox" name="follow_modes" ${(a.follow_modes??a.modes.length===3)?'checked':''}> 跟随知识库设置</label></div>
 <div id="agentModes"></div><small id="modeHint"></small></div>
 <div id="toolFields" class="field">本地项目工具${checks(projectToolsNames,'tools',a.tools)}
 <small>需要在浏览器对话中选择项目。读取内容会发送给模型，写入、命令和 Git 操作逐次审批。</small></div>
 <div id="agentBindings" class="field"><h3>Agent 可用资源</h3>
 <small id="bindingHint">勾选后，该 Agent 可在浏览器对话中调用对应资源。MCP 与工作流执行仍会请求本次确认。</small>
 <div class="field" id="skillConfig">
  <div class="row">Skill<span class="spacer"></span></div>
  <div id="skillChoices">${skillChoices(a.skill_ids||[])}</div>
 </div>
 <div class="field" id="mcpConfig">
 <div class="row">MCP 服务</div>
 <div id="mcpChoices">${mcpChoices(a.mcp_ids||[])}</div>
 ${a.mcp?.length?`<div class="notice">此 Agent 还保留旧版私有 MCP 配置（${esc(a.mcp.map(s=>s.name).join('、'))}）。新服务请先在设置中添加，再回到这里勾选。勾选下方选项会移除旧配置。</div><label class="caption"><input type="checkbox" name="clear_legacy_mcp"> 移除旧版私有 MCP 配置</label>`:''}</div>
 <div class="field">子 Agent${(()=>{const list=S.agents.filter(x=>x.id!==a.id&&!x.system);return list.length?checks(Object.fromEntries(list.map(x=>[x.id,x.name])),'child_agent_ids',a.child_agent_ids||[]):'<small>还没有其他 Agent。</small>'})()}<small>子 Agent 使用各自的模型、知识库和资源配置。系统会阻止绑定循环。</small></div>
 <div class="field">工作流${(()=>{const list=S.flows.filter(x=>!x.archived);return list.length?checks(Object.fromEntries(list.map(x=>[x.id,x.name])),'flow_ids',a.flow_ids||[]):'<small>还没有可绑定的工作流。</small>'})()}<small>被绑定的工作流可由 Agent 按需调用，运行前会显示确认。</small></div></div>`,
 setup:el=>{
  const follow=$('[name=follow_modes]',el),manual=new Set(a.modes);
  const addModel=$('[data-agent-add-model]',el);
  addModel.onclick=async()=>{
   const before=new Set(S.models.map(m=>m.id));
   try{
    await modelEditor();
    const added=S.models.find(m=>m.type==='chat'&&!before.has(m.id));
    if(added){
     const select=$('[name=model_id]',el);
     select.innerHTML=opts(S.models.filter(m=>m.type==='chat'),added.id);
     select.value=added.id;sync()
     if(view==='agents')showAgents()
    }
   }catch(e){toast(e.message||'打开模型编辑器失败')}
  };
  const sync=ev=>{
   const ids=$$('[name=kb_ids]:checked',el).map(e=>e.value),available=availableModes(ids);
   $('#agentRetrieval',el).hidden=!ids.length;
   if(ev?.target.name==='modes'){
    follow.checked=false;
    for(const i of $$('[name=modes]',el))i.checked?manual.add(i.value):manual.delete(i.value)
   }else if(!ev||['kb_ids','follow_modes'].includes(ev.target.name)){
    if(ev?.target===follow&&!follow.checked)available.forEach(k=>manual.add(k));
    const which=Object.fromEntries(available.map(k=>[k,modeNames[k]]));
    $('#agentModes',el).innerHTML=checks(which,'modes',follow.checked?available:[...manual])
   }
   $('#modeHint',el).textContent=!$('[name=modes]:checked',el)?'当前没有可用的检索方式，请勾选或改为跟随知识库设置。':follow.checked?'每个库使用自己启用的方式，调整知识库后自动跟随。':'仅在各库已启用的范围内使用勾选的方式。';
   const local=$('[name=model_id]',el).value==='local';
   $('#modelHint',el).textContent=local?'本地摘录只返回命中原文，不使用生成模型或角色指令。添加模型后可生成回答。':'将问题、近期对话、较早对话摘要和相关材料发送给选定模型。摘要会产生额外模型请求。';
   addModel.hidden=S.models.some(m=>m.type==='chat'&&m.id!=='local') || !local;
   $('#toolFields',el).hidden=local;
   $('#bindingHint',el).textContent=local?'本地摘录模型只返回知识库原文，不能调用 MCP、Skill、子 Agent 或工作流。请选择对话模型后再绑定。':'勾选后，该 Agent 可在浏览器对话中调用对应资源。MCP 与工作流执行仍会请求本次确认。';
   $$('#agentBindings input, #agentBindings textarea, #agentBindings button',el).forEach(item=>item.disabled=local)
  };
  el.addEventListener('change',sync);sync()
  if(bindMcp)requestAnimationFrame(()=>$('#mcpConfig',el).scrollIntoView({block:'nearest'}))
 },
 save:async f=>{
  let data=Object.fromEntries(f);data.id=a.id;data.kb_ids=f.getAll('kb_ids');data.modes=f.getAll('modes');data.tools=data.model_id==='local'?[]:f.getAll('tools');
  data.follow_modes=f.has('follow_modes');
  data.mcp_ids=f.getAll('mcp_ids');data.skill_ids=f.getAll('skill_ids');
  data.child_agent_ids=f.getAll('child_agent_ids');data.flow_ids=f.getAll('flow_ids');
  const rulesText=(f.get('rules_json')||'').trim();
  try{data.rules=rulesText?JSON.parse(rulesText):{}}catch{throw Error('业务规则 JSON 格式不对，请检查括号和引号')}
  delete data.rules_json;
  if(f.has('clear_legacy_mcp'))data.mcp=[]
  const saved=await api('save_agent',data);
  // Update shared state before closing so reopening the editor sees the saved values.
  await refresh();return saved
 }});
 if(result){
  chosen=result.id;toast(agent?'Agent 已更新':'Agent 已创建');
  if(view==='agents')showAgents();else if(view==='mcp')showMcp();else await navigate('chat')
 }
}
window.createAgent=createAgent;
async function removeItem(kind,id){
 const names={model:'模型',agent:'Agent',thread:'对话',flow:'工作流',run:'运行记录'};
 if(kind==='model'){
  const model=lookup(S.models,id),users=S.agents.filter(a=>a.model_id===id),active=model&&activeModel(model);
  if(users.length||active){
   const reasons=[];
   if(users.length)reasons.push(`<p>仍被 ${users.length} 个 Agent 使用</p><ul>${users.map(a=>`<li>${esc(a.name)}</li>`).join('')}</ul><p class="caption">请先编辑这些 Agent，改用其他对话模型。</p>`);
   if(active)reasons.push('<p>这是当前已启用的检索模型。</p><p class="caption">请先在模型卡片上停用，再删除。</p>');
   await dialog({title:'暂不能删除模型',html:`<strong>${esc(model?.name||'模型')}</strong>${reasons.join('')}`,ok:'知道了',cancel:'',width:470});return
  }
  if(!await dialog({title:'删除模型',ok:'删除模型',style:'danger',width:500,
   html:`<strong>${esc(model.name)}</strong><p>${esc(categories[model.type]?.name||'')} · ${esc(model.model)} · ${esc(modelVendor(model))}</p><p class="caption">删除后将移除接口地址和已保存密钥，此操作无法撤销。</p>`}))return
 }else if(!await confirmBox('删除'+names[kind],`确认删除这条${names[kind]}吗？此操作无法撤销。`))return;
 await api('remove',{kind,id});await refresh();
 if(kind==='thread'){if(current===id)await navigate('chat');return}
 if(kind==='model')showModels();if(kind==='agent')showAgents();if(kind==='flow')await navigate('flows')
}
function savedTask(value){
 try{if(value===null)sessionStorage.removeItem('lattice-task');else if(value)sessionStorage.setItem('lattice-task',JSON.stringify(value));else return JSON.parse(sessionStorage.getItem('lattice-task')||'null')}catch{return null}
}
async function runJob(action,payload,receive=()=>{},existing=null){
 if(busy)throw Error('已有任务正在运行');
 busy={id:''};bridge?.postMessage('busy');
 let terminal=false;
 try{
  if(existing)busy=existing;
  else{
   const request_id=payload.request_id||uid();
   savedTask({action,request_id});
   busy=await api(action,{...payload,request_id});
  }
  savedTask({id:busy.id,action});
  let offset=0,last='',failures=0;
  while(true){
   let res;
   try{res=await api('poll',{id:busy.id,offset});failures=0}
   catch(e){
    if(!(e instanceof TypeError)||++failures>30)throw e;
    toast('连接中断，正在重连当前任务');await sleep(1000);continue
   }
   offset=res.offset;
   for(const [kind,data] of res.events)receive(kind,data);
   if(res.approval&&res.approval.id!==last){
    const a=res.approval;last=a.id;
    const accepted=await dialog({title:'允许这次操作？',html:`<strong>${esc(a.tool)}</strong><pre class="scriptPreview">${esc(a.details)}</pre><div class="notice warn">命令和 MCP 服务具有当前 Windows 用户权限，请先检查具体内容。</div>`,ok:'允许本次',cancel:'拒绝',width:690});
    try{await api('respond',{id:busy.id,request:a.id,accepted})}catch(e){toast(e.message||'审批已经结束')}
   }
   if(res.state!=='running')terminal=true;
   if(res.state==='error')throw Error(res.error);
   if(res.state==='cancelled')throw Error('已停止');
   if(res.state==='done')return res.out;
   await sleep(125)
  }
 }finally{if(terminal)savedTask(null);busy=null;bridge?.postMessage('idle')}
}
async function recoverTask(selected=null){
 const tasks=await api('tasks'),saved=savedTask();
 let task=selected||tasks.find(t=>t.id===saved?.id||saved?.request_id&&t.request_id===saved.request_id)||tasks.find(t=>t.state==='running');
 if(!task){
  if(saved){savedTask(null);toast('上次服务已结束，原提问保存在对话中。请核对执行结果后手动重试')}
  return false
 }
 if(task.kind==='chat'&&!task.thread_id){await sleep(100);task=(await api('tasks')).find(t=>t.id===task.id)||task}
 view='tasks';current=task.thread_id||'';drawRail();
 page('已重新连接任务','恢复输出和控制，执行中的操作保持原状态。',btn('cancel','Square','停止'),'<div id="recoverStatus" class="notice">正在恢复事件…</div><div id="recoverTools"></div><div id="recoverText" class="markdown"></div><div id="recoverSources"></div>');
 let output='',thread=task.thread_id||'';
 try{
  const result=await runJob(task.kind,{},(kind,v)=>{
   if(kind==='chat_run')thread=v.thread_id;
   if(kind==='delta'||kind==='log'){output+=String(v);$('#recoverText').innerHTML=md(output)}
   if(kind==='tool')$('#recoverTools').insertAdjacentHTML('beforeend',toolLine(v));
   if(kind==='sources')$('#recoverSources').innerHTML=showRefs(v);
   if(kind==='step')$('#recoverTools').insertAdjacentHTML('beforeend',`<pre>${esc(v.output)}</pre>`);
   if(kind==='budget')$('#recoverStatus').textContent=`模型请求 ${v.calls} 次 · 工具 ${v.tool_calls} 次 · 预算计量 ${v.charged_tokens}`;
  },task);
  thread=result?.thread_id||thread;
 }catch(e){await dialog({title:'任务已停止或连接结束',html:`<p>${esc(e.message)}</p><p>已完成操作可能仍然有效。重新执行前请先检查文件和运行记录。</p>`,ok:'知道了',cancel:''})}
 await refresh();await navigate('chat',thread);return true
}
async function showTasks(){
 const tasks=(await api('tasks')).filter(t=>t.state==='running');
 const selected=await dialog({title:'运行中的任务',ok:'关闭',cancel:'',html:tasks.map(t=>`<button type="submit" class="btn" data-task="${esc(t.id)}">${esc(t.kind)} · ${esc(t.id.slice(0,10))} · 连接</button>`).join('')||'<p>没有运行中的任务</p>',setup:el=>{$$('[data-task]',el).forEach(b=>b.onclick=()=>{el.choice=tasks.find(t=>t.id===b.dataset.task);})},save:(_,el)=>el.choice||false});
 if(selected)await recoverTask(selected);
}
