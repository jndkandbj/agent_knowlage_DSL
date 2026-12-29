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
const SC_CASE_QUESTION='华桥制造采购伺服电机10台，三家报价比价并判定是否需要审批。';
const scTime=ms=>ms?new Date(ms).toLocaleString('zh-CN',{hour12:false}):'—';
const scStatusName={done:'已完成',error:'失败',cancelled:'已停止',running:'运行中',waiting_approval:'等审批'};

/* ---------- 演示中心 ---------- */
let scReplayPage=1;
async function showShowcase(){
 page('演示中心','采购案例演示：专用智能体协同、工作流串联，过程在任务回放里看。',
  btn('sc-refresh','RefreshCw','刷新状态','soft'),
  `   <article class="card sc-card">
    <div class="agentline"><span class="avatar">${ico('Workflow',22)}</span>
     <div class="grow"><h3>企业案例 · 华桥制造采购比价</h3><div class="subline">主编排 Agent 派发抽取/核价/复核三子 Agent（并行抽取，串行复核），命中规则先审批后存档</div></div></div>
    <div class="sc-status" id="scCaseStatus">正在读取案例状态…</div>
    <div class="sc-question"><span class="grow">测试问题：「${SC_CASE_QUESTION}」</span>
     <button type="button" class="btn tiny" data-sc="case-copy-question">${ico('Copy',14)}复制问题</button></div>
    <div class="sc-actions">
     <button type="button" class="btn primary" data-sc="case-run">${ico('Sparkles',15)}运行示例案例</button>
     <button type="button" class="btn primary" data-sc="case-flow-run">${ico('Workflow',15)}一键运行采购工作流</button>
    </div>
    <div id="scCaseResult"></div>
    <div id="scCaseRules"><div class="sc-status">正在读取审批规则…</div></div>
   </article>
   <article class="card sc-card">
    <div class="agentline"><span class="avatar violet">${ico('History',22)}</span>
     <div class="grow"><h3>任务回放</h3><div class="subline">指令 → 工具调用 → 审批 → 结果，保留最近 3 天，过期自动清理</div></div></div>
    <div id="scReplayList"><div class="sc-status">正在读取任务记录…</div></div>
    <div id="scReplayDetail"></div>
   </article>`);
 main.querySelector('[data-act=sc-refresh]').onclick=()=>showShowcase();
 main.querySelectorAll('[data-sc]').forEach(b=>b.onclick=()=>scAction(b).catch(e=>toast(friendlyError(e).message)));
 await Promise.all([scLoadCase(),scLoadReplay(scReplayPage)]);
}
async function scAction(b){
 const act=b.dataset.sc;
 if(act==='case-copy-question'){
  try{await navigator.clipboard.writeText(SC_CASE_QUESTION);toast('测试问题已复制')}
  catch{
   const ta=document.createElement('textarea');ta.value=SC_CASE_QUESTION;
   ta.style.position='fixed';ta.style.opacity='0';document.body.appendChild(ta);
   ta.select();
   const ok=document.execCommand&&document.execCommand('copy');ta.remove();
   if(ok)toast('测试问题已复制');
   else await dialog({title:'请选中后复制',ok:'完成',cancel:'',html:`<textarea class="input" rows="3" readonly>${esc(SC_CASE_QUESTION)}</textarea>`,setup:el=>setTimeout(()=>$('textarea',el).select(),10)});
  }
  return;
 }
 if(act==='case-flow-run')return scFlowRun(b);
 if(act==='case-run')return scCaseAction(act,b);
}

