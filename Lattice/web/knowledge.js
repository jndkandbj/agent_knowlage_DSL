(() => {
  'use strict';
  const query = (el, s) => el.querySelector(s);
  const all = (el, s) => [...el.querySelectorAll(s)];
  const kb = (fn, ...args) => api('kb', {fn, args});
  const e = v => esc(String(v ?? ''));
  const fmt = n => Number(n || 0).toLocaleString('zh-CN');
  const date = s => s ? new Date(s.replace(' ', 'T') + 'Z').toLocaleString('zh-CN', {
    month:'short', day:'numeric', hour:'2-digit', minute:'2-digit', hour12:false
  }) : '';
  const labels = {rag:'RAG', wiki:'Wiki', graph:'知识图谱'};
  const modeInfo = {
    rag:{icon:'Search', purpose:'将文档分块，按问题查找相关原文。', field:'chunks', count:'分块', task:'将原文分块'},
    wiki:{icon:'BookOpen', purpose:'按标题整理可编辑的页面，支持互链和版本历史。', field:'pages', count:'Wiki', task:'按标题生成 Wiki 页面'},
    graph:{icon:'Network', purpose:'提取实体和关系，沿着关联查找原文证据。', field:'relations', count:'关系', task:'提取实体关系'}
  };
  const allModes = Object.keys(labels);
  const enabled = base => allModes.filter(key=>!base?.modes || base.modes.includes(key));
  const modeTags = modes => `<div class="kb-modes" aria-label="已启用的检索方式">${modes.map(key=>
    `<span class="kb-tag">${labels[key]}</span>`).join('')}</div>`;
  const actions = {
    docs:['Files', '文档'], wiki:['BookOpen','Wiki'], graph:['Network','知识图谱'], search:['Search','检索测试']
  };
  const accept = '.txt,.text,.md,.markdown,.mdx,.csv,.tsv,.json,.jsonl,.ndjson,.log,.yaml,.yml,.xml,.html,.htm,.rst,.py,.js,.ts,.css,.sql,.ini,.toml,.go,.rs,.java,.c,.h,.cpp,.vue,.pdf,.docx,.pptx,.xlsx';
  const btn = (act, icon, title, style = '', id = '') =>
    `<button type="button" class="kb-btn ${style}" data-k-act="${act}" data-k-id="${e(id)}">${icon ? ico(icon,16) : ''}${e(title)}</button>`;
  const ibtn = (act, icon, title, id = '') =>
    `<button type="button" class="kb-btn kb-icon" data-k-act="${act}" data-k-id="${e(id)}" title="${e(title)}" aria-label="${e(title)}">${ico(icon,16)}</button>`;
  const blank = (icon, title, body, action = '') =>
    `<div class="kb-blank"><span class="kb-mark">${ico(icon,26)}</span><h3>${e(title)}</h3><p>${e(body)}</p>${action}</div>`;
  const wrap = (fn) => async (...args) => {
    try { return await fn(...args); } catch (err) { toast(err.message || String(err)); }
  };
  function bind(el, handler) {
    el.addEventListener('click', wrap(async event => {
      const target = event.target.closest('[data-k-act]');
      if (target && el.contains(target) && !target.disabled) {
        event.preventDefault();
        await handler(target.dataset.kAct, target.dataset.kId, target);
      }
    }));
  }

  // Native modal dialogs keep keyboard focus on the current source or editor.
  function modal(title, body, options = {}) {
    const d = document.createElement('dialog');
    d.className = 'kb-dialog ' + (options.wide ? 'kb-wide' : '');
    d.setAttribute('aria-label', title);
    d.innerHTML = `<form class="kb-dialog-body">
      <header><h2>${e(title)}</h2>${ibtn('close','X','关闭')}</header>
      <div class="kb-dialog-scroll">${body}</div>
      <footer><span class="kb-error" role="alert"></span>
        ${btn('close','',options.save ? '取消' : '关闭')}
        ${options.save ? `<button type="submit" class="kb-btn kb-primary">${e(options.save)}</button>` : ''}
      </footer></form>`;
    document.body.append(d);
    let busy = false;
    d.addEventListener('cancel', event => { if (busy) event.preventDefault(); });
    d.addEventListener('close', () => d.remove(), {once:true});
    bind(d, (action, id, target) => {
      if (action === 'close') { if (!busy) d.close(); }
      else if (options.onClick && !busy) return options.onClick(action, id, target, d);
    });
    query(d,'form').onsubmit = async event => {
      event.preventDefault();
      if (!options.submit || busy) return;
      busy = true;
      const error = query(d,'.kb-error');
      const save = query(d,'[type=submit]');
      error.textContent = '';
      save.disabled = true;
      try {
        const data = Object.fromEntries(new FormData(event.currentTarget));
        const result = await options.submit(data, d);
        if (result !== false) d.close();
      } catch (err) {
        error.textContent = err.message || String(err);
      } finally { busy = false; save.disabled = false; }
    };
    d.showModal();
    return d;
  }

  async function source(base, doc, start, end, pageId, version) {
    const data = await kb('document', base, doc);
    let revision = '';
    if (pageId && version > 1) {
      const snapshot = (await kb('history', base, pageId)).find(row => row.version === version);
      if (snapshot) revision = `<div class="kb-caption">本次引用的 Wiki · v${version}</div><pre class="kb-source">${e(snapshot.text)}</pre>`;
    }
    let content;
    if (Number.isInteger(start) && Number.isInteger(end) && end > start && start >= 0) {
      // SQLite uses Unicode scalar offsets while JS strings index UTF-16 code units.
      const chars = Array.from(data.text);
      const slice = (a,b) => e(chars.slice(a,b).join(''));
      content = slice(0,start) + '<mark>' + slice(start,end) + '</mark>' + slice(end);
    } else content = e(data.text);
    const d = modal(data.title, `${revision}<div class="kb-caption">原始文档 · ${fmt(Array.from(data.text).length)} 字符</div>
        <pre class="kb-source">${content}</pre>`, {wide:true});
    if (!revision) requestAnimationFrame(() => query(d,'mark')?.scrollIntoView({block:'center'}));
  }
  window.showSource = wrap(source);

  function mount() {
    const root = document.createElement('section');
    root.className = 'kb-root';
    query(document, '#main').replaceChildren(root);
    return root;
  }
  function configureModes(root, base = null, fromList = false) {
    const previous = enabled(base);
    const d = modal(base ? '设置检索方式' : '新建知识库', `
      ${base ? `<p class="kb-mode-title">${e(base.name)}</p>` :
        '<label>知识库名称<input name="name" maxlength="255" placeholder="例如，研发项目资料" autofocus required></label>'}
      <fieldset class="kb-mode-picker">
        <legend>检索方式 <span class="kb-caption">可多选，至少选择一种</span></legend>
        ${btn('all-modes','','全选','kb-link')}
        ${allModes.map(key=>`<label>
          <input type="checkbox" name="modes" value="${key}" ${previous.includes(key)?'checked':''}>
          ${ico(modeInfo[key].icon,18)}
          <span><strong>${labels[key]}</strong><small>${modeInfo[key].purpose}</small></span>
        </label>`).join('')}
      </fieldset>
      ${base ? '<p class="kb-caption">关闭后保留已有数据，重新启用会补建缺失的索引。变更后，绑定此库的 Agent 需新开对话，历史对话仍可查看。</p>' : ''}
      <div class="kb-mode-warning notice warn" role="status" hidden></div>`, {
      save:base ? '保存修改' : '创建知识库',
      onClick(action) {
        if (action==='all-modes') {
          for (const box of all(d,'[name=modes]')) box.checked=true;
          update();
        }
      },
      submit:async ({name}) => {
        const modes = all(d,'[name=modes]:checked').map(box=>box.value);
        if (!modes.length) throw new Error('请至少选择一种检索方式');
        if (!base && !name.trim()) throw new Error('请填写知识库名称');
        const save = query(d,'[type=submit]'), fields = query(d,'fieldset');
        const label = save.textContent;
        fields.disabled=true;
        save.textContent=base ? '正在更新…' : '正在创建…';
        try {
          const entry = base ? await kb('set_modes',base.id,modes) : await kb('create_base',name.trim(),modes);
          await refresh();
          if (root.isConnected) {
            if (fromList) bases();
            else await openBase(entry.id);
          }
        } finally { fields.disabled=false; save.textContent=label; }
      }
    });
    function update() {
      const warn = query(d,'.kb-mode-warning');
      warn.hidden = !(S.embeddings && query(d,'[value=rag]').checked);
      warn.textContent = base?.documents && !previous.includes('rag') ?
        '已配置向量服务。启用 RAG 时，已有文档的分块可能发送至该服务，服务商可能按用量计费。' :
        '已配置向量服务。启用 RAG 后，导入的文档分块和检索问题会发送至该服务。';
      query(d,'.kb-error').textContent='';
    }
    d.addEventListener('change',update);
    update();
  }
  function bases() {
    unsaved = null;
    const root = mount();
    root.innerHTML = `<div class="kb-scroll"><div class="kb-wrap">
      <header class="kb-line kb-title"><h1>知识库</h1>${btn('new','Plus','新建知识库','kb-primary')}</header>
      <p class="kb-note">每个知识库可单独选择 RAG、Wiki 和知识图谱，也可以组合使用。</p>
      <div class="kb-grid">${S.bases.map(b => {
        const agents = S.agents.filter(a => a.kb_ids?.includes(b.id));
        const modes = enabled(b), stats = [['文档',b.documents]];
        if (modes.includes('wiki')) stats.push(['Wiki 页面',b.pages]);
        if (modes.includes('graph')) stats.push(['实体关系',b.relations]);
        return `<article class="kb-tile">
          <button class="kb-open" type="button" data-k-act="open" data-k-id="${e(b.id)}">
            <span class="kb-mark">${ico('Library',23)}</span>
            <span class="kb-name" title="${e(b.name)}">${e(b.name)}</span>${ico('ArrowRight',17)}
          </button>
          ${modeTags(modes)}
          <div class="kb-stats">${stats
            .map(([name,n])=>`<span><b>${fmt(n)}</b>${name}</span>`).join('')}</div>
          <footer>${ico('Bot',16)}<span class="kb-grow kb-trunc" title="${e(agents.map(a=>a.name).join('、'))}">已绑定 ${agents.length} 个 Agent</span>
            ${ibtn('modes','SlidersHorizontal','设置检索方式',b.id)}${ibtn('delete','Trash2','删除知识库',b.id)}</footer>
        </article>`;
      }).join('')}</div>
      ${!S.bases.length ? blank('Library','创建第一个知识库','新建后可粘贴文本或批量导入本地文件。',btn('new','Plus','新建知识库','kb-primary')) : ''}
      </div></div>`;
    bind(root, async (action, id) => {
      if (action === 'open') return openBase(id);
      if (action === 'new') return configureModes(root);
      if (action === 'modes') return configureModes(root,S.bases.find(b=>b.id===id),true);
      if (action === 'delete') {
        const b = S.bases.find(x => x.id === id);
        const agents = S.agents.filter(a => a.kb_ids?.includes(id));
        if (agents.length) {
          modal('知识库仍在使用',`<p>以下 Agent 仍在使用「${e(b.name)}」，请先在 Agent 管理中更改绑定。</p>
            <ul>${agents.map(a=>`<li>${e(a.name)}</li>`).join('')}</ul>${btn('manage','Bot','前往 Agent 管理')}`, {
            onClick:async (action, key, target, d) => {
              if (action === 'manage') { d.close(); await navigate('agents'); }
            }
          });
          return;
        }
        if (!b || !await confirmBox('删除知识库', `将删除「${b.name}」中的 ${b.documents} 份文档和所有关联数据，包括已停用方式的历史数据。此操作无法撤销。`)) return;
        await kb('delete_base',id);
        await refresh();
        if (root.isConnected) bases();
      }
    });
  }

  function openBase(id, page = '') {
    const base = () => S.bases.find(b => b.id === id);
    if (!base()) { toast('知识库已不存在'); return bases(); }
    const modes = enabled(base());
    const visible = key => key==='search' || key==='docs' || modes.includes(key);
    const root = mount();
    root.innerHTML = `<header class="kb-head">
      <div class="kb-line">
        <div class="kb-trail">${btn('back','ArrowLeft','知识库','kb-link')}${ico('ChevronRight',14)}
          <h1 title="${e(base().name)}">${e(base().name)}</h1></div>
        <div class="kb-row kb-head-actions">${btn('modes','SlidersHorizontal','检索方式') }${btn('agent','Bot','创建并绑定 Agent')}</div>
      </div>
      <div class="kb-line kb-tabrow"><nav class="kb-tabs">${Object.entries(actions).filter(([key])=>visible(key)).map(([key,[icon,title]]) =>
        btn('tab',icon,title,'kb-tab',key)).join('')}</nav>${modeTags(modes)}</div>
    </header><div class="kb-panel"></div>`;
    const panel = query(root,'.kb-panel');
    let dirty = false;
    unsaved = () => root.isConnected && dirty;
    let token = 0;
    const change = async (tab, pageId = '') => {
      if (!visible(tab)) tab='docs';
      if (dirty && !await confirmBox('放弃编辑', '当前 Wiki 修改尚未保存，确定离开吗？')) return;
      dirty = false;
      const seq = ++token;
      all(root,'.kb-tab').forEach(el => el.classList.toggle('kb-selected', el.dataset.kId === tab));
      const host = document.createElement('div');
      host.className = 'kb-view';
      panel.replaceChildren(host);
      const ctx = {host, id, change, modes, active:()=>root.isConnected && seq === token,
        dirty:(value)=>{ if (seq===token) dirty=value; }};
      try { await ({docs:documentsView,wiki:wikiView,graph:graphView,search:searchView}[tab])(ctx,pageId); }
      catch (err) { if (ctx.active()) host.innerHTML = blank('Database','读取失败', err.message || String(err)); }
    };
    bind(root, async (action, key) => {
      if (action === 'back' && (!dirty || await confirmBox('放弃编辑','尚未保存的修改将丢失，确定离开吗？'))) bases();
      if (action === 'tab') await change(key);
      if (action === 'modes') {
        if (dirty) return toast('请先保存或取消当前 Wiki 修改');
        configureModes(root,base());
      }
      if (action === 'agent') await window.createAgent(id);
    });
    return change(page ? 'wiki' : 'docs',page);
  }
  window.showKnowledge = wrap((id = '',page = '') => id ? openBase(id,page) : bases());

  function fileBase64(file) {
    return new Promise((resolve,reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(reader.result.split(',')[1]);
      reader.onerror = () => reject(new Error('文件读取失败'));
      reader.readAsDataURL(file);
    });
  }
  const mediaTypes = {png:'vllm', jpg:'vllm', jpeg:'vllm', webp:'vllm', mp3:'asr', mp4:'asr', mpeg:'asr',
    mpga:'asr', m4a:'asr', wav:'asr', webm:'asr', flac:'asr', ogg:'asr'};
  function selectMediaModel(file,type,vectors) {
    const models = S.models.filter(m=>m.type===type);
    const label = type==='asr' ? '语音识别（ASR）' : '视觉理解（VLLM）';
    const kind = type==='asr' ? '音频' : '图片';
    if (!models.length) throw new Error(`请先在「设置 → 模型」中添加${label}模型，再导入${kind}。`);
    return new Promise(resolve=>{
      const d = modal(`导入${kind}`,`<p class="kb-mode-title">${e(file.name)}</p>
        <label>${label}模型<select name="media_model" required>${models.map(m=>
          `<option value="${e(m.id)}">${e(m.name)}</option>`).join('')}</select></label>
        <div class="kb-media-url notice"></div>
        <p>确认后会将完整${kind}发送至所选服务，识别出的文字将导入知识库。服务商可能按用量计费。</p>
        ${vectors ? '<p class="kb-caption">识别后的文字分块也会发送至已配置的向量服务。</p>' : ''}`,{
        save:'发送并导入',submit:({media_model})=>resolve(media_model)
      });
      d.addEventListener('close',()=>resolve(''),{once:true});
      const select = query(d,'select');
      select.onchange = () => {
        const m=models.find(m=>m.id===select.value);
        query(d,'.kb-media-url').textContent = [m.model,m.url || '官方服务地址'].filter(Boolean).join(' · ');
      };
      select.onchange();
    });
  }
  async function documentsView(ctx) {
    const {host,id,change,active,modes} = ctx;
    const columns = modes.map(key=>modeInfo[key]);
    const indexHint = `导入后将自动${columns.map(c=>c.task).join('、')}。`;
    const vectors = S.embeddings && modes.includes('rag');
    const docs = await kb('documents',id);
    if (!active()) return;
    host.innerHTML = `<div class="kb-scroll"><div class="kb-wrap kb-docs">
      <header class="kb-line"><h2>文档 <small>${fmt(docs.length)}</small></h2>
        <div class="kb-row">${vectors && docs.length ? btn('reindex','RefreshCw','重建向量','kb-link') : ''}
          ${btn('paste','Plus','粘贴文本')}${btn('upload','Upload','导入文件','kb-primary')}</div>
      </header>
      ${vectors ? '<p class="kb-caption kb-privacy">已启用向量服务。导入或重建时，文档分块会发送至所配置的服务。</p>' : ''}
      <input type="file" hidden multiple accept="${accept},${Object.keys(mediaTypes).map(k=>'.'+k).join(',')}">
      <button type="button" class="kb-drop" data-k-act="upload">
        ${ico('Upload',19)}<span><b>将文件拖到这里，或点击选择</b>
        <small>支持 PDF 文字版、Word、Excel、PPT、Markdown、纯文本和源码 · 单个文件最大 16 MiB</small>
        <small>图片和音频需选择识别模型，发送前将逐个确认。</small></span>
      </button>
      <div class="kb-progress" role="status"></div>
      ${docs.length ? `<div class="kb-table" style="--kb-cols:${columns.length}"><div class="kb-docrow kb-columns">
         <span>文档名称</span>${columns.map(c=>`<span>${c.count}</span>`).join('')}<span>导入时间</span><span></span>
        </div>${docs.slice().reverse().map(d => `<div class="kb-docrow">
         <button class="kb-docname" data-k-act="read" data-k-id="${e(d.id)}" title="${e(d.title)}">
           ${ico('FileText',18)}<span class="kb-trunc">${e(d.title)}</span></button>
         ${columns.map(c=>`<span>${fmt(d[c.field])}</span>`).join('')}
         <span>${e(date(d.created_at))}</span>${ibtn('remove','Trash2','删除文档',d.id)}</div>`).join('')}</div>` :
        blank('Files','暂时没有文档',indexHint)}
    </div></div>`;
    const input = query(host,'input[type=file]');
    const drop = query(host,'.kb-drop');
    const progress = query(host,'.kb-progress');
    let importing = false;
    const load = wrap(async files => {
      if (importing || !files.length) return;
      importing = true;
      const failures = [];
      let done = 0, skipped = 0;
      all(host,'[data-k-act="upload"]').forEach(b=>b.disabled=true);
      try {
        for (const [n,file] of files.entries()) {
          progress.textContent = `正在导入 ${n+1} / ${files.length}　${file.name}`;
          try {
            if (file.size > 16*1024*1024) throw new Error('文件超过 16 MiB');
            const ext = file.name.split('.').pop().toLowerCase();
            const type = Object.hasOwn(mediaTypes,ext) && mediaTypes[ext];
            if (type) {
              const model = await selectMediaModel(file,type,vectors);
              if (!model) { skipped++; continue; }
              await kb('import_file',id,file.name,await fileBase64(file),model);
            } else await kb('import_file',id,file.name,await fileBase64(file));
            done++;
          } catch (err) { failures.push(`${file.name} · ${err.message}`); }
        }
        await refresh();
        if (active()) await change('docs');
        if (failures.length) modal(`已导入 ${done} 份，${failures.length} 份未导入`,`<pre class="kb-source">${e(failures.join('\n'))}</pre>`);
        else toast(`已导入 ${done} 份文档`+(skipped ? `，已跳过 ${skipped} 份` : ''));
      } finally {
        input.value = '';
        importing = false;
        progress.textContent = '';
        all(host,'[data-k-act="upload"]').forEach(b=>b.disabled=false);
      }
    });
    input.onchange = () => load([...input.files]);
    host.ondragover = event => { event.preventDefault(); drop.classList.add('kb-hover'); };
    host.ondragleave = event => { if (!host.contains(event.relatedTarget)) drop.classList.remove('kb-hover'); };
    host.ondrop = event => {
      event.preventDefault();
      drop.classList.remove('kb-hover');
      load([...event.dataTransfer.files]);
    };
    bind(host, async (action, key, target) => {
      if (action === 'reindex') {
        const count = docs.reduce((n, d) => n + d.chunks, 0);
        if (!await confirmBox('重建知识库向量', `将 ${fmt(count)} 个文档分块发送至当前向量服务，成功后替换原有向量。服务商可能按用量计费。确定继续吗？`)) return;
        target.disabled = true;
        try {
          target.textContent = '正在重建…';
          const result = await kb('reindex_embeddings',id);
          toast(`已重建 ${fmt(result.chunks)} 个分块的向量`);
        } finally {
          target.innerHTML = ico('RefreshCw',16) + '重建向量';
          target.disabled = false;
        }
      }
      if (action === 'read') await source(id,key);
      if (action === 'upload') input.click();
      if (action === 'paste') modal('粘贴文本', `<label>文档名称<input name="title" placeholder="例如，项目说明.md" maxlength="255" autofocus required></label>
        <label>正文<textarea rows="13" name="text" placeholder="# 项目说明&#10;星桥项目依赖检索服务。" required></textarea></label>
        <p class="kb-caption">${indexHint}${vectors ? '文档分块会发送至已配置的向量服务。' : ''}</p>`,
        {wide:true,save:'导入文档',submit:async ({title,text}) => {
          await kb('add_document',id,title,text);
          await refresh();
          if (active()) await change('docs');
          toast('文档已导入');
        }});
      if (action === 'remove') {
        const doc = docs.find(d=>d.id===key);
        if (!await confirmBox('删除文档',`删除「${doc.title}」会同时清理所有关联数据，包括已停用方式的历史数据。此操作无法撤销。`)) return;
        await kb('delete_document',id,key);
        await refresh();
        if (active()) await change('docs');
      }
    });
  }
  async function wikiView({host,id,change,active,dirty},pageId) {
    const pages = await kb('pages',id);
    if (!active()) return;
    if (!pages.length) {
      host.innerHTML = blank('BookOpen','尚无 Wiki 页面','导入第一份文档后，按章节生成的 Wiki 会显示在这里。',btn('tab','Upload','去导入','kb-primary','docs'));
      return;
    }
    const grouped = new Map();
    pages.forEach(p => {
      if (!grouped.has(p.doc_id)) grouped.set(p.doc_id,[]);
      grouped.get(p.doc_id).push(p);
    });
    host.innerHTML = `<div class="kb-split">
      <aside class="kb-wikinav"><input placeholder="筛选页面" type="search" aria-label="筛选页面">
        <div class="kb-wikilist">${[...grouped.values()].map(group => `<section>
            <h4 class="kb-trunc" title="${e(group[0].source_title)}">${e(group[0].source_title)}</h4>
            ${group.map(p=>`<button type="button" data-k-act="page" data-k-id="${e(p.id)}"
              style="padding-left:${10+Math.min(5,p.heading_path.split(' / ').length-1)*12}px"
              title="${e(p.heading_path)}">${ico('BookOpen',14)}<span class="kb-trunc">${e(p.title)}</span></button>`).join('')}
          </section>`).join('')}</div>
      </aside>
      <article class="kb-article"></article>
    </div>`;
    const aside = query(host,'aside');
    const article = query(host,'.kb-article');
    let pending = 0, page, editing = false;
    const mode = (edit) => {
      editing = edit;
      dirty(false);
      article.innerHTML = `<header class="kb-line">
          <span class="kb-caption kb-trunc" title="${e(page.heading_path)}">${e(page.heading_path)} · v${page.version}</span>
          <div class="kb-row">${editing ? btn('cancel','','取消')+btn('save','Check','保存','kb-primary') :
            btn('history','History','版本历史','kb-link')+btn('edit','Pencil','编辑')}</div>
        </header>
        ${editing ? '<textarea class="kb-editor" aria-label="编辑 Wiki 正文" spellcheck="false"></textarea>' :
          `<div class="kb-reading">
            ${!/^#{1,6}\s/.test(page.text) ? `<h2>${e(page.title)}</h2>` : ''}
            <div class="kb-markdown md">${md(page.text)}</div>
            <button type="button" class="kb-ref" data-k-act="source">${ico('FileText',16)}
              <span class="kb-trunc">查看原文 · ${e(page.source_title)}</span>${ico('ArrowRight',14)}</button>
            ${page.links.length ? `<div class="kb-links"><h4>相关页面</h4><div class="kb-row">
              ${page.links.map(p=>btn('page','Link2',p.title,'kb-small',p.id)).join('')}</div></div>` : ''}
          </div>`}`;
      if (editing) {
        const editor = query(article,'textarea');
        editor.value = page.text;
        const initial = editor.value;
        editor.oninput = () => dirty(initial !== editor.value);
        editor.onkeydown = evt => {
          if ((evt.ctrlKey || evt.metaKey) && evt.key.toLowerCase() === 's') {
            evt.preventDefault();
            query(article,'[data-k-act="save"]').click();
          }
        };
        editor.focus();
      }
    };
    async function allowLeave() {
      return !editing || !unsaved?.() ||
        await confirmBox('放弃编辑','当前修改尚未保存，确定离开吗？');
    }
    async function read(pid) {
      const seq = ++pending;
      const result = await kb('page',id,pid);
      if (!active() || seq !== pending) return;
      page = result;
      for (const node of all(aside,'button')) node.classList.toggle('kb-current',node.dataset.kId===pid);
      query(aside,'.kb-current')?.scrollIntoView({block:'nearest'});
      mode(false);
    }
    query(host,'input').oninput = event => {
      const match = event.target.value.trim().toLocaleLowerCase();
      for (const section of all(aside,'section')) {
        for (const b of all(section,'button')) b.hidden = !b.title.toLocaleLowerCase().includes(match);
        section.hidden = !query(section,'button:not([hidden])');
      }
    };
    bind(host, async (act, key, target) => {
      if (act === 'page' && await allowLeave()) await read(key);
      if (!page) return;
      if (act === 'source') await source(id,page.doc_id,page.start,page.end);
      if (act === 'edit') mode(true);
      if (act === 'cancel' && await allowLeave()) mode(false);
      if (act === 'save') {
        target.disabled = true;
        try {
          const editor = query(article,'textarea');
          const body = editor.value;
          const changed = await kb('edit_page',id,page.id,body,page.version);
          if (!active() || !editor.isConnected) return;
          page = changed;
          if (editor.value !== body) {
            dirty(true);
            return toast('已保存之前的内容，后续修改可再次保存');
          }
          mode(false);
          toast('Wiki 已保存');
        } finally { target.disabled = false; }
      }
      if (act === 'history') {
        const snapshots = await kb('history',id,page.id);
        if (!active()) return;
        const labels = {import:'导入',edit:'编辑',restore:'恢复'};
        modal('版本历史', `<div class="kb-history">${snapshots.map((r,i) => `<details ${!i?'open':''}>
          <summary>版本 ${r.version}　${e(labels[r.origin])} · ${e(date(r.created_at))} ${!i?'（当前版本）':''}</summary>
          <pre class="kb-source">${e(r.text)}</pre>
          ${i ? btn('restore','History','恢复此版本','',r.version) : ''}
        </details>`).join('')}</div>`,{wide:true,onClick:async (action,version,b,d)=>{
          if (action !== 'restore') return;
          b.disabled = true;
          try {
            page = await kb('restore_page',id,page.id,Number(version),page.version);
            mode(false);
            d.close();
            toast('已恢复为新版本');
          } finally { b.disabled = false; }
        }});
      }
    });
    await read(pages.some(p=>p.id===pageId) ? pageId : pages[0].id);
  }

  function searchView({host,id,change,active,modes:available}) {
    host.innerHTML = `<div class="kb-scroll"><div class="kb-wrap kb-search">
      <form><div class="kb-row">
        <input type="search" placeholder="输入问题，查看实际召回的内容" aria-label="检索问题" required maxlength="4000">
        <button type="submit" class="kb-btn kb-primary">${ico('Search',16)}检索</button></div>
        <div class="kb-row kb-options">${available.map(mode=>`<label>
          <input type="checkbox" value="${mode}" checked>${labels[mode]}</label>`).join('')}
        <label>结果数 <select><option>5</option><option selected>10</option><option>20</option><option>50</option></select></label></div>
        ${S.embeddings && available.includes('rag') ? '<p class="kb-caption kb-vector-hint">使用语义向量检索时，查询词会发送至所配置的向量服务。</p>' : ''}
        ${S.reranker ? '<p class="kb-caption">已启用重排序，查询词和候选片段会发送至所配置的重排序服务。</p>' : ''}</form>
      <div class="kb-results" aria-live="polite">${blank('Search','试试知识库检索','输入问题，查看匹配的内容和原始出处。')}</div>
    </div></div>`;
    const form = query(host,'form'), results = query(host,'.kb-results'), input=query(host,'input');
    const vectorHint = query(form,'.kb-vector-hint');
    if (vectorHint) query(form,'[value=rag]').onchange = event=>{vectorHint.hidden=!event.target.checked;};
    let hits = [];
    form.onsubmit = async event => {
      event.preventDefault();
      const modes = all(form,'input:checked').map(el=>el.value);
      if (!modes.length) return toast('请选择一种检索方式');
      if (!input.value.trim()) return input.focus();
      const button = query(form,'button');
      if (button.disabled) return;
      button.disabled = true;
      results.innerHTML = '<p class="kb-caption">检索中…</p>';
      try {
        hits = await kb('search',[id],input.value,modes,Number(query(form,'select').value));
        if (!active()) return;
        const order = S.reranker && hits.length>1 ? '已按模型重排序，分数为初始检索得分' : '按检索得分排序';
        results.innerHTML = hits.length ? `<div class="kb-caption">匹配到 ${hits.length} 条内容 · ${order}</div>` +
          hits.map((r,i) => `<article class="kb-result">
            <div class="kb-row"><span class="kb-tag">${labels[r.mode]}</span>
              <strong class="kb-grow kb-trunc" title="${e(r.title)}">${e(r.title)}</strong>
              <span class="kb-caption">${Number(r.score).toFixed(3)}</span></div>
            <p>${e(r.text)}</p><footer class="kb-line">
              <span class="kb-caption kb-trunc">${e(r.source_title)}${r.mode==='rag'?' · 分块 '+(r.chunk_index+1):r.mode==='wiki'?' · v'+r.version:''}</span>
              <div class="kb-row">${r.page_id ? btn('wiki','BookOpen','打开 Wiki','kb-link',i) : ''}
              ${btn('ref','FileText','查看原文','kb-link',i)}</div></footer>
          </article>`).join('') : blank('Search','没有匹配内容','尝试更短的关键词，或检查资料中是否包含相关内容。');
      } catch (err) { results.textContent = err.message || String(err); }
      finally { button.disabled = false; }
    };
    bind(host, async (act,index) => {
      const r = hits[index];
      if (act==='wiki') await change('wiki',r.page_id);
      if (act==='ref') await source(id,r.doc_id,r.start,r.end,r.page_id,r.version);
    });
    input.focus();
  }

  async function graphView({host,id,change,active}) {
    const graph = await kb('graph',id);
    if (!active()) return;
    host.innerHTML = `<div class="kb-graphbar kb-line">
      <input type="search" aria-label="查找实体" placeholder="查找实体或关系">
      <span class="kb-caption kb-grow">${fmt(graph.nodes.length)} 个实体 · ${fmt(graph.edges.length)} 条关系</span>
      ${btn('add','Plus','添加关系','kb-primary')}</div>
      <div class="kb-grapharea"><div class="kb-canvas">
        <svg aria-label="实体关系图" role="group" class="kb-svg"></svg>
        <div class="kb-tools">${ibtn('in','ZoomIn','放大')}${ibtn('out','ZoomOut','缩小')}${ibtn('fit','Maximize2','还原视图')}</div>
        <small class="kb-tip"></small></div><aside class="kb-detail"></aside>
      </div>`;
    const detail = query(host,'.kb-detail');
    const canvas = query(host,'.kb-canvas');
    const svg = query(host,'.kb-svg');
    let chosen='', selection='', matches=graph.edges, camera;
    if (!graph.edges.length) {
      query(host,'.kb-grapharea').innerHTML = blank('Network','还没有实体关系','在文档中写入“项目 → 依赖 → 服务”，或手工添加关系并选择证据。',btn('tab','Files','查看文档','','docs'));
    }
    const list = () => {
      const items = chosen ? matches.filter(r=>[r.source,r.target].includes(chosen)) : matches;
      detail.innerHTML = `<div class="kb-line kb-sticky"><h3 class="kb-trunc" title="${e(chosen)}">${e(chosen || '关系证据')} <small>${fmt(items.length)}</small></h3>
        ${chosen ? ibtn('reset','X','清除选择') : ''}</div><div class="kb-evidence"></div>`;
      const stack = query(detail,'.kb-evidence');
      let cursor=0;
      function more() {
        query(stack,'[data-k-more]')?.remove();
        const slice=items.slice(cursor,cursor+40);
        cursor+=slice.length;
        stack.insertAdjacentHTML('beforeend',slice.map(r=>`<section class="kb-edge ${r.id===selection?'kb-edge-current':''}" data-k-edge="${e(r.id)}">
          <button type="button" class="kb-edge-name" data-k-act="locate" data-k-id="${e(r.id)}">${e(r.source)} <span>→ ${e(r.relation)} →</span> ${e(r.target)}</button>
          <p>${e(r.evidence)}</p><div class="kb-line">
            <button class="kb-ref" type="button" data-k-act="evidence" data-k-id="${e(r.id)}" title="${e(r.source_title)}">
              ${ico('FileText',14)}<span class="kb-trunc">${e(r.source_title)}</span></button>
            ${ibtn('delete-edge','Trash2','删除关系',r.id)}
          </div></section>`).join(''));
        if (cursor<items.length) {
          const next=document.createElement('button');
          next.className='kb-btn kb-link'; next.textContent='显示更多'; next.dataset.kMore=''; next.onclick=more;
          stack.append(next);
        }
      }
      more();
      if (selection) query(stack,'.kb-edge-current')?.scrollIntoView({block:'nearest'});
    };
    function draw() {
      if (!graph.edges.length) return;
      const picked=matches.find(r=>r.id===selection);
      const related=chosen ? matches.filter(r=>[r.source,r.target].includes(chosen)) : matches;
      const edges=[...new Set([picked,...related,...matches].filter(Boolean))].slice(0,80);
      const tip=query(canvas,'.kb-tip');
      tip.textContent=matches.length>80 ? '展示前 80 条关系，可筛选实体缩小范围' :
        matches.length ? '单击实体查看证据，拖动空白处平移，滚轮缩放' : '没有匹配的实体或关系';
      camera=plot(svg,edges,chosen,selection);
      list();
    }
    query(host,'input').oninput = event => {
      const term=event.target.value.trim().toLocaleLowerCase();
      chosen=selection='';
      matches=graph.edges.filter(r=>[r.source,r.target,r.relation].some(x=>x.toLocaleLowerCase().includes(term)));
      draw();
    };
    bind(host,async (act,key,target) => {
      if (act==='in' || act==='out') camera?.zoom(act==='in'?1.25:.8);
      if (act==='fit') camera?.reset();
      if (act==='node') { chosen=chosen===key?'':key; selection=''; draw(); }
      if (act==='reset') { chosen=selection=''; draw(); }
      if (act==='locate') { selection=key; draw(); }
      if (act==='evidence') {
        const r=graph.edges.find(x=>x.id===key);
        await source(id,r.doc_id,r.start,r.end);
      }
      if (act==='delete-edge') {
        const r=graph.edges.find(x=>x.id===key);
        if (!await confirmBox('删除关系',`移除「${r.source} → ${r.relation} → ${r.target}」？原文将保留。`)) return;
        await kb('delete_edge',id,key);
        await refresh();
        if(active()) await change('graph');
      }
      if (act==='add') {
        const docs=await kb('documents',id);
        if (!docs.length) return toast('请先导入来源文档');
        modal('添加实体关系',`<div class="kb-fields">
          <label>起点实体<input name="from" value="${e(chosen)}" maxlength="255" required placeholder="星桥项目" autofocus></label>
          <label>关系<input name="relation" maxlength="80" required placeholder="依赖"></label>
          <label>终点实体<input name="to" maxlength="255" required placeholder="检索服务"></label></div>
          <label>来源文档<select name="doc" required>${docs.map(d=>`<option value="${e(d.id)}">${e(d.title)}</option>`).join('')}</select></label>
          ${btn('preview','FileText','查看来源文档','kb-link')}
          <label>证据摘录<textarea rows="4" maxlength="2000" name="quote" placeholder="可选。填写时请粘贴原文，留空则查找实体附近的文字。"></textarea></label>`,
          {wide:true,save:'添加关系',onClick:(action,key,b,d)=>{
            if (action==='preview') return source(id,query(d,'select').value);
          }, submit:async data=>{
            await kb('add_edge',id,data.from,data.relation,data.to,data.doc,data.quote);
            await refresh();
            if (active()) await change('graph');
          }});
      }
    });
    draw();
  }

  function plot(svg,edges,chosen,selection) {
    const nodes = new Map(), pairs = new Map();
    const add = name => {
      if (!nodes.has(name)) nodes.set(name,{name,degree:0,index:nodes.size,x:0,y:0});
      nodes.get(name).degree++;
      return nodes.get(name);
    };
    const list = edges.map(edge=>{
      const a=add(edge.source), b=add(edge.target);
      const pair = [a.index,b.index].sort((x,y)=>x-y).join(':');
      const n=pairs.get(pair)||0;
      pairs.set(pair,n+1);
      return {a,b,edge,n,pair};
    });
    const points=[...nodes.values()].sort((a,b)=>b.degree-a.degree);
    points.forEach((p,i)=>{
      const angle=i*2.4;
      const distance=120*Math.sqrt(i);
      p.x=distance*Math.cos(angle);
      p.y=distance*Math.sin(angle);
    });
    // Deterministic spring layout with bounded size and no background timer.
    for (let pass=0;pass<100;pass++) {
      const cool=1-pass/110;
      for(const p of points) { p.dx=-p.x*.004; p.dy=-p.y*.004; }
      for(let i=0;i<points.length;i++) for(let j=i+1;j<points.length;j++) {
        const a=points[i],b=points[j],dx=b.x-a.x,dy=b.y-a.y;
        const d=Math.max(1,Math.hypot(dx,dy));
        const k=Math.min(32,130000/(d*d))/d;
        a.dx-=dx*k; a.dy-=dy*k; b.dx+=dx*k; b.dy+=dy*k;
      }
      for(const {a,b} of list) {
        const dx=b.x-a.x,dy=b.y-a.y;
        const d=Math.max(1,Math.hypot(dx,dy));
        const k=.08*(d-195)/d;
        a.dx+=dx*k; a.dy+=dy*k; b.dx-=dx*k; b.dy-=dy*k;
      }
      for(const p of points) {
        p.x+=Math.min(25,Math.max(-25,p.dx))*cool;
        p.y+=Math.min(25,Math.max(-25,p.dy))*cool;
      }
    }
    const extent=axis=> {
      const v=points.map(p=>p[axis]);
      return [Math.min(0,...v),Math.max(0,...v)];
    };
    const [x0,x1]=extent('x'), [y0,y1]=extent('y');
    const width=Math.max(x1-x0+240,500),height=Math.max(y1-y0+200,310);
    svg.setAttribute('viewBox',`0 0 ${width} ${height}`);
    for(const p of points) { p.x+=(width-x1-x0)/2; p.y+=(height-y1-y0)/2; }
    const short=(name,n)=>Array.from(name).length>n?Array.from(name).slice(0,n).join('')+'…':name;
    svg.innerHTML=`<defs><marker id="kb-arrow-tip" viewBox="0 0 8 8" refX="7" refY="4"
      markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0 0L8 4L0 8z" fill="#6d9e90"/></marker></defs>
      <g class="kb-plot">${list.map(({a,b,edge,n,pair})=>{
        const dx=b.x-a.x,dy=b.y-a.y,d=Math.max(1,Math.hypot(dx,dy));
        const offset=(n-(pairs.get(pair)-1)/2)*54*(a.index>b.index?-1:1);
        const mx=(a.x+b.x)/2, my=(a.y+b.y)/2;
        const cx=mx-offset*dy/d, cy=my+offset*dx/d;
        const path=a===b ? `M ${a.x-8} ${a.y-10} c -65 -85, 92 -78, 18 0` :
          `M ${a.x} ${a.y} Q ${cx} ${cy} ${b.x-21*dx/d} ${b.y-21*dy/d}`;
        const highlight=selection===edge.id || (chosen && [a.name,b.name].includes(chosen));
        return `<g class="kb-path ${highlight?'kb-focus':''}" data-k-act="locate" data-k-id="${e(edge.id)}">
          <title>${e(edge.source)} → ${e(edge.relation)} → ${e(edge.target)}</title>
          <path d="${path}" marker-end="url(#kb-arrow-tip)"/>
          <text x="${(cx+mx)/2}" y="${(cy+my)/2+(a===b?-62:-4)}">${e(short(edge.relation,9))}</text>
        </g>`;
      }).join('')}${points.map(p=>`<g transform="translate(${p.x} ${p.y})" tabindex="0" role="button" aria-label="${e(p.name)}"
          class="kb-vertex ${chosen===p.name?'kb-vertex-active':''}" data-k-act="node" data-k-id="${e(p.name)}">
        <title>${e(p.name)}</title><circle r="${Math.min(19,11+1.6*p.degree)}"/><circle r="4"/>
        <text y="39">${e(short(p.name,11))}</text></g>`).join('')}</g>`;
    const group=query(svg,'.kb-plot');
    let x=0,y=0,scale=1,start;
    const apply=()=>group.setAttribute('transform',`translate(${x} ${y}) scale(${scale})`);
    const zoom=(amount,cx=width/2,cy=height/2)=>{
      const next=Math.min(9,Math.max(.33,scale*amount));
      x=cx+(x-cx)*next/scale;
      y=cy+(y-cy)*next/scale;
      scale=next;
      apply();
    };
    const pos=ev=>new DOMPoint(ev.clientX,ev.clientY).matrixTransform(svg.getScreenCTM().inverse());
    svg.onwheel=ev=> { ev.preventDefault(); const p=pos(ev); zoom(ev.deltaY>0?.88:1.14,p.x,p.y); };
    svg.onpointerdown=ev=>{
      if(ev.target.closest('[data-k-act]')) return;
      svg.setPointerCapture(ev.pointerId);
      start={x,y,p:pos(ev)};
    };
    svg.onpointermove=ev=>{
      if (!start) return;
      const p=pos(ev);
      x=start.x+p.x-start.p.x; y=start.y+p.y-start.p.y;
      apply();
    };
    svg.onpointerup=svg.onpointercancel=()=>{start=null;};
    svg.onkeydown=ev=>{
      if (['Enter',' '].includes(ev.key) && ev.target.closest('[data-k-act]')) {
        ev.preventDefault();
        ev.target.dispatchEvent(new MouseEvent('click',{bubbles:true}));
      }
    };
    return {zoom,reset:()=>{x=y=0;scale=1;apply();}};
  }
})();
