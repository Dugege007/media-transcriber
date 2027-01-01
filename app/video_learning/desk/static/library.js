'use strict'
function lineItem(g,title,note,op,id='',end='') {
  const tag=op?'button':'div'
  return `<${tag} class="optline" ${op?attr(op,id)+' type="button"':''}>${ill(g)}
    <span class="grow"><strong>${esc(title)}</strong><small>${esc(note)}</small></span>${end|| (op?icon('right',16):'')}</${tag}>`
}
const learningGoals={
  local:['device','我想本地转写','安装轻量组件，在这台电脑上处理录音。'],
  subtitle:['notes','用已有字幕','只需 FFmpeg，导入后添加 SRT 或 VTT。'],
  cloud:['globe','使用在线服务','先配置服务，确认发送前不上传音频。'],
  ai:['link','连接 AI','查询已有文字，无需装语音模型。']
}
function goalPicker(){
  return `<div class="between"><h2>第一次使用</h2>${linkBtn('tutorial','跳过','skip')}</div>
    ${Object.entries(learningGoals).map(([id,[g,title,note]])=>lineItem(g,title,note,'tutorial',id)).join('')}`
}
function nextStep(goal){
  if(goal==='ai')return lineItem('link','连接 AI 平台','先确认授权范围，再将配置添加到信任的客户端。','settings','ai')
  if(goal==='cloud'&&!cfg.api)return lineItem('globe','添加转写服务','使用自己的密钥，核对服务商和模型。','settings','cloud')
  if(!cfg.ready.ffmpeg||goal==='local'&&!cfg.local)return lineItem('device','准备本机组件',
    goal==='local'?'先选轻量，安装完成后回到资料库。':'只需选择「仅导入 / 在线」，无需 Whisper。','settings','local')
  if(tasks.some(active))return lineItem('queue','查看任务进度','等待当前处理完成，无需再次导入。','nav','queue')
  if(!db.items.length)return lineItem('upload','导入一份媒体',
    goal==='local'?'在处理方式中选择本地转写。':'选择「仅保存原件与音轨」，完成后打开资料。','tutorialImport',goal)
  const current=db.items.find(i=>i.id===tasks.find(t=>t.episode)?.episode)||db.items[0]
  const action=current.track?'点击原话回听，校对后导出 Markdown 或 SRT。':
    goal==='subtitle'?'选择「导入字幕」，添加已有文字。':goal==='cloud'?'选择「转写服务」，检查请求和费用后再确认。':'选择「本机处理」进行转写。'
  return lineItem('folder',current.title,action,'open',current.id)
}
function tutorialPanel(){
  const goal=cfg.tutorial
  if(!learningGoals[goal])return ''
  return `<div class="between"><h2>${esc(learningGoals[goal][1])}</h2>
    <div class="actions">${linkBtn('guide','换目标')}${linkBtn('tutorial','结束引导','skip')}</div></div>
    ${nextStep(goal)}
    ${goal==='ai'?'':`<small>准备组件 → 导入 → 回听与校对 → 导出</small>`}`
}
function welcome() {
  const help=cfg.tutorial==='skip'
  return `<div class="hero">${coast()}<span class="eyebrow">${icon('sound',19)} 本机资料库</span>
    <h2>从一段声音开始</h2><p>把播客、访谈和视频整理成可回听的逐字稿。<br class="hide-sm">标记发言人，在原话旁留下你的想法。</p>
    <div class="actions">${btn('import','导入文件','upload') }${btn('import','粘贴链接','link','ghost','url')}</div></div>
    <div class="startgrid"><section class="panel">${help?lineItem('help','使用指南','重开向导，选择转写或整理方式。','guide'):tutorialPanel()||goalPicker()}</section>
    <section class="panel"><h2>先试一试</h2>
    ${lineItem('play','用示例回听、改字和导出','浏览器内的短音效与示例字幕，不写入资料库。','demo')}
    ${lineItem('folder','本机资料库',cfg.home,'settings','local')}
    ${lineItem('lock','隐私与联网','本机转写不会上传录音。下载组件或使用在线服务可能联网。','guide')}</section></div>`
}
handlers.tutorial=async goal=>{
  await api('tutorial',{goal})
  cfg.tutorial=goal
  shutdownModal()
  await openView('library')
}
handlers.tutorialImport=goal=>{
  handlers.import()
  const mode=$('#mode')
  if(mode){mode.value=goal==='local'?'local':'only';mode.onchange()}
}
// Two short, synthetic taps. The accompanying captions are authored examples, not ASR output.
function demoSound(){
  const rate=16000, n=rate*4, buffer=new ArrayBuffer(44+n*2), view=new DataView(buffer)
  const str=(i,t)=>[...t].forEach((c,j)=>view.setUint8(i+j,c.charCodeAt(0)))
  const u32=(i,v)=>view.setUint32(i,v,true),u16=(i,v)=>view.setUint16(i,v,true)
  str(0,'RIFF');u32(4,n*2+36);str(8,'WAVEfmt ');u32(16,16);u16(20,1);u16(22,1)
  u32(24,rate);u32(28,rate*2);u16(32,2);u16(34,16);str(36,'data');u32(40,n*2)
  for(const t of [.2,2.2,2.5]){
    for(let i=0;i<rate*.14;i++){
      view.setInt16(44+(t*rate+i)*2,(Math.random()-.5)*13000*Math.exp(-i/380),true)
    }
  }
  return URL.createObjectURL(new Blob([buffer],{type:'audio/wav'}))
}
handlers.demo=()=>{
  const url=demoSound()
  popup('试一试回听和导出',`<p>本机生成的敲击音，字幕为手写示例。点时间回听，改正第二行的次数后导出。关闭后示例即清空。</p>
    <div class="player"><audio id="demoAudio" controls src="${url}"></audio></div>
    <div class="actions">${btn('demoPlay','00:00','play','tiny','0')}<input class="grow" id="demoFirst" required aria-label="第一行字幕" value="敲击一次"></div>
    <div class="actions">${btn('demoPlay','00:02','play','tiny','2')}<input class="grow" id="demoSecond" required aria-label="第二行字幕" value="敲击一次"></div>`,
    '导出示例 SRT',()=>{
      const srt=`1\n00:00:00,000 --> 00:00:02,000\n${$('#demoFirst').value}\n\n2\n00:00:02,000 --> 00:00:04,000\n${$('#demoSecond').value}\n`
      const a=document.createElement('a')
      a.download='回听练习-示例.srt'
      a.href=URL.createObjectURL(new Blob([srt],{type:'text/plain;charset=utf-8'}))
      a.click()
      setTimeout(()=>URL.revokeObjectURL(a.href),60000)
    })
  modal.addEventListener('close',()=>URL.revokeObjectURL(url),{once:true})
}
handlers.demoPlay=async at=>{
  const audio=$('#demoAudio')
  audio.currentTime=Number(at)
  audio.ontimeupdate=()=>{if(audio.currentTime>=Number(at)+2)audio.pause()}
  await audio.play()
}
function wave(key){
  const offset=String(key).charCodeAt(0)
  const strokes=Array.from({length:61},(_,i)=>{
    const height=5+Math.abs(Math.sin((i+offset)/9)*Math.cos(i*.7)*(1+.2*Math.sin(i*3)))*70
    return `<path d="M${i*6} ${42-height/2}v${height}" />`
  }).join('')
  return `<svg viewBox="0 0 360 90" preserveAspectRatio="none" class="soundwave" aria-hidden="true" stroke="currentColor" stroke-width="3" stroke-linecap="round">${strokes}</svg>`
}
function artwork(item,grid) {
  return `<span class="album" style="--tone:${tone(item.series||item.id)}">${wave(item.id)}${icon(item.medium,grid?35:24)}${grid?`<span class="duration">${time(item.duration)}</span>`:''}</span>`
}
function card(item,grid){
  const state=item.track?'有逐字稿':item.tracks?'选择版本':item.stage==='待取材'?'待取材':'待转写'
  const copy=`<span class="name stack tight"><b class="truncate" title="${esc(item.title)}">${esc(item.title)}</b>
    <small class="truncate">${esc([seriesName(item.series),...item.voices].join(' · '))}</small></span>`
  const progress=Math.min(100,100*item.position/(item.duration||1))
  const badge=pill(state,item.track?'':'neutral')
  const desc=`<small>${item.medium==='audio'?'音频':'视频'} · ${item.position>=1?'已听 '+time(item.position):grid?date(item.updated)||'已导入':time(item.duration)}</small>`
  return `<button class="${grid?'card':'item'}" ${attr('open',item.id)}>
    ${artwork(item,grid)}${copy}${grid?`<span class="between">${badge}${desc}</span>
    <span class="line"><i style="width:${progress}%"></i></span>`:`<span class="hide-sm">${desc}</span>${badge}${icon('right',16)}`}</button>`
}
renderers.library=()=>{
  const series=ui.series
  const selected=series?db.items.filter(x=>x.series===series):db.items
  const items=selected.filter(x=>(ui.kind==='all'||x.medium===ui.kind||(ui.kind==='pending'&&!x.tracks)) &&
    (!ui.query||includes([x.title,seriesName(x.series),...x.voices].join(' '),ui.query)||
    db.notes.some(n=>n.episode===x.id&&includes(n.body,ui.query))))
  const grid=ui.layout==='grid'
  const title=series?seriesName(series):'资料库'
  const actions=series?btn('seriesEdit','系列设置','settings','tiny',series):btn('guide','使用指南','help','tiny')
  const amount=selected.length+' 份资料 · '+selected.filter(x=>x.tracks).length+' 份已有逐字稿'
  const intro=heading(title,selected.length?amount:'',actions)
  const note=tasks.some(active)?`<div class="notice green between">${tasks.filter(active).length} 项任务正在处理 ${linkBtn('nav','查看进度','queue')}</div>`:''
  if(!series&&!db.items.length&&!ui.query){page.innerHTML=intro+note+welcome();return}
  const hint=!series&&!ui.query&&learningGoals[cfg.tutorial]?`<section class="sheet">${tutorialPanel()}</section>`:''
  page.innerHTML=intro+note+hint+`<div class="filters">${tabs('kind',{all:'全部',audio:'音频',video:'视频',pending:'待转写'},ui.kind,'seg')}
    <div class="actions"><small>${items.length} 项</small>${tool('layout',grid?'切换为列表':'切换为网格',grid?'list':'grid') }${linkBtn('refresh','刷新')}</div></div>
    ${items.length?`<div class="${grid?'cardgrid':'stack'}">${items.map(i=>card(i,grid)).join('')}</div>`:
    selected.length||ui.query?empty('search','没有找到对应资料','换一个关键词或清除筛选再试。',btn('reset','清除筛选')):
    empty('series','给这个系列添加第一期','建议先选主持人发言清晰的一期。',btn('import','导入本期','plus','primary'))}`
}
handlers.kind=value=>{ui.kind=value;renderers.library()}
handlers.reset=()=>{ui.query='';ui.kind='all';draw()}
handlers.layout=()=>{
  ui.layout=ui.layout==='grid'?'list':'grid'
  localStorage.setItem('layout',ui.layout)
  renderers.library()
}
handlers.settings=config=>{shutdownModal();return openView('settings',{config})}
handlers.guide=()=>popup('使用指南',`<div>${goalPicker()}${lineItem('play','试用回听示例','无需安装，也不需要联网。','demo')}</div><div>
  ${lineItem('device','1　选处理方式','在设置中检查本机组件。使用本地转写时，导入的录音只在这台电脑上处理。','settings','local')}
  ${lineItem('upload','2　添加节目','导入文件或单集链接。多人节目可分辨说话人，已知字幕也可单独导入。')}
  ${lineItem('play','在 Chrome 看视频','经授权，用程序包里的 chrome 扩展录制单个标签页。保存的 WebM 从「标签页录音」导入，MP3 和 M4A 使用「本地文件」。','import','tab')}
  ${lineItem('person','3　认领发言人','在本期人物里试听片段、填写姓名。为常驻人物勾选记住声音，下一期加入同一系列后自动比对。')}
  ${lineItem('notes','4　校对与整理','点击原话跳到时间点。校对后保留旧稿，学习笔记可随逐字稿导出。')}
  ${lineItem('link','5　连接其他 AI','可选用只读 MCP 连接，或直接把导出的文档交给熟悉的工具。','settings','ai')}</div>`)