async function scFlowRun(b){
 const host=$('#scCaseResult');b.disabled=true;
 await apiSoft('case_seed');await refresh();
 const flow=(S.flows||[]).find(f=>f.id==='demo-procurement-flow');
 if(!flow){b.disabled=false;return toast('采购工作流未填充')}
 const st=await apiSoft('case_status');const mode=st.ok?st.data.default_mode:'offline';
 const started=Date.now();const tick=()=>{host.innerHTML=`<div class="sc-status">采购工作流运行中（${mode==='model'?'真实模型':'离线确定性'}模式）：抽取→核价→复核→汇总四步，已等待 ${Math.round((Date.now()-started)/1000)} 秒…</div>`};
 tick();const timer=setInterval(tick,1000);
 try{
  const value=await runJob('run_flow',{id:flow.id,script:flow.script,question:flow.question,confirmed:true},()=>{});
  clearInterval(timer);window.scPendingRunId=value.id;
  toast('工作流完成，打开运行详情');await navigate('flows',flow.id);
 }catch(e){clearInterval(timer);host.innerHTML=`<div class="sc-status"><span class="warn">${esc(friendlyError(e).message)}</span></div>`}
 b.disabled=false;
}
async function scLoadCase(){
 const host=$('#scCaseStatus');if(!host)return;
 const r=await apiSoft('case_status');
 if(!host.isConnected)return;
 if(!r.ok){host.innerHTML=`<span class="warn">${esc(r.error.message)}</span>`;return}
 let d=r.data;
 if(!d.seeded){await apiSoft('case_seed');const r2=await apiSoft('case_status');if(r2.ok)d=r2.data;await refresh()}
 host.innerHTML=(d.seeded?`<span class="tag mint">${ico('Check',13)}案例已就绪</span> ${esc(d.company)}`
  :`<span class="tag">案例准备中</span>`)
  +`<br><span class="hint">${d.default_mode==='model'?'已配置在线模型：点运行将真实派发子 Agent（约 1-2 分钟）。':'无在线模型：案例走离线确定性流程（明确标注，不冒充模型结果）。'}</span>`;
 scRenderRules(d);
}
function scRenderRules(d){
 const host=$('#scCaseRules');if(!host||!d.rules)return;
 const audit=d.rules_audit||[];
 host.innerHTML=`<div class="sc-rules"><h4>${ico('ShieldCheck',15)} 审批规则（采购编排 Agent 的业务规则）</h4>
  <p class="hint">${esc(d.rules_text||'')}</p>
  <p class="hint">规则是通用机制：每个专用智能体都可配置自己的业务规则。在「Agent 管理 → 采购编排 Agent → 业务规则」里修改，改动记审计；判定读配置，不写死在代码里。</p>
  ${audit.length?`<div class="sc-rule-audit"><b>最近改动</b>${audit.map(a=>`<div>${esc(scTime(a.at))} · ${esc(a.actor||'管理员')}：阈值 ${esc(a.old?.approval_total_limit)} → ${esc(a.new?.approval_total_limit)} 元</div>`).join('')}</div>`:''}
 </div>`;
}
function scCaseResultHtml(c){
 const rows=(c.rows||[]).map(r=>`<tr><td>${esc(r.supplier)}</td><td>${r.unit_price??'—'}</td><td>${esc(r.spec||'缺失')}</td><td>${r.delivery_days??'—'} 天</td><td>${r.eligible?'<span class="tag mint">合格</span>':'<span class="tag warn">排除</span>'} ${esc((r.flags||[]).join('；'))}</td></tr>`).join('');
 return `<div class="sc-detail"><h3>${esc(c.material_name||c.material_id||'采购案例')} × ${c.quantity}</h3>
  <div class="tags"><span class="tag ${c.status==='archived'?'mint':'warn'}">${esc({archived:'已存档',waiting_approval:'待审批',rejected:'已拒绝'}[c.status]||c.status)}</span>
  <span class="tag ${c.mode==='model'?'mint':''}">${c.mode==='model'?'真实模型模式（子 Agent 真实派发）':'离线确定性模式（无 LLM）'}</span>
  ${c.selected_supplier?`<span class="tag mint">选中 ${esc(c.selected_supplier)} · 总额 ${c.total} 元</span>`:''}</div>
  ${c.approval_reasons?.length?`<div class="notice" style="margin-top:10px">审批原因：${esc(c.approval_reasons.join('；'))}</div>`:''}
  <div style="overflow-x:auto"><table class="sc-table"><thead><tr><th>供应商</th><th>单价</th><th>规格</th><th>交期</th><th>判定</th></tr></thead><tbody>${rows}</tbody></table></div>
  ${c.status==='waiting_approval'?`<div class="sc-actions"><button type="button" class="btn primary" data-case-approve="${esc(c.id)}">批准并存档</button>
   <button type="button" class="btn danger" data-case-reject="${esc(c.id)}">拒绝</button></div>`:''}
  <p class="hint">子任务过程见下方任务回放（delegation 父子树）。</p></div>`;
}
async function scCaseAction(act,b){
 const host=$('#scCaseResult');
 if(act==='case-run'){
  await apiSoft('case_seed');
  b.disabled=true;host.innerHTML='<div class="sc-status">正在确认模型配置…</div>';
  const [st,setup]=await Promise.all([apiSoft('case_status'),apiSoft('setup_status')]);
  const online=setup.ok&&!setup.data.needs_setup;
  const mode=online?'model':'offline';
  const input=st.ok?{...st.data.sample_input}:{};
  input.idempotency_key='showcase-'+Date.now();
  const started=Date.now();
  const tick=()=>{const sec=Math.round((Date.now()-started)/1000);
   host.innerHTML=`<div class="sc-status">${mode==='model'
    ?`真实模型运行中：主 Agent 正在派发抽取/核价/复核三个子 Agent，约需 1-2 分钟，已等待 ${sec} 秒，请勿重复点击…`
    :`案例运行中（离线确定性模式，无 LLM 调用），已等待 ${sec} 秒…`}</div>`};
  tick();const timer=setInterval(tick,1000);
  const r=await apiSoft('case_run',{input,mode,confirm:mode==='model'});
  clearInterval(timer);
  b.disabled=false;
  if(!r.ok){host.innerHTML=`<div class="sc-status"><span class="warn">${esc(r.error.message)}</span></div>`;return}
  host.innerHTML=scCaseResultHtml(r.data);
  host.querySelectorAll('[data-case-approve],[data-case-reject]').forEach(btn=>btn.onclick=async()=>{
   const approved=btn.hasAttribute('data-case-approve');
   const a=await apiSoft('case_approve',{case_id:btn.dataset.caseApprove||btn.dataset.caseReject,approved});
   if(!a.ok)return toast(a.error.message);
   host.innerHTML=scCaseResultHtml(a.data);await scLoadCase();await scLoadReplay(1);
  });
  await scLoadCase();await scLoadReplay(1);return;
 }
}
async function scLoadReplay(pageNo){
 const host=$('#scReplayList');if(!host)return;
 scReplayPage=pageNo;
 const r=await apiSoft('replay_list',{page:pageNo,page_size:10});
 if(!host.isConnected)return;
 if(!r.ok){host.innerHTML=`<div class="sc-status"><span class="warn">${esc(r.error.message)}</span></div>`;return}
 const d=r.data;
 if(!d.items?.length){host.innerHTML=empty('History','还没有任务记录','先运行采购案例，或发一条指令，任务过程会出现在这里。');return}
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
 const names={tool:'工具调用',approval:'审批',delta:'模型输出',log:'日志',sources:'引用来源',step:'工作流步骤',budget:'预算',chat_run:'任务开始',delegation_start:'子任务派发',delegation_end:'子任务完成',warning:'警告'};
 let body='';
 if(kind==='approval'&&data&&typeof data==='object')
  body=`${esc(data.tool||'工具操作')} · ${data.approved===true?'已批准':data.approved===false?'已拒绝':'已处理'}${data.at?' · '+esc(scTime(data.at)):''}`;
 else if((kind==='delegation_start'||kind==='delegation_end')&&data&&typeof data==='object')
  body=`主 Agent → ${data.temporary?'临时子智能体':''}「${esc(data.task_name||data.child_name||data.child_agent_id||'子 Agent')}」 · ${esc(data.status||'')}${data.elapsed_ms!=null?' · '+(data.elapsed_ms/1000).toFixed(1)+' 秒':''}${data.prompt?' · '+esc(String(data.prompt).slice(0,160)):''}`;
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
  if(view==='showcase'){await scLoadCase()}
  return true;
 }
 sessionStorage.setItem('lattice-setup-dismissed','1');
 return false;
}
window.showShowcase=showShowcase;
window.openSetupWizard=openSetupWizard;
window.friendlyError=friendlyError;

