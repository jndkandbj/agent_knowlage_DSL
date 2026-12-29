'use strict';
/* 求职展示：错误说人话、演示中心（演示数据/配置向导/任务回放）。
   后端接口 demo_status/demo_seed/demo_reset、setup_status、replay_list/replay_detail；
   接口未就绪（404/未知动作）时优雅降级，不白屏。 */

/* 把技术错误翻译成「发生了什么 + 下一步做什么」。保留原文附在后面便于排查。 */
function friendlyError(err,action=''){
 const raw=String(err?.message||err||'').trim();
 const status=err?.status;
 const wrap=(head,next)=>{const e=new Error(next?`${head}。${next}`:head);e.status=status;e.raw=raw;return e};
 if(err instanceof TypeError||/failed to fetch|networkerror|load failed/i.test(raw))
  return wrap('连不上智枢服务（服务器离线或网络中断）','请确认智枢还在运行、网络正常，然后刷新页面重试');
 if(/origin|请求来源|跨站|cors/i.test(raw))
  return wrap('请求来源被拦截（Origin 不匹配）','公网部署时请检查 LATTICE_PUBLIC_ORIGIN 是否与访问域名一致，改后重启智枢');
 if(status===403||/令牌|token|unauthorized|forbidden/i.test(raw)&&/失效|无效|过期|错误|invalid|expired/i.test(raw))
  return wrap('管理员令牌失效或不正确','请用终端最新输出的完整地址（含 # 后令牌）重新打开；服务器重启后旧链接可能作废');
 if(status===404||/未知.*(动作|接口|操作)|unknown (action|endpoint)|not found/i.test(raw))
  return wrap('这个功能后端还没就绪','请更新到最新版智枢并重启后再试，其它功能不受影响');
 if(/尚未配置|未配置.*模型|没有可用模型|needs_setup|api.?key.*(为空|未填|缺失)|请.*(填写|配置).*密钥/i.test(raw))
  return wrap('模型还没配置好','到「演示中心 → 模型配置向导」填好模型与 API Key，或先用内置本地摘录演示');
 if(/linux 不明文保存/i.test(raw))
  return wrap('Linux 上不能明文保存 API Key','请改填环境变量名（如 LATTICE_MODEL_KEY），并在服务器环境里注入密钥后重启智枢');
 if(/正在运行，请等待/.test(raw))
  return wrap('有任务或数据操作正在进行','等它完成后再重试，演示数据不会被删一半');
 if(/连接.*(超时|失败)|timed? ?out|connection (refused|reset)/i.test(raw))
  return wrap('连接超时或被拒绝','请检查服务是否在线、地址端口是否正确，稍后重试');
 if(status>=500)
  return wrap('智枢服务内部出错','请刷新重试；若反复出现，看终端日志定位'+(raw?`（${raw}）`:''));
 return err instanceof Error?err:wrap(raw||'操作失败','请稍后重试');
}
async function apiSoft(action,data={}){
 try{return {ok:true,data:await api(action,data)}}
 catch(e){return {ok:false,error:friendlyError(e,action)}}
}
const scTime=ms=>ms?new Date(ms).toLocaleString('zh-CN',{hour12:false}):'—';
const scStatusName={done:'已完成',error:'失败',cancelled:'已停止',running:'运行中',waiting_approval:'等审批'};