renderers.series=()=>{
  const groups=Object.entries(db.series)
  page.innerHTML=heading('节目系列','按节目管理各期内容和常驻人物。',btn('newSeries','新建系列','plus','primary'))+
    (groups.length?`<div class="cardgrid">${groups.map(([k,v])=>`<section class="card">
      <div class="split"><div class="album" style="--tone:${tone(k)}">${icon('series',28)}</div>${tool('seriesEdit','系列设置','settings',k)}</div>
      <div><h2>${esc(v.title)}</h2><p class="muted">${db.items.filter(x=>x.series===k).length} 期 · ${Object.values(db.people).filter(p=>p.series.includes(k)).length} 位常驻人物</p></div>
      <div class="between">${pill(v.cross?'跨系列仅提示':'仅本系列','neutral')}${btn('collection','打开系列','right','tiny',k)}</div></section>`).join('')}</div>`:
    empty('series','还没有节目系列','同一档节目的主持人和嘉宾可以在不同期之间复用。'))
}
handlers.newSeries=()=>popup('新建系列',
  field('节目名称','<input id="seriesTitle" maxlength="48" required autofocus placeholder="例如，城市漫游">','后续导入时，选择同一系列即可复用说话人样本。'),
  '新建',async()=>{
    const result=await api('newSeries',{title:$('#seriesTitle').value})
    await reload()
    await handlers.collection(result.series)
  })
