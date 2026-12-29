'use strict';
const categories={
 chat:{name:'对话',icon:'MessagesSquare',color:'green',use:'供 Agent 生成回答和调用工具。在「Agent 管理」中选择回答模型。',sample:'gpt-4.1-mini'},
 embedding:{name:'向量',icon:'Database',color:'blue',use:'将文档分块和问题转为向量，用于 RAG 语义检索。保存后可手动启用。',sample:'text-embedding-3-small'},
 rerank:{name:'重排序',icon:'ListFilter',color:'violet',use:'根据问题重新排列检索结果，让相关片段排在前面。保存后可手动启用。',sample:'jina-reranker-v2-base-multilingual'},
 vllm:{name:'视觉',icon:'ScanText',color:'amber',use:'导入图片时选择视觉模型，识别文字后写入知识库。每次发送前都会确认。',sample:'gpt-4.1-mini'},
 asr:{name:'语音识别',icon:'AudioLines',color:'rose',use:'导入音频时选择语音识别模型，将录音转写到知识库。每次发送前都会确认。',sample:'whisper-1'}
};
const vendors={
 openai:{name:'OpenAI',url:'https://api.openai.com/v1'},
 deepseek:{name:'DeepSeek',url:'https://api.deepseek.com/v1',sample:'deepseek-chat'},
 qwen:{name:'通义千问 · 百炼',url:'https://dashscope.aliyuncs.com/compatible-mode/v1'},
 anthropic:{name:'Anthropic',url:'https://api.anthropic.com/v1',provider:'anthropic'},
 gemini:{name:'Google Gemini',url:'https://generativelanguage.googleapis.com/v1beta',provider:'gemini'},
 ollama:{name:'Ollama 本机服务',url:'http://127.0.0.1:11434/v1'},
 jina:{name:'Jina AI',url:'https://api.jina.ai/v1'},
 cohere:{name:'Cohere',url:'https://api.cohere.com/v2',sample:'rerank-v3.5'},
 siliconflow:{name:'硅基流动',url:'https://api.siliconflow.cn/v1'},
 groq:{name:'Groq',url:'https://api.groq.com/openai/v1'},
 zhipu:{name:'智谱',url:'https://open.bigmodel.cn/api/paas/v4'},
 custom:{name:'自定义服务',url:''}
};
const presets={chat:['openai','deepseek','qwen','siliconflow','groq','zhipu','anthropic','gemini','ollama','custom'],
 embedding:['siliconflow','openai','qwen','jina','ollama','custom'],rerank:['siliconflow','jina','cohere','custom'],
 vllm:['openai','qwen','ollama','custom'],asr:['openai','custom']};
const protocols={chat:'OpenAI 兼容 · Chat Completions',embedding:'OpenAI 兼容 · Embeddings',
 rerank:'Jina / Cohere 兼容 · Rerank',vllm:'OpenAI 兼容 · 视觉对话',asr:'OpenAI 兼容 · Audio Transcriptions'};
