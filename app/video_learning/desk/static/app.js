'use strict'
// Shared state and navigation. Media and the online provider key never enter browser storage.
const $ = selector => document.querySelector(selector)
const all = selector => [...document.querySelectorAll(selector)]
const page = $('#page'), modal = $('#modal'), side = $('#side'), header = $('#top')
const token = location.hash.slice(1) || sessionStorage.getItem('access')
if (location.hash) history.replaceState(null,'','/')
const handlers = Object.create(null)
const renderers = Object.create(null)
const labels = {library:'资料库',queue:'处理任务',series:'节目系列',people:'常驻人物',notes:'学习笔记',learning:'校对学习库',settings:'设置与连接',detail:'精读'}
const ui = {view:'library',series:'',query:'',layout:localStorage.getItem('layout') || 'grid',
            kind:'all',pane:'text',speaker:'',find:'',follow:true,config:'local'}
let db, boot, cfg, detail, tasks=[], revision=0, pollTimer, toastTimer, submitAction, closing=false
const esc = value => String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]))
const encode = encodeURIComponent
const digits = v => String(Math.floor(v)).padStart(2,'0')
function time(n) {
  n=Math.max(0,Number(n)||0)
  return (n>=3600?Math.floor(n/3600)+':':'')+digits(n%3600/60)+':'+digits(n%60)
}
function date(s) {
  if(!s) return ''
  const d=new Date(s)
  return `${d.getMonth()+1} 月 ${d.getDate()} 日 ${digits(d.getHours())}:${digits(d.getMinutes())}`
}
function tone(v='') {
  const n=Array.from(String(v)).reduce((n,c)=>(n*31+c.codePointAt(0))>>>0,0)
  return ['#216d65','#466282','#905d38','#5c6d45','#865377','#315b6b','#704c40'][n%7]
}
const attr = (op,id='')=>`data-op="${esc(op)}" data-id="${esc(id)}"`
const btn = (op,text,g='',cls='',id='')=>`<button type="button" class="btn ${cls}" ${attr(op,id)}>${g?icon(g,17):''}${esc(text)}</button>`
const tool = (op,text,g,id='',cls='')=>`<button type="button" title="${esc(text)}" aria-label="${esc(text)}" class="tool ${cls}" ${attr(op,id)}>${icon(g,18)}</button>`
const linkBtn = (op,text,id='')=>`<button type="button" class="textbtn" ${attr(op,id)}>${esc(text)}</button>`
const pill = (s,cls='')=>`<span class="pill ${cls}">${esc(s)}</span>`
const ill = (g,size=22)=>`<span class="illus">${icon(g,size)}</span>`
const option = (k,t,sel)=>`<option value="${esc(k)}" ${String(k)===String(sel)?'selected':''}>${esc(t)}</option>`
const choices = (obj,value)=>Object.entries(obj).map(([k,t])=>option(k,t,value)).join('')
const field = (text,inside,tip='')=>`<label class="field">${esc(text)}${inside}${tip?`<small>${esc(tip)}</small>`:''}</label>`
const check = (id,text,on=false)=>`<label class="check"><input type="checkbox" id="${id}" ${on?'checked':''}>${esc(text)}</label>`
const info = (text,yes=false)=>`<div class="notice ${yes?'green':''}">${esc(text)}</div>`
const heading = (text,note='',actions='')=>`<div class="head between"><div class="name"><h1>${esc(text)}</h1>${note?`<p>${esc(note)}</p>`:''}</div>${actions}</div>`
const empty = (g,title,note,cmd='')=>`<div class="empty">${ill(g,30)}<h3>${esc(title)}</h3><p>${esc(note)}</p>${cmd}</div>`
const tabs = (op,options,selected,cls='tabs')=>`<div class="${cls}">${Object.entries(options).map(([k,v])=>`<button type="button" ${attr(op,k)} aria-pressed="${k===selected}" class="${k===selected?'sel':''}">${esc(v)}</button>`).join('')}</div>`
const seriesName = id=>db.series[id]?.title || '未分系列'
const itemName = uid=>db.items.find(it=>it.id===uid)?.title || '资料暂不可用'
const active = r=>['queued','running','stopping'].includes(r.state)
const focusField = id=>$(id)?.focus({preventScroll:true})
const fileUrl = (id,slot)=>`/files/${boot.media}/${encode(id)}/${encode(slot)}`
const includes = (a,b)=>String(a).toLocaleLowerCase().includes(b.trim().toLocaleLowerCase())
function say(text,ttl=3200) {
  const node=$('#toast')
  clearTimeout(toastTimer)
  node.textContent=text
  node.hidden=false
  toastTimer=setTimeout(()=>{node.hidden=true},ttl)
}
function fail(err) {
  const message=err?.message||'操作中断，请重试'
  if(modal.open && $('#message')) {
    $('#message').textContent=message
    $('#message').hidden=false
    $('#message').scrollIntoView({block:'center'})
  } else say(message,6800)
}
async function api(action,data={},keepalive=false) {
  let res
  try {
    res=await fetch('/api',{method:'POST',keepalive,headers:{'Content-Type':'application/json',Authorization:'Bearer '+token},
      body:JSON.stringify({action,data})})
  } catch {throw new Error('工作台已断开。请从桌面重新打开音视频转写助手。')}
  const obj=await res.json()
  if(!res.ok || obj.error) throw new Error(obj.error||'请求未完成')
  return obj.result
}
function shutdownModal() {
  if(modal.open && !modal.hasAttribute('aria-busy')) modal.close()
}
function popup(title,content,ok,run,wide=false,extra='') {
  submitAction=run
  modal.className=wide?'wide':''
  modal.innerHTML=`<form id="dialogForm" autocomplete="off">
    <div class="dialoghead"><h2 id="modalTitle">${esc(title)}</h2>${tool('close','关闭','cross')}</div>
    <div class="dialogbody">${content}<div class="alert" role="alert" id="message" hidden></div></div>
    <div class="dialogfoot">${extra}${btn('close',ok?'取消':'关闭')}${ok?`<button id="accept" class="btn primary" type="submit">${esc(ok)}</button>`:''}</div>
    </form>`
  if(!modal.open) modal.showModal()
  modal.scrollTop=0
  modal.querySelector('[autofocus]')?.focus()
}
modal.addEventListener('cancel',e=>{if(modal.hasAttribute('aria-busy')) e.preventDefault()})
modal.addEventListener('close',()=>{if(!modal.open){modal.replaceChildren();submitAction=null}})
modal.addEventListener('submit',async e=>{
  e.preventDefault()
  if(!submitAction || modal.hasAttribute('aria-busy')) return
  const form=e.target
  modal.setAttribute('aria-busy','true')
  $('#message').hidden=true
  const accept=$('#accept'), caption=accept.textContent
  accept.disabled=true
  accept.textContent='请稍候…'
  try {
    const keep=await submitAction()
    if(keep!==false && form.isConnected) modal.close()
  } catch(err){fail(err)}
  finally{modal.removeAttribute('aria-busy');accept.disabled=false;accept.textContent=caption}
})
document.addEventListener('click',async e=>{
  const b=e.target.closest('[data-op]')
  if(!b||b.disabled||b.dataset.busy||!handlers[b.dataset.op]) return
  if(modal.open && modal.hasAttribute('aria-busy') && b.dataset.op!=='abortUpload') return
  b.dataset.busy='1'
  try{await handlers[b.dataset.op](b.dataset.id,b)}catch(err){fail(err)}
  finally{delete b.dataset.busy}
})
handlers.close=shutdownModal
function sidebar(on=false) {
  side.classList.toggle('open',on)
  $('#shade').hidden=!on
}
handlers.menu=()=>sidebar(true)
$('#shade').onclick=()=>sidebar()
document.addEventListener('keydown',e=>{
  if(modal.open) return
  if(e.key==='Escape') sidebar()
  if((e.ctrlKey||e.metaKey) && e.key.toLowerCase()==='k') {
    e.preventDefault()
    $('#search')?.select()
  }
})
function drawSide() {
  const nav=(key,n)=>`<button class="nav ${ui.view===key && !ui.series?'active':''}" ${attr('nav',key)}>${icon(key)}${labels[key]}${n?`<em>${n}</em>`:''}</button>`
  side.innerHTML=`<button class="brand" ${attr('nav','library')}><img src="/logo.svg" alt=""><span>音视频转写助手<small>Media Transcriber</small></span></button>
    <nav>${nav('library',db.items.length)}${nav('queue',tasks.filter(active).length)}${nav('series') }${nav('people') }${nav('notes',db.notes.length)}${nav('learning')}</nav>
    <div><div class="navlabel">最近系列${tool('newSeries','新建系列','plus','','sm')}</div>
    ${Object.entries(db.series).slice(-6).reverse().map(([k,v])=>`<button class="nav ${ui.series===k?'active':''}" ${attr('collection',k)}><i class="pin" style="--tone:${tone(k)}"></i><span class="truncate">${esc(v.title)}</span></button>`).join('')||`<button class="nav" ${attr('newSeries')}>${icon('plus',16)}新建系列</button>`}</div>
    <div class="sidebottom">${nav('settings')}
    <div class="sidehint"><span class="dot ${cfg.ready.ffmpeg?'':'amber'}"></span>${cfg.local?'本地转写已就绪':cfg.ready.ffmpeg?(cfg.api?'已配置在线服务':'可导入媒体'):'媒体组件待配置'} · v${esc(boot.version)}</div></div>`
}
function topbar() {
  header.innerHTML=`${tool('menu','菜单','menu','','mobile')}
    <label class="search">${icon('search',17)}<input type="search" id="search" aria-label="搜索资料库" placeholder="搜索标题、系列、人物或笔记" value="${esc(ui.query)}"><kbd>Ctrl K</kbd></label>
    <div class="actions">${tool('guide','使用指南','help','','hide-sm')}${recorderButton()}${btn('import','导入','plus','primary') }${tool('exit','退出工作台','off')}</div>`
  $('#search').oninput=e=>{
    const q=e.target.value
    if(ui.view!=='library'||ui.series) {
      openView('library',{query:q}).then(()=>{const s=$('#search');s.focus();s.setSelectionRange(s.value.length,s.value.length)}).catch(fail)
    } else {ui.query=q;renderers.library()}
  }
}
async function reload() {
  const [data,settings,jobs]=await Promise.all([api('list'),api('settings'),api('tasks')])
  db=data;cfg=settings;tasks=jobs
}
function draw() {
  drawSide();topbar()
  document.title=(ui.view==='detail'?detail.title:labels[ui.view])+' · 音视频转写助手'
  page.classList.toggle('detail',ui.view==='detail')
  renderers[ui.view]()
}
async function openView(view,options={},navigation='push') {
  const seq=++revision
  sidebar()
  if(view==='detail'){
    const data=await api('detail',{uid:options.uid})
    if(seq!==revision) return
    detail=data
  }
  if(view==='learning'){
    const data=await api('learning')
    if(seq!==revision)return
    study=data
  }
  if(!renderers[view]) view='library'
  saveProgress()
  Object.assign(ui,{view,query:'',series:'',kind:'all',pane:'text',find:'',speaker:'',follow:true,at:null},options)
  const entry={view,options}
  if(navigation==='push') history.pushState(entry,'','/')
  if(navigation==='replace') history.replaceState(entry,'','/')
  draw()
  window.scrollTo(0,0)
  page.focus({preventScroll:true})
}
handlers.nav=view=>openView(view)
handlers.collection=series=>openView('library',{series})
handlers.open=uid=>openView('detail',{uid})
window.addEventListener('popstate',e=>{
  if(closing) return
  if(modal.open){history.forward();shutdownModal();return}
  openView(e.state?.view||'library',e.state?.options||{},'back').catch(fail)
})
async function updated(message) {
  const oldPos=$('#player')?.currentTime
  const seq=++revision
  await reload()
  if(seq!==revision)return
  if(ui.view==='detail'){
    const data=await api('detail',{uid:detail.id})
    if(seq!==revision)return
    detail=data
    ui.at=oldPos??null
    if(ui.speaker && ui.speaker!=='?' && !data.people.includes(ui.speaker)) ui.speaker=''
  }
  if(ui.view==='learning'){
    const data=await api('learning')
    if(seq!==revision)return
    study=data
  }
  draw()
  if(message)say(message)
}
handlers.refresh=()=>updated('已刷新')
async function queued() {
  await reload()
  await openView('queue')
  schedule(800)
}
function schedule(ms) {
  clearTimeout(pollTimer)
  if(!closing) pollTimer=setTimeout(poll,ms)
}
async function poll() {
  try {
    const latest=await api('tasks')
    if(closing)return
    if(JSON.stringify(tasks)!==JSON.stringify(latest)){
      const finished=latest.some(t=>!active(t)&&!tasks.some(x=>x.id===t.id&&x.state===t.state))
      tasks=latest
      if(finished) {
        db=await api('list')
        cfg=await api('settings')
        if(ui.view==='detail' && !$('#announce')) {
          page.insertAdjacentHTML('afterbegin',`<div id="announce">任务状态已更新。${linkBtn('refresh','刷新查看')}</div>`)
        }
      }
      drawSide()
      if(ui.view==='queue'||(finished && ui.view==='library')) renderers[ui.view]()
    }
  } catch(err){if(!closing)say(err.message)}
  schedule(tasks.some(active)?850:25000)
}
handlers.exit=()=>popup('退出音视频转写助手',info('本机服务将停止。资料、笔记和加密保存的服务配置会保留。',true),'退出工作台',async()=>{
  await saveProgress()
  await api('exit')
  closing=true
  clearTimeout(pollTimer)
  sessionStorage.removeItem('access')
  $('#shell').innerHTML=empty('check','工作台已退出','可以关闭此页。下次双击桌面上的「音视频转写助手」即可重新打开。')
})
async function start() {
  if(!token) throw new Error('请双击桌面快捷方式，或运行解压目录里的「打开音视频转写助手.cmd」。')
  boot=await api('boot')
  sessionStorage.setItem('access',token)
  await reload()
  await openView(history.state?.view||'library',history.state?.options||{},'replace')
  watchRecorder()
  schedule(tasks.some(active)?800:9000)
}
window.addEventListener('DOMContentLoaded',()=>start().catch(err=>{
  $('#shell').innerHTML=empty('lock','请重新打开音视频转写助手',err.message)
}))
