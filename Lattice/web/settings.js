'use strict';

function settingsPage(title,description,actions,content){
 const tabs=[['models','Cpu','模型'],['mcp','Cable','MCP'],['skills','BookOpenText','Skills'],['data','HardDrive','数据与备份']];
 const nav=tabs.map(([id,icon,label])=>`<button data-act="nav" data-id="${id}" ${id===view?'aria-current="page"':''}>${ico(icon)}${label}</button>`).join('');
 page('设置','', '',`<nav class="settingsTabs" aria-label="设置分类">${nav}</nav>
 <div class="settingsHead"><div class="grow"><h2>${title}</h2><p>${description}</p></div>${actions}</div>${content}`);
 $('.page',main).classList.add('settingsPage')
}

const backupReasons={manual:'手动备份',automatic:'自动备份','before-update':'更新前备份','before-restore':'恢复前备份'};
function backupSize(bytes){return (bytes/1024/1024).toFixed(2)+' MiB'}
async function showData(){
 settingsPage('数据与备份','检查实际数据位置，备份聊天、知识库、配置及托管文件。',
  btn('backup-data','Save','立即备份','primary')+btn('refresh-data','RefreshCw','刷新','soft'),
  '<div id="dataStatus" role="status">正在读取数据状态…</div>');
 const host=$('#dataStatus');
 try{
  const state=await api('data');
  if(!host.isConnected)return;
  host.innerHTML=`<div class="notice"><p><strong>当前数据目录</strong></p><code>${esc(state.data_dir)}</code>
   <p><strong>备份目录</strong></p><code>${esc(state.backup_dir)}</code>
   <p>每天在数据有变化且任务空闲时自动备份，运行期间每分钟检查一次。${esc(state.retention)}。</p></div>
   ${state.error?`<p class="notice warn" role="alert">${esc(state.error)}</p>`:''}
   ${state.recovered?'<p class="notice">上次未完成的恢复已在启动时处理，消息渠道保持停止。</p>':''}
   <p class="caption">备份包含密钥的加密值及明文聊天、资料，请妥善保管。同一磁盘上的备份无法防范磁盘损坏。项目目录、项目中独立保存的 Skill 和外部文件不在备份范围内。</p>
   <div class="settingsRows">${state.backups.map(item=>`<article class="settingRow"><span class="avatar blue">${ico('Archive',21)}</span>
    <div class="grow"><strong>${esc(item.invalid?'清单无效':backupReasons[item.reason]||item.reason)}</strong>
    <div class="caption">${esc(item.created?new Date(item.created).toLocaleString():'')} ${item.invalid?'':backupSize(item.size)}</div>
    <code>${esc(item.id)}</code></div>${item.invalid?'':btn('restore-data','History','恢复','soft',item.id)}</article>`).join('')||'<p class="caption">暂无备份，点击「立即备份」创建第一份。</p>'}</div>`
 }catch(e){if(host.isConnected)host.innerHTML=empty('CircleAlert','无法读取数据状态',e.message)}
}
async function backupData(){
 const button=$('[data-act=backup-data]');if(button)button.disabled=true;
 try{await api('data',{op:'backup'});toast('完整备份已创建');if(view==='data')await showData()}
 finally{if(button?.isConnected)button.disabled=false}
}
async function restoreData(id){
 const preview=await api('data',{op:'preview',id});
 const result=await dialog({title:'从备份恢复',ok:'确认恢复',style:'danger',width:650,
  html:`<p>将恢复到 ${esc(new Date(preview.created).toLocaleString())} 的备份，包含 ${preview.files} 个文件。</p>
   <code>${esc(preview.id)}</code><div class="notice warn"><p>这会替换当前聊天、知识库、模型、Agent 和托管文件。程序会先保存当前完整备份。</p>
   <p>恢复后消息渠道保持停止，未完成的任务不会自动执行。Windows DPAPI 密钥在其他电脑或账户下可能需要重新配置。</p></div>
   ${input('输入“恢复”以确认','confirmation','','恢复','text',true)}`,
  setup:el=>{const field=$('[name=confirmation]',el),button=$('[type=submit]',el);button.disabled=true;field.oninput=()=>button.disabled=field.value!=='恢复'},
  save:f=>{if(f.get('confirmation')!=='恢复')throw Error('请输入“恢复”以确认');return api('data',{op:'restore',id,revision:preview.revision,confirmed:true})}
 });
 if(result){
  current='';chosen='';project='';unsaved=null;messages=[];
  chatModelChoice='';chatModelAgent='';chatWasThread=false;chatAttachmentOwner='';pendingAttachments=[];
  await refresh();await navigate('data');
  toast('数据已恢复，消息渠道保持停止')
 }
}

