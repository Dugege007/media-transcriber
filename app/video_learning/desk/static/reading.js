'use strict'
// Playback lives outside the tab content. Scrolling a long transcript or saving a note
// never recreates the media element.
let progressTick=0
function saveProgress(keepalive=false) {
  const player=$('#player')
  if(!player||!player.dataset.uid||!player.readyState||closing)return
  return api('position',{uid:player.dataset.uid,at:player.currentTime},keepalive).catch(()=>{})
}
window.addEventListener('pagehide',()=>saveProgress(true))
const baseFields=()=>({uid:detail.id,tid:detail.track,rev:detail.rev})
function who(sid){
  const label=detail.labels[sid]
  return label?.automatic?label.name.replace(/ · 自动$/,''):label?.name||'说话人 '+sid
}
function seek(value,play=true) {
  const player=$('#player')
  if(!player)return
  player.currentTime=Math.max(0,Math.min(+value,detail.duration))
  if(play)return player.play().catch(()=>say('未能播放原件，请尝试制作兼容副本。'))
}
handlers.seek=value=>seek(value)
function bindPlayer(){
  const el=$('#player')
  progressTick=0
  // Use the media clock even between timeupdate events, including at changed speeds.
  let frame=0
  function syncPlayback(){
    if(!el.isConnected||!ui.syncText)return
    ui.syncText(el.currentTime)
    if(!el.paused&&!el.ended&&!frame){
      frame=requestAnimationFrame(()=>{frame=0;syncPlayback()})
    }
  }
  el.onplaying=el.onseeked=syncPlayback
  el.onloadedmetadata=()=>{
    const at=ui.at??detail.position
    if(at && (ui.at!==null || at<detail.duration-2))el.currentTime=Math.min(at,detail.duration)
    el.playbackRate=Number($('#speed').value)
  }
  el.ontimeupdate=()=>{
    if(!el.isConnected)return
    syncPlayback()
    if(!el.paused && Date.now()-progressTick>10000) {
      progressTick=Date.now()
      saveProgress()
    }
  }
  el.onpause=()=>{if(el.isConnected){syncPlayback();saveProgress()}}
  el.onerror=()=>{if(el.isConnected)$('#unsupported').hidden=false}
  $('#speed').onchange=e=>{el.playbackRate=Number(e.target.value);localStorage.setItem('speed',e.target.value)}
  el.src=fileUrl(detail.id,detail.preview?'preview':'media')
}
function playerView() {
  const video=detail.medium==='video'
  const tag=video?'video':'audio'
  return `<div class="player">
    ${video?'':`<div class="audioart">${coast()}<span class="eyebrow">${icon('audio',18)}音频 · ${time(detail.duration)}</span></div>`}
    <${tag} controls playsinline preload="metadata" id="player" data-uid="${esc(detail.id)}"></${tag}></div>
    <div id="unsupported" hidden>${info('浏览器可能不支持当前格式。请先尝试制作兼容副本。')}</div>
    <div class="between">
      <select aria-label="播放倍速" id="speed">${[.5,.75,1,1.25,1.5,1.75,2,2.5].map(v=>option(v,v+' ×',localStorage.getItem('speed')||'1')).join('')}</select>
      <div class="actions">${detail.preview?pill('兼容副本','neutral'):linkBtn('preview','制作兼容副本')}${btn('note','记笔记','notes','tiny pale')}</div>
    </div>`
}
renderers.detail=()=>{
  const d=detail
  page.innerHTML=`<div class="between" style="margin-bottom:12px">
    <div class="row">${tool('return','返回资料库','back')}
    ${d.series?linkBtn('collection',seriesName(d.series),d.series):linkBtn('editItem','选择系列')}
    <small class="hide-sm">${d.medium==='audio'?'音频':'视频'} · ${time(d.duration)}</small></div>
    <div class="actions">${btn('editItem','编辑信息','edit','tiny') }${btn('export','导出','save','tiny primary')}</div></div>
    <h1 class="head">${esc(d.title)}</h1>
    <div class="reading"><div class="stack"><section class="sheet">
      ${playerView()}
      <div class="actions">
        ${d.has_audio?btn('local','本机处理','mic','tiny')+btn('online','转写服务','globe','tiny'):''}
        ${btn('subtitle','导入字幕','upload','tiny')}${linkBtn('historyTimes','历次处理记录',d.id)}</div>
      ${d.url?.startsWith('https://')?`<a class="truncate" target="_blank" rel="noreferrer noopener" href="${esc(d.url)}">打开节目原链接 ↗</a>`:''}
    </section><section id="participants" class="sheet">${voicesView()}</section></div>
    <section class="sheet transcript"><div id="reader"></div></section></div>`
  bindPlayer()
  reader()
}
handlers.return=()=>openView('library',{series:detail.series})
handlers.preview=async()=>{await api('preview',{uid:detail.id});await queued()}
handlers.editItem=()=>{
  const {id:uid,title,series,rev}=detail
  popup('编辑资料信息',field('标题',`<input id="editTitle" required maxlength="320" value="${esc(title)}">`)+seriesField(series)+
    field('原始标题',`<span class="muted wrap">${esc(detail.source_name)}</span>`)+
    (series?info('更换系列后会解除当前稿的自动姓名和人物关联。若有本期声音样本，需要先撤回。'):''),
    '保存信息',async()=>{
      const adding=$('#groupSelect').value==='+'
      const selected=await currentGroup()
      await api('editItem',{uid,rev:adding?db.rev:rev,series:selected,title:$('#editTitle').value})
      await updated('资料信息已更新')
    })
  bindGroup()
}
handlers.export=()=>{
  const {id:uid,track:tid,title}=detail
  popup('导出本期',
    field('文件格式',`<select id="format">${option('md','Markdown · 逐字稿与笔记') }${tid?option('srt','SRT · 带时间和发言人的字幕'):''}</select>`)+
    (detail.pendingParts?.length?info(`还有 ${detail.pendingParts.length} 段文字待核，导出时会保留待核标记。`):'')+
    info(detail.audit&&!detail.audit.complete?'当前仍是待审稿。请先完成全文审校，或按草稿导出。':'只导出当前一份文字，不含各路候选和审校记录。',true),
    '下载文件',async()=>{
      const fmt=$('#format').value
      const {content}=await api('export',{uid,tid,fmt})
      const a=document.createElement('a')
      a.download=(title.replace(/[\\/:*?"<>|]/g,'_').slice(0,105)||'音视频转写助手')+(detail.audit?(detail.audit.complete?'-订正稿':'-待审稿'):'')+'.'+fmt
      a.href=URL.createObjectURL(new Blob([content],{type:'text/plain;charset=utf-8'}))
      a.click()
      setTimeout(()=>URL.revokeObjectURL(a.href),60000)
    })
}
handlers.subtitle=()=>{
  const input=$('#subtitle'),uid=detail.id
  input.value=''
  input.onchange=async e=>{
    try{
      const f=e.target.files[0]
      if(!f || detail.id!==uid)return
      if(f.size>10000000)throw new Error('字幕文件过大，请选择不超过 10 MB 的字幕')
      const content=new TextDecoder('utf-8',{fatal:true}).decode(await f.arrayBuffer())
      const result=await api('importText',{uid,content})
      ui.pane=result.selected===result.track?'text':'versions'
      await updated(ui.pane==='text'?'字幕已导入':'新字幕已另存，请选择要阅读的版本')
    }catch(err){fail(err instanceof TypeError?new Error('请使用 UTF-8 编码的 SRT、WebVTT 或 JSON 字幕'):err)}
  }
  input.click()
}
handlers.pane=value=>{ui.pane=value;reader()}
function reader(){
  const d=detail
  ui.syncText=null
  if(ui.pane==='audit'&&!d.audit)ui.pane='text'
  $('#reader').innerHTML=tabs('pane',{text:d.audit?.complete?'订正稿':'逐字稿',...(d.audit?{audit:'全文审校'}:{}),notes:'笔记 · '+d.notes.length,versions:'版本 · '+d.versions.length,editions:'成果'},ui.pane)+
    (ui.pane==='text'?readingControls():ui.pane==='audit'?auditView():`<div class="scroll stack">${ui.pane==='notes'?notesView():ui.pane==='versions'?versionsView():editionsView()}</div>`)
  if(!$('#find'))return
  $('#find').oninput=e=>{ui.find=e.target.value;filterRows(true)}
  $('#by').onchange=e=>{ui.speaker=e.target.value;filterRows(true)}
  $('#follow').onchange=e=>e.target.checked?handlers.follow():stopFollowing()
  filterRows()
}
function readingControls(){
  const d=detail
  if(!d.track){
    if(d.versions.length)return empty('history','选择本次使用的底稿','这份资料有多个文字版本。',btn('pane','选择版本','history','primary','versions'))
    return empty('file','还没有逐字稿','导入带时间的 SRT、WebVTT、JSON 字幕，或选择一种转写方式。',
      `<div class="actions">${d.has_audio?btn('online','选择服务转写','mic','primary'):''}
      ${btn('subtitle','导入字幕','upload')}${d.has_audio&&!cfg.local&&!cfg.api?btn('settings','配置模型','settings','','local'):''}</div>`)
  }
  const current=d.versions.find(x=>x.track===d.track)
  const online=current?.source||current?.engine.startsWith('openai')
  const gaps=d.pendingParts||[]
  const preview=d.speakerPreview
  const hints=preview?Object.values(preview.rows):[]
  const people=preview?[...new Set(hints.map(r=>r.speaker_id).filter(Boolean))].sort((a,b)=>a.localeCompare(b,'zh',{numeric:true})):d.people
  const pending=preview?hints.filter(r=>r.speaker_issue).length:d.pending
  if(ui.speaker && !(ui.speaker==='?'?pending:people.includes(ui.speaker)))ui.speaker=''
  return `${gaps.length?`<div class="notice between"><b>${gaps.length} 段文字待核</b>${linkBtn('pendingParts','查看待核段')}</div>`:''}
    ${d.audit?auditBanner():online?info('转写时间为音频片段范围，请回听核实。'):''}
    <div class="readerbar">
      <label class="search grow">${icon('search',15)}<input id="find" type="search" aria-label="搜索逐字稿" placeholder="搜索原话" value="${esc(ui.find)}"></label>
      <select id="by" aria-label="筛选说话人">${option('','全部发言',ui.speaker)}
      ${pending?option('?','归属待核 · '+pending,ui.speaker):''}
      ${people.map(s=>option(s,preview?'预览 · '+s:who(s),ui.speaker)).join('')}</select>
      ${btn('follow','回到播放位置','sound','tiny pale')}</div>
    <div class="lineTools">
      <div class="between">
        <div class="row"><small id="lineCount"></small>${linkBtn('firstLine','开头')}${linkBtn('lastLine','结尾')}</div>
        <label class="check caps"><input type="checkbox" id="follow" ${ui.follow?'checked':''}>跟随播放</label></div>
      ${preview?`<small>说话人编号仅供预览，未写入当前稿。${linkBtn('groups','试听分组',preview.diarization)}</small>`:''}
    </div>
    <div class="scroll" id="lines" tabindex="0" role="region" aria-label="逐字稿正文"></div>`
}
function stopFollowing(){
  ui.follow=false
  $('#follow').checked=false
}
function attribution(r){
  return detail.speakerPreview?.rows[r.line]||r
}
function filterRows(reset=false){
  const q=ui.find.trim()
  if(reset){stopFollowing();ui.readLine=1}
  const rows=detail.rows.filter(r=>(!q||includes(r.text,q))&&
    (!ui.speaker||(ui.speaker==='?'?attribution(r).speaker_issue:ui.speaker===attribution(r).speaker_id)))
  ui.syncText=transcriptList($('#lines'),rows)
  ui.syncText?.($('#player').currentTime,true)
}
function highlight(s) {
  const q=ui.find.trim()
  if(!q)return esc(s)
  let pos=0,result='',start
  const re=new RegExp(q.replace(/[.*+?^${}()|[\]\\]/g,'\\$&'),'igu')
  for(const m of s.matchAll(re)){
    start=m.index
    result+=esc(s.slice(pos,start))+'<mark>'+esc(m[0])+'</mark>'
    pos=start+m[0].length
  }
  return result+esc(s.slice(pos))
}
function utterance(r){
  const voice=attribution(r),sid=voice.speaker_id,label=detail.labels[sid]
  let name=''
  if(voice!==r){
    name=sid?`<span class="role preview" style="--tone:${tone(sid)}">${esc(sid)} · 预览</span>`:
      pill(voice.speaker_label||'归属待核','wait')
  }else if(sid){
    name=`<button class="role" style="--tone:${tone(label?.person||sid)}" ${attr('label',sid)}>${esc(who(sid))}</button>`
  }else if(r.speaker_issue){
    name=`<button ${attr('correct',r.line)}>${pill(r.speaker_label||'归属待核','wait')}</button>`
  }
  return `<article class="entry" id="line${r.line}">
    <button class="time" ${attr('seek',r.start)}>${time(r.start)}</button>
    <div class="grow speechText">${name}${label?.automatic?' '+pill('自动','neutral'):''}
      ${r.sound_kind&&r.sound_kind!=='speech'?pill(r.sound_kind==='mixed'?'音乐中讲话':'无对白','neutral'):''}
      ${r.learned?linkBtn('learnSource','学习库填录',r.line):''}
      ${detail.termHints?.[r.line]?linkBtn('correct','用词建议',r.line):''}
      <button class="word" ${attr('seek',r.start)}>${highlight(r.text)}</button></div>
    ${tool('correct','校对第 '+r.line+' 行','edit',r.line)}</article>`
}
// Last item at or before a playback time or scroll position.
function atOrBefore(items,position,key){
  let lo=0,hi=items.length
  while(lo<hi){
    const mid=(lo+hi)>>1
    if(key(items[mid])<=position)lo=mid+1
    else hi=mid
  }
  return lo-1
}
function transcriptList(list,rows){
  const count=$('#lineCount'),n=rows.length
  const first=$('[data-op=firstLine]'),last=$('[data-op=lastLine]')
  first.disabled=last.disabled=n<2
  list.onscroll=first.onclick=last.onclick=null
  list.replaceChildren()
  if(!n){
    count.textContent='0 行'
    list.innerHTML=empty('search','此范围没有原话','调整筛选或搜索内容。')
    return null
  }

  // Empty blocks reserve scroll space. Keep the block in view and its
  // neighbours mounted, remembering measured heights as they leave the window.
  const size=30,blocks=[],mounted=new Set()
  for(let i=0;i<n;i+=size){
    const block=document.createElement('div')
    block.style.height=Math.min(size,n-i)*56+'px'
    blocks.push(block)
    list.append(block)
  }
  let center=-1,expectedTop=0,playing=-1
  const node=i=>i<0?null:document.getElementById('line'+rows[i].line)
  const bar=document.createElement('progress')
  bar.className='sentenceProgress'
  bar.setAttribute('aria-label','本句播放进度')
  function markPlaying(){
    const row=node(playing)
    if(!row){bar.remove();return}
    row.classList.add('current')
    if(bar.parentElement!==row)row.append(bar)
  }
  function mount(index){
    if(center===index)return
    center=index
    for(const i of mounted){
      if(Math.abs(i-index)<=1)continue
      const block=blocks[i]
      block.style.height=block.getBoundingClientRect().height+'px'
      block.replaceChildren()
      mounted.delete(i)
    }
    for(let i=Math.max(0,index-1);i<=Math.min(index+1,blocks.length-1);i++){
      if(mounted.has(i))continue
      const block=blocks[i]
      block.innerHTML=rows.slice(i*size,(i+1)*size).map(utterance).join('')
      block.style.height=''
      mounted.add(i)
    }
    markPlaying()
  }
  function showPosition(i){
    const r=rows[i]
    ui.readLine=r.line
    count.textContent=`${i+1} / ${n} ${n===detail.rows.length?'行':'条结果'} · ${time(r.start)}`
  }
  function reveal(i,manual=false){
    if(manual)stopFollowing()
    mount(Math.floor(i/size))
    const row=node(i),top=row.offsetTop
    list.querySelector('.targetLine')?.classList.remove('targetLine')
    if(manual)row.classList.add('targetLine')
    if(manual||top<list.scrollTop||top+row.offsetHeight>list.scrollTop+list.clientHeight){
      list.scrollTop=top-(manual?0:list.clientHeight*.27)
    }
    expectedTop=list.scrollTop
    showPosition(i)
  }
  first.onclick=()=>reveal(0,true)
  last.onclick=()=>reveal(n-1,true)
  list.onscroll=()=>{
    if(list.scrollTop===expectedTop)return
    stopFollowing()
    list.querySelector('.targetLine')?.classList.remove('targetLine')
    const index=Math.max(0,atOrBefore(blocks,list.scrollTop,b=>b.offsetTop))
    const block=blocks[index],fraction=(list.scrollTop-block.offsetTop)/block.offsetHeight
    const bottom=list.scrollHeight-list.clientHeight-list.scrollTop<1
    mount(index)
    // A newly rendered preceding block can be taller than its placeholder.
    // Compensate without moving the user's anchor or scrolling the outer page.
    list.scrollTop=bottom?list.scrollHeight:block.offsetTop+fraction*block.offsetHeight
    expectedTop=list.scrollTop
    const line=atOrBefore(block.children,expectedTop+1,r=>r.offsetTop)
    showPosition(bottom?n-1:index*size+Math.max(0,line))
  }
  if(!ui.follow)reveal(Math.max(0,atOrBefore(rows,ui.readLine,r=>r.line)),true)
  let preceding=-2
  return (at,force=false)=>{
    const i=atOrBefore(rows,at,r=>r.start)
    const active=i>=0&&at<rows[i].end?i:-1
    if(active>=0){
      const {start,end}=rows[active]
      bar.value=(at-start)/(end-start)
    }
    if(!force && i===preceding && active===playing)return
    preceding=i
    node(playing)?.classList.remove('current')
    playing=active
    if(ui.follow)reveal(Math.max(0,i))
    markPlaying()
  }
}
handlers.follow=()=>{
  ui.follow=true
  $('#follow').checked=true
  if(ui.find||ui.speaker){ui.find='';ui.speaker='';reader()}
  else ui.syncText?.($('#player').currentTime,true)
}
function partRange(row){
  const stamp=ms=>time(ms/1000)+'.'+String(ms%1000).padStart(3,'0')
  return stamp(Math.round(row.start*1000))+' – '+stamp(Math.round(row.end*1000))
}
handlers.pendingParts=()=>{
  const gaps=detail.pendingParts||[]
  if(!gaps.length)return say('当前版本没有待核片段。')
  $('#player').pause()
  popup('待核片段 · '+gaps.length+' 段',`<audio id="sample" controls hidden></audio>
    ${gaps.map(row=>`<div class="paper stack tight">
      <div class="between"><b>第 ${esc(row.part)} 段</b>${linkBtn('locatePart','定位原文',row.line)}</div>
      <small>${partRange(row)}</small>
      <div class="actions">
        ${btn('listen','回听','play','tiny',[detail.id,row.start,row.end].join(','))}
        ${btn('correct','手动校对','','tiny',row.line)}
        ${btn('markSound','标记无对白','','tiny',row.line)}
        ${btn('retryPart','单段重试','','tiny pale',row.line)}
      </div></div>`).join('')}`)
}
handlers.locatePart=id=>{
  const row=detail.pendingParts.find(r=>r.line===+id)
  shutdownModal()
  Object.assign(ui,{pane:'text',find:'',speaker:'',follow:true,at:row.start})
  reader()
  seek(row.start,false)
  ui.syncText?.(row.start,true)
  $('#line'+row.line+' .word')?.focus()
}
handlers.retryPart=id=>{
  const row=detail.pendingParts.find(r=>r.line===+id)
  const base=baseFields(),models=Object.keys(cfg.models)
  $('#sample')?.pause()
  if(!models.length||!cfg.local)return popup('本机转写尚未就绪',
    info('请先安装本机转写组件和模型。也可以返回待核片段，回听后手动校对。')+linkBtn('settings','检查本机组件','local'))
  const languages={auto:'自动检测',zh:'中文',en:'英语',ja:'日语',ko:'韩语',fr:'法语',de:'德语',es:'西班牙语'}
  popup('单段重试 · 第 '+row.part+' 段',`<b>${partRange(row)}</b>
    ${field('本机模型',`<select id="partModel">${models.map(m=>option(m,'Whisper '+m,cfg.model)).join('')}</select>`)}
    ${field('音频语言',`<select id="partLanguage">${choices(languages,'auto')}</select>`,'短片段可能误判语言。如果听到的是中文，建议直接选「中文」。')}
    <label class="row"><input id="partLearn" type="checkbox" checked>优先复用已授权的相同原音</label>
    ${info('只在本机识别这一段。首次识别不可靠时会自动换一种方式重试。成功后另存新版，保留原稿和其他段落。',true)}`,
    '只重试此段',async()=>{
      await api('retryPart',{...base,line:row.line,model:$('#partModel').value,language:$('#partLanguage').value,prefer:$('#partLearn').checked})
      await queued()
    })
}
handlers.markSound=id=>editLine(id,'music')
handlers.correct=id=>editLine(id)
function editLine(id,kind){
  const row=detail.rows.find(r=>r.line===+id)
  const gap=detail.pendingParts?.find(r=>r.line===row.line)
  const inUse=new Set([...detail.people,...Object.keys(selectedGroups()?.seconds||{})])
  let number=1
  while(inUse.has('S'+number))number++
  const extra='S'+number
  const base=baseFields()
  $('#player').pause()
  $('#sample')?.pause()
  const audit=detail.audit, needsCheck=audit&&!audit.reviewed.includes(+id)
  popup(gap?'手动校对 · 第 '+gap.part+' 段':'校对第 '+id+' 行',`<div class="actions">${btn('listen',gap?partRange(row):time(row.start)+' – '+time(row.end),'play','tiny',detail.id+','+row.start+','+row.end)}
    <small>${esc(row.speaker_label)}</small></div><audio id="sample" controls hidden></audio>
    ${audit?candidateView(row):''}
    <div id="audioHints" class="stack tight" aria-live="polite">${linkBtn('findSounds','查找相似原音和音乐提示',row.line)}</div>
    ${soundField(row,kind)}
    <div id="spokenFields" class="stack">
    ${termHints(row)}
    ${field('原话',`<textarea id="after" rows="3" required maxlength="6000">${gap||nonSpeech(row.sound_kind)?'':esc(row.text)}</textarea>`)}
    ${detail.people.length?field('发言人',`<select id="correctSpeaker">${row.speaker_id?'':option('','保留待核状态')}${detail.people.map(s=>option(s,who(s),row.speaker_id)).join('')}${option(extra,'另用新编号 '+extra+'（仅本行）')}</select>`,'发言人校订仅影响本行，原音轨分组和声音档案保持不变。'):''}
    ${recordTerm(row,gap)}
    </div>
    ${field('校对依据','<input id="basis" required maxlength="320" placeholder="例如，回听确认人名">')}
    ${studyFields()}`,needsCheck?'确认本段':'另存校对版',async()=>{
      const sound=$('#soundKind').value
      const event=nonSpeech(sound)
      const remember=$('#learnSample').checked
      const saved=await api('learnConfirm',{...base,line:+id,confirm:!!needsCheck,before:row.text,
        after:event?'':$('#after').value,kind:sound,sid:event?'':$('#correctSpeaker')?.value||'',
        basis:$('#basis').value.trim(),remember,auto:remember&&$('#learnAuto').checked,
        scope:$('#learnScope')?.value||'library',term:termChoice(event)})
      if(ui.speaker==='?')ui.speaker=''
      await updated(saved.term?(saved.sample?'校对、样本和词条已保存':'校对和词条已保存'):
        saved.sample?'已保存校对，样本可在「校对学习库」回听':needsCheck?'已确认本段':'校对已另存，可切回旧版')
    })
  if(audit)modal.classList.add('wide')
  bindStudy(row)
  if(gap)findSounds(row.line)
}
function notesView(){
  return detail.notes.length?detail.notes.slice().sort((a,b)=>a.at-b.at).map(n=>noteCard(n,true)).join(''):
    empty('notes','记下此刻的想法','笔记会关联当前播放时间。',btn('note','记笔记','plus'))
}
function versionsView(){
  const d=detail
  if(!d.versions.length) return empty('history','暂无文字版本','转写、导入字幕和每次校对后都会保留相应的版本。')
  return d.versions.slice().sort((a,b)=>Number(b.track===d.track)-Number(a.track===d.track)).map(v=>
    `<article class="paper stack tight"><div class="between"><b class="wrap">${esc(v.source||v.engine)} · ${v.lines} 行</b>
      ${v.track===d.track?pill('使用中'):btn('switch','切换到此版','','tiny',v.track)}</div>
      <code>${esc(v.track)}${v.parent?' ← '+esc(v.parent):''}</code>
      <small>${v.pending?v.pending+' 行归属待核 · ':''}${v.latest_in_branch?'分支最新版':'历史版本'}</small></article>`).join('')
}
handlers.switch=async tid=>{
  await api('switch',{uid:detail.id,tid,rev:detail.rev})
  ui.pane='text';ui.find='';ui.speaker=''
  await updated('已切换逐字稿')
}
function editionsView(){
  if(!detail.editions.length)return empty('notes','暂无已归档成果','已有的精读稿和思维导图会显示在这里。也可直接导出本期逐字稿与笔记。',btn('export','导出本期','save'))
  return detail.editions.map(e=>e.error?info(e.error):
    `<article class="paper stack tight"><div class="between"><strong>${esc(e.model)}</strong>${pill(e.track===detail.track?'基于当前稿':'基于其他版本','neutral')}</div>
    <p>${esc(e.message)}</p><div class="actions">${['原文','精读','导图'].map((t,i)=>`<a download href="${fileUrl(detail.id,'report-'+e.report+'-'+i)}">${t}</a>`).join('')}</div></article>`).join('')
}