/* ---------- 演示中心 ---------- */
let scReplayPage=1;
async function showShowcase(){
 page('演示中心','求职展示一站式：填充演示数据、配置模型、回放任务，再按三步走完手机远程演示。',
  btn('sc-refresh','RefreshCw','刷新状态','soft'),
  `<div class="sc-steps">
    <div class="sc-step"><b><span class="num">1</span>填充演示数据</b><p>一键生成示例知识库、工作流、对话与任务记录，打开就有内容可讲。</p></div>
    <div class="sc-step"><b><span class="num">2</span>手机发指令</b><p>打开「远程控制」配对手机，在手机控制台发一条指令。</p><button type="button" class="btn tiny" data-sc="go-remote">${ico('Monitor',14)}去远程控制</button></div>
    <div class="sc-step"><b><span class="num">3</span>审批并看结果</b><p>敏感操作先在手机上审批，执行完在下方任务回放里复盘全过程。</p></div>
   </div>
   <div class="sc-grid">
    <article class="card sc-card"><div class="agentline"><span class="avatar">${ico('Sparkles',22)}</span>
     <div class="grow"><h3>演示数据</h3><div class="subline">示例知识库 · 工作流 · 对话 · 任务记录</div></div></div>
     <div class="sc-status" id="scDemoStatus">正在读取演示数据状态…</div>
     <div class="sc-actions">
      <button type="button" class="btn primary" data-sc="demo-seed">${ico('Play',15)}一键填充演示数据</button>
      <button type="button" class="btn danger" data-sc="demo-reset">${ico('RotateCcw',15)}重置演示数据</button>
     </div></article>
    <article class="card sc-card"><div class="agentline"><span class="avatar blue">${ico('KeyRound',22)}</span>
     <div class="grow"><h3>模型配置向导</h3><div class="subline">首次使用引导填模型与 API Key</div></div></div>
     <div class="sc-status" id="scSetupStatus">正在检查模型配置…</div>
     <div class="sc-actions">
      <button type="button" class="btn primary" data-sc="setup-wizard">${ico('KeyRound',15)}打开配置向导</button>
      <button type="button" class="btn" data-sc="go-models">${ico('Settings2',15)}去模型设置</button>
     </div></article>
   </div>
   <article class="card sc-card">
    <div class="agentline"><span class="avatar violet">${ico('History',22)}</span>
     <div class="grow"><h3>任务回放</h3><div class="subline">指令 → 工具调用 → 审批 → 结果，保留最近 3 天，过期自动清理</div></div></div>
    <div id="scReplayList"><div class="sc-status">正在读取任务记录…</div></div>
    <div id="scReplayDetail"></div>
   </article>`);
 main.querySelector('[data-act=sc-refresh]').onclick=()=>showShowcase();
 main.querySelectorAll('[data-sc]').forEach(b=>b.onclick=()=>scAction(b).catch(e=>toast(friendlyError(e).message)));
 await Promise.all([scLoadDemo(),scLoadSetup(),scLoadReplay(scReplayPage)]);
}
async function scAction(b){
 const act=b.dataset.sc;
 if(act==='go-remote')return navigate('remote');
 if(act==='go-models')return navigate('models');
 if(act==='setup-wizard')return openSetupWizard(true);
 if(act==='demo-seed'){
  b.disabled=true;
  const r=await apiSoft('demo_seed');
  b.disabled=false;
  if(!r.ok)return toast(r.error.message);
  toast(r.data.created?'演示数据已填充，去知识库和工作流看看':'演示数据已经在了，无需重复填充');
  await refresh();await scLoadDemo();await scLoadReplay(1);return;
 }
 if(act==='demo-reset'){
  const yes=await dialog({title:'重置演示数据',ok:'确认重置',style:'danger',width:470,
   html:'<p>将删除一键填充生成的演示知识库、工作流、对话和任务记录，并先自动做一份快照备份。</p><p class="caption">你自己的真实数据和无标记的遗留示例不会被删除。</p>'});
  if(!yes)return;
  b.disabled=true;
  const r=await apiSoft('demo_reset',{confirm:'RESET_DEMO'});
  b.disabled=false;
  if(!r.ok)return toast(r.error.message);
  toast(r.data.reset?'演示数据已重置':'当前没有可重置的演示数据');
  await refresh();await scLoadDemo();await scLoadReplay(1);
 }
}
async function scLoadDemo(){
 const host=$('#scDemoStatus');if(!host)return;
 const r=await apiSoft('demo_status');
 if(!host.isConnected)return;
 if(!r.ok){host.innerHTML=`<span class="warn">${esc(r.error.message)}</span>`;return}
 const d=r.data,counts=Object.entries(d.items||{}).map(([k,v])=>`${({kb:'知识库',agent:'Agent',flow:'工作流',thread:'对话',chat_run:'对话任务',run:'工作流运行'})[k]||k} ${v.length}`).join(' · ');
 host.innerHTML=d.seeded
  ?`<span class="tag mint">${ico('Check',13)}已填充</span> ${esc(counts)}<br><span class="hint">填充于 ${esc(scTime(d.seeded_at))}。${esc(d.note||'')}</span>${d.legacy_examples?.length?`<br><span class="hint">另有遗留示例：${esc(d.legacy_examples.join('、'))}（重置不会动它们）</span>`:''}`
  :`<span class="tag">未填充</span> 点下方按钮一键生成演示内容，重复填充不会翻倍。${d.legacy_examples?.length?`<br><span class="hint">已有遗留示例：${esc(d.legacy_examples.join('、'))}</span>`:''}`;
}
async function scLoadSetup(){
 const host=$('#scSetupStatus');if(!host)return;
 const r=await apiSoft('setup_status');
 if(!host.isConnected)return;
 if(!r.ok){host.innerHTML=`<span class="warn">${esc(r.error.message)}</span>`;return}
 const d=r.data;
 host.innerHTML=d.needs_setup
  ?`<span class="tag warn">尚未配置</span> ${esc(d.reason||'还没有可用模型')}。打开向导填好即可生成回答；不填也能用内置本地摘录演示知识库问答。`
  :`<span class="tag mint">${ico('Check',13)}已配置</span> ${esc(d.reason||'模型可用')}。${d.credential_storage==='environment_variable'?'当前为 Linux 环境变量注入密钥。':'密钥由 Windows 账户加密保存。'}`;
}
async function scLoadReplay(pageNo){
 const host=$('#scReplayList');if(!host)return;
 scReplayPage=pageNo;
 const r=await apiSoft('replay_list',{page:pageNo,page_size:10});
 if(!host.isConnected)return;
 if(!r.ok){host.innerHTML=`<div class="sc-status"><span class="warn">${esc(r.error.message)}</span></div>`;return}
 const d=r.data;
 if(!d.items?.length){host.innerHTML=empty('History','还没有任务记录','先填充演示数据，或发一条指令，任务过程会出现在这里。');return}
 host.innerHTML=`<div class="sc-replay">${d.items.map(it=>`
  <button type="button" class="sc-replay-item" data-replay="${esc(it.kind)}:${esc(it.id)}">
   <span class="avatar mini ${it.kind==='run'?'blue':''}">${ico(it.kind==='run'?'Workflow':'MessagesSquare',17)}</span>
   <span class="grow"><strong>${esc(it.question||it.name||it.id)}</strong>
   <span class="subline">${it.kind==='run'?'工作流运行':'对话任务'} · ${esc(scTime(it.started))}${it.elapsed_ms!=null?' · '+(it.elapsed_ms/1000).toFixed(1)+' 秒':''}${it.approval_history_available?'':' · 审批历史未记录'}</span></span>
   <span class="tag ${it.status==='done'?'mint':it.status==='error'?'warn':''}">${esc(scStatusName[it.status]||it.status||'—')}</span>
  </button>`).join('')}</div>
  <div class="sc-pager"><span class="hint">共 ${d.total} 条 · 保留 ${d.retention_days??3} 天</span><span class="spacer"></span>
   <button type="button" class="btn tiny" data-pager="-1" ${d.page<=1?'disabled':''}>上一页</button>
   <span class="hint">${d.page} / ${d.pages||1}</span>
   <button type="button" class="btn tiny" data-pager="1" ${d.page>=(d.pages||1)?'disabled':''}>下一页</button></div>`;
 host.querySelectorAll('[data-replay]').forEach(b=>b.onclick=()=>{
  const [kind,id]=b.dataset.replay.split(/:(.+)/);scLoadReplayDetail(kind,id);
 });
 host.querySelectorAll('[data-pager]').forEach(b=>b.onclick=()=>scLoadReplay(scReplayPage+Number(b.dataset.pager)));
}
function scEventHtml(ev){
 const [kind,data]=Array.isArray(ev)?ev:[ev?.kind||ev?.type||'事件',ev?.data??ev];
 const names={tool:'工具调用',approval:'审批',delta:'模型输出',log:'日志',sources:'引用来源',step:'工作流步骤',budget:'预算',chat_run:'任务开始'};
 let body='';
 if(kind==='approval'&&data&&typeof data==='object')
  body=`${esc(data.tool||'工具操作')} · ${data.approved===true?'已批准':data.approved===false?'已拒绝':'已处理'}${data.at?' · '+esc(scTime(data.at)):''}`;
 else if(typeof data==='string')body=esc(data.slice(0,600));
 else if(data&&typeof data==='object')
  body=`<pre>${esc(JSON.stringify(data,null,2).slice(0,1200))}</pre>`;
 return `<div class="sc-event"><b>${esc(names[kind]||kind)}</b> ${body}</div>`;
}
async function scLoadReplayDetail(kind,id){
 const host=$('#scReplayDetail');if(!host)return;
 host.innerHTML='<div class="sc-status">正在读取回放详情…</div>';
 const r=await apiSoft('replay_detail',{kind,id,page:1,page_size:50});
 if(!host.isConnected)return;
 if(!r.ok){host.innerHTML=`<div class="sc-status"><span class="warn">${esc(r.error.message)}</span></div>`;return}
 const d=r.data,det=d.detail||{};
 const result=det.partial||det.result||'';
 host.innerHTML=`<div class="sc-detail">
  <h3>${esc(det.question||det.name||id)}</h3>
  <div class="tags"><span class="tag ${det.status==='done'?'mint':'warn'}">${esc(scStatusName[det.status]||det.status||'—')}</span>
  <span class="tag">${esc(scTime(det.started))}</span>
  ${d.approval_history_available?'<span class="tag mint">含审批记录</span>':'<span class="tag warn">审批历史未记录（旧任务）</span>'}</div>
  ${result?`<div class="notice" style="margin-top:10px">${esc(String(result).slice(0,800))}</div>`:''}
  <div class="sc-events">${(d.events||[]).map(scEventHtml).join('')||'<div class="sc-status">这条任务没有过程事件。</div>'}</div>
  ${d.events_total>(d.events||[]).length?`<p class="hint">共 ${d.events_total} 个事件，这里显示前 ${(d.events||[]).length} 个。</p>`:''}
 </div>`;
 host.scrollIntoView({behavior:'smooth',block:'nearest'});
}