async function zipToBase64(file){
 const bytes=new Uint8Array(await file.arrayBuffer());
 const parts=[];
 for(let offset=0;offset<bytes.length;offset+=0x8000){
  parts.push(String.fromCharCode(...bytes.subarray(offset,Math.min(offset+0x8000,bytes.length))))
 }
 return btoa(parts.join(''))
}

const settingsSearch={mcp:'',skills:''};
function settingsList(items,placeholder,blank,render,searchText){
 const host=$('#settingsList');
 if(!items.length){host.innerHTML=blank;return}
 host.innerHTML=`<div class="row settingsFilter">
 <label class="modelSearch">${ico('Search',16)}<input type="search" placeholder="${placeholder}" aria-label="${placeholder}"></label>
 <span class="caption" role="status"></span></div><div class="settingsRows"></div>`;
 const search=$('input',host),rows=$('.settingsRows',host);
 search.value=settingsSearch[view];
 const draw=()=>{
  settingsSearch[view]=search.value;
  const q=search.value.trim().toLowerCase();
  const matches=items.filter(item=>searchText(item).toLowerCase().includes(q));
  $('.caption',host).textContent=`${matches.length} 项 · ${matches.filter(x=>x.enabled&&!x.shadowed).length} 项已启用`;
  rows.innerHTML=matches.map(render).join('')||empty('Search','没有匹配的结果','请尝试其他关键词。')
 };
 search.oninput=draw;draw()
}

function settingRow(kind,item,details,extra=''){
 const mcp=kind==='mcp',label=mcp?'MCP 服务':'Skill';
 const {id,name,enabled,shadowed}=item;
 return `<article class="settingRow">
 <span class="avatar ${mcp?'blue':'violet'}">${ico(mcp?'Server':'BookOpenText',21)}</span>
 <div class="grow"><strong>${esc(name)}</strong>
 <div class="settingDetail elide" title="${esc(details)}">${esc(details)}</div>${extra}</div>
 <div class="row settingActions">
 <button class="settingSwitch" type="button" role="switch" aria-checked="${enabled}" aria-label="${esc('启用 '+name)}"
 data-act="toggle-${kind}" data-id="${esc(id)}"><span></span>${shadowed?'同名覆盖':enabled?'已启用':'已停用'}</button>
 ${mcp?btn('test-mcp','Plug','测试连接','tiny',id):''}${btn('edit-'+kind,'Pencil','编辑','tiny',id)}${ib('remove-'+kind,'Trash2','删除'+label,id,'danger')}</div>
 </article>`
}

function mcpChoices(ids){
 const servers=S.mcp_servers||[];
 if(!servers.length)return '<small>还没有 MCP 服务。添加后可在多个 Agent 中勾选。</small>';
 return checks(Object.fromEntries(servers.map(s=>[s.id,s.name+(s.enabled?'':'（已停用）')])),'mcp_ids',ids)
}
function skillChoices(ids){
 const skills=S.skills||[];
 if(!skills.length)return '<small>还没有 Skill。请到「设置 → Skills」添加或导入 SKILL.md。</small>';
 return `<div class="checks">${skills.map(skill=>`<label title="${esc(skill.description||skill.name)}">
  <input name="skill_ids" type="checkbox" value="${esc(skill.id)}" ${ids.includes(skill.id)?'checked':''}>
  ${esc(skill.name)}${skill.enabled?'':'（已停用）'}</label>`).join('')}</div>
  <small>只会加载已勾选且已启用的 Skill。停用状态可在设置页管理。</small>`
}
function mcpUsers(id){return S.agents.filter(a=>a.mcp_ids?.includes(id))}