handlers.seriesEdit=sid=>{
  const {title,cross}=db.series[sid],rev=db.rev
  popup('系列设置',field('名称',`<input id="seriesTitle" maxlength="48" value="${esc(title)}" required>`)+
    check('cross','提示其他系列的相似声音',cross)+info('默认只在本系列比对。开启后，其他系列的人物仅作为候选，需要手动核实。',true),'保存',async()=>{
    await api('series',{sid,title:$('#seriesTitle').value,cross:$('#cross').checked,rev})
    await updated('系列设置已保存')
  })
}
function personIcon(name,key){
  return `<span class="person" style="--tone:${tone(key)}">${esc(Array.from(name)[0])}</span>`
}
renderers.people=()=>{
  const people=Object.entries(db.people)
  page.innerHTML=heading('常驻人物','只保存你明确选择的声音样本。可暂停比对、撤回某一期或忘记档案。')+
    (people.length?`<div class="cardgrid">${people.map(([id,v])=>`<button class="card" ${attr('person',id)}>
      <span class="split"><span class="row">${personIcon(v.name,id)}<b class="wrap">${esc(v.name)}</b></span>
      ${pill(v.active?(v.samples.length?'可参与比对':'暂无样本'):'已暂停',v.active&&v.samples.length?'':'neutral')}</span>
      <small class="wrap">${esc(v.series.map(seriesName).join('、'))}</small>
      <span class="split"><small>${v.samples.length} 组 · ${v.samples.reduce((n,x)=>n+x.spans.length,0)} 段声音</small>${icon('right',17)}</span></button>`).join('')}</div>`:
      empty('people','还没有声音档案','打开一份已经分人的逐字稿，在本期人物里试听，然后选择记住声音。',btn('nav','前往资料库','library')))+
    `<p class="section muted">声音特征使用当前 Windows 用户加密保存在本机。暂停或撤回样本会影响之后的匹配，旧稿中的姓名仍会保留。</p>`
}
handlers.person=pid=>{
  const p=db.people[pid],rev=db.rev
  popup(p.name,`<div class="between"><span class="muted wrap">${esc(p.series.map(seriesName).join(' · '))}</span>
    ${btn('manage',p.active?'暂停比对':'恢复比对',p.active?'pause':'play','tiny',p.active?'pause':'resume')}</div>
    <h3>已授权的声音样本</h3>
    ${p.samples.map((s,i)=>`<div class="paper stack tight">
      <div class="between"><b class="wrap">${esc(itemName(s.episode))}</b>${linkBtn('manage','撤回这组',String(i))}</div>
      <small>${esc(s.sid)} · ${date(s.date)}</small>
      <div class="actions">${s.spans.map(([a,b])=>btn('listen',time(a)+' – '+time(b),'play','tiny',s.episode+','+a+','+b)).join('')}</div></div>`).join('')||info('此人还没有可用于比对的样本。')}
    <audio id="sample" controls hidden></audio>`,'',null,false,btn('manage','忘记档案','','warn tiny','forget'))
  handlers.manage=kind=>{
    const sample=p.samples[Number(kind)]
    const action=sample?'withdraw':kind
    const prompt={pause:'暂停今后的声音比对',resume:'恢复声音比对',withdraw:'撤回本期声音样本',forget:'忘记这个人物档案'}[action]
    popup(prompt,info(p.name+' · '+(sample?itemName(sample.episode)+'。':'')+
      (['withdraw','forget'].includes(action)?'所选声音特征会从当前档案移除，需重新选择样本才能恢复。':'此操作随时可以调整。')+'原始录音和历史稿件不会改变。'),
      '确认',async()=>{
        await api('manage',{pid,action,rev,uid:sample?.episode||'',sid:sample?.sid||''})
        await updated('人物档案已更新')
      })
  }
}
function noteCard(n,inDetail=false){
  return `<article class="paper">
    <div class="between"><div class="row grow"><button class="time" ${attr('gotoNote',n.id)}>${icon('play',12)}${time(n.at)}</button>
    ${inDetail?`<small>${date(n.updated)}</small>`:`<button class="truncate textbtn" ${attr('gotoNote',n.id)}>${esc(itemName(n.episode))}</button>`}</div>
    ${tool('note','编辑笔记','edit',n.id)}</div><p>${esc(n.body)}</p>
    ${!inDetail?`<small>${date(n.updated)}</small>`:''}</article>`
}
renderers.notes=()=>{
  page.innerHTML=heading('学习笔记','点击时间回听原话。')+(db.notes.length?`<div class="cardgrid">${db.notes.map(n=>noteCard(n)).join('')}</div>`:
    empty('notes','还没有笔记','打开已导入的音视频，在播放时选择记笔记。',btn('nav','前往资料库','library')))
}
handlers.gotoNote=id=>{
  const n=db.notes.find(x=>x.id===id)
  if(ui.view==='detail'&&detail.id===n.episode) return seek(n.at)
  return openView('detail',{uid:n.episode,at:n.at,pane:'notes'})
}
handlers.note=id=>{
  const prev=db.notes.find(x=>x.id===id),uid=prev?.episode||detail.id,tid=prev?prev.track:detail.track
  const at=prev?.at??$('#player').currentTime
  popup(prev?'编辑笔记':'记笔记',`<div class="row"><span class="time">${time(at)}</span><strong class="wrap">${esc(itemName(uid))}</strong></div>
    <textarea id="noteBody" rows="7" autofocus required maxlength="20000" aria-label="笔记内容" placeholder="写下你的想法…">${esc(prev?.body||'')}</textarea>`,'保存笔记',async()=>{
      await api('note',{uid,tid,at,body:$('#noteBody').value,note_id:prev?.id||'',previous:prev?.updated})
      db=await api('list')
      if(ui.view==='detail'){
        const fresh=await api('detail',{uid})
        if(fresh.track!==detail.track || fresh.series!==detail.series || fresh.title!==detail.title){
          ui.pane='notes'
          await updated('笔记已保存，已同步本期资料')
          return
        }
        detail=fresh
        ui.pane='notes'
        reader()
      }
      else renderers.notes()
      drawSide()
      say('笔记已保存')
    })
}
const jobStates={queued:'排队',running:'处理中',done:'完成',stopping:'停止中',cancelled:'已停止',failed:'需处理'}
function attemptKind(t){
  if(t.attemptKind)return t.attemptKind
  if(!t.parentTask)return ''
  // 0.7.0 recorded the parent for all three recovery dialog actions.
  if(t.title?.startsWith('另存待核草稿 · '))return 'draft'
  if(t.title?.startsWith('普通转写 · '))return 'ordinary'
  return 'resume'
}
function queueGroups(){
  // The API lists newest first. Build from older attempts so a retry of a
  // retry finds the same card, then order cards by their latest submission.
  const byId=new Map(),derived=new Map()
  for(const t of [...tasks].reverse()){
    const kind=attemptKind(t)
    const key=['draft','ordinary'].includes(kind)&&t.request&&[kind,t.parentTask,t.request].join('/')
    let group=key?derived.get(key):null
    if(['resume','retry','part'].includes(kind))group=byId.get(t.parentTask)
    // Never hide an active job's stop button or join unrelated episodes.
    if(!group || active(group[0]) || (t.episode && group[0].episode && t.episode!==group[0].episode))group=[]
    group.unshift(t)
    byId.set(t.id,group)
    if(key)derived.set(key,group)
  }
  return [...new Set(tasks.map(t=>byId.get(t.id)))]
}
function recoverySource(group){
  if(attemptKind(group[0])==='part'||!['failed','cancelled'].includes(group[0].state))return null
  // A stop while queued or a failure during validation has no plan of its own.
  return group.find(canRecover)||null
}
function taskCard(group){
  const t=group[0],original=group.at(-1),source=recoverySource(group)
  const episode=t.episode||original.episode
  const history=group.length>1?linkBtn('taskAttempts',`执行记录（${group.length}）`,t.id):''
  const kind=attemptKind(t)
  const draft=group.find(row=>row.currentPending!=null)||group.find(row=>row.draftTrack)
  const pending=draft?.currentPending??draft?.pendingCount
  const action=t.state==='running'&&({resume:'续转中',retry:'重试中',part:'单段补转中'})[kind]
  const complete=t.state==='done'&&draft
  const textOnly=['resume','part'].includes(kind)&&t.state==='done'
  const followUp=textOnly&&group.some(row=>row.recording)
    ?'本次只恢复了转写。请在「录音历史与补录」核对录后处理回执。'
    :textOnly&&group.some(row=>row.stages?.some(s=>s.name==='notes'))?'本次只恢复了转写，请另行核对录后笔记。':''
  const status=complete?(followUp?'转写完成':'已完成')+(pending?'，'+pending+' 段待核':''):
    textOnly?'转写完成':action||jobStates[t.state]||t.state
  const message=complete&&pending!==t.pendingCount
    ?(pending?'当前稿还有 '+pending+' 段待核，可回听、补转或手动校对。':'当前稿的待核段已全部处理。')
    :t.message
  return `<article class="sheet">
      <div class="between taskHead"><div class="row grow">${ill(t.state==='done'?'check':active(t)?'clock':'queue')}
      <div class="name"><h3>${esc(original.title)}</h3><small>${date(t.created)}</small> ${history}</div></div>
      <div class="actions">${linkBtn('taskInfo',taskTiming(t),t.id)}
      ${pill(t.interrupted?'已中断':status,t.state==='failed'?'fail':active(t)||complete&&pending?'wait':t.state==='done'?'':'neutral')}</div></div>
      ${followUp?info(followUp):''}
      ${t.learnedCount&&t.state==='done'?info('本机学习库已自动填录 '+t.learnedCount+' 段，在稿件中可核对来源。'):''}
      ${group.some(row=>row.logIssue)?`<div class="alert">日志未完整保存，请检查磁盘与权限。${linkBtn('retryLogs','重试补记')}</div>`:''}
      ${t.archiveDue&&t===tasks[0]?info('诊断日志已达到 5 卷，请按需归档。',true):''}
      ${t.lanes?.length?progressLanes(t):t.state==='running'?'<div class="bars"></div>':''}
      <div class="between"><p class="muted wrap">${esc((message||'').replace(/分出 (\d+) 人/g,'得到 $1 个声音分组，人数待核'))}</p>
      <div class="actions">${['queued','running'].includes(t.state)?btn('cancel','停止','stop','tiny',t.id):''}
      ${source?btn('recovery','查看恢复计划','queue','tiny',source.id):''}
      ${pending&&!active(t)?btn('pendingTask','查看待核段','queue','tiny',draft.id):''}
      ${episode?btn('open','打开资料','right','tiny pale',episode):!active(t)?btn('settings','查看配置','settings','tiny','local'):''}</div></div>
    </article>`
}
renderers.queue=()=>{
  const back=learningGoals[cfg.tutorial]?btn('nav','继续引导','library','tiny pale','library'):''
  page.innerHTML=heading('处理任务','按任务排队，同一任务内多路并行。进度从慢到快排列，悬停或轻触可看详情。',`<div class="actions">${back}${btn('refresh','刷新','','tiny')}</div>`)+
    (tasks.length?`<div class="stack">${queueGroups().map(taskCard).join('')}</div>`:empty('queue','暂无处理任务','导入的内容和安装进度会显示在这里。',btn('import','导入','plus','primary')))
}
handlers.cancel=async task=>{await api('cancel',{task});await poll()}
handlers.pendingTask=async id=>{
  const t=tasks.find(row=>row.id===id)
  if(!t)return say('任务记录已变化，请刷新。')
  await openView('detail',{uid:t.episode})
  if(ui.view!=='detail'||detail.id!==t.episode)return
  if(detail.track===t.pendingTrack||detail.track===t.draftTrack)return handlers.pendingParts()
  if(t.pendingTrack)return say('当前稿件已切换，请核对所选版本。')
  const {id:uid,rev}=detail
  popup('切换到待核稿',info('这次转写另存了一份待核稿。切换后可处理该稿的待核段，当前稿仍保留在版本列表中。'),
    '切换并查看',async()=>{
      await api('switch',{uid,tid:t.draftTrack,rev})
      await updated()
      handlers.pendingParts()
    })
}
