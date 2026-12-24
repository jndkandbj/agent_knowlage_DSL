(() => {
  "use strict";
  const providers = {
    ilink: {title:"个人微信", icon:"MessagesSquare", sub:"iLink 扫码授权",
      help:"通过腾讯 iLink 机器人收发文字，无需公网地址。使用前请确认账号已开放 iLink。"},
    feishu: {title:"飞书", icon:"Send", sub:"企业自建应用",
      help:"开启应用机器人，订阅 im.message.receive_v1 事件并授予单聊消息的收发权限。"},
    wechat: {title:"微信公众号", icon:"Megaphone", sub:"公众平台回调",
      help:"在微信公众平台配置消息服务器。回答生成较慢时，用户可以发送“查看回复”取回结果。"}
  };
  const escapes = value => esc(String(value ?? ''));
  const button = (act, icon, label, cls = '', disabled = false) =>
    `<button type="button" data-ch-act="${act}" class="ch-btn ${cls}" ${disabled?'disabled':''}>${icon ? ico(icon,15) : ''}${label}</button>`;

  window.showChannels = async (prefill = {}) => {
    const main = document.getElementById('main');
    const root = document.createElement("section");
    root.className = 'ch-view';
    root.innerHTML = `<div class="ch-wrap"><div class="ch-heading"><div>
        <h1>消息渠道</h1>
        <p>让指定的 Agent 或 Python 工作流在微信、飞书中处理私聊消息。</p>
      </div><span class="ch-live"></span></div>
      <div class="ch-intent" hidden></div>
      <div class="ch-picker" role="group" aria-label="选择消息渠道"></div>
      <div class="ch-config">正在读取渠道设置…</div>
      <section class="ch-history"><div class="ch-row"><h2>渠道日志</h2>
      ${button("refresh","RefreshCw","刷新","ch-link")}</div><div class="ch-events"></div></section></div>`;
    main.replaceChildren(root);
    const find = s => root.querySelector(s);
    let state, kind = "ilink", timer, epoch = 0, busy = false, dirty = false;
    const prefillKinds = new Set();
    const preferred = ['agent','flow'].includes(prefill?.target_type) &&
      typeof prefill?.[prefill.target_type+'_id'] === 'string'
      ? {type:prefill.target_type,id:prefill[prefill.target_type+'_id']} : null;
    const preferredItem = preferred && lookup(preferred.type==='agent'?S.agents:S.flows,preferred.id);
    if (preferred && preferredItem) {
      const intent=find('.ch-intent');
      intent.hidden=false;
      intent.textContent=`正在为「${preferredItem.name}」设置消息渠道。选择一个平台并保存后，该平台将绑定此对象。已有平台凭据会保留。`;
    }
    unsaved = () => root.isConnected && dirty;
    const current = () => state.items[kind];
    const scanning = () => kind === "ilink" && ["loading","wait","scaned"].includes(state?.stage);
    const call = (action, data = {}) => api("channels", {action, kind, ...data});

    function overview() {
      const count = Object.values(state.items).filter(item => item.running).length;
      find('.ch-live').textContent = `${count} / 3 运行中`;
      find('.ch-live').classList.toggle("ch-on",count > 0);
      find('.ch-picker').innerHTML = Object.entries(providers).map(([id, p]) => {
        const item = state.items[id], flow = item.target_type === 'flow';
        const bound = flow ? lookup(S.flows, item.flow_id) : lookup(S.agents, item.agent_id);
        const status = item.needs_review ? '待确认脚本' : item.running ? '运行中' : '未启动';
        const summary = item.saved ? status + ' · ' + (flow ? '工作流' : '智能体') : p.sub;
        return `<button class="ch-pick" type="button" aria-pressed="${id===kind}" data-ch-kind="${id}" title="${escapes(bound?.name || p.title)}">
          <span class="ch-icon ch-${id}">${ico(p.icon,21)}</span><span class="grow"><strong>${p.title}</strong>
          <small class="elide">${summary}</small></span>
          <span aria-hidden="true" class="ch-dot ${item.running?'ch-on':''}"></span></button>`;
      }).join('');
    }

    function logs() {
      find(".ch-events").innerHTML = state.events.length ? state.events.map(evt =>
        `<div class="ch-log"><time>${new Date(evt.at).toLocaleTimeString('zh-CN',{hour12:false})}</time>
          <span>${esc(providers[evt.kind]?.title || "渠道")}</span><span>${esc(evt.message)}</span></div>`
      ).join("") : '<p>启动、授权和回复记录将显示在这里，仅保留本次运行的最近 100 条。</p>';
    }

    function account(row) {
      if (kind === 'ilink') {
        const text = {loading:"正在向微信获取二维码…", wait:"请使用手机微信扫码", scaned:"已扫码，请在手机上确认",
          expired:"二维码已过期，请重新获取", failed:"授权失败，请检查网络和账号权限"}[state.stage];
        return `<div class="ch-account ${state.svg?'ch-with-qr':''}">
            ${state.svg ? `<img class="ch-code" alt="微信登录二维码" src="data:image/svg+xml;charset=utf-8,${encodeURIComponent(state.svg)}">`
              : `<div class="ch-icon">${ico("QrCode",25)}</div>`}
            <div><strong>${text || (row.authorized ? "微信已授权" : "使用微信扫码授权")}</strong>
            <p>${state.svg ? '二维码仅供本人使用，请勿分享。' : row.authorized
                 ? '凭据已由 Windows 加密保存在本机。' : '先保存绑定，再获取登录二维码。授权后请手动启动。'}</p></div>
            ${scanning() ? button("cancel","X","取消扫码")
              : button("scan","QrCode",row.authorized?"重新授权":"获取二维码","",row.running || !row.saved)}
          </div>`;
      }
      const fs = kind === "feishu";
      const value = ok => ok ? '已加密保存，留空沿用' : '请输入';
      return `<div class="ch-grid">
        <label>${fs?'Verification Token':'回调 Token'}
          <input type="password" autocomplete="new-password" name="token" placeholder="${value(row.has_token)}" ${row.has_token?'':'required'}></label>
        <label>本机回调端口<input type="number" name="port" min="1024" max="65535" required value="${Number(row.port)}"></label>
        <label>App ID ${fs?'':'（选填）'}<input name="app_id" value="${escapes(row.app_id)}" ${fs?'required':''} placeholder="${fs?'cli_…':'启用客服消息时填写'}"></label>
        <label>App Secret ${fs?'':'（选填）'}<input type="password" autocomplete="new-password" name="app_secret" placeholder="${value(row.has_secret)}" ${fs&&!row.has_secret?'required':''}></label></div>
        <div class="ch-address"><div><span>本机转发目标</span><code></code></div>${button("copy","Copy","复制","ch-link")}</div>
        <p>请用公网 HTTPS 转发此路径，回调仅支持明文事件体。${fs?'请选择 2.0 版事件。':'自动推送延迟回答需要客服消息权限，并同时填写两项应用凭据。'}</p>`;
    }

    function form() {
      const row = current(), p = providers[kind], link = kind === "ilink";
      const locked = row.running || scanning();
      const intent = find('.ch-intent');
      if (preferred && preferredItem) {
        intent.hidden = false;
        intent.textContent = row.running
          ? `该平台正在运行，绑定设置已锁定。请先停止渠道，再为「${preferredItem.name}」设置绑定。`
          : scanning()
            ? `该平台正在等待微信扫码，绑定设置已锁定。请先取消扫码，再为「${preferredItem.name}」设置绑定。`
            : `正在为「${preferredItem.name}」设置消息渠道。选择一个平台并保存后，该平台将绑定此对象。已有平台凭据会保留。`;
      }
      const usePrefill = preferred && preferredItem && !prefillKinds.has(kind) && !locked;
      const target = usePrefill ? preferred.type : row.saved ? (row.target_type || 'agent') : (!S.agents.length && S.flows.length ? 'flow' : 'agent');
      const agentId = usePrefill && preferred.type === 'agent' ? preferred.id : row.agent_id;
      const flowId = usePrefill && preferred.type === 'flow' ? preferred.id : row.flow_id;
      const flowList = [...S.flows].sort((a,b) => Number(a.archived)-Number(b.archived)
        || flowCompare(a.folder,b.folder) || flowCompare(a.name,b.name)).map(f => ({
          id:f.id, name:`${f.archived?'[已归档] ':''}${f.name}${f.folder?' · '+f.folder:''}`
        }));
      const allowed = link ? '留空时仅允许扫码本人，填写后仅允许列出的 iLink 用户 ID' :
        kind === 'feishu' ? '填写此应用下的 open_id，例如 ou_…' : '填写此公众号下的粉丝 OpenID';
      const stateName = row.needs_review ? '待确认脚本' : row.running ? '运行中' : scanning() ? '等待授权' : row.saved ? '未启动' : '未配置';
      find('.ch-config').innerHTML = `<div class="ch-row"><h2>${p.title}设置</h2>
        <span class="ch-state ${row.running?'ch-on':''}">${stateName}</span></div>
        <p>${p.help}</p>
        <form autocomplete="off"><fieldset>
        <div class="ch-target" role="group" aria-label="绑定对象">
          <span>绑定对象</span>
          <div class="ch-switch">
            <label><input type="radio" name="target_type" value="agent" ${target==='agent'?'checked':''}>${ico('Bot',16)}智能体</label>
            <label><input type="radio" name="target_type" value="flow" ${target==='flow'?'checked':''}>${ico('Workflow',16)}工作流</label>
          </div>
        </div>
        <div class="ch-bind">
          <label data-ch-field="agent">绑定智能体<select name="agent_id" required>
            <option value="">${S.agents.length ? '选择一个智能体' : '请先在 Agent 管理中创建智能体'}</option>${opts(S.agents,agentId)}</select></label>
          <label data-ch-field="flow">绑定工作流<select name="flow_id" required>
            <option value="">${flowList.length ? '选择一个工作流' : '请先在工作流页面创建工作流'}</option>${opts(flowList,flowId)}</select></label>
          <label>允许发送消息的用户${link?'（选填）':''}${row.allowed.length?' · 已保存 '+row.allowed.length+' 人':''}
            <textarea name="allowed" rows="${Math.max(1, Math.min(6,row.allowed.length))}" ${link?'':'required'} placeholder="可用逗号或换行分隔多个 ID">${escapes(row.allowed.join("\n"))}</textarea></label>
          <p class="ch-kbs"></p><p>${allowed}</p>
          <div class="ch-flow-info" hidden></div>
        </div>
        ${link ? '' : account(row)}
        </fieldset>
        ${link ? account(row) : ''}
        <div class="ch-privacy"></div>
        <div class="ch-actions">
          ${row.saved ? button('clear','Trash2','清除绑定与凭据','ch-danger') : ''}
          <span class="ch-spacer"></span>
          ${!row.running && !scanning() ? button('save','Save','保存设置') : ''}
          ${row.running ? button('stop','Square','停止渠道')
            : row.saved&&!scanning() ? button('start','Play','启动渠道','ch-primary',link&&!row.authorized) : ''}
        </div></form>`;
      dirty = false;
      if (usePrefill) prefillKinds.add(kind);
      if (row.running || scanning()) {
        find('fieldset').querySelectorAll('input,select,textarea').forEach(node=>node.disabled=true);
      }
      updateMeta();
    }

    function showScript(flow, users) {
      const review = users !== undefined;
      const audience = users?.length ? [...new Set(users)].join('、') : '仅限扫码本人';
      return dialog({
        title:review ? '确认允许渠道自动运行工作流' : '查看 Python 脚本', width:700,
        ok:review ? '确认并保存' : '关闭', cancel:review ? '取消' : '',
        html:`<p><b>${providers[kind].title} · ${escapes(flow.name)}</b></p>
          ${review ? `<div class="notice warn">渠道启动后，允许的用户发送消息即可自动触发此脚本，无需逐次确认。Python 将以当前 Windows 用户权限运行，可访问本机文件和网络。只绑定可信脚本，请勿将收到的消息当作代码或命令执行。</div>
            <p><b>允许的用户</b>　${escapes(audience)}</p>` : ''}
          <p>消息文本传入 <code>question</code>，只回复 <code>result</code>。脚本调用 Agent 时，相关消息和资料可能发给配置的模型。</p>
          <pre class="scriptPreview ch-script">${escapes(flow.script)}</pre>`
      });
    }

    function updateMeta() {
      const f = find("form"), row = current(), isFlow = f.elements.target_type.value === 'flow';
      for (const label of f.querySelectorAll('[data-ch-field]')) {
        label.hidden = label.dataset.chField !== f.elements.target_type.value;
        label.querySelector('select').disabled = label.hidden || row.running || scanning();
      }
      const agent = lookup(S.agents, f.elements.agent_id.value);
      const flow = lookup(S.flows, f.elements.flow_id.value);
      const bases = S.bases.filter(b=>agent?.kb_ids?.includes(b.id)).map(b=>b.name);
      const review = isFlow && row.needs_review && row.flow_id === flow?.id;
      find('.ch-kbs').textContent = isFlow
        ? '消息传入 question，向发送者回复 result。'
        : agent ? (bases.length ? `知识库 · ${bases.join('、')}` : '未绑定知识库') : '每个渠道单独指定一个智能体';
      const info = find('.ch-flow-info');
      info.hidden = !isFlow || !flow;
      if (!info.hidden) {
        const agents = [...new Set((flow.agent_refs || []).map(id => lookup(S.agents,id)?.name || id))];
        info.innerHTML = `<div class="ch-row">
          <div class="ch-flow-title">${ico('Folder',15)}${escapes(flow.folder || '未分组')}
            ${flow.archived ? '<span class="ch-state">已归档</span>' : ''}
            ${agents.length ? `<span class="ch-flow-agents">${ico('Bot',15)}${escapes(agents.join(' · '))}</span>` : ''}
          </div>${button('preview','FileCode2','查看脚本','ch-link')}</div>
          ${flow.description ? `<p>${escapes(flow.description)}</p>` : ''}
          ${review ? '<p class="ch-review" role="alert">脚本已修改。请重新核对并保存渠道设置，再启动渠道。</p>' : ''}`;
      }
      const privacy = find('.ch-privacy');
      privacy.classList.toggle('ch-warning', isFlow);
      privacy.innerHTML = isFlow
        ? ico('TriangleAlert',16)+'<span>允许的用户可触发自动运行。Python 脚本可访问本机文件和网络。脚本修改后，渠道会停止，需重新确认。</span>'
        : ico('ShieldCheck',16)+'<span>渠道智能体不使用本机项目工具。允许的用户可查询该智能体绑定的资料。</span>';
      if (kind !== 'ilink') {
        find('.ch-address code').textContent = `http://127.0.0.1:${f.elements.port.value}/channels/${kind}`;
      }
      for (const act of ['start','scan']) {
        const node = find(`[data-ch-act="${act}"]`);
        if (node) node.disabled = dirty || row.running || !row.saved || row.needs_review ||
          (act === "start" && kind === "ilink" && !current().authorized);
      }
      const save = find('[data-ch-act="save"]');
      if (save) {
        save.disabled = isFlow ? !flow : !agent;
        save.classList.toggle("ch-primary", dirty || !row.saved || review);
      }
    }

    function render(newState, force = false) {
      const before = state;
      state = newState;
      if (!root.isConnected) return;
      const selectedChanged = !before || JSON.stringify(before.items[kind]) !== JSON.stringify(current())
        || (kind === 'ilink' && state.stage !== before.stage);
      if (force || !before || state.stage !== before.stage || JSON.stringify(state.items) !== JSON.stringify(before.items)) {
        overview();
      }
      if (force || (selectedChanged && !dirty)) form();
      if (force || !before || JSON.stringify(state.events)!==JSON.stringify(before.events)) logs();
    }

    function schedule() {
      clearTimeout(timer);
      if (!root.isConnected) return;
      timer = setTimeout(async () => {
        if (!root.isConnected) return;
        const tag=epoch;
        if (!busy && !document.hidden) {
          try {
            const data = await call("status");
            if (tag === epoch) render(data);
          } catch { /* the refresh button can retry a temporary desktop error */ }
        }
        schedule();
      }, scanning() ? 1100 : 4500);
    }

    root.addEventListener("submit", e => {
      e.preventDefault();
      find('[data-ch-act="save"]')?.click();
    });
    root.addEventListener("input", e => {
      if (e.target.closest('form')) {
        dirty=true;
        if (e.target.name === 'allowed') e.target.rows = Math.min(6, e.target.value.split('\n').length);
        updateMeta();
      }
    });
    root.addEventListener("click", async event => {
      const el=event.target.closest('button');
      if (!el || busy || (!state && el.dataset.chAct !== "refresh") || el.disabled) return;
      const act = el.dataset.chAct, pick = el.dataset.chKind;
      epoch++;
      busy = true;
      try {
        if (pick) {
          if (pick===kind || (dirty && !await confirmBox('放弃未保存的修改？','切换渠道会丢弃当前表单的修改。'))) return;
          kind = pick;
          overview();
          form();
          return;
        }
        if (act === 'preview') {
          await showScript(lookup(S.flows, find('form').elements.flow_id.value));
          return;
        }
        if (act === 'copy') {
          await navigator.clipboard.writeText(find('.ch-address code').textContent);
          toast("已复制本机转发目标");
          return;
        }
        if (act === 'clear' && !await confirmBox("清除绑定与凭据？",
          `将停止${providers[kind].title}并移除本机保存的渠道配置。智能体、工作流和知识库会保留。已授权的应用需到对应平台撤销授权。`)) return;
        const data = {};
        if (act==="save") {
          const f = find('form');
          if (!f.reportValidity()) return;
          Object.assign(data,Object.fromEntries(new FormData(f)));
          data.allowed = data.allowed.split(/[\s,，;；]+/u).filter(Boolean);
          if (data.port) data.port = Number(data.port);
          if (data.target_type === 'flow') {
            const flow = lookup(S.flows, data.flow_id);
            if (!flow || !await showScript(flow, data.allowed)) return;
            data.confirmed = true;
            data.script = flow.script;
          }
        }
        if (act === 'scan' && current().authorized &&
          !await confirmBox("重新授权微信？", "扫码确认后将更新本机保存的微信授权。")) return;
        const result = await call(act === 'refresh'?'status':act,data);
        render(result,act!=='refresh');
        const info = {save:'设置已保存', clear:'已清除本机绑定与凭据', start:'渠道已启动', stop:'渠道已停止', refresh:'日志已刷新'};
        if (info[act]) toast(info[act]);
      } catch (error) {
        toast(error.message || "渠道操作失败");
      } finally {
        busy = false;
        schedule();
      }
    });
    try {
      render(await call('status'),true);
      schedule();
    } catch (error) {
      if (root.isConnected) find('.ch-config').textContent = error.message || '读取渠道配置失败。';
    }
  };
})();