/* ---------- 模型配置向导 ---------- */
async function openSetupWizard(force=false){
 const r=await apiSoft('setup_status');
 if(!r.ok){if(force)toast(r.error.message);return false}
 const d=r.data;
 if(!d.needs_setup&&!force)return false;
 if(!force&&sessionStorage.getItem('lattice-setup-dismissed'))return false;
 const linux=d.credential_storage==='environment_variable';
 const presetKeys=presets.chat.filter(k=>k!=='ollama');
 const saved=await dialog({title:'模型配置向导',width:560,ok:'保存并开始使用',cancel:'先用本地摘录演示',
  html:`<p class="setup-note">${d.needs_setup?esc(d.reason||'还没有可用模型')+'。填好一个对话模型，智枢就能生成回答、调用工具。':'模型已配置，也可以再添加一个。'}</p>
  <label class="field">服务商<select class="input" name="vendor">${opts(presetKeys.map(k=>({id:k,name:vendors[k].name})),'deepseek')}</select></label>
  ${input('显示名称','name','我的模型','例如：DeepSeek 对话','text',true)}
  ${input('模型 ID','model','deepseek-chat','服务商提供的模型 ID','text',true)}
  <label class="field">服务基础地址<input class="input" name="url" value="${esc(vendors.deepseek.url)}" autocomplete="off"><small>包含接口版本路径，例如 /v1。</small></label>
  ${linux
   ?`<label class="field">API Key 环境变量名<input class="input" name="api_key_env" value="LATTICE_MODEL_KEY" autocomplete="off">
     <small>Linux 上智枢不明文保存 API Key：这里只填变量名，请在服务器环境（如 systemd EnvironmentFile 或 .env）里设置同名变量为真实密钥，重启智枢后生效。</small></label>`
   :`<label class="field">API Key<input type="password" class="input" name="api_key" autocomplete="off" placeholder="粘贴服务商的 API Key">
     <small>密钥由当前 Windows 账户加密保存，不会显示在界面上。</small></label>`}
  <div class="row"><button type="button" class="btn" data-wizard-test>${ico('Cable',15)}测试连接</button>
  <span class="caption grow" data-wizard-result role="status">测试会发送内置样例，可能产生少量费用；不测试也可直接保存。</span></div>`,
  setup:el=>{
   const form=$('form',el),vendor=form.elements.vendor;
   vendor.onchange=()=>{
    const v=vendors[vendor.value];
    form.elements.url.value=v.url;
    form.elements.model.value=v.sample||'';
    form.elements.model.placeholder=v.sample||'请填写模型 ID';
   };
   const draft=()=>{
    const f=new FormData(form);
    return {type:'chat',provider:vendors[f.get('vendor')].provider||'openai',
     name:f.get('name'),model:f.get('model'),url:f.get('url'),
     api_key:f.get('api_key')||'',api_key_env:f.get('api_key_env')||'',
     context_tokens:32768,output_tokens:4096};
   };
   el._wizardDraft=draft;
   $('[data-wizard-test]',el).onclick=async ev=>{
    const btnEl=ev.currentTarget,result=$('[data-wizard-result]',el);
    btnEl.disabled=true;result.textContent='正在测试连接…';
    const t=await apiSoft('test_model',draft());
    btnEl.disabled=false;
    result.textContent=t.ok?String(t.data||'连接成功'):t.error.message;
    result.className='caption grow '+(t.ok?'success':'failed');
   };
  },
  save:async(_,el)=>{
   const data=el._wizardDraft();
   if(!data.model?.trim())throw Error('请填写模型 ID');
   if(linux&&!data.api_key_env?.trim())throw Error('请填写 API Key 环境变量名');
   if(!linux&&!data.api_key?.trim())throw Error('请填写 API Key，或点「先用本地摘录演示」跳过');
   await api('save_model',data);
   return true;
  }});
 if(saved){
  sessionStorage.removeItem('lattice-setup-dismissed');
  await refresh();
  toast(linux?'模型已保存：请确认服务器环境变量已注入密钥，重启后生效':'模型已保存，可以开始对话了');
  if(view==='showcase'){await scLoadSetup()}
  return true;
 }
 sessionStorage.setItem('lattice-setup-dismissed','1');
 return false;
}
window.showShowcase=showShowcase;
window.openSetupWizard=openSetupWizard;
window.friendlyError=friendlyError;