let modelCategory='all',modelFilter='';
function vendorFor(m){
 if(!m.url&&m.type==='chat')return m.provider;
 return presets[m.type].find(v=>vendors[v].url===m.url?.replace(/\/+$/,'')&&(vendors[v].provider||'openai')===m.provider)||'custom'
}
function modelVendor(m){
 if(m.id==='local')return '内置';
 const key=vendorFor(m);
 if(key!=='custom')return vendors[key].name;
 return m.provider==='openai'?(m.type==='rerank'?'兼容服务':'OpenAI 兼容'):vendors[m.provider]?.name||'自定义服务'
}
function activeModel(m){
 return (m.type==='embedding'&&m.id===S.embedding.id)||(m.type==='rerank'&&m.id===S.reranker)
}
function renderModel(m){
 const type=categories[m.type],local=m.id==='local',active=activeModel(m);
 const used=S.agents.filter(a=>a.model_id===m.id).length;
 const address=m.url||vendors[m.provider]?.url||'';
 const details=local?'直接返回命中的知识库原文和来源，不调用生成模型。':address;
 const action=m.type==='chat'?tag('Bot',used+' 个 Agent'):['embedding','rerank'].includes(m.type)
  ?btn('toggle-model',active?'CircleStop':'Play',active?'停用':'启用',active?'tiny':'tiny primary',m.id)
  :tag('FileInput',m.type==='asr'?'导入音频时选择':'导入图片时选择');
 return `<article class="card modelCard ${active?'isActive':''}">
 <div class="agentline"><span class="avatar ${type.color}">${ico(local?'HardDrive':type.icon,22)}</span>
 <div class="grow"><h3 class="elide" title="${esc(m.name)}">${esc(m.name)}</h3><div class="subline elide" title="${esc(m.model)}">${esc(m.model)}</div></div>
 ${m.is_default?tag('Check','默认','mint'):''}${tag('',type.name,'kind '+type.color)}</div>
 <div class="modelMeta">${local?'':`<div class="row">${ico('Server',14)}<span class="grow elide">${esc(modelVendor(m))}</span>${ico('KeyRound',13)}${m.has_key?('密钥已配置'+(m.key_source?.startsWith('env:')?'（环境变量）':'')):'无密钥'}</div><div>近7天：${m.usage_7d?.calls?m.usage_7d.calls+' 次 · '+m.usage_7d.tokens+' tokens':'暂无记录'}</div>`}
 <div class="${local?'':'elide'}" title="${esc(details)}">${esc(details)}</div></div>
 <div class="cardActions">${action}${active?tag('Check','已启用','mint'):''}<span class="spacer"></span>
 ${local?tag('Check','内置','mint'):btn('test-model-card','Cable','测试','tiny',m.id)+(m.is_default?'':btn('set-default-model','Check','设默认','tiny',m.id))+btn('edit-model','Pencil','编辑','tiny',m.id)+ib('del-model','Trash2','删除模型',m.id,'danger')}</div></article>`
}
function showModels(){
 const emb=S.embedding,rerank=lookup(S.models,S.reranker);
 const labels={all:'全部',...Object.fromEntries(Object.entries(categories).map(([key,v])=>[key,v.name]))};
 const tabs=Object.entries(labels).map(([key,label])=>{
  const n=key==='all'?S.models.length:S.models.filter(m=>m.type===key).length;
  return `<button type="button" data-category="${key}" aria-pressed="${key===modelCategory}">${label}<span>${n}</span></button>`
 }).join('');
 const canDiscover=S.models.some(m=>m.id!=='local'&&m.provider==='openai');
 settingsPage('模型','对话 / 向量 / 重排序三类模型，密钥不回显。',`<div class="row">${canDiscover?btn('discover-models','List','获取模型列表',''):''}${btn('new-model','Plus','添加模型','primary')}</div>`,
 `<div id="setupBar" class="notice">正在检查模型配置…</div><div class="modelBar">
 <div class="modelTabs" role="group" aria-label="按模型分类筛选">${tabs}</div>
 <label class="modelSearch">${ico('Search',16)}<input id="modelSearch" type="search" aria-label="搜索模型" value="${esc(modelFilter)}" placeholder="搜索模型或服务商"></label>
 </div>
 <div id="modelUse" class="caption"></div><div id="modelList"></div>
 <h3 class="modelSub">知识库检索</h3>
 <div class="notice retrieval">
 <div class="row">${ico('Database',17)}<b>向量</b><span class="grow">${esc(emb.error||(S.embeddings?emb.model+(emb.env?' · 环境变量':''):'本地词频向量与 BM25'))}</span>
 ${emb.env?btn('toggle-model','','停用','tiny',''):''}</div>
 <div class="row">${ico('ListFilter',17)}<b>重排序</b><span class="grow">${esc(rerank?rerank.name+' · '+rerank.model:'未启用')}</span></div>
 ${S.embeddings||rerank?'<div class="caption">已启用的服务也适用于本地摘录、工作流和消息渠道。更换向量模型后，请在知识库的「文档」页重建向量。</div>':''}</div>
 <h3 class="modelSub">本地数据</h3><div class="row modelPath">${ico('HardDrive')}<code class="grow">${esc(S.data_dir)}</code>${ib('copy-path','Copy','复制数据目录')}</div>`);
 const draw=()=>{
  const search=modelFilter.toLowerCase().trim(),category=categories[modelCategory];
  const matches=S.models.filter(m=>(!category||m.type===modelCategory)&&
   [m.name,m.model,m.url,m.provider,modelVendor(m),categories[m.type].name].join(' ').toLowerCase().includes(search));
  $('#modelUse').textContent=category&&matches.length?category.use:'';
  $('#modelList').innerHTML=matches.length?`<div class="cards">${matches.map(renderModel).join('')}</div>`:
   search?empty('Search','没有匹配的模型','试试其他名称、模型 ID 或服务商。'):
   empty(category.icon,'还没有'+category.name+'模型',category.use)
 };
 for(const b of $$('[data-category]',main))b.onclick=()=>{
  modelCategory=b.dataset.category;
  for(const el of $$('[data-category]',main))el.setAttribute('aria-pressed',String(el===b));
  draw()
 };
 $('#modelSearch').oninput=e=>{modelFilter=e.target.value;draw()};
 draw();
 api('setup_status').then(st=>{const bar=$('#setupBar');if(bar)bar.innerHTML=(st.needs_setup?'⚠ 尚未配置可用模型：':'✓ 模型已就绪：')+esc(st.reason)}).catch(()=>{})
}
async function testModelCard(id){const m=lookup(S.models,id);try{toast(await api('test_model',{...m,api_key:''}))}catch(e){toast(e.message)}}
async function setDefaultModel(id){const m=lookup(S.models,id);await api('model_set_default',{type:m.type,id});await refresh();showModels();toast('已设为默认'+categories[m.type].name+'模型')}
async function discoverModels(){
 const sources=S.models.filter(m=>m.id!=='local'&&m.provider==='openai');
 if(!sources.length){toast('请先添加并保存一个 OpenAI 兼容服务');return}
 const initial=sources[0].id;
 await dialog({title:'导入服务商模型',width:560,ok:'导入所选模型',html:`<label class="field">已保存的服务<select class="input" id="discoverySource">${opts(sources,initial)}</select><small>只请求该服务的 GET /models 接口。使用已保存的密钥，列表仅在本机展示。</small></label>
 <label class="field">模型用途<select class="input" id="discoveryType">${opts(Object.entries(categories).map(([id,c])=>({id,name:c.name+'模型'})),'chat')}</select></label>
 <div class="row"><button type="button" class="btn" id="reloadModels">刷新列表</button><span class="caption grow" id="discoveryStatus">正在获取模型列表…</span></div>
 <div id="discoveredModels" class="discoveredModels" aria-live="polite"></div>`,
  setup:el=>{
   const source=$('#discoverySource',el),status=$('#discoveryStatus',el),list=$('#discoveredModels',el),reload=$('#reloadModels',el);
   const load=async()=>{
    reload.disabled=true;status.textContent='正在获取模型列表…';status.className='caption grow';list.replaceChildren();
    try{
     const result=await api('discover_models',{id:source.value});
     if(!result.models.length)status.textContent='服务返回了空模型列表，可继续手动添加。';
     else{
      status.textContent=`发现 ${result.models.length} 个模型，请勾选要保存的项目。`;
      list.innerHTML=result.models.map(m=>`<label class="discoveredModel"><input type="checkbox" value="${esc(m.id)}"><span class="grow"><strong>${esc(m.id)}</strong>${m.owned_by?`<small>${esc(m.owned_by)}</small>`:''}</span></label>`).join('');
     }
    }catch(e){status.textContent=e.message;status.className='caption failed'}
    finally{reload.disabled=false}
   };
   reload.onclick=load;source.onchange=load;load()
  },
  save:async(_,el)=>{
   const selected=$$('input[type=checkbox]:checked',$('#discoveredModels',el)).map(input=>input.value);
   if(!selected.length)throw Error('请至少勾选一个模型');
   if(selected.length>200)throw Error('每次最多导入 200 个模型');
   const result=await api('import_models',{id:$('#discoverySource',el).value,type:$('#discoveryType',el).value,model_ids:selected});
   await refresh();showModels();
   toast(`已导入 ${result.ids.length} 个模型${result.skipped.length?`，跳过 ${result.skipped.length} 个重复项`:''}`)
  }
 })
}
const shareNote={
 embedding:'启用 RAG 的知识库在导入、补建或重建时会发送文档分块，使用匹配向量检索时会发送查询。',
 rerank:'检索到多个候选结果时，会发送用户问题和候选片段，包含所选的 Wiki、RAG 和图谱结果。'
};
async function toggleModel(id){
 const m=id?lookup(S.models,id):{type:'embedding',name:'环境变量中的向量服务'};
 const on=!id||activeModel(m),kind=categories[m.type].name;
 const hint=on?(id?'停用后将保留模型配置和密钥，仍可再次启用。':'停用后将忽略环境变量。请在「设置 → 模型」中添加服务后再启用。'):
  `此设置将应用到所有知识库，包括本地摘录、工作流和渠道问答，同类已启用模型将被替换。${shareNote[m.type]}`;
 const yes=await dialog({title:(on?'停用':'启用')+kind+'模型',width:484,ok:on?'确认停用':'确认启用',
  html:`<strong>${esc(m.name)}</strong>${m.url?`<code class="modelAddress">${esc(m.url)}</code>`:''}<div class="notice ${on?'':'warn'}">${esc(hint)}</div>`});
 if(!yes)return;
 await api('set_active',{type:m.type,id:on?'':id});await refresh();showModels();toast(kind+'模型已'+(on?'停用':'启用'))
}

