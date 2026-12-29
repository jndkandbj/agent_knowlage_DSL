'use strict';
/* 远程控制页：Relay 状态、手机控制台地址、配对码、已配对设备。 */
let remoteTimer=null;
async function showRemote(){
 clearInterval(remoteTimer);
 page('远程控制','用手机远程指挥这台电脑上的智枢：发指令、看任务、批审批。',
  btn('remote-refresh','RefreshCw','刷新状态','soft'),
  `<div id="remoteBody"><div class="notice">正在读取 Relay 状态…</div></div>`);
 const body=()=>document.querySelector('#remoteBody');
 const fmtTime=ms=>ms?new Date(ms).toLocaleString('zh-CN',{hour12:false}):'';
 const countdown=exp=>{
  const left=Math.max(0,Math.round((exp-Date.now())/1000));
  return left>0?`剩余 ${Math.floor(left/60)}:${String(left%60).padStart(2,'0')}`:'已过期，请刷新新码';
 };
 async function load(action='status',data={}){
  const st=await api('relay',{action,...data});
  if(!body())return;
  if(!st.enabled){
   body().innerHTML=`
   <div class="cards">
    <article class="card rc-card">
     <div class="agentline"><span class="avatar">${ico('Monitor',24)}</span>
      <div class="grow"><h3>Relay 未启用</h3><div class="subline">设置环境变量后重启智枢即可开启手机远程控制</div></div>
      <span class="tag rc-off">未启用</span></div>
     <p class="desc rc-desc">电脑只主动出站连接 Relay，不开入站端口；手机与电脑端到端加密，Relay 只转发密文。</p>
     <pre class="scriptPreview rc-env">$env:LATTICE_RELAY_ENABLED = "1"
$env:LATTICE_RELAY_URL = "${esc(st.relay_url)}"
$env:RELAY_TOKEN_SECRET = "&lt;你的 Relay 注册密钥&gt;"
.\\start.ps1</pre>
     <div class="tags">${tag('Smartphone' in icons?'Smartphone':'Monitor','手机控制台 '+st.phone_url,'mint')}</div>
    </article>
   </div>`;
   return;
  }
  const pairing=st.pairing;
  body().innerHTML=`
  <div class="sc-steps">
   <div class="sc-step"><b><span class="num">1</span>手机打开控制台</b><p>用手机浏览器打开下方手机控制台地址。</p></div>
   <div class="sc-step"><b><span class="num">2</span>粘贴配对码</b><p>复制下方一次性配对码（10 分钟有效），在手机上粘贴配对。</p></div>
   <div class="sc-step"><b><span class="num">3</span>发指令 → 审批 → 看结果</b><p>手机发指令，敏感操作在手机上审批，完成后在「演示中心」回放全过程。</p></div>
  </div>
  <div class="cards rc-grid">
   <article class="card rc-card">
    <div class="agentline"><span class="avatar">${ico('Monitor',24)}</span>
     <div class="grow"><h3>这台电脑</h3><div class="subline elide">Relay：${esc(st.relay_url)}</div></div>
     <span class="tag ${st.connected?'mint rc-on':'rc-off'}">${st.connected?'● 已连接 Relay':'○ 未连接，正在重连'}</span></div>
    <div class="tags">${tag('Bot','绑定 Agent：'+(st.agent||'资料助手'))}${tag('Lock','端到端加密')}</div>
    <div class="rc-row"><span class="grow elide">手机控制台：<strong>${esc(st.phone_url)}</strong></span>
     <button type="button" class="btn tiny" data-rc="copy-url">${ico('Copy',14)}复制地址</button>
     <a class="btn tiny primary" href="${esc(st.phone_url)}" target="_blank" rel="noreferrer">${ico('ExternalLink',14)}打开</a></div>
   </article>
   <article class="card rc-card">
    <div class="agentline"><span class="avatar">${ico('KeyRound',24)}</span>
     <div class="grow"><h3>配对新手机</h3><div class="subline">手机打开控制台，粘贴配对码即可配对（一次性，10 分钟有效）</div></div></div>
    ${pairing?`<div class="rc-code" title="配对码">${esc(pairing.code)}</div>
    <div class="rc-row"><span class="hint" data-rc-countdown="${pairing.expires_at}">${countdown(pairing.expires_at)}</span><span class="spacer"></span>
     <button type="button" class="btn tiny" data-rc="copy-code">${ico('Copy',14)}复制配对码</button>
     <button type="button" class="btn tiny" data-rc="refresh-code">${ico('RefreshCw',14)}刷新新码</button></div>`
    :'<div class="notice warn">Relay 尚未连接，连接成功后这里会显示配对码。</div>'}
   </article>
  </div>
  <h2 class="rc-h2">已配对设备</h2>
  ${st.devices.length?`<div class="cards">${st.devices.map(d=>`
   <article class="card rc-card">
    <div class="agentline"><span class="avatar ${d.online?'':'amber'}">${ico('Monitor',24)}</span>
     <div class="grow"><h3 class="elide">${esc(d.name)}</h3>
      <div class="subline elide">${esc(d.id)} · 配对于 ${esc(fmtTime(d.paired_at))}</div></div>
     <span class="tag ${d.online?'mint rc-on':'rc-off'}">${d.online?'● 在线':'○ 离线'}</span></div>
    <div class="cardActions"><span class="hint">撤销后该手机需重新配对才能连接</span><span class="spacer"></span>
     <button type="button" class="btn tiny danger" data-rc="revoke" data-id="${esc(d.id)}">${ico('Unplug',14)}撤销设备</button></div>
   </article>`).join('')}</div>`
  :empty('KeyRound','还没有配对设备','用上方配对码在手机控制台完成第一次配对。')}
  <div class="notice rc-note">启用方式：环境变量 <code>LATTICE_RELAY_ENABLED=1</code>、<code>LATTICE_RELAY_URL</code>、<code>RELAY_TOKEN_SECRET</code>（可选 <code>LATTICE_RELAY_AGENT</code>、<code>LATTICE_RELAY_PHONE_URL</code>）。密钥只从环境读取，不显示在本页。电脑休眠或智枢退出时手机连不上。</div>`;
  body().querySelectorAll('[data-rc]').forEach(b=>b.onclick=async()=>{
   try{
    if(b.dataset.rc==='copy-url')await copyText(st.phone_url);
    if(b.dataset.rc==='copy-code')await copyText(pairing.code);
    if(b.dataset.rc==='refresh-code'){await load('refresh_code');toast('已生成新配对码，旧码作废')}
    if(b.dataset.rc==='revoke'){
     if(await confirmBox('撤销设备','撤销后这台手机将断开并需要重新配对，确定吗？')){
      await load('revoke',{device_id:b.dataset.id});toast('设备已撤销')}
    }
   }catch(e){toast(e.message||'操作失败')}
  });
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
  if(++ticks%4===0){try{await load()}catch{/* 状态轮询失败静默，下轮重试 */}}
 },1000);
}
window.showRemote=showRemote;
