'use strict';

function settingsPage(title,description,actions,content){
 const tabs=[['models','Cpu','模型'],['mcp','Cable','MCP'],['skills','BookOpenText','Skills']];
 const nav=tabs.map(([id,icon,label])=>`<button data-act="nav" data-id="${id}" ${id===view?'aria-current="page"':''}>${ico(icon)}${label}</button>`).join('');
 page('设置','', '',`<nav class="settingsTabs" aria-label="设置分类">${nav}</nav>
 <div class="settingsHead"><div class="grow"><h2>${title}</h2><p>${description}</p></div>${actions}</div>${content}`);
 $('.page',main).classList.add('settingsPage')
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
 ${btn('edit-'+kind,'Pencil','编辑','tiny',id)}${ib('remove-'+kind,'Trash2','删除'+label,id,'danger')}</div>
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
 settingsPage('MCP 服务','统一管理本机服务，再到 Agent 设置中选择可用服务。每次查询或调用工具前都需要确认。',
  btn('new-mcp','Plus','添加服务','primary')+btn('import-mcp-zip','Archive','导入 ZIP','soft'),
  `<div id="settingsList"></div>
  ${custom.length?`<h3 class="modelSub">旧版 Agent 私有配置</h3><div class="settingUsers">${custom.map(a=>btn('edit-agent','Bot',a.name+' · '+a.mcp.map(s=>s.name).join('、'),'tiny soft',a.id)).join('')}</div><p class="caption">这些配置保留以兼容旧 Agent。编辑时可以将服务迁移到共享 MCP，再清除私有配置。</p>`:''}
  <div class="settingsNote">${ico('ShieldCheck',16)}<span>仅支持本机标准输入输出（stdio）服务。在 Agent 新建或编辑窗口中选择可用服务。</span></div>`);
 settingsList(S.mcp_servers||[],'搜索服务、命令或 Agent',
  empty('Cable',custom.length?'还没有共享 MCP 服务':'还没有 MCP 服务','添加已安装的服务，绑定 Agent 后即可在项目对话中使用。'),
  server=>{
   const users=mcpUsers(server.id);
   const usage=(users.length?users.map(a=>btn('edit-agent','Bot',a.name,'tiny soft',a.id)).join(''):'未绑定 Agent')+
    btn('bind-mcp','Plus','绑定 Agent','tiny soft',server.id);
   return settingRow('mcp',server,[server.command,...server.args].join(' '),`<div class="settingUsers">${usage}</div>`)
  },s=>[s.name,s.command,...mcpUsers(s.id).map(a=>a.name)].join(' '))
}

async function mcpEditor(id){
 const server=id?lookup(S.mcp_servers,id):{name:'',command:'',args:[],cwd:'',enabled:true};
 const users=id?mcpUsers(id):[];
 const result=await dialog({title:id?'编辑 MCP 服务':'添加 MCP 服务',width:560,
  html:`${input('服务名称','name',server.name,'例如 project-tools','text',true)}
  ${input('启动程序','command',server.command,'例如 node.exe 或程序的绝对路径','text',true)}
  <label class="field">启动参数<textarea class="input code" name="args" rows="4" spellcheck="false" placeholder="C:\\Tools\\server.js&#10;--verbose">${esc(server.args.join('\n'))}</textarea>
  <small>每行一个参数，路径包含空格时也无需加引号。参数以明文保存，请勿填写密钥。</small></label>
  ${server.cwd?`<div class="notice">工作目录由 ZIP 导入包管理，当前为 <code>${esc(server.cwd)}</code>。</div>`:''}
  <label class="row"><input type="checkbox" name="enabled" ${server.enabled?'checked':''}>启用服务</label>
  ${users.length?`<div class="notice">修改将从下一轮对话起应用到 ${esc(users.map(a=>a.name).join('、'))}。</div>`:''}`,
  save:f=>api('save_mcp',{id,name:f.get('name'),command:f.get('command'),enabled:f.has('enabled'),
   args:f.get('args').split(/\r?\n/).filter(v=>v.trim()),...(server.cwd?{cwd:server.cwd}:{})})
 });
 if(result){
  if(!id)settingsSearch.mcp='';
  await refresh();
  if(view==='mcp')showMcp();
  toast('MCP 服务已保存')
 }
 return result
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
   html:`<div class="notice">导入会保留 ZIP 内文件。Lattice 不会自动安装依赖或运行服务。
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
   <div class="settingsNote">${ico('ShieldCheck',16)}<span>Skill 独立保存在 Lattice 本地数据目录。设置页负责管理，Agent 编辑器负责选择绑定。</span></div>`);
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