async function bindMcpAgent(id){
 const agents=S.agents.filter(a=>a.model_id!=='local'&&!a.mcp_ids?.includes(id));
 if(!agents.length){
  await dialog({title:'没有可绑定的 Agent',ok:'知道了',cancel:'',
   html:'<p>请先在「Agent 管理」中添加使用对话模型的 Agent。已绑定的 Agent 和使用本地摘录的 Agent 不会出现在候选列表中。</p>'});
  return
 }
 const selected=await dialog({title:'绑定 MCP 服务',ok:'检查 Agent 配置',
  html:`<label class="field">为「${esc(lookup(S.mcp_servers,id).name)}」选择 Agent
  <select name="agent" class="input">${opts(agents,'')}</select></label>
  <p class="caption">下一步会打开 Agent 编辑器，保存后生效。</p>`,save:f=>f.get('agent')});
 if(selected)await createAgent('',lookup(S.agents,selected),id)
}

function showMcp(){
 const custom=S.agents.filter(a=>a.mcp?.length);
 settingsPage('MCP 服务','统一管理本机与远程服务，再到 Agent 设置中选择可用服务。每次查询或调用工具前都需要确认。',
  btn('new-mcp','Plus','添加服务','primary')+btn('import-mcp-zip','Archive','导入 ZIP','soft'),
  `<div id="settingsList"></div>
  ${custom.length?`<h3 class="modelSub">旧版 Agent 私有配置</h3><div class="settingUsers">${custom.map(a=>btn('edit-agent','Bot',a.name+' · '+a.mcp.map(s=>s.name).join('、'),'tiny soft',a.id)).join('')}</div><p class="caption">这些配置保留以兼容旧 Agent。编辑时可以将服务迁移到共享 MCP，再清除私有配置。</p>`:''}
  <div class="settingsNote">${ico('ShieldCheck',16)}<span>支持 stdio、SSE 和 Streamable HTTP。同一任务内复用连接，任务结束后关闭。失败调用不会自动重试。</span></div>`);
 settingsList(S.mcp_servers||[],'搜索服务、命令或 Agent',
  empty('Cable',custom.length?'还没有共享 MCP 服务':'还没有 MCP 服务','添加已安装的服务，绑定 Agent 后即可在项目对话中使用。'),
  server=>{
   const users=mcpUsers(server.id);
   const usage=(users.length?users.map(a=>btn('edit-agent','Bot',a.name,'tiny soft',a.id)).join(''):'未绑定 Agent')+
    btn('bind-mcp','Plus','绑定 Agent','tiny soft',server.id);
   const tested=server.test?.checked?`<div class="caption">上次测试 ${esc(new Date(server.test.checked).toLocaleString())} · ${server.test.status==='done'?'连接成功 · '+Number(server.test.tools_count)+' 个工具':'连接失败'}</div>`:'';
   return settingRow('mcp',server,server.transport&&server.transport!=='stdio'?server.transport+' · '+server.url:[server.command,...(server.args||[])].join(' '),`<div class="settingUsers">${usage}</div>${tested}`)
  },s=>[s.name,s.command,s.url,...mcpUsers(s.id).map(a=>a.name)].join(' '))
}

