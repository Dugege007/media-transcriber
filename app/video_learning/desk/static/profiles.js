'use strict'
function groupLabel(g){
  return [g.label,g.count+' 组',g.notice,g.diarization.slice(0,6)].filter(Boolean).join(' · ')
}
function selectedGroups(){
  const items=(detail.groupings||[]).filter(g=>!g.error)
  return items.find(g=>g.active)||items.find(g=>g.speakerRange)||items[0]
}
function groupingSummary(g){
  return `<div class="stack tight wrap">
    <small>${esc(g.label)}${g.active?' · 当前稿':''}</small>
    <strong>${g.count} 个声音分组 · ${g.segments} 段发言</strong>
    <small>${g.active?'手动确认 '+g.confirmed+' 人':'本版未关联当前稿'} · ${g.shortCount} 组累计不足 20 秒</small>
    ${g.notice?info(g.notice+'。短发言也可能来自嘉宾。'):''}</div>`
}
function groupPanel(){
  const g=selectedGroups()
  if(!g)return detail.groupings?.length?info('分段无法核验，请检查原始文件。'):''
  return `<div class="paper stack tight">${groupingSummary(g)}
    <div class="actions">${btn('groups','分组与试听','sound','tiny pale',g.diarization)}
    ${g.active&&g.count>1?linkBtn('mergePreview','合并编号'):''}
    ${cfg.ready.speakers?linkBtn('local','调整人数'):''}
    ${undoGroupLink(g)}</div></div>`
}
function undoGroupLink(g){
  const current=detail.versions.find(v=>v.track===detail.track)
  return g.active&&current?.engine==='本期编号合并'&&current.parent?linkBtn('switch','撤销合并，切回原稿',current.parent):''
}
function groupSamples(g,sid){
  const samples=g.clips[sid]||[],anchor=g.anchors[sid]
  const play=(times,title)=>btn('listen',title,'play','tiny',[detail.id,...times].join(','))
  return `<div class="actions">${samples.length?samples.map(ab=>play(ab,time(ab[0]))).join(''):
    '<small>清晰独白不足，仅供核对</small>'+(anchor?play(anchor,'回听附近'):'')}</div>`
}
handlers.groups=version=>{
  const items=detail.groupings.filter(g=>!g.error)
  const g=items.find(x=>x.diarization===version)||selectedGroups()
  popup('声音分组与试听',`${field('分人版本',`<select id="groupVersion">${items.map(x=>option(x.diarization,groupLabel(x),g.diarization)).join('')}</select>`)}
    ${groupingSummary(g)}
    <div class="between"><small>编号仅在此版有效。试听不会登记声音。</small>
      ${linkBtn('briefSpeech','核对短发言',g.diarization)}</div>
    <audio id="sample" hidden controls></audio>
    ${Object.keys(g.seconds).sort().map(sid=>`<div class="paper stack tight">
      <div class="between"><strong class="wrap">${esc(g.active?who(sid):sid)}</strong>
        <small>${g.turnCounts[sid]} 段 · ${elapsed(g.seconds[sid])}</small></div>
      ${groupSamples(g,sid)}</div>`).join('')}
    ${items.length!==detail.groupings.length?info('有分段无法核验，已停用相应版本。'):''}`)
  $('#groupVersion').onchange=e=>handlers.groups(e.target.value)
}
handlers.briefSpeech=async version=>{
  const g=detail.groupings.find(x=>x.diarization===version),uid=detail.id
  say('正在本机查找短发言…')
  const allClips=await api('briefSpeech',{uid,version})
  if(!modal.open||detail?.id!==uid||$('#groupVersion')?.value!==version)return
  const ids=[...new Set(allClips.map(x=>x.sid))].sort()
  popup('核对短发言',`<div class="between"><b>${allClips.length} 处可回听</b>
    ${linkBtn('groups','返回分组',version)}</div>
    <small>列出 6 秒以内的发言，以及长段中由停顿隔开的短句。短句可能来自临时嘉宾，也可能是同一人换气。试听含前后各 1 秒。</small>
    <div class="between">
      <select id="briefFilter" aria-label="筛选分组">${option('','全部分组')}${ids.map(id=>option(id,id)).join('')}</select>
      ${check('pauseOnly','只看组内停顿')}</div>
    <audio id="sample" hidden controls></audio>
    <div id="shortList" class="stack tight"></div><div class="between" id="shortPages"></div>`)
  function drawPage(offset){
    const pageSize=30
    const sid=$('#briefFilter').value,pauses=$('#pauseOnly').checked
    const clips=allClips.filter(x=>(!sid||x.sid===sid)&&(!pauses||x.kind==='pause'))
    $('#sample').pause()
    $('#shortList').innerHTML=clips.slice(offset,offset+pageSize).map(x=>{
      const id=[uid,Math.max(0,x.start-1),Math.min(detail.duration,x.end+1)].join(',')
      const rows=g.active?detail.rows.filter(r=>r.start<x.end&&r.end>x.start):[]
      return `<div class="paper stack tight"><div class="between">
        <b>${esc(x.sid)} · ${x.kind==='pause'?'组内停顿':'短发言'}</b>
        ${btn('listen',time(x.start)+' – '+time(x.end),'play','tiny',id)}</div>
        <div class="actions">${rows.map(r=>linkBtn('correct','校对第 '+r.line+' 行',r.line)).join('')}</div></div>`
    }).join('')||info('没有找到符合条件的短发言。仍可在分组中试听各段。',true)
    $('#shortPages').innerHTML=(offset?'<button type="button" class="textbtn" id="briefPrev">上一页</button>':'')+
      (offset+pageSize<clips.length?'<button type="button" class="textbtn" id="briefNext">下一页</button>':'')
    if($('#briefPrev'))$('#briefPrev').onclick=()=>drawPage(offset-pageSize)
    if($('#briefNext'))$('#briefNext').onclick=()=>drawPage(offset+pageSize)
    modal.scrollTop=0
  }
  $('#briefFilter').onchange=$('#pauseOnly').onchange=()=>drawPage(0)
  drawPage(0)
}
handlers.mergePreview=()=>{
  const g=selectedGroups(),ids=Object.keys(g.seconds).sort()
  if(!g.active||ids.length<2)throw new Error('请先选择已分人的逐字稿')
  const base={...baseFields(),version:g.diarization}
  const label=sid=>detail.labels[sid]?sid+' · '+who(sid):sid
  const picker=(id,n)=>`<select id="${id}">${ids.map(s=>option(s,label(s),ids[n])).join('')}</select>`
  popup('合并本期编号',`<small>分别试听两个编号，确认属于同一人后再合并。</small>
    <audio id="sample" hidden controls></audio>
    ${field('将这个编号',picker('mergeFrom',0))}<div id="firstClips"></div>
    ${field('并入这个编号',picker('mergeTo',1))}<div id="secondClips"></div>`,'预览合并',async()=>{
      const source=$('#mergeFrom').value,target=$('#mergeTo').value
      const inputs={...base,source,target}
      const p=await api('previewMerge',inputs)
      popup('确认合并',`<h3 class="wrap">${esc(label(source))} → ${esc(label(target))}</h3>
        <div class="paper stack tight"><strong>${p.before} 组变为 ${p.after} 组 · 影响 ${p.affected} 行</strong>
          <div>${p.pending} 行仍需核对 · ${p.overlaps} 处发言重叠</div>
          <div>${p.confirmed?'保留本期姓名「'+esc(p.confirmed)+'」':'合并后暂未命名'}${p.automatic?' · 撤回 '+p.automatic+' 项自动标注':''}</div></div>
        ${p.examples.slice(0,3).map(i=>`<small class="wrap">第 ${i} 行　${esc(detail.rows[i-1].text.slice(0,55))}</small>`).join('')}
        ${info('另存新的分段和文字版本，原话与时间不变。不会更新常驻人物档案。切回原稿即可撤销。',true)}
        ${check('confirmGroup','我已试听，确认这两个编号属于同一人',false)}`,'合并并另存',async()=>{
          if(!$('#confirmGroup').checked)throw new Error('请试听并确认两个编号属于同一人')
          await api('mergeGroups',{...inputs,signature:p.signature,confirm:true})
          ui.speaker=''
          await updated('已另存分人版本，可在本期人物中撤销')
        })
      return false
    })
  const refresh=()=>{
    $('#sample').pause()
    $('#sample').hidden=true
    $('#firstClips').innerHTML=groupSamples(g,$('#mergeFrom').value)
    $('#secondClips').innerHTML=groupSamples(g,$('#mergeTo').value)
  }
  $('#mergeFrom').onchange=$('#mergeTo').onchange=refresh
  refresh()
}
function voicesView(){
  const d=detail
  const can=d.has_audio&&cfg.ready.speakers
  if(!d.people.length&&d.groupings?.length)return `<h2>本期声音</h2>${groupPanel()}`
  if(!d.people.length)return `<h2>本期人物</h2>
    <p class="muted">${!d.has_audio?'这份材料没有音轨。':can?'本地处理时开启分辨说话人。已有字幕可以沿用文字，只做分人。':'可选装分人组件，区分访谈嘉宾和不同主持人。'}</p>
    ${!d.has_audio?'':can?btn('local','设置分人','people','tiny'):btn('settings','查看组件','settings','tiny','local')}`
  const known=d.people.filter(s=>d.labels[s]&&!d.labels[s].automatic).length
  return `<div class="between"><h2>本期人物</h2>
    ${can&&d.series?btn('match','重新比对','sound','tiny'):!d.series?linkBtn('editItem','选择系列'):''}</div>
    ${groupPanel()}
    <small>稿中共 ${d.people.length} 个编号，已手动确认 ${known} 位。点击编号试听、标名字或记住声音。</small>
    <div class="stack tight">${d.people.map(sid=>{
      const label=d.labels[sid],m=d.matches[sid],p=db.people[m?.person],clips=d.clips[sid]||[]
      const desc=label?[sid,label.role].filter(Boolean).join(' · '):p?'可能是 '+p.name:clips.length?clips.length+' 段可试听':'暂无独立长片段'
      const status=label?label.automatic?pill('自动 · 待核','wait'):pill('已确认'):
        p?pill('需核对','wait'):pill('待命名','neutral')
      return `<button class="voice" ${attr('label',sid)}>
        ${label?personIcon(label.name,label.person||sid):`<span class="person" style="--tone:${tone(sid)}">${icon('person',18)}</span>`}
        <span class="name"><strong class="role">${esc(who(sid))}</strong><small class="wrap">${esc(desc)}</small></span>
        ${status}${icon('right',15)}</button>`
    }).join('')}</div>`
}
handlers.match=async(id,b)=>{
  const text=b.innerHTML
  b.disabled=true;b.textContent='正在比对…'
  try{
    const result=await api('match',baseFields())
    const n=Object.values(result.matches).filter(m=>m.status==='auto').length
    await updated('本次自动匹配 '+n+' 位。请回听核对。')
  } finally {b.disabled=false;b.innerHTML=text}
}
handlers.listen=async(id,b)=>{
  const [uid,a,end]=id.split(',')
  const sample=$('#sample')
  $('#player')?.pause()
  if(!sample.paused&&sample.dataset.clip===id){sample.pause();return}
  // pause events are queued. Restore the old button before binding the next clip.
  sample.restoreCaption?.()
  sample.pause()
  const src=fileUrl(uid,'voice')
  if(sample.getAttribute('src')!==src)sample.src=src
  sample.dataset.clip=id
  sample.hidden=false
  sample.currentTime=+a
  sample.ontimeupdate=()=>{if(sample.currentTime>=Number(end))sample.pause()}
  const caption=b.innerHTML
  sample.restoreCaption=()=>{b.innerHTML=caption}
  sample.onpause=()=>{if(sample.paused)sample.restoreCaption()}
  sample.onplaying=()=>{if(!sample.paused)b.innerHTML=icon('pause',15)+' 暂停'}
  try{await sample.play()}
  catch{
    if(!sample.isConnected||sample.dataset.clip!==id||!modal.open)return
    b.innerHTML=caption
    throw new Error('无法读取本机音轨。请先进行一次本地处理。')
  }
}
handlers.label=sid=>{
  const d=detail,base=baseFields(),label=d.labels[sid],m=d.matches[sid]
  const clips=d.clips[sid]||[],series=db.series[d.series]
  const records=series?Object.entries(db.people).filter(([,p])=>p.active&&(p.series.includes(d.series)||series.cross)):[]
  const existing=records.find(([k])=>k===label?.person)?.[0]||''
  const enrolled=Object.entries(db.people).filter(([,p])=>p.samples.some(x=>x.episode===d.id&&x.sid===sid))
  const rememberOK=!!(series&&d.has_audio&&clips.length&&cfg.ready.speakers&&cfg.platform.startsWith('Windows'))
  const previewClips=clips.length?clips:d.rows.filter(r=>r.speaker_id===sid).slice(0,3).map(r=>[r.start,Math.min(r.end,r.start+9)])
  $('#player').pause()
  popup('核对说话人 · '+sid,`
    ${m?.person&&db.people[m.person]?info((m.cross?'其他系列候选':'本系列匹配')+' · '+db.people[m.person].name+'。相似度 '+m.score+'，并非准确率，请先回听。',m.status==='auto'):''}
    ${label?.basis?`<small class="wrap">上次依据 · ${esc(label.basis)}</small>`:''}
    ${d.has_audio?`<div class="stack tight"><h3>试听发言</h3>
    ${previewClips.map(([a,b],i)=>`<div class="split">${btn('listen',time(a)+' – '+time(b),'play','tiny',d.id+','+a+','+b)}
      ${rememberOK?`<label class="check caps sampleChoice" hidden><input type="checkbox" name="clip" value="${i}"> 用作样本</label>`:''}</div>`).join('')||'<small>未找到可单独试听的片段，可回到逐字稿逐行回听。</small>'}
      <audio id="sample" controls hidden></audio></div>`:''}
    ${records.length?field('关联常驻人物',`<select id="member">${option('','手动输入姓名',existing)}${records.map(([id,p])=>option(id,p.name+(p.series.includes(d.series)?'':' · 其他系列'),existing)).join('')}</select>`):''}
    <div class="fieldgrid">
      ${field('姓名或称呼',`<input id="personName" value="${esc(label?who(sid):'')}" maxlength="48" placeholder="例如，小雨" required>`)}
      ${field('本期身份（可选）',`<input id="role" maxlength="48" placeholder="主持人 / 嘉宾" value="${esc(label?.role||'')}">`)}
    </div>
    ${field('确认依据','<input id="basis" maxlength="320" required placeholder="例如，开场自我介绍或回听确认">')}
    ${rememberOK?`<div class="paper stack tight">${check('remember','记住声音，供以后各期比对')}
      <small>只选本人清晰独白。勾选即确认你有权保存这些样本。特征由当前 Windows 用户加密保存在本机，同系列后续分人时可自动匹配。</small>
      <small id="sampleHelp" class="lt" hidden>请到上方选择至少一段已试听的样本。</small></div>`:
      info(!series?'当前仅标记本期。先为本期选择系列，即可配置长期样本。':!clips.length?'清晰独白不足，本次仅支持标注本期。':'在 Windows 上准备好本机分人组件后可保存声音样本。',true)}
    ${enrolled.length?info('本期已给 '+enrolled.map(([,p])=>p.name).join('、')+' 提供声音样本。改绑或清除标注会撤回这组样本，再次勾选记住声音会替换本组。'):''}
    `,'确认标注',async()=>{
      const remember=!!$('#remember')?.checked
      const indices=remember?all('[name=clip]:checked').map(c=>+c.value):[]
      if(remember&&!indices.length)throw new Error('请勾选至少一个清晰的发言片段')
      await api('label',{...base,sid,title:$('#personName').value,role:$('#role').value,
        person:$('#member')?.value||'',remember,indices,basis:$('#basis').value})
      await updated(remember?'已保存姓名和声音样本':'已确认本期标注')
    },false,label?btn('unlabel','清除标注','','tiny warn',sid):'')
  if($('#member')){
    const sync=()=>{
      const id=$('#member').value
      const input=$('#personName')
      input.readOnly=!!id
      if(id)input.value=db.people[id].name
    }
    $('#member').onchange=sync
    sync()
  }
  all('[name=clip]').forEach(c=>c.onchange=()=>{
    $('#sampleHelp').hidden=!!$('[name=clip]:checked')
  })
  if($('#remember'))$('#remember').onchange=e=>{
    all('.sampleChoice,#sampleHelp').forEach(x=>x.hidden=!e.target.checked)
    if(e.target.checked)modal.querySelector('.sampleChoice')?.scrollIntoView({block:'center'})
  }
}
handlers.unlabel=sid=>{
  const base=baseFields()
  popup('清除 '+sid+' 的标注',info('当前版本会解除此人的关联并撤回本期对应样本。旧稿保留。')+
    field('变更依据','<input id="basis" required maxlength="320" placeholder="例如，回听发现误认">'),'确认清除',async()=>{
      await api('label',{...base,sid,clear:true,basis:$('#basis').value})
      await updated('已清除当前标注')
    })
}
