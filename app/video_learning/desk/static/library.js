'use strict'
function lineItem(g,title,note,op,id='',end='') {
  const tag=op?'button':'div'
  return `<${tag} class="optline" ${op?attr(op,id)+' type="button"':''}>${ill(g)}
    <span class="grow"><strong>${esc(title)}</strong><small>${esc(note)}</small></span>${end|| (op?icon('right',16):'')}</${tag}>`
}
function modelStatus(){
  if(cfg.local) return `<div class="between"><h2>本机环境</h2>${pill('可以开始')}</div>
    ${lineItem('mic','转写服务',cfg.cloud.options[0]?.name||'Whisper · '+cfg.model,'settings','cloud',pill('默认'))}
    ${lineItem('people','多说话人','分辨发言人和匹配常驻人物','settings','local',cfg.ready.speakers?pill('就绪'):pill('可选','neutral'))}
    ${lineItem('link','链接下载','哔哩哔哩、YouTube','settings','local',cfg.ready.downloader?pill('就绪'):pill('可选','neutral'))}`
  return `<div class="between"><h2>设置转写方式</h2>${pill('首次配置','wait')}</div>
    ${lineItem('device','在这台电脑上转写','检测缺少的组件，自选轻量或标准模型','settings','local')}
    ${lineItem('globe','设置转写服务','添加豆包、百炼、OpenAI 等服务或选择本机模型','settings','cloud')}
    ${lineItem('lock','仅整理已有字幕','安装音视频组件后，即可导入文件和字幕','settings','local')}`
}
function welcome() {
  return `<div class="hero">${coast()}<span class="eyebrow">${icon('sound',19)} 本机资料库</span>
    <h2>从一段声音开始</h2><p>把播客、访谈和视频整理成可回听的逐字稿。<br class="hide-sm">标记发言人，在原话旁留下你的想法。</p>
    <div class="actions">${btn('import','导入文件','upload') }${btn('import','粘贴链接','link','ghost','url')}</div></div>
    <div class="startgrid"><section class="panel"><h2>第一次使用</h2>
    ${lineItem('folder','添加一份音视频','直接拖放文件，或粘贴有权下载的单集链接。','import')}
    ${lineItem('series','整理系列节目','为同一档节目建一个系列，后续各期可复用主持人样本。','newSeries')}
    ${lineItem('notes','边听边做笔记','点击原话回听，记下时间点，再导出为 Markdown。','guide')}</section>
    <section class="panel">${modelStatus()}</section></div>`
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
  const actions=series?btn('seriesEdit','系列设置','settings','tiny',series):''
  const amount=selected.length+' 份资料 · '+selected.filter(x=>x.tracks).length+' 份已有逐字稿'
  const intro=heading(title,selected.length?amount:'',actions)
  const note=tasks.some(active)?`<div class="notice green between">${tasks.filter(active).length} 项任务正在处理 ${linkBtn('nav','查看进度','queue')}</div>`:''
  if(!series&&!db.items.length&&!ui.query){page.innerHTML=intro+note+welcome();return}
  page.innerHTML=intro+note+`<div class="filters">${tabs('kind',{all:'全部',audio:'音频',video:'视频',pending:'待转写'},ui.kind,'seg')}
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
handlers.guide=()=>popup('如何学习一期节目',`<div>
  ${lineItem('device','1　选处理方式','在设置中检查本机组件。使用本地转写时，导入的录音只在这台电脑上处理。','settings','local')}
  ${lineItem('upload','2　添加节目','导入文件或单集链接。多人节目勾选分辨说话人，人数已知时可指定。已知字幕也可单独导入。')}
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
renderers.queue=()=>{
  page.innerHTML=heading('处理任务','按任务排队，同一任务内多路并行。进度从慢到快排列，悬停或轻触可看详情。',btn('refresh','刷新','','tiny'))+
    (tasks.length?`<div class="stack">${tasks.map(t=>`<article class="sheet">
      <div class="between"><div class="row grow">${ill(t.state==='done'?'check':active(t)?'clock':'queue')}
      <div class="name"><h3>${esc(t.title)}</h3><small>${date(t.created)}</small></div></div>
      ${pill(jobStates[t.state]||t.state,t.state==='failed'?'fail':active(t)?'wait':t.state==='done'?'':'neutral')}</div>
      ${t.lanes?.length?progressLanes(t):t.state==='running'?'<div class="bars"></div>':''}
      <div class="between"><p class="muted wrap">${esc(t.message)}</p>
      <div class="actions">${['queued','running'].includes(t.state)?btn('cancel','停止','stop','tiny',t.id):''}
      ${t.episode?btn('open','打开资料','right','tiny pale',t.episode):!active(t)?btn('settings','查看配置','settings','tiny','local'):''}</div></div>
    </article>`).join('')}</div>`:empty('queue','暂无处理任务','导入的内容和安装进度会显示在这里。',btn('import','导入','plus','primary')))
}
handlers.cancel=async task=>{await api('cancel',{task});await poll()}
