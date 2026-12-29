'use strict';
const flowStates={done:'已完成',error:'运行失败',running:'运行中',cancelled:'已停止',interrupted:'已中断'};
function flowBadge(status){
 const icon={done:'CircleCheck',running:'LoaderCircle',error:'TriangleAlert'}[status]||'CircleStop';
 return tag(icon,flowStates[status]||status,status==='done'?'mint':status==='error'?'failed':'')
}
function flowRunMeta(run){
 const channels={feishu:'飞书',ilink:'个人微信',wechat:'微信公众号'};
 const source=!run.channel?'本机':Object.hasOwn(channels,run.channel)?channels[run.channel]:'其他渠道';
 return source+' · '+esc(new Date(run.started).toLocaleString())
}
const flowFilters={scope:'all',query:'',folder:'',status:'',sort:'updated',scroll:0};
const flowCompare=new Intl.Collator('zh-CN',{numeric:true,sensitivity:'base'}).compare;
function flowFolders(){
 return [...new Set(S.flows.map(f=>f.folder).filter(Boolean))].sort(flowCompare)
}
function flowTags(flow){
 const tags=flow?.tags;
 return Array.isArray(tags)?tags:(tags?String(tags).split(/[,，]/).map(x=>x.trim()).filter(Boolean):[])
}
function flowFolderInput(value=''){
 return `<label class="field">文件夹<input class="input" list="flowFolders" name="folder" value="${esc(value)}" maxlength="60" placeholder="选择或输入新文件夹，留空则不分组" autocomplete="off"></label>
 <datalist id="flowFolders">${flowFolders().map(x=>`<option value="${esc(x)}"></option>`).join('')}</datalist>`
}
function flowFields(flow={}){
 return `<div class="flowFields">
 <label class="field">工作流名称<input class="input" name="name" value="${esc(flow.name)}" placeholder="例如：技术方案复核" maxlength="60" required autofocus autocomplete="off"></label>
 <label class="row flowCheck"><input type="checkbox" name="favorite" ${flow.favorite?'checked':''}>加入收藏</label>
 <label class="field wide">说明<textarea class="input" name="description" rows="2" maxlength="1000" placeholder="简述用途和需要提供的输入">${esc(flow.description)}</textarea></label>
 <div>${flowFolderInput(flow.folder)}</div>
 <label class="field">标签<input class="input" name="tags" value="${esc(flowTags(flow).join('，'))}" placeholder="多个标签用逗号分隔"></label></div>`
}
function flowData(f){
 return {name:f.get('name'),description:f.get('description'),folder:f.get('folder'),favorite:f.has('favorite'),
  tags:f.get('tags').split(/[,，]/).map(x=>x.trim()).filter(Boolean)}
}
async function openCreatedFlow(saved){
 unsaved=null;
 await refresh();
 Object.assign(flowFilters,{scope:'all',query:'',status:'',scroll:0,folder:flowFilters.folder===saved.folder?saved.folder:''});
 await navigate('flows',saved.id)
}
async function newFlow(){
 if(unsaved?.()&&!await confirmBox('新建工作流','放弃当前未保存的内容吗？'))return;
 const saved=await dialog({title:'新建工作流',ok:'创建',width:650,
 html:`${flowFields({folder:flowFolders().includes(flowFilters.folder)?flowFilters.folder:''})}
 <div class="flowFields">
 <label class="field">首个 Agent<select class="input" name="first"><option value="">空白脚本</option>${opts(S.agents,S.agents[0]?.id)}</select></label>
 <label class="field">下一步交给<select class="input" name="second"><option value="">无需第二步</option>${opts(S.agents,'')}</select></label></div>
 <div class="notice">创建后可以自由修改 Python 脚本，增加更多步骤、分支或循环。</div>`,
 save:f=>{
  const a=lookup(S.agents,f.get('first')),b=lookup(S.agents,f.get('second'));
  const first=a?`ask(${JSON.stringify(a.name)}, question)`:'question';
  const script=b?`draft = ${first}\nresult = ask(${JSON.stringify(b.name)}, draft)`:'result = '+first;
  return api('save_flow',{...flowData(f),question:'',script})
 }});
 if(saved)await openCreatedFlow(saved)
}
function editFlowMetadata(flow,copy=false){
 const fields=copy?{...flow,name:[...flow.name].slice(0,57).join('')+' 副本',favorite:false}:flow;
 return dialog({title:copy?'复制工作流':'编辑工作流信息',ok:copy?'创建副本':'保存',width:650,
  html:flowFields(fields)+(copy?'<div class="notice">复制脚本和运行输入，副本拥有独立的运行记录。</div>':''),
  save:f=>api('save_flow',{...flowData(f),...(copy?{script:flow.script,question:flow.question}:{id:flow.id})})})
}
function flowTime(value){
 if(!value)return '—';
 const date=new Date(value),now=new Date();
 if(Number.isNaN(date.getTime()))return '—';
 const pad=n=>String(n).padStart(2,'0');
 const prefix=date.toDateString()===now.toDateString()?'今天':(date.getFullYear()!==now.getFullYear()?date.getFullYear()+'/':'')+pad(date.getMonth()+1)+'/'+pad(date.getDate());
 return `<time datetime="${date.toISOString()}" title="${esc(date.toLocaleString())}">${prefix} ${pad(date.getHours())}:${pad(date.getMinutes())}</time>`
}
function flowRow(flow,agents){
 const {id,name,description,folder,favorite,last_run:run}=flow,tags=flowTags(flow);
 const label=favorite?'取消收藏':'收藏';
 const names=agents.join(' · ');
 const extra=tags.length>2?`<span class="hint" title="${esc(tags.slice(2).join('、'))}">+${tags.length-2}</span>`:'';
 return `<article class="flowRow flowColumns" data-flow-id="${esc(id)}">
  <input type="checkbox" aria-label="选择 ${esc(name)}" data-flow-check="${esc(id)}">
  <button type="button" class="ib flowStar" data-act="favorite-flow" data-id="${esc(id)}" aria-pressed="${!!favorite}" title="${label}" aria-label="${label}">
   <svg class="icon" aria-hidden="true" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linejoin="round"><path d="m12 2 3.1 6.5 7 1-5.05 5 1.2 7L12 18.2l-6.25 3.3 1.2-7-5.05-5 7-1z"/></svg></button>
  <button class="flowOpen" type="button" data-act="open-flow" data-id="${esc(id)}" title="打开 ${esc(name)}">
   <span class="avatar mini">${ico('Workflow',18)}</span>
   <span class="grow"><strong class="elide">${esc(name)}</strong>
   ${description?`<span class="hint elide" title="${esc(description)}">${esc(description)}</span>`:''}
   ${names?`<span class="flowAgents" title="脚本中引用的 Agent：${esc(names)}">${ico('Bot',14)}<span class="elide">${esc(names)}</span></span>`:''}</span>
  </button>
  <div class="flowLabels">
   <span class="row hint" title="${esc(folder||'未分组')}">${ico('Folder',14)}<span class="elide">${esc(folder||'未分组')}</span></span>
   ${tags.length?`<div class="row" title="${esc(tags.join('、'))}">${tags.slice(0,2).map(t=>tag('',t)).join('')}${extra}</div>`:''}
  </div>
  <button type="button" class="flowRecent" data-act="recent-flow" data-id="${esc(id)}" title="查看运行记录（共 ${Number(flow.run_count||0)} 次）">
   ${run?flowBadge(run.status):tag('Clock3','未运行')}
   ${run?`<span class="hint">${flowTime(run.started)}</span>`:''}
  </button>
  <div class="flowUpdated hint">${flowTime(flow.updated)}<span>${Number(flow.run_count||0)} 次运行</span></div>
  <div class="flowRowActions row">${btn('quick-run-flow','Play','运行','tiny',id)}${ib('more-flow','MoreHorizontal','更多操作',id)}</div>
 </article>`
}
function showFlowLibrary(){
 const state=flowFilters,folders=flowFolders(),active=S.flows.filter(f=>!f.archived);
 const groups={all:active,favorite:active.filter(f=>f.favorite),archived:S.flows.filter(f=>f.archived)};
 const titles={all:'全部',favorite:'收藏',archived:'已归档'};
 const agentNames=new Map(S.agents.map(a=>[a.id,a.name]));
 const references=new Map(S.flows.map(f=>[f.id,[...new Set((f.agent_refs||[]).map(a=>agentNames.get(a)||String(a)))]]));
 const scopes=Object.entries(groups).map(([k,v])=>`<button type="button" data-flow-scope="${k}">${titles[k]}<span>${v.length}</span></button>`).join('');
 // A leading space is trimmed from real folder names by the backend.
 const unfiled=' ';
 if(state.folder!==unfiled&&!folders.includes(state.folder))state.folder='';
 page('工作流','用 Python 串联多个 Agent。点击工作流名称编辑脚本，点击运行状态查看记录。',btn('new-flow','Plus','新建工作流','primary'),
 `<section class="flowLibrary">
  <div class="flowLibraryBar row">
   <div class="modelTabs" role="group" aria-label="工作流范围">${scopes}</div><span class="spacer"></span>
   <label class="modelSearch">${ico('Search',16)}<input id="flowSearch" type="search" value="${esc(state.query)}" aria-label="搜索工作流" placeholder="搜索名称、Agent、标签或脚本"></label>
  </div>
  <div class="flowFilters row">
   <select id="flowFolder" class="input" aria-label="按文件夹筛选"><option value="">全部文件夹</option><option value=" ">未分组</option>${opts(folders.map(id=>({id,name:id})),state.folder)}</select>
   <select id="flowStatus" class="input" aria-label="按最近运行状态筛选"><option value="">全部状态</option>${opts(Object.entries({...flowStates,none:'未运行'}).map(([id,name])=>({id,name})),state.status)}</select>
   <span class="spacer"></span><span id="flowCount" class="hint" role="status"></span>
   <select id="flowSort" class="input" aria-label="排序"><option value="updated">最近修改</option><option value="run">最近运行</option><option value="name">按名称</option><option value="count">运行次数</option></select>
  </div>
  <div id="flowList">
   <div class="flowTableHead flowColumns">
    <input type="checkbox" id="flowAll" aria-label="全选当前结果"><span></span>
    <span>工作流名称</span><span>文件夹 / 标签</span><span>最近运行</span><span class="flowUpdated">最新修改</span><span>操作</span>
    <div id="flowBulk" class="row" hidden><b id="flowSelected"></b><span class="spacer"></span>${btn('move-flows','Folder','移动到文件夹','tiny')}${btn('archive-flows','Archive','归档所选','tiny')}${ib('clear-flows','X','取消选择')}</div>
   </div>
   <div id="flowRows"></div>
  </div>
  <div id="flowMenu" popover></div>
 </section>`);
 const library=$('.flowLibrary'),container=$('.page',main),rows=$('#flowRows'),all=$('#flowAll'),menu=$('#flowMenu');
 const selected=()=>$$('[data-flow-check]:checked',rows).map(x=>x.dataset.flowCheck);
 let saving=false;
 function selection(){
  const total=rows.querySelectorAll('[data-flow-check]').length,n=selected().length;
  all.indeterminate=n>0&&n<total;all.checked=n>0&&n===total;
  $('#flowBulk').hidden=!n;
  $('#flowSelected').textContent=`已选 ${n} 项`;
  const restore=state.scope==='archived';
  $('[data-act=archive-flows]',library).innerHTML=ico(restore?'Undo2':'Archive',15)+(restore?'恢复所选':'归档所选')
 }
 function draw(){
  const group=groups[state.scope],search=state.query.trim().toLowerCase();
  const matches=group.filter(f=>
   (!state.folder||(f.folder||unfiled)===state.folder)&&(!state.status||(f.last_run?.status||'none')===state.status)&&
   (!search||[f.name,f.description,f.folder,...flowTags(f),...references.get(f.id),f.script].some(x=>String(x??'').toLowerCase().includes(search)))
  ).sort((a,b)=>{
   if(state.sort==='name')return flowCompare(a.name,b.name);
   if(state.sort==='run')return (b.last_run?.started||0)-(a.last_run?.started||0);
   if(state.sort==='count')return (b.run_count||0)-(a.run_count||0);
   return b.updated-a.updated
  });
  const filtered=search||state.status||state.folder;
  const placeholder=!S.flows.length?empty('Workflow','创建第一个工作流','使用右上角的「新建工作流」选择 Agent 或从空白脚本开始。'):
   filtered?empty('Search','没有匹配的工作流','更换关键词或调整筛选条件。',btn('reset-flow','RotateCcw','清除筛选')):
   state.scope==='favorite'?empty('BookMarked','暂无收藏','在工作流名称旁点亮星标，常用工作流就会显示在这里。'):
   state.scope==='archived'?empty('Archive','暂无归档','归档后会保留脚本和运行记录，随时可以恢复。'):
   empty('Workflow','工作流已全部归档','在「已归档」中恢复工作流，或新建一个。');
  $('.flowTableHead',library).hidden=!matches.length;
  rows.innerHTML=matches.map(f=>flowRow(f,references.get(f.id))).join('')||placeholder;
  $('#flowCount').textContent=`${matches.length} 个工作流`;
  for(const b of $$('[data-flow-scope]',library))b.setAttribute('aria-pressed',String(b.dataset.flowScope===state.scope));
  selection()
 }
 function showMenu(b,f){
  menu.innerHTML=btn('edit-flow','Pencil','编辑信息','',f.id)+btn('bind-flow','MessagesSquare','绑定消息渠道','',f.id)+btn('copy-flow','Copy','复制工作流','',f.id)+
   btn('runs-flow','History','运行记录','',f.id)+btn('archive-flow',f.archived?'Undo2':'Archive',f.archived?'恢复工作流':'归档工作流','',f.id)+
   btn('delete-flow','Trash2','删除工作流','danger',f.id);
  menu.showPopover();
  const pos=b.getBoundingClientRect();
  menu.style.left=Math.max(8,pos.right-menu.offsetWidth)+'px';
  menu.style.top=(pos.bottom+menu.offsetHeight+8<innerHeight?pos.bottom+4:Math.max(8,pos.top-menu.offsetHeight-4))+'px';
  $('button',menu).focus()
 }
 async function applyListChange(act,f){
  if(act==='bind-flow'){
   await navigate('channels',{target_type:'flow',flow_id:f.id});return
  }else if(act==='edit-flow'||act==='copy-flow'){
   const saved=await editFlowMetadata(f,act==='copy-flow');
   if(!saved)return;
   if(act==='copy-flow')return openCreatedFlow(saved)
  }else if(act==='favorite-flow'||act==='archive-flow'){
   const key=act==='favorite-flow'?'favorite':'archived';
   await api('save_flow',{id:f.id,[key]:!f[key]});
   if(key==='archived')toast(f.archived?'已恢复工作流':'已归档，脚本和运行记录已保留')
  }else if(act==='delete-flow'){
   if(!await confirmBox('删除工作流',`将永久删除「${f.name}」和关联运行记录，确定继续吗？`))return;
   await api('remove',{kind:'flow',id:f.id})
  }else if(act==='move-flows'||act==='archive-flows'){
   const ids=selected();
   if(!ids.length)return;
   if(act==='move-flows'){
    const result=await dialog({title:`移动 ${ids.length} 个工作流`,ok:'移动',html:flowFolderInput(),save:data=>({folder:data.get('folder')})});
    if(!result)return;
    await api('organize_flows',{ids,...result});toast(`已移动 ${ids.length} 个工作流`)
   }else{
    const archived=state.scope!=='archived',verb=archived?'归档':'恢复';
    if(!await confirmBox(verb+'工作流',`确认${verb}选中的 ${ids.length} 个工作流吗？脚本和运行记录都会保留。`))return;
    await api('organize_flows',{ids,archived});toast(`已${verb} ${ids.length} 个工作流`)
   }
  }else return;
  await refresh();if(library.isConnected)showFlowLibrary()
 }
 library.onclick=async e=>{
  const b=e.target.closest('button');if(!b||busy||saving)return;
  const {act,id,flowScope}=b.dataset,f=lookup(S.flows,id);
  if(flowScope){state.scope=flowScope;draw();return}
  if(act==='reset-flow'){Object.assign(state,{query:'',folder:'',status:'',scroll:0});showFlowLibrary();return}
  if(act==='clear-flows'){all.checked=false;all.onchange();return}
  if(act==='more-flow'){showMenu(b,f);return}
  if(menu.contains(b))menu.hidePopover();
  saving=true;
  try{
   if(['open-flow','quick-run-flow','runs-flow','recent-flow'].includes(act)){
    await navigate('flows',id);
    if(act==='quick-run-flow')$('[data-act=run-flow]',main)?.click();
    if(act==='runs-flow'||act==='recent-flow')$('[data-act=history-flow]',main)?.click()
   }else await applyListChange(act,f)
  }catch(err){toast(err.message)}finally{saving=false}
 };
 $('#flowSearch').oninput=e=>{state.query=e.target.value;draw()};
 for(const [selector,key] of [['#flowFolder','folder'],['#flowSort','sort'],['#flowStatus','status']]){
  const filter=$(selector);filter.value=state[key];filter.onchange=()=>{state[key]=filter.value;draw()}
 }
 all.onchange=()=>{$$('[data-flow-check]',rows).forEach(x=>x.checked=all.checked);selection()};
 rows.onchange=selection;
 container.onscroll=()=>{if(container.isConnected)state.scroll=container.scrollTop;if(menu.matches(':popover-open'))menu.hidePopover()};
 draw();container.scrollTop=state.scroll
}
function flowOptions(flow){
 return opts(S.flows.filter(f=>!f.archived||f.id===flow.id).map(f=>f.archived?{id:f.id,name:f.name+'（已归档）'}:f),flow.id)
}
async function showFlows(id=''){
 let flow=lookup(S.flows,id);
 if(!flow)return showFlowLibrary();
 main.innerHTML=`<header class="top flowHead">${btn('flow-home','ArrowLeft','工作流','soft')}
 <select id="flowSelect" aria-label="当前工作流">${flowOptions(flow)}</select>
 ${ib('bind-flow','MessagesSquare','绑定消息渠道',flow.id)}${ib('rename-flow','Pencil','重命名') }${ib('delete-flow','Trash2','删除工作流','','danger')}<span class="spacer"></span>
 ${btn('new-flow','Plus','新建','soft')}${btn('save-flow','Save','保存')}${btn('run-flow','Play','运行','primary')}
 <button type="button" class="btn danger" data-act="cancel" hidden>${ico('Square',14)} 停止</button></header>
 <section class="flowGrid">
 <div class="flowEditor">
 <div class="flowbar">${ico('FileCode2',16)} <b>Python 脚本</b><span id="saveState" class="hint">已保存</span><span class="spacer"></span>
 ${btn('insert-agent','Bot','插入 Agent','tiny')}${ib('flow-help','CircleHelp','脚本说明')}</div>
 <div class="editorPane"><div id="lineNos" aria-hidden="true"></div><textarea id="script" spellcheck="false" aria-label="Python 脚本" wrap="off" maxlength="150000"></textarea></div>
 <div class="editorFoot"><code>ask(agent, prompt)</code><span class="spacer"></span>Tab 缩进　 Ctrl S 保存</div>
 <label class="flowInput field">运行输入 <textarea id="flowQ" rows="3" class="input" placeholder="这里的内容会传给脚本变量 question" maxlength="32000"></textarea></label>
 </div>
 <div class="flowSide"><div class="flowbar"><div class="segment"><button class="on" data-act="output-flow">运行结果</button><button data-act="history-flow">历史记录</button></div>
 <span class="spacer"></span><span id="runState"></span></div><div id="flowOutput"></div></div>
 </section>`;
 const code=$('#script'),q=$('#flowQ'),nr=$('#lineNos'),out=$('#flowOutput'),sel=$('#flowSelect');
 const ctl=key=>$('[data-act="'+key+'"]',main);
 let last=null,saving=false,tab='output';
 code.value=flow.script;q.value=flow.question;
 const changed=()=>code.value!==flow.script||q.value!==flow.question;
 unsaved=changed;
 const sync=()=>{
  const count=code.value.split('\n').length;
  if(+nr.dataset.n!==count){
   nr.dataset.n=count;nr.textContent=Array.from({length:count},(_,i)=>i+1).join('\n')
  }
  nr.scrollTop=code.scrollTop;$('#saveState').textContent=changed()?'未保存':'已保存'
 };
 code.oninput=q.oninput=sync;code.onscroll=()=>nr.scrollTop=code.scrollTop;sync();
 const insert=s=>{code.focus();code.setRangeText(s,code.selectionStart,code.selectionEnd,'end');sync()};
 code.onkeydown=e=>{if(e.key==='Tab'&&!e.shiftKey){e.preventDefault();insert('    ')}};
 sel.onchange=()=>{const next=sel.value;sel.value=flow.id;navigate('flows',next).catch(e=>toast(e.message))};
 function setTab(name){
  tab=name;
  for(const key of ['output','history'])ctl(key+'-flow').classList.toggle('on',tab===key);
  $('#runState').innerHTML=tab==='output'&&last?flowBadge(last.status):''
 }
 function drawRun(run){
  last=run;setTab('output');
  if(!run){out.innerHTML=empty('Play','准备就绪','输入问题，运行后在这里查看各个 Agent 的回答和最终结果。');return}
  let steps='',refs=[],logs=[];const stepMap=new Map();
  for(const [kind,data] of run.events||[]){
   if(kind==='sources')refs=data;
   if(kind==='log')logs.push(data);
   if(kind==='step_start')stepMap.set(data.index,{...data,refs:[]});
   if(kind==='step_end'){const prev=stepMap.get(data.index)||{};stepMap.set(data.index,{...prev,...data,refs});refs=[]}
   if(kind==='step'&&![...stepMap.values()].some(x=>x.agent===data.agent&&x.output===data.output)){
    const idx=stepMap.size+1;stepMap.set(idx,{index:idx,agent:data.agent,input:data.input,output:data.output,status:'done',refs});refs=[]}
  }
  const planned=run.planned_steps||[];
  const ordered=[...stepMap.values()].sort((a,b)=>a.index-b.index);
  steps=ordered.map(data=>`<details class="flowStep" ${data.status==='error'?'style="border-color:#c0392b"':''}><summary><span class="stepNum">${data.index}</span><b class="grow elide">${esc(data.agent)}</b><span class="hint">${data.status==='error'?'失败':data.status==='running'?'运行中':'完成'}${data.elapsed_ms!=null?' · '+(data.elapsed_ms/1000).toFixed(1)+'s':''}</span>${ico('ChevronDown',15)}</summary>
    <div class="stepBody"><h4>输入</h4><div class="plain">${esc(data.input_summary||data.input||'')}</div><h4>输出</h4><div class="markdown">${md(data.output_summary||data.output||'')}</div>${data.error?`<div class="error-line">${esc(data.error)}</div>`:''}${showRefs(data.refs||[])}</div></details>`).join('');
  if(planned.length&&ordered.length<planned.length&&(run.status==='error'||run.status==='cancelled'))
   steps+=planned.slice(ordered.length).map((name,j)=>`<div class="flowStep" style="opacity:.55"><span class="stepNum">${ordered.length+j+1}</span> <b>${esc(name)}</b> <span class="hint">未执行</span></div>`).join('');
  const canResume=run.id&&!run.channel&&run.recovery?.eligible&&['error','cancelled','interrupted'].includes(run.status);
  const checkpoints=run.checkpoints||[],states={done:'已完成',pending:'执行结果待核对',uncertain:'执行结果待核对'};
  out.innerHTML=`${run.started?`<details class="runIn"><summary>${flowRunMeta(run)} · 本次输入与脚本</summary><div class="plain">${esc(run.question||'无输入')}</div><pre class="scriptPreview">${esc(run.script)}</pre></details>`:''}
   ${run.parent_run?`<p class="caption">从运行 ${esc(run.parent_run)} 续跑。</p>`:''}
   ${run.recovery?`<p class="caption">${esc(run.recovery.reason)}</p>`:''}
   ${checkpoints.length?`<details class="runIn" open><summary>步骤检查点 · ${checkpoints.filter(s=>s.status==='done').length}/${checkpoints.length} 已完成</summary>${checkpoints.map((s,i)=>`<div class="logline">${i+1} · ${esc(s.agent)} · ${esc(states[s.status]||s.status)}${s.reused?' · 已复用':''}</div>`).join('')}</details>`:''}
   ${canResume?`<div class="notice">续跑将复用已完成步骤的输出。${btn('resume-flow','Play','检查并续跑','tiny')}</div>`:''}
   ${run.mode?`<p class="caption">模式：${run.mode==='model'?'真实模型':'离线确定性'}${run.case_id?' · 案例 '+esc(run.case_id):''}${run.selected_supplier?' · 选中 '+esc(run.selected_supplier)+' · 总额 '+run.total+' 元':''}</p>`:''}
   ${run.elapsed_ms!=null?`<p class="caption">耗时 ${(run.elapsed_ms/1000).toFixed(2)} 秒</p>`:''}
   ${runUsageMarkup(run.events||[])}
   ${steps?`<div class="flowSteps">${steps}</div>`:''}
   ${logs.length?`<details class="runIn"><summary>日志 · ${logs.length}</summary><pre class="scriptPreview">${esc(logs.join('\n'))}</pre></details>`:''}
   ${run.status==='running'?'<div class="hint pulse">脚本运行中…</div>':''}
   ${run.error?`<div class="error-line">${esc(run.error)}</div>`:''}
   ${run.status==='done'?`<div class="row finalHead"><strong class="grow">最终结果</strong>${ib('copy-result','Copy','复制结果')}</div><div class="markdown">${md(run.result||'（空结果）')}</div>`:''}`;
 }
 async function historyList(){
  setTab('history');out.innerHTML='<div class="hint">读取中…</div>';
  const rows=await api('runs',{id:flow.id});if(tab!=='history'||!out.isConnected)return;
  out.innerHTML=rows.map(r=>`<div class="runRow row"><button class="grow" data-act="view-run" data-id="${r.id}"><div class="row">${flowBadge(r.status)}<span class="hint">${flowRunMeta(r)}</span></div><div class="elide">${esc(r.question||'无输入')}</div></button>${ib('remove-run','Trash2','删除记录',r.id,'danger')}</div>`).join('')||empty('History','暂无运行记录','本机保存每次脚本的运行结果。')
 }
 function lock(on,running=false){
  sel.disabled=code.disabled=q.disabled=on;
  for(const act of ['flow-home','insert-agent','save-flow','new-flow','bind-flow','delete-flow','rename-flow','run-flow','history-flow'])ctl(act).disabled=on;
  ctl('cancel').hidden=!running;ctl('run-flow').hidden=running
 }
 async function save(name=flow.name){
  if(saving||busy)return false;
  saving=true;lock(true);
  try{
   const updated=await api('save_flow',{id:flow.id,name,script:code.value,question:q.value});
   if(!out.isConnected)return false;
   flow=updated;code.value=flow.script;q.value=flow.question;sync();
   await refresh();sel.innerHTML=flowOptions(flow);return true
  }finally{saving=false;if(out.isConnected)lock(false)}
 }
 async function run(previous=null){
  if(previous&&(changed()||previous.script!==flow.script||previous.question!==flow.question)){
   toast('当前脚本或输入与原运行不同，请恢复原内容并保存后再续跑');return
  }
  if(changed()&&!await save())return;
  const uncertain=previous?.checkpoints?.some(s=>s.status!=='done');
  const confirmed=await dialog({title:(previous?'确认续跑「':'确认运行「')+flow.name+'」',width:680,ok:previous?'确认续跑':'确认运行',
   html:`<div class="notice warn">Python 脚本以当前 Windows 用户权限运行，可以访问文件和网络。请只运行已检查、可信的代码。每次调用 Agent 都可能发送输入和检索资料给其配置的模型。</div>
   ${previous?'<p>已完成的 Agent 步骤会直接复用原输出。系统会检查脚本、输入、Agent 和模型配置是否保持一致。</p>':''}
   ${uncertain?'<div class="notice warn">上次未完成的 Agent 调用可能已执行部分工具。请先核对外部服务和文件的实际结果。</div><label class="row"><input type="checkbox" name="retry_uncertain" required>我已核对执行结果，允许重新执行状态不确定的步骤</label>':''}
   <div class="flowConfirm"><b>运行输入</b><div class="plain">${esc(flow.question||'无输入')}</div></div>
   <div class="flowConfirm"><b>Python 脚本</b><pre class="scriptPreview">${esc(flow.script)}</pre></div>`,save:f=>({retry_uncertain:f.has('retry_uncertain')})});
  if(!confirmed)return;
  lock(true,true);
  const rec={...flow,id:'',events:[],status:'running',started:Date.now()};drawRun(rec);
  let raf=0;
  try{
   const value=await runJob('run_flow',{id:flow.id,script:flow.script,question:flow.question,confirmed:true,
    ...(previous?{resume_id:previous.id,retry_uncertain:confirmed.retry_uncertain}:{})},(k,v)=>{
    if(k==='flow_run'){rec.id=v.id;return}
    if(!['step','step_start','step_end','sources','log','tool','usage','mcp','context','warning'].includes(k))return;
    rec.events.push([k,v]);
    if(!raf)raf=requestAnimationFrame(()=>{raf=0;drawRun(rec)})
   });
   rec.id=value.id;rec.status='done';rec.result=value.result
  }catch(e){rec.error=e.message;rec.status=e.message==='已停止'?'cancelled':'error'}
  finally{
   cancelAnimationFrame(raf);
   // Refresh first so a fast return to the library cannot render stale run counts.
   try{
    if(rec.id)Object.assign(rec,await api('run_detail',{id:rec.id}));
    await refresh()
   }
   finally{
    if(out.isConnected){lock(false);drawRun(rec)}
    else if($('#flowRows'))showFlowLibrary()
   }
  }
 }
 const actions={
  'flow-home':()=>navigate('flows'),
  'bind-flow':b=>navigate('channels',{target_type:'flow',flow_id:b.dataset.id}),
  'flow-help':()=>dialog({title:'Python 工作流',cancel:'',ok:'知道了',html:`<p>用 question 读取运行输入，用 ask 按名称或 ID 调用 Agent。每次调用独立检索，返回文本。将最终文本赋给 result，使用 print 记录日志。</p><pre class="scriptPreview">draft = ask("资料助手", question)
print("已完成检索")
result = ask("验收专员", f"请核对以下资料：\\n{draft}")</pre><p>可使用标准库、分支和循环。每次运行最多 100 步、10 分钟。临时目录在结束后清理。需要保留的文件请使用绝对路径。</p>`}),
  'insert-agent':async()=>{
   if(!S.agents.length){toast('请先创建 Agent');return}
   const text=await dialog({title:'插入 Agent 调用',html:`<label class="field">Agent<select class="input" name="agent">${opts(S.agents,chosen)}</select></label>
    <label><input type="checkbox" name="stable"> 使用固定 ID，重命名后仍可调用</label><small class="hint">在光标处插入 ask 调用。将 question 改成上一步的变量即可传递结果。</small>`,ok:'插入',
    save:f=>{const a=lookup(S.agents,f.get('agent'));return `ask(${JSON.stringify(f.has('stable')?a.id:a.name)}, question)`}});
   if(text)insert(text)
  },
  'save-flow':async()=>{if(await save())toast('工作流已保存')},
  'run-flow':()=>run(),
  'resume-flow':()=>run(last),
  'rename-flow':()=>dialog({title:'重命名并保存',html:input('名称','name',flow.name,'','text',true),save:f=>save(f.get('name'))}),
  'delete-flow':async()=>{
   if(!await confirmBox('删除工作流','此工作流、尚未保存的修改和关联运行记录将一起删除，确定继续吗？'))return;
   await api('remove',{kind:'flow',id:flow.id});unsaved=null;await refresh();await navigate('flows')
  },
  'history-flow':historyList,'output-flow':()=>drawRun(last),
  'view-run':async b=>{const rec=await api('run_detail',{id:b.dataset.id});if(out.isConnected)drawRun(rec)},
  'copy-result':()=>copyText(last.result),
  'remove-run':async b=>{
   if(!await confirmBox('删除运行记录','确定删除这次运行的内容吗？'))return;
   await api('remove',{kind:'run',id:b.dataset.id});if(last?.id===b.dataset.id||(!last?.ended&&last?.status!=='done'))last=null;
   await refresh();if(out.isConnected)await historyList()
  }
 };
 main.querySelectorAll('.flowHead,.flowGrid').forEach(part=>part.onclick=async e=>{
  const b=e.target.closest('button[data-act]'),fn=b&&actions[b.dataset.act];
  if(!fn||busy||saving)return;
  try{await fn(b)}catch(err){toast(err.message)}
 });
 drawRun(null);
 if(window.scPendingRunId){const rid=window.scPendingRunId;window.scPendingRunId='';api('run_detail',{id:rid}).then(rec=>{if(out.isConnected)drawRun(rec)}).catch(()=>{})}
}