async function mcpEditor(id){
 const server=id?lookup(S.mcp_servers,id):{name:'',command:'',args:[],cwd:'',transport:'stdio',enabled:true};
 const users=id?mcpUsers(id):[];
 const result=await dialog({title:id?'编辑 MCP 服务':'添加 MCP 服务',width:560,
  html:`${input('服务名称','name',server.name,'例如 project-tools','text',true)}
  <label class="field">传输方式<select name="transport" class="input">${opts([{id:'stdio',name:'本机 stdio'},{id:'streamable_http',name:'Streamable HTTP'},{id:'sse',name:'SSE'}],server.transport||'stdio')}</select></label>
  <div data-mcp-stdio>${input('启动程序','command',server.command||'','例如 node.exe 或程序的绝对路径','text',true)}
  <label class="field">启动参数<textarea class="input code" name="args" rows="4" spellcheck="false" placeholder="C:\\Tools\\server.js&#10;--verbose">${esc(server.args.join('\n'))}</textarea>
  <small>每行一个参数，路径包含空格时也无需加引号。参数以明文保存，请勿填写密钥。</small></label>
  ${server.cwd?`<div class="notice">工作目录由 ZIP 导入包管理，当前为 <code>${esc(server.cwd)}</code>。</div>`:''}</div>
  <div data-mcp-remote>${input('服务 URL','url',server.url||'','https://example.com/mcp','url')}
  ${input('Bearer Token','bearer_token','',server.has_token?'已保存，留空保留':'可选，使用 Windows DPAPI 加密保存','password')}
  <label><input type="checkbox" name="clear_token">清除已保存的 Token</label><p class="caption">URL 不允许携带凭据或查询参数。远程地址使用 HTTPS，本机回环可用 HTTP。当前仅支持 Bearer Token 认证。更改 URL 会清除旧 Token，需要重新填写。</p></div>
  <label class="row"><input type="checkbox" name="enabled" ${server.enabled?'checked':''}>启用服务</label>
  ${users.length?`<div class="notice">修改将从下一轮对话起应用到 ${esc(users.map(a=>a.name).join('、'))}。</div>`:''}`,
  setup:el=>{
   const select=$('[name=transport]',el),sync=()=>{
    const local=select.value==='stdio';
    for(const [selector,on] of [['[data-mcp-stdio]',local],['[data-mcp-remote]',!local]]){
     const part=$(selector,el);part.hidden=!on;$$('input,textarea',part).forEach(x=>x.disabled=!on)
    }
   };select.onchange=sync;sync()
  },
  save:f=>api('save_mcp',{id,name:f.get('name'),transport:f.get('transport'),command:f.get('command')||'',url:f.get('url')||'',enabled:f.has('enabled'),
   args:(f.get('args')||'').split(/\r?\n/).filter(v=>v.trim()),...(server.cwd&&f.get('transport')==='stdio'?{cwd:server.cwd}:{}),
   ...(f.get('bearer_token')?{bearer_token:f.get('bearer_token')}:{}),clear_token:f.has('clear_token')})
 });
 if(result){
  if(!id)settingsSearch.mcp='';
  await refresh();
  if(view==='mcp')showMcp();
  toast('MCP 服务已保存')
 }
 return result
}

async function testMcp(id){
 const server=lookup(S.mcp_servers,id),local=!server.transport||server.transport==='stdio';
 if(!await confirmBox('测试 MCP 连接',local?'将启动该本机程序并读取工具清单。程序具有当前系统账号权限，确认继续吗？':'将连接 '+server.url+' 并读取工具清单。若已配置 Token，会发送给该服务，确认继续吗？'))return;
 try{
  const result=await runJob('test_mcp',{id,confirmed:true});
  await dialog({title:'MCP 连接成功',ok:'关闭',cancel:'',html:`<p>发现 ${result.tools_count} 个工具。</p><div class="plain">${esc(result.tools.join('\n'))}</div>`})
 }finally{await refresh();if(view==='mcp')showMcp()}
}