async function modelEditor(id){
 const m=lookup(S.models,id)||{type:modelCategory==='all'?'chat':modelCategory};
 const types=Object.entries(categories).map(([id,kind])=>({id,name:kind.name+'模型'}));
 const draft=el=>{
  const f=new FormData($('form',el));
  return {...Object.fromEntries(f),id,type:id?m.type:f.get('type'),clear_key:f.has('clear_key'),stream_usage:f.has('stream_usage'),set_default:f.has('set_default')}
 };
 const saved=await dialog({title:id?'编辑模型':'添加模型',width:580,
 html:`<div class="caption wide">三步：①选供应商预设（自动填地址）②填 Key 测试并拉模型列表 ③保存（可选设默认）</div><div class="modelForm">
 <label class="field">模型类别<select class="input" name="type" ${id?'disabled':''}>${opts(types,m.type)}</select></label>
 <label class="field">服务商预设<select class="input" name="vendor"></select></label>
 ${input('显示名称','name',m.name,'例如：项目问答','text',true)}
 ${input('模型 ID','model',m.model,'填写服务商提供的模型 ID','text',true)}
 <label class="field wide">接口协议<select class="input" name="provider"></select></label>
 <label class="field wide">服务基础地址<input class="input" name="url" value="${esc(m.url)}" autocomplete="off"><small>包含接口版本路径，例如 /v1。本机服务可以使用 HTTP。</small></label>
 <label class="field wide">API 密钥<input type="password" class="input" name="api_key" autocomplete="off" placeholder="${m.has_key?'留空保留原密钥':'本机服务可留空'}"><small>修改服务地址或接口协议时，请重新输入密钥，或勾选清空已保存的密钥。</small></label>
 <label class="field wide">密钥环境变量名（Linux 服务器用）<input class="input" name="api_key_env" value="${esc(m.api_key_env||'')}" placeholder="LATTICE_MODEL_KEY_XXX" autocomplete="off"><small>只接受 LATTICE_MODEL_KEY 前缀；填了则从服务器环境读 Key，不回显。</small></label>
 <label class="wide caption"><input type="checkbox" name="set_default"> 保存后设为该类别默认模型</label>
 ${m.has_key?'<label class="wide caption"><input type="checkbox" name="clear_key"> 清空已保存的密钥</label>':''}
 <div id="contextSettings" class="wide">
 <div class="splitrow">${input('上下文容量（token）','context_tokens',m.context_tokens||32768,'填写模型实际支持的容量','number',true)}${input('单次输出上限（token）','output_tokens',m.output_tokens||4096,'须小于上下文容量的一半','number',true)}</div>
 <small>用于分配历史、摘要和工具预算。默认容量为 32768，请按模型资料调整。历史压缩会额外请求当前模型并可能产生费用。文本用量采用保守估算，图片按每张 8192 预留，实际限制由服务商决定。</small>
 <div id="openaiOptions"><label class="field">输出限制参数<select class="input" name="output_parameter">${opts([{id:'max_tokens',name:'max_tokens（多数兼容服务）'},{id:'max_completion_tokens',name:'max_completion_tokens'}],m.output_parameter||'max_tokens')}</select></label>
 <label class="caption"><input type="checkbox" name="stream_usage" ${m.stream_usage?'checked':''}> 请求流式 token 用量（服务商需支持 include_usage）</label></div></div>
 <div id="typeHint" class="wide notice"></div>
 <div class="row wide">${btn('test-model','Cable','测试连接')}<button type="button" class="btn" id="listRemote">拉模型列表</button><select class="input grow" id="remoteModels" hidden></select><span class="caption grow" id="probeResult" role="status"></span></div>
 </div>`,
 setup:el=>{
  const form=$('form',el),{type,vendor,provider,url,model,api_key}=form.elements;
  const hint=$('#typeHint',el),probe=$('[data-act=test-model]',el),result=$('#probeResult',el);
  const defaultProbe='发送内置样例，可能产生费用。测试不会保存配置。';
  const syncBudget=()=>{
   const chat=type.value==='chat',openai=chat&&provider.value==='openai';
   $('#contextSettings',el).hidden=!chat;$('#openaiOptions',el).hidden=!openai;
   $$('#contextSettings input,#contextSettings select',el).forEach(x=>x.disabled=!chat||(!openai&&x.closest('#openaiOptions')))
  };
  let serial=0;
  const reset=()=>{serial++;result.textContent=defaultProbe;result.className='caption grow'};
  const setPreset=(key,first=false)=>{
   const service=vendors[key],kind=type.value;
   provider.value=(id&&first?m.provider:service.provider)||'openai';
   if(!first||!id)url.value=service.url;
   if(!first){api_key.value='';model.value=''}
   url.required=kind!=='chat'||key==='custom';
   url.placeholder=url.required?'请输入服务基础地址':vendors[provider.value].url;
   model.placeholder=service.sample||(['openai','jina'].includes(key)?categories[kind].sample:'请填写模型 ID')
   syncBudget()
  };
  const init=(first=false)=>{
   const kind=type.value,choices=[{id:'openai',name:protocols[kind]}];
   if(kind==='chat')choices.push({id:'anthropic',name:'Anthropic Messages'},{id:'gemini',name:'Google Gemini'});
   provider.innerHTML=opts(choices);
   const key=first&&id?vendorFor(m):presets[kind][0];
   vendor.innerHTML=opts(presets[kind].map(id=>({id,name:vendors[id].name})),key);
   setPreset(key,first);
   if(activeModel(m)){
    hint.classList.add('warn');
    hint.textContent='此模型已启用，保存修改后全局生效。'+shareNote[kind]
   }else hint.textContent=categories[kind].use
  };
  init(true);reset();
  type.onchange=()=>init();
  vendor.onchange=()=>setPreset(vendor.value);
  url.oninput=()=>{
   vendor.value=vendorFor({url:url.value,type:type.value,provider:provider.value});
   url.required=type.value!=='chat'||vendor.value==='custom'
  };
  provider.onchange=()=>{vendor.value=provider.value;setPreset(provider.value)};
  form.addEventListener('input',reset);
  $('#listRemote',el).onclick=async()=>{try{const r=await api('model_list_remote',{provider:provider.value,url:url.value,api_key:api_key.value,api_key_env:form.elements.api_key_env.value});const sel=$('#remoteModels',el);sel.innerHTML=r.models.map(x=>`<option value="${esc(x.id)}">${esc(x.id)}</option>`).join('');sel.hidden=!r.models.length;if(r.models.length)model.value=r.models[0].id;result.textContent='已拉取 '+r.models.length+' 个模型，可下拉选择'}catch(e){result.textContent=e.message;result.classList.add('failed')}};
  $('#remoteModels',el).onchange=e=>{model.value=e.target.value};
  probe.onclick=async()=>{
   if(!url.reportValidity()||!model.reportValidity())return;
   const seq=++serial;
   probe.disabled=true;result.textContent='正在测试连接…';result.className='caption grow';
   try{
    const msg=await api('test_model',draft(el));
    if(seq===serial){result.textContent=msg;result.classList.add('success')}
   }catch(e){if(seq===serial){result.textContent=e.message;result.classList.add('failed')}}
   finally{probe.disabled=false}
  }
 },save:async(_,el)=>{
  const data=draft(el);
  if(activeModel(m)&&(m.url!==data.url.trim()||m.model!==data.model.trim())&&!await confirmBox('更改正在使用的服务','新的配置会立即用于所有知识库。'+shareNote[m.type]+'确定保存吗？'))throw Error('已取消修改，原配置仍然生效。');
  const savedModel=await api('save_model',data);if(data.set_default)await api('model_set_default',{type:data.type,id:savedModel.id});return {...savedModel,type:data.type}
 }});
 if(saved){
  modelFilter='';
  if(modelCategory!=='all')modelCategory=saved.type;
  await refresh();showModels();toast('模型已保存')
 }
}
