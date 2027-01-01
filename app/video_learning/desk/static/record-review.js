'use strict'
// A preview is bound to a manifest revision. A confirmed edit always creates a new WAV.
const recordReview=(()=>{
  const {current,requestId,clock,format,audio,show}=smartRecording
  let draft=null, pending=null
  const seconds=frames=>+(frames/48000).toFixed(7)
  const run=id=>current().runs.find(r=>r.id===id)
  const version=id=>current().versions.find(v=>v.id===id)
  const number=id=>current().runs.findIndex(r=>r.id===id)+1
  async function review(op,data={}) {
    const d=current()
    if(pending)throw Error('请等待当前操作结束。')
    const request=requestId()
    const args={record:d.id,revision:d.revision,request,op,...data}
    pending=args
    const body=$('#recDialog')
    const status=document.createElement('div')
    status.className='notice'
    status.setAttribute('role','status')
    status.innerHTML=(op==='compose'?'正在核验并写入新版本…':op==='preview'?'正在本机比对原声音频…':'正在保存…')+
      (['compose','preview'].includes(op)?linkBtn('smCancel','取消'):'')
    body?.prepend(status)
    status.scrollIntoView({block:'nearest'})
    try{
      const result=await api('recordReview',args)
      if(!body?.isConnected||current()!==d)return null
      return result
    }finally{
      pending=null
      status.remove()
    }
  }
  handlers.smCancel=async()=>{
    if(!pending)return
    const {record,request}=pending
    await api('cancelRecordingReview',{record,request})
  }
  handlers.smBack=()=>smartRecording.detail(current().id)
  handlers.smPlace=id=>{
    const d=current(),r=run(id)
    popup('校准片段 '+number(id),`<div id="recDialog" class="stack">
      <small>回听这一段的开头，填写第一帧对应的节目位置。修改会保留原定位和已生成的版本。</small>
      ${audio(d.id,r.parts[0].id,'片段开头')}
      ${smartRecording.anchorFields(r.position,d.duration,r.rate??1)}
      <label class="recToggle"><input id="smPlaceOK" type="checkbox" required>已核对节目、起点和倍速</label></div>`,
      '保存位置',async()=>{
        const result=await review('place',{run:id,...smartRecording.readAnchor(),confirmed:$('#smPlaceOK').checked})
        if(result)show(result)
        return false
      },false,btn('smBack','返回'))
  }
  handlers.smExclude=async id=>{
    const result=await review('exclude',{run:id,excluded:!run(id).excluded})
    if(result)show(result)
  }
  handlers.smSelect=async id=>{
    const result=await review('select',{version:id||null})
    if(result)show(result)
  }
  function versions(d) {
    if(!d.versions.length)return ''
    const v=d.versions.find(x=>x.id===d.current)
    return `<section class="smBox stack tight">
      <div class="between"><b>录音版本</b>
        <select id="smVersion" aria-label="切换录音版本">${option('','原始分段',d.current)}
        ${d.versions.map((x,i)=>option(x.id,'版本 '+(i+1)+' · '+(x.scope==='whole'?'整期':'片段')+' · '+clock(x.frames/48),d.current)).join('')}</select>
      </div>
      ${v?`<div class="smPlayer">${audio(d.id,v.id,'回听当前版本')}</div>
        <small class="wrap">录音/智能录音/${esc(d.id)}/${esc(v.label)}-${esc(v.id)}.wav</small>
        <div class="row">${v.seams.map((s,i)=>btn('smSeam','试听接缝 '+(i+1),'','tiny',i)).join('')}
        ${btn('smSelect','撤回到原片段','','tiny')}</div>
        <div id="smDelivery"></div>`:'<small>已回到原始分段，之前的版本仍可切换。</small>'}
    </section>`
  }
  function bind() {
    if($('#smVersion'))$('#smVersion').onchange=e=>handlers.smSelect(e.target.value).catch(fail)
    const panel=$('#smDelivery')
    if(!panel)return
    const d=current()
    const names={save:'仅保存 WAV',only:'导入资料库',local:'导入并本地转写',notes:'本地转写、校对与摘要'}
    const modes={save:names.save}
    if(cfg.ready.ffmpeg)modes.only=names.only
    if(cfg.local)Object.assign(modes,{local:names.local,notes:names.notes})
    const rows=Object.values(d.receipts).filter(r=>r.version===d.current||!r.version)
    panel.innerHTML=`<div class="stack tight">
      <div class="between"><b>确认录后处理</b>${linkBtn('smBack','刷新回执')}</div>
      ${rows.map(r=>`<div class="smReceipt"><b>${esc(names[r.mode]||'待核对')}</b>
        · ${esc(r.message)}${r.task?`<small>用时 ${used(r)} · 任务 ${esc(r.task)}${r.track?' · 文字版本 '+esc(r.track):''}</small>`:''}
        ${['failed','cancelled'].includes(r.state)?btn('smRetry','重试此步骤','','tiny',r.key):''}</div>`).join('')}
      ${rows.some(r=>r.task)?linkBtn('recQueue','查看处理任务'):''}
      <div class="between"><select id="smMode" aria-label="录后处理方式">${choices(modes,d.options.mode)}</select>
      ${btn('smDeliver','确认处理','','primary')}</div>
      <small>仅处理当前版本。已有文字和笔记会保留，同样的选项不会重复提交。</small>
    </div>`
  }
  async function deliver(prior=null) {
    const d=current(),mode=prior?.mode||$('#smMode').value
    const options={mode,model:d.options.model||cfg.model||'',series:d.options.series||'',lang:d.options.lang||'auto'}
    const result=await api('recordDeliver',{record:d.id,revision:d.revision,version:d.current,
      options,confirmed:true,retry:prior?.request||null})
    if(result.task)schedule(100)
    if(current()!==d||!$('#smDelivery'))return
    d.receipts[result.key]=result
    bind()
    $('#smMode').value=mode
    say(result.reused?'此版本已有处理记录，请核对回执。':result.message)
  }
  handlers.smDeliver=()=>deliver()
  handlers.smRetry=key=>deliver(current().receipts[key])
  function playAt(node,start,end) {
    for(const prior of modal.querySelectorAll('audio'))prior.pause()
    node.onerror=()=>fail(Error('音频不可用，请核对原始文件。'))
    node.ontimeupdate=()=>{if(node.currentTime>=end){node.pause();node.ontimeupdate=null}}
    const begin=()=>{
      node.currentTime=Math.max(0,start)
      node.play().catch(()=>{})
    }
    if(node.readyState>=1)begin()
    else{node.onloadedmetadata=begin;node.load()}
  }
  handlers.smSeam=i=>{
    const s=version(current().current).seams[Number(i)]
    const at=seconds(s.output)
    playAt($('.smPlayer audio'),at-5,at+5)
  }
  function fields(s,i) {
    const a=run(s.left),b=run(s.right)
    return `<article class="smBox stack tight" data-seam="${i}">
      <div class="between"><b>片段 ${number(a.id)} → ${number(b.id)}</b>
        ${pill(s.automatic?'唯一匹配':s.manual?'人工定点':'待核对',s.automatic?'green':'neutral')}</div>
      <small>${esc(s.reason)}${s.automatic?' · 去重 '+seconds(s.frames)+' 秒 · '+s.windows+' 个窗口 · 最低相关度 '+s.score.toFixed(4):''}</small>
      ${!s.automatic&&s.candidates?.length?`<small>候选交叠 ${s.candidates.map(v=>seconds(v.frames)+' 秒').join('、')}</small>`:''}
      <div class="row">${btn('smBefore','听前 5 秒','','tiny',i)}${btn('smAfter','听后 5 秒','','tiny',i)}</div>
      <div class="smAudition"></div>
      <details ${s.automatic?'':'open'}><summary>手动指定接缝</summary>
        <div class="fieldgrid">
          ${field('左段保留至（秒）',`<input class="smLeft" type="number" min="0" max="${seconds(a.frames)}" step="any" value="${seconds(s.leftEnd)}">`)}
          ${field('右段从这里开始（秒）',`<input class="smRight" type="number" min="0" max="${seconds(b.frames)}" step="any" value="${seconds(s.rightStart)}">`)}
        </div>
        ${btn('smCut','应用定点并复核','','tiny',i)}
      </details></article>`
  }
  function render() {
    const {plan,selected}=draft
    const whole=plan.whole&&!selected
    const message=plan.ready?
      '预计保留 '+seconds(plan.frames).toFixed(3)+' 秒。'+(whole?'请核对节目开头和末尾。':'仅作为片段保存，未确认整期覆盖。'):
      '仍有接缝无法核对。可返回补录、排除有误的片段，或回听后手动定点。'
    popup('比对与接缝',`<div id="recDialog" class="stack">
      ${info(message,plan.ready)}
      ${plan.ready?'':`<small>${smartRecording.volumeTip}</small>`}
      ${plan.seams.map(fields).join('')}
      ${plan.ready?`<div class="stack tight">
        ${field('生成范围',`<select id="smScope">${whole?option('whole','已核对整期'):''}${option('excerpt','仅保留所选片段')}</select>`)}
        <label class="recToggle"><input type="checkbox" id="smConfirm" required>已核对为同一期，保留范围和接缝正确</label>
        <small>会生成独立 WAV，原始录音与旧版本均可取回。录后处理将在确认版本后进行。</small>
        ${btn('smCompose','生成新版本','','primary')}</div>`:''}
      <div class="row">${btn('smReset','重新比对','','tiny')}${btn('smBack','保留分段并返回','','tiny')}</div>
    </div>`,'',null,true)
  }
  async function preview(selected=null,cuts={}) {
    const plan=await review('preview',{selected,cuts})
    if(plan){draft={selected,cuts,plan};render()}
  }
  handlers.smPreview=()=>preview()
  handlers.smSingle=id=>preview([id])
  handlers.smReset=()=>preview(draft.selected)
  handlers.smCompose=async()=>{
    if(!$('#smConfirm').checked)throw Error('请先确认节目、范围和接缝。')
    const result=await review('compose',{selected:draft.selected,cuts:draft.cuts,proof:draft.plan.proof,
      scope:$('#smScope').value,confirmed:true})
    if(result)show(result)
  }
  function points(i) {
    const el=$('[data-seam="'+i+'"]')
    return {leftEnd:Math.round(el.querySelector('.smLeft').valueAsNumber*48000),
            rightStart:Math.round(el.querySelector('.smRight').valueAsNumber*48000)}
  }
  handlers.smCut=i=>preview(draft.selected,{...draft.cuts,[draft.plan.seams[i].right]:points(i)})
  function audition(i,before) {
    const s=draft.plan.seams[i]
    const r=run(before?s.left:s.right)
    const cut=before?points(i).leftEnd:points(i).rightStart
    if(!Number.isInteger(cut)||cut<0||cut>r.frames)throw Error('请先核对剪接位置。')
    const first=before?Math.max(0,cut-5*48000):cut
    const last=before?cut:Math.min(r.frames,cut+5*48000)
    const el=$('[data-seam="'+i+'"] .smAudition')
    let pos=0
    const clips=[]
    for(const part of r.parts){
      const a=Math.max(first-pos,0),b=Math.min(last-pos,part.frames)
      if(b>a)clips.push({id:part.id,a:seconds(a),b:seconds(b)})
      pos+=part.frames
    }
    const next=()=>{
      const clip=clips.shift()
      if(!clip||!el.isConnected)return
      el.innerHTML=audio(current().id,clip.id,'接缝试听')
      const player=el.querySelector('audio')
      if(clips.length)player.onended=next
      playAt(player,clip.a,clips.length?Infinity:clip.b)
    }
    next()
  }
  handlers.smBefore=i=>audition(i,true)
  handlers.smAfter=i=>audition(i,false)
  return {versions,bind}
})()