async function importMcpZip(){
 const file=await new Promise(resolve=>{
  const picker=document.createElement('input');picker.type='file';picker.accept='.zip,application/zip';
  picker.onchange=()=>resolve(picker.files?.[0]||null);picker.click()
 });
 if(!file)return;
 try{
  if(file.size>12*1024*1024)throw Error('压缩包最多 12 MiB');
  const archive=await zipToBase64(file);
  const suggested=await api('inspect_mcp_zip',{archive,filename:file.name});
  const command=suggested.command||'';
  const args=(suggested.args||[]).join('\n');
  const result=await dialog({title:'导入 MCP 压缩包',width:600,
   html:`<div class="notice">导入会保留 ZIP 内文件。智枢不会自动安装依赖或运行服务。
    检测到 ${suggested.total_files} 个文件${command?`，建议入口为 ${esc(command)} ${esc(args)}`:'，未能唯一识别入口，请填写启动方式'}。</div>
    ${input('服务名称','name',suggested.name||file.name.replace(/\.zip$/i,''),'例如项目工具','text',true)}
    ${input('启动程序','command',command,'Python、Node.js 或已安装的 .exe 程序','text',true)}
    <label class="field">启动参数<textarea class="input code" name="args" rows="4" placeholder="每行一个参数">${esc(args)}</textarea></label>
    <small>如缺少依赖，请先查看包内 README 或清单，手动安装后再运行。</small>`,
   save:f=>api('import_mcp_zip',{archive,filename:file.name,name:f.get('name').trim(),command:f.get('command').trim(),
    args:f.get('args').split(/\r?\n/).filter(v=>v.trim())})
  });
  if(result){settingsSearch.mcp='';await refresh();if(view==='mcp')showMcp();toast('MCP 压缩包已导入')}
 }catch(e){await dialog({title:'导入失败',ok:'知道了',cancel:'',html:`<p>${esc(e.message)}</p>`})}
}

async function changeMcp(id,remove){
 const server=lookup(S.mcp_servers,id);
 if(remove){
  const users=mcpUsers(id);
  if(users.length){
   await dialog({title:'服务仍在使用',ok:'知道了',cancel:'',
    html:`<p>${esc(users.map(a=>a.name).join('、'))} 已绑定此服务。可点击服务下方的 Agent 名称解除绑定，也可以直接停用服务。</p>`});
   return
  }
  if(!await confirmBox('删除 MCP 服务',`确认删除「${server.name}」的配置吗？本机程序会保留。`))return;
  await api('remove',{kind:'mcp',id})
 }else await api('save_mcp',{...server,enabled:!server.enabled});
 await refresh();
 if(view==='mcp')showMcp();
 toast(remove?'服务配置已删除':server.enabled?'MCP 服务已停用':'MCP 服务已启用')
}

let skillItems=[];
function skillPath(item){return item.path||`skills/${item.name}/SKILL.md`}
function skillUsers(id){return S.agents.filter(a=>(a.skill_ids||[]).includes(id))}

async function showSkills(){
 settingsPage('Skills','集中管理可供 Agent 选择的 Skill 指南。这里的启停会影响下一轮对话。',
  btn('new-skill','Plus','添加 Skill','primary'),
  `<div id="settingsList"><div class="caption">正在读取 Skills…</div></div>
   <div class="settingsNote">${ico('ShieldCheck',16)}<span>Skill 独立保存在智枢本地数据目录。设置页负责管理，Agent 编辑器负责选择绑定。</span></div>`);
 const host=$('#settingsList');
 try{
  const listing=await api('skills',{op:'list'});
  if(!host.isConnected)return;
  skillItems=listing.items||[];
  settingsList(skillItems,'搜索 Skill 名称、说明或路径',
   empty('BookOpenText','还没有 Skill','先添加或导入一份 SKILL.md，再到 Agent 编辑器中勾选。'),
   item=>{
    const users=skillUsers(item.id);
    const usage=users.length?`${users.length} 个 Agent 已绑定`:'未绑定 Agent';
    return settingRow('skill',item,`${skillPath(item)} · ${usage}`,
      `<div class="settingUsers">${users.map(a=>btn('edit-agent','Bot',a.name,'tiny soft',a.id)).join('')}</div>`)
   },item=>[item.name,item.description,item.path,...skillUsers(item.id).map(a=>a.name)].join(' '));
 }catch(e){host.innerHTML=empty('CircleAlert','无法读取 Skills',e.message)}
}

