'use strict'
;(()=>{
  const releasePage='https://github.com/Dugege007/media-transcriber/releases'
  const kind={setup:'安装版',portable:'便携版',source:'源码版'}
  const dateText=v=>v?new Date(v*1000).toLocaleString('zh-CN'):'暂无'
  const tip={
    setup:'升级前请确认来源和版本，等任务处理结束后退出工作台。',
    portable:'等任务结束后退出工作台，另行解压便携包，核对原库和组件。移动程序后需更新 AI 连接。',
    source:'源码版请按开发流程更新。本工具不会修改 Git 仓库或运行安装包。'
  }
  let status, busy=false, timer
  const link=`<a href="${releasePage}" target="_blank" rel="noopener noreferrer">查看 GitHub 发布页 ↗</a>`
  function contents(){
    const v=status
    if(!v)return '<small>正在读取本机检查设置…</small>'
    const available=v.code==='available'
    const badge=available?'可更新至 '+v.version:v.version?'正式版 '+v.version:''
    return `<div class="between"><h2>当前 ${kind[v.package]} · ${esc(v.current)}</h2>${badge?pill(badge):''}</div>
      <div class="settingrow">
        <div class="grow">${check('checkAutomatically','空闲时自动检查稳定版',v.enabled)}
          <small>默认关闭。开启后在工作台运行时，每 24 小时最多自动检查一次。仅查询固定仓库，不发送节目、账号或设备标识。</small></div>
        ${btn('checkNow',busy?'正在检查…':'检查更新','globe','primary')}</div>
      <small>最近检查　${dateText(v.attempt)}　·　最近成功　${dateText(v.success)}</small>
      ${info(v.message,available||v.code==='current')}
      ${available?`<article class="paper wrap">
        <b>对应附件 · ${(v.size/1048576).toFixed(1)} MiB</b>
        <p>${esc(v.asset)}</p>
        ${v.notes?`<details><summary>发布说明摘录</summary><p>${esc(v.notes)}</p></details>`:''}
        <small>${esc(tip[v.package])}</small></article>
        <div class="actions">${btn('updateLater','稍后提醒','','tiny',v.version)}
          ${btn('ignoreRelease','忽略此版本','','tiny',v.version)}
          ${v.ignored?pill('已忽略，手动检查仍可查看','neutral'):v.later?pill('已推迟 24 小时','neutral'):''}</div>`:''}
      <div class="between">${link}<small>只显示提醒，不下载或执行安装包。</small></div>`
  }
  function draw(){
    const box=$('#updatePanel')
    if(!box)return
    box.innerHTML=contents()
    const toggle=$('#checkAutomatically')
    if(toggle){
      toggle.disabled=busy
      toggle.onchange=()=>configure(toggle.checked)
    }
    box.querySelectorAll('button').forEach(b=>b.disabled=busy)
  }
  async function request(action,params={}){
    if(busy||closing)return
    busy=true
    draw()
    try{
      status=await api('updates',{action,...params})
      if(!closing&&status.notify)say('发现新版本 '+status.version+'，请在「设置与连接 → 版本更新」查看。',10000)
    }catch(err){
      if(action!=='auto')fail(err)
      if(!status&&$('#updatePanel')){
        $('#updatePanel').innerHTML=info(err.message)+link
        return
      }
    }finally{
      busy=false
      if(status)draw()
    }
  }
  async function configure(enabled){
    await request('configure',{enabled})
    if(enabled&&status?.enabled)tick()
  }
  handlers.checkNow=()=>request('check')
  handlers.ignoreRelease=version=>request('ignore',{version})
  handlers.updateLater=version=>request('later',{version})
  globalThis.extraSettings={...globalThis.extraSettings,updates:{
    title:'版本更新',
    render:()=>'<div class="sheet" id="updatePanel"></div>',
    bind:()=>{draw();request('status')}
  }}
  async function tick(){
    clearTimeout(timer)
    if(closing||!token)return
    if(!boot||!cfg){
      if(!$('#side'))return
      timer=setTimeout(tick,2000)
      return
    }
    if(!status)await request('status')
    if(!busy&&status?.enabled&&!tasks.some(active))await request('auto')
    if(!closing)timer=setTimeout(tick,15*60*1000)
  }
  window.addEventListener('DOMContentLoaded',()=>{timer=setTimeout(tick,2000)})
})()
