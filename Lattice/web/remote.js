'use strict';
/* 远程控制页（Alma 式分区）：状态条 / 手机配对 / 已配对设备 / 加密 / 自建中继 / 身份。 */
let remoteTimer=null;
async function showRemote(){
 clearInterval(remoteTimer);
 page('远程控制','用手机远程指挥这台电脑上的智枢：发指令、看任务、批审批。',
  btn('remote-refresh','RefreshCw','刷新状态','soft'),
  `<div id="remoteBody"><div class="notice">正在读取 Relay 状态…</div></div>`);
 const body=()=>document.querySelector('#remoteBody');
 const fmtTime=ms=>ms?new Date(ms).toLocaleString('zh-CN',{hour12:false}):'—';
 const countdown=exp=>{
  const left=Math.max(0,Math.round((exp-Date.now())/1000));
  return left>0?`剩余 ${Math.floor(left/60)}:${String(left%60).padStart(2,'0')}`:'已过期，点「刷新新码」';
 };
 let qrShown=false,lastCode='';
 async function load(action='relay_status',data={}){
  const st=await api('relay',{action,...data});
  if(!body())return st;
  if(!st.enabled){
   body().innerHTML=`<div class="cards"><article class="card rc-card">
    <div class="agentline"><span class="avatar">${ico('Monitor',24)}</span>
     <div class="grow"><h3>Relay 未启用</h3><div class="subline">设置环境变量后重启智枢即可开启</div></div>
     <span class="tag rc-off">未启用</span></div>
    <pre class="scriptPreview rc-env">$env:LATTICE_RELAY_ENABLED = "1"
$env:LATTICE_RELAY_URL = "${esc(st.relay_url)}"
$env:RELAY_TOKEN_SECRET = "&lt;你的 Relay 注册密钥&gt;"</pre></article></div>`;
   return st;
  }
  const pairing=st.pairing;
  if(pairing&&pairing.code!==lastCode){lastCode=pairing.code;qrShown=false}
  body().innerHTML=`
  <div class="notice rc-statusbar">${st.disabled?'⛔ 远程连接已停用，手机无法连接':st.connected?'● 已连接 Relay：'+esc(st.relay_url):'○ 未连接 Relay，正在重连：'+esc(st.relay_url)}
   <span class="spacer"></span>
   ${st.disabled?`<button type="button" class="btn tiny primary" data-rc="enable">启用连接</button>`
                :`<button type="button" class="btn tiny danger" data-rc="disable">停用连接</button>`}</div>
  <div class="cards rc-grid">
   <article class="card rc-card">
    <div class="agentline"><span class="avatar">${ico('KeyRound',24)}</span>
     <div class="grow"><h3>配对手机</h3><div class="subline">手机扫码打开控制台自动配对；二维码含密钥，只展示给自己的手机</div></div></div>
    ${pairing?`
    <div class="rc-qrwrap ${qrShown?'':'rc-blur'}" data-rc="show-qr" title="点击显示二维码">
     ${st.pairing_qr||''}${qrShown?'':'<span class="rc-qrcover">点击显示二维码</span>'}</div>
    <div class="rc-code">${esc(pairing.code)}</div>
    <div class="rc-row"><span class="hint" data-rc-countdown="${pairing.expires_at}">${countdown(pairing.expires_at)}</span>
     <span class="hint">一次性 · 2 分钟过期 · 配对成功即失效</span><span class="spacer"></span>
     <button type="button" class="btn tiny" data-rc="copy-code">${ico('Copy',14)}复制配对码</button>
     <button type="button" class="btn tiny" data-rc="refresh-code">${ico('RefreshCw',14)}刷新新码</button></div>`
    :`<div class="notice warn">${st.disabled?'连接已停用，启用后生成配对码。':'Relay 尚未连接，连接成功后显示配对码。'}</div>`}
    <div class="rc-row"><span class="grow elide">手机控制台：<strong>${esc(st.phone_url)}</strong></span>
     <button type="button" class="btn tiny" data-rc="copy-url">${ico('Copy',14)}复制地址</button></div>
   </article>
   <article class="card rc-card">
    <div class="agentline"><span class="avatar">${ico('Lock',24)}</span>
     <div class="grow"><h3>端到端加密</h3><div class="subline">${esc(st.encryption?.mode||'E2E')}</div></div>
     <span class="tag mint rc-on">始终开启</span></div>
    <p class="desc rc-desc">${esc(st.encryption?.note||'')}。电脑只主动出站连接，不开入站端口。</p>
    <div class="agentline"><span class="avatar">${ico('Bot',24)}</span>
     <div class="grow"><h3>身份</h3><div class="subline">${esc(st.identity?.note||'')}</div></div>
     <span class="tag ${st.identity?.admin_token_configured?'mint rc-on':'rc-off'}">${st.identity?.admin_token_configured?'管理员令牌已配置':'未配置固定令牌'}</span></div>
    <div class="tags">${tag('Bot','绑定 Agent：'+(st.agent||'资料助手'))}</div>
   </article>
   <article class="card rc-card">
    <div class="agentline"><span class="avatar">${ico('Monitor',24)}</span>
     <div class="grow"><h3>自建中继服务器</h3><div class="subline">只允许 https:// 或 wss://；保存前测试握手，切换后旧设备需重新配对</div></div></div>
    <div class="rc-row"><input class="input grow" id="rcRelayUrl" value="${esc(st.relay_url)}" spellcheck="false">
     <button type="button" class="btn tiny" data-rc="config-test">测试握手</button>
     <button type="button" class="btn tiny primary" data-rc="config-save">保存并切换</button></div>
   </article>
  </div>
  <h2 class="rc-h2">已配对设备</h2>
  ${st.devices.length?`<div class="cards">${st.devices.map(d=>`
   <article class="card rc-card">
    <div class="agentline"><span class="avatar ${d.online?'':'amber'}">${ico('Monitor',24)}</span>
     <div class="grow"><h3 class="elide">${esc(d.name)}</h3>
      <div class="subline">配于 ${esc(fmtTime(d.paired_at))} · 最近连接 ${esc(fmtTime(d.last_seen_at))}</div></div>
     <span class="tag ${d.online?'mint rc-on':'rc-off'}">${d.online?'● 在线':'○ 离线'}</span></div>
    <div class="cardActions"><span class="hint">删除后会话立即失效，需重新配对</span><span class="spacer"></span>
     <button type="button" class="btn tiny danger" data-rc="revoke" data-id="${esc(d.id)}">${ico('Unplug',14)}删除设备</button></div>
   </article>`).join('')}</div>`
  :empty('KeyRound','还没有配对设备','用上方二维码或配对码在手机控制台完成第一次配对。')}
  ${st.audit?.length?`<h2 class="rc-h2">审计日志</h2><div class="card rc-card">${st.audit.map(a=>
   `<div class="rc-row"><span class="hint">${esc(fmtTime(a.at))}</span><span>${esc(a.event)}</span><span class="hint elide">${esc(a.detail||'')}</span></div>`).join('')}</div>`:''}`;
  body().querySelectorAll('[data-rc]').forEach(b=>b.onclick=async()=>{
   try{
    const act=b.dataset.rc;
    if(act==='show-qr'){qrShown=true;await load();return}
    if(act==='copy-url')await copyText(st.phone_url);
    if(act==='copy-code')await copyText(pairing.code);
    if(act==='refresh-code'){qrShown=false;await load('pair_create');toast('已生成新配对码，旧码作废')}
    if(act==='disable'&&await confirmBox('停用远程连接','停用后手机立即断开且无法重连，确定吗？')){await load('disable');toast('已停用')}
    if(act==='enable'){await load('enable');toast('已启用，正在连接')}
    if(act==='revoke'&&await confirmBox('删除设备','删除后该手机会话立即失效，需重新配对，确定吗？')){
     await load('device_revoke',{device_id:b.dataset.id});toast('设备已删除')}
    if(act==='config-test'){
     const r=await api('relay',{action:'config_test',relay_url:body().querySelector('#rcRelayUrl').value});
     toast('握手成功：'+r.relay_url)}
    if(act==='config-save'&&await confirmBox('切换中继','切换后已配对设备将被清除，需重新配对，确定吗？')){
     await load('config_save',{relay_url:body().querySelector('#rcRelayUrl').value});toast('已切换中继，请重新配对手机')}
   }catch(e){toast(e.message||'操作失败')}
  });
  return st;
 }
 try{await load()}catch(e){if(body())body().innerHTML=`<div class="notice warn">${esc(friendlyError(e).message)}<br><button type="button" class="btn tiny" onclick="showRemote()">重试</button></div>`}
 remoteTimer=setInterval(async()=>{
  if(view!=='remote'||!body()){clearInterval(remoteTimer);return}
  const cd=body().querySelector('[data-rc-countdown]');
  if(cd)cd.textContent=countdown(Number(cd.dataset.rcCountdown));
 },1000);
 let ticks=0;
 const poll=setInterval(async()=>{
  if(view!=='remote'||!body()){clearInterval(poll);return}
  if(++ticks%4===0){try{await load()}catch{}}
 },1000);
}
window.showRemote=showRemote;