async function skillEditor(id){
 const item=id?lookup(skillItems,id):null;
 const file=item?await api('skills',{op:'get',id:item.id}):{content:'',version:''};
 const result=await dialog({title:item?'编辑 Skill':'添加 Skill',width:750,
  html:`${input('Skill 名称','name',item?.name||'','例如 code-review','text',true)}
  <div class="row"><strong class="grow">SKILL.md</strong>
  <button type="button" class="btn tiny" id="importSkill">导入 Markdown</button>
  <button type="button" class="btn tiny" id="importSkillZip">导入 Skill ZIP</button>
  <input type="file" accept=".md,.markdown,.zip,application/zip" hidden>
  <button type="button" class="btn tiny" id="previewSkill">预览</button></div>
  <textarea class="input code" rows="13" aria-label="Skill 指南" name="content" spellcheck="false" placeholder="# 使用场景&#10;&#10;说明何时使用此 Skill，以及具体步骤。">${esc(file.content)}</textarea>
  <div class="markdown skillPreview" hidden></div>
  ${item?`<label class="row"><input type="checkbox" name="enabled" ${item.enabled?'checked':''}>启用 Skill</label>`:''}
  <small class="caption settingPath">${item?`已绑定 ${skillUsers(item.id).length} 个 Agent`:'保存后可在 Agent 编辑器中绑定'}</small>`,
  setup:el=>{
   const editor=$('[name=content]',el),preview=$('.skillPreview',el),toggle=$('#previewSkill',el),source=$('[type=file]',el);
   toggle.onclick=()=>{editor.hidden=!editor.hidden;preview.hidden=!editor.hidden;toggle.textContent=editor.hidden?'继续编辑':'预览';if(editor.hidden)preview.innerHTML=md(editor.value)||'暂无内容'};
   $('#importSkill',el).onclick=()=>{source.accept='.md,.markdown';source.click()};
   $('#importSkillZip',el).onclick=()=>{source.accept='.zip,application/zip';source.click()};
   source.onchange=async()=>{const file=source.files[0],error=$('.error-line',el);if(!file)return;try{
    if(/\.zip$/i.test(file.name)){
     if(file.size>12*1024*1024)throw Error('压缩包最多 12 MiB');
     const archive=await zipToBase64(file);
     const imported=await api('skills',{op:'import_zip',archive,filename:file.name,name:$('[name=name]',el).value.trim()});
     error.textContent='';source.value='';await refresh();if(view==='skills')showSkills();toast(`已导入 Skill ZIP（${imported.files} 个文件）`);el.close();return
    }
    if(file.size>1024*1024)throw Error('仅支持 1 MiB 以内的指南');
    const content=new TextDecoder('utf-8',{fatal:true}).decode(await file.arrayBuffer());
    if(editor.value&&!await confirmBox('替换内容','使用导入的 Markdown 替换当前草稿吗？'))return;
    editor.value=content;error.textContent='';if(editor.hidden)toggle.click();
    const name=$('[name=name]',el);if(!name.value&&!/^skill\\.md$/i.test(file.name))name.value=file.name.replace(/\\.(md|markdown)$/i,'')
   }catch(e){error.textContent=e.message}finally{source.value=''}}
  },
  save:f=>api('skills',{op:'save',id:item?.id,name:f.get('name').trim(),version:file.version,content:f.get('content'),enabled:f.has('enabled')?f.has('enabled'):true})
 });
 if(result){settingsSearch.skills='';await refresh();if(view==='skills')showSkills();toast('Skill 已保存')}
}

window.importMcpZip=importMcpZip;

async function changeSkill(id,remove){
 const item=lookup(skillItems,id);if(!item)return;
 if(remove){
  const users=skillUsers(id);
  if(users.length){await dialog({title:'Skill 仍在使用',ok:'知道了',cancel:'',html:`<p>「${esc(item.name)}」已绑定 ${users.length} 个 Agent，请先解除绑定。</p>`});return}
  if(!await confirmBox('删除 Skill',`确认删除「${item.name}」吗？此操作会删除本地 Skill 文件。`))return;
  await api('remove',{kind:'skill',id})
 }else await api('skills',{op:'toggle',id,version:item.version,enabled:!item.enabled});
 await refresh();if(view==='skills')showSkills();toast(remove?'Skill 已删除':item.enabled?'Skill 已停用':'Skill 已启用')
}
