'use strict'
const cfgRef = c=>({id:c.id,revision:c.revision})
const speechLabel = c=>c.provider==='local'?'本机运行':cfg.cloud.services[c.provider]?.label||'在线服务'
const configById = id=>[...cfg.cloud.options,...cfg.cloud.profiles].find(r=>r.id===id)
const speechMark = c=>c.provider==='local'?'W':({doubao:'豆',bailian:'千',openai:'O',review:'AI'})[c.provider]||'云'
function serviceTile(c, select=false){
  const isDefault=cfg.cloud.default===c.id,local=c.provider==='local',isReview=c.provider==='review'
  const tag=select?'label':'article'
  return `<${tag} class="speechRow ${select?'selectable':''}">
    ${select?`<input type="checkbox" name="asr" value="${esc(c.id)}" ${isDefault?'checked':''}>`:''}
    <span class="serviceMark ${esc(c.provider)}">${esc(speechMark(c))}</span>
    <div class="grow wrap"><div class="actions"><b>${esc(c.name)}</b>${isDefault?pill('默认'):''}${c.provider==='doubao'?pill('推荐','neutral'):''}</div>
      <small>${esc(speechLabel(c))} · ${esc(c.model)}</small>
      ${local?'':`<small class="destination">${esc(new URL(c.endpoint).host)}</small>`}</div>
    ${select?'':`<div class="actions">
      ${!isDefault&&!isReview?btn('chooseDefault','设为默认','','tiny',c.id):''}
      ${local?btn('settings','管理组件','device','tiny','local'):
        btn('testServer','测试连接','','tiny',c.id)+btn('editServer','编辑','edit','tiny',c.id)+btn('removeServer','移除','','tiny warn',c.id)}
    </div>`}</${tag}>`
}
function settingsCloud(){
  const {profiles,options,error}=cfg.cloud,reviewers=profiles.filter(c=>c.provider==='review')
  return `<section class="sheet">
    <div class="between"><div class="row">${ill('mic')}<div><h2>语音转写</h2>
    <small>默认选一项。转写时可混选本机与在线服务。</small></div></div>
    ${error?'':btn('addServer','添加服务','plus','primary')}</div>
    ${error?info(error):''}
    <div>${options.map(c=>serviceTile(c)).join('')||empty('globe','还没有转写服务','建议先添加火山引擎豆包，或安装本机 Whisper。')}</div>
    ${!options.some(c=>c.provider==='local')?lineItem('device','添加本机模型','在本机组件中安装 Whisper 和所需模型。','settings','local'):''}
    ${!cfg.ready.ffmpeg?lineItem('device','先准备音视频组件','提取音轨需要 FFmpeg。','settings','local'):''}
    <small>导入时选择「仅保存原件与音轨」，打开资料后点「转写服务」。发送前会逐项列出目标和请求数。</small>
    </section>
    <section class="sheet"><div class="between"><div class="row">${ill('edit')}<div><h2>全文审校</h2>
      <small>用已有 AI 平台审校文件，或直接调用兼容 Chat Completions 的模型。</small></div></div>
      ${error?'':btn('addServer','添加审校模型','plus','tiny','review')}</div>
      ${reviewers.length?`<div>${reviewers.map(c=>serviceTile(c)).join('')}</div>`:''}
      <small>多路转写后进入「全文审校」。审校模型只接收分段文字和时间，不接收音频。可以直接在本机逐段回听校对。</small>
    </section>
    <div class="row muted">${icon('lock',17)}<small>API Key 由当前 Windows 用户加密保存。测试连接只检查网络和证书，不验证额度或转写权限。</small></div>`
}
handlers.addServer=type=>editService(null,type)
handlers.editServer=id=>editService(configById(id))
function editService(c,type){
  const services=cfg.cloud.services, isReview=(c?.provider||type)==='review'
  const provider=c?.provider||(isReview?'review':'doubao')
  const kinds=Object.fromEntries(Object.entries(services).filter(([k])=>isReview===(k==='review')).map(([k,s])=>[k,s.label]))
  popup(c?'编辑配置':isReview?'添加审校模型':'添加转写服务',`
    <div class="fieldgrid">
    ${field('服务商',`<select id="provider" ${c?'disabled':''}>${choices(kinds,provider)}</select>`)}
    ${field('配置名称',`<input id="profileName" required maxlength="36" value="${esc(c?.name)}" placeholder="例如，豆包 · 工作">`)}
    </div>
    ${field('接口地址',`<input id="endpoint" type="url" required maxlength="360" spellcheck="false" placeholder="https://…/${isReview?'chat/completions':'audio/transcriptions'}">`)}
    ${field('模型或资源 ID','<input id="engine" maxlength="120" required spellcheck="false" placeholder="填写服务商提供的模型名">')}
    <small id="providerHint"></small>
    ${field('API Key',`<input type="password" id="secret" ${c?'':'required'} placeholder="${c?'留空沿用已保存的密钥':'粘贴此服务的密钥'}" autocomplete="new-password" spellcheck="false" maxlength="512">`,c?'如需更换，直接填写新 Key。修改地址时必须重新填写。':'仅在当前 Windows 账户下加密保存。请勿把密钥写进配置名或地址。')}
    ${isReview?'':c&&cfg.cloud.default===c.id?'<small>当前默认项。可在列表中将其他项设为默认。</small>':check('makeDefault','设为默认转写服务')}
    <div id="customNotice" hidden>${info('请核实服务地址。确认调用后，密钥和待处理的内容将发给这个地址。')}</div>`,
    '加密保存',async()=>{
      const data={provider:$('#provider').value,name:$('#profileName').value.trim(),model:$('#engine').value.trim(),
        endpoint:$('#endpoint').value.trim(),secret:$('#secret').value.trim(),default:!!$('#makeDefault')?.checked}
      if(c)Object.assign(data,{uid:c.id,revision:c.revision})
      await api('saveProfile',data)
      $('#secret').value=''
      await updated('已加密保存，下次打开仍可使用')
    })
  let previous=''
  const refresh=()=>{
    const id=$('#provider').value,s=services[id]
    if(!c&&(!$('#profileName').value||$('#profileName').value===previous)){
      const base=s.label.split(' · ')[0],names=cfg.cloud.profiles.map(x=>x.name)
      let next=base,i=2
      while(names.includes(next))next=base+' '+i++
      $('#profileName').value=previous=next
    }
    $('#endpoint').value=c?.endpoint||s.endpoint
    $('#endpoint').readOnly=['openai','doubao'].includes(id)
    $('#engine').value=c?.model||s.model
    $('#engine').readOnly=id==='doubao'
    $('#providerHint').textContent=s.hint
    $('#customNotice').hidden=!['compatible','review'].includes(id)
    $('#secret').value=''
  }
  refresh()
  $('#provider').onchange=refresh
}
handlers.chooseDefault=async uid=>{
  await api('changeProfile',{uid,revision:configById(uid).revision,action:'default'})
  await updated('已设为默认转写服务')
}
handlers.removeServer=uid=>{
  const c=configById(uid)
  popup('移除配置',info(`移除「${c.name}」和保存的密钥？已有稿件与历史任务会保留。${cfg.cloud.default===uid?'下次将优先推荐可用的豆包配置。':''}`),'确认移除',async()=>{
    await api('changeProfile',{uid,revision:c.revision,action:'remove'})
    await updated('配置已移除')
  })
}
handlers.testServer=async(uid,b)=>{
  const c=configById(uid)
  b.disabled=true
  b.textContent='连接中…'
  try{
    const r=await api('testProfile',{uid,revision:c.revision})
    popup('连接测试',info(r.message,true)+`<small>${esc(c.name)} · ${esc(c.endpoint)}</small>`)
  }finally{b.disabled=false;b.textContent='测试连接'}
}
const repeatWarning=()=>info('上次提交的计费状态不明，或旧版存在回执。请先核对账单。')+check('ack','我接受可能重复计费，继续发送')
function checkAck(plan){
  if(plan.pending&&!$('#ack')?.checked)throw new Error('请先确认重复计费风险')
  return !!$('#ack')?.checked
}
handlers.online=async()=>{
  cfg=await api('settings')
  const {id:uid,title}=detail
  const versions=(detail.groupings||[]).filter(g=>!g.error)
  const only=versions.length===1&&!versions[0].notice?versions[0].diarization:''
  const options=cfg.cloud.options
  if(!options.length)return handlers.settings('cloud')
  popup('选择转写服务',`<div class="between"><small>可选 1 到 4 项，结果合成一份稿。</small>${linkBtn('settings','管理服务','cloud')}</div>
     <div>${options.map(c=>serviceTile(c,true)).join('')}</div>
     ${versions.length?field('发言人分段',`<select id="segmentation">${option('','不关联分段',only)}${versions.map(g=>option(g.diarization,groupLabel(g),only)).join('')}</select>`):''}
     ${options.some(x=>x.provider==='local')?field('本机识别语言',`<select id="localLanguage">${choices({auto:'自动检测',zh:'中文',en:'英语',ja:'日语',ko:'韩语',fr:'法语',de:'德语',es:'西班牙语'},'auto')}</select>`):''}
     <small id="serviceNote"></small>`, '查看处理计划',async()=>{
       const selected=all('[name=asr]:checked').map(x=>configById(x.value))
       if(!selected.length||selected.length>4)throw new Error('请选择 1 到 4 路服务')
       const version=$('#segmentation')?.value||null
       const plan=await api('plan',{uid,version,choices:selected.map(cfgRef),language:$('#localLanguage')?.value||'auto'})
       const duplicate=new Set(selected.map(c=>c.model.toLowerCase())).size<selected.length
       popup('确认转写范围',`<div><h3>${esc(title)}</h3><small>全长 ${time(plan.seconds)} · ${plan.native?'本机原生时间轴':plan.parts+' 段'} · ${version?'关联本机分人':'未关联分人'}</small></div>
         ${plan.lanes.map(c=>`<div class="paper wrap"><div class="between"><b>${esc(c.name)}</b>${pill(c.provider==='local'?'本机':c.requests+' 次请求')}</div>
         <small>${esc(c.model)}${c.done?' · 已复用 '+c.done+' 段':''}</small>
         ${c.endpoint?`<div class="destination">${esc(c.endpoint)}</div>`:''}</div>`).join('')}
         ${plan.requests?info('合计 '+plan.requests+' 次在线请求。仅发送待处理的音频片段，各服务可能分别计费。'):info('本次不会发送音频。使用本机模型或已有回执。',true)}
         ${duplicate?info('已选同一模型的不同配置，可能重复计费。相同模型的结果只计一票。'):''}
         ${selected.length>1?'<small>逐段对齐，优先采纳过半读法。没有多数时暂用列表中靠前的有效结果。随后可以全文审校。</small>':''}
         ${plan.pending?repeatWarning():''}`,plan.requests?'确认发送':'开始处理',async()=>{
           await api('send',{uid,version,ticket:plan.ticket,acknowledge:checkAck(plan)})
           await queued()
         })
       return false
     })
  const sync=()=>{
    const picked=all('[name=asr]:checked').map(n=>configById(n.value))
    $('#serviceNote').textContent=`已选 ${picked.length} 项 · ${picked.filter(x=>x.provider!=='local').length} 路在线。下一步核对地址与费用。`
    if($('#localLanguage'))$('#localLanguage').parentElement.hidden=!picked.some(x=>x.provider==='local')
  }
  all('[name=asr]').forEach(el=>el.onchange=sync)
  sync()
}
function elapsed(s) {
  if(!Number.isFinite(s))return '未记录'
  if(s>0&&s<1)return '不足 1 秒'
  const n=Math.max(0,Math.round(s)),h=Math.floor(n/3600),m=Math.floor(n%3600/60)
  return [h?h+' 小时':'',m||h?m+' 分':'',n%60+' 秒'].filter(Boolean).join(' ')
}
const stageLabels={prepare:'入库和音轨',audio:'提取音轨',speakers:'自动分人',fixed:'指定人数分人',align:'发言对齐',combine:'合成',save:'保存',match:'人物比对',notes:'整理笔记',validate:'检查计划'}
function used(r){
  if(['waiting','skipped'].includes(r.state))return '未启动'
  if(!Number.isFinite(r.elapsed))return r.interrupted?'未知':'未记录'
  return (r.lowerBound?'至少 ':'')+elapsed(r.elapsed)
}
function taskTiming(t){
  if(t.state==='queued')return '已排队 '+elapsed(t.wait)
  if(t.state==='cancelled'&&!t.started&&Number.isFinite(t.wait))return '排队 '+elapsed(t.wait)+' · 未启动'
  return (active(t)?'已用 ':'本次用时 ')+used(t)+(t.wait>=1?' · 排队 '+elapsed(t.wait):'')
}
function laneStatus(r){
  if(r.interrupted)return '已中断'
  if(r.code==='timeout')return '超时'
  return ({failed:'失败',cancelled:'已停止',waiting:'等待',skipped:'未启动',done:'完成',running:'已用'})[r.state]||'待核'
}
function laneName(r, rows) {
  const model=r.model&&!r.name.includes(r.model)?' · '+r.model:''
  const order=rows.length>1?'第 '+(r.lane||rows.indexOf(r)+1)+' 路 · ':''
  return order+r.name+model
}
function progressLanes(t){
  const lanes=t.lanes.map((r,i)=>({...r,lane:r.lane||i+1})).sort((a,b)=>a.percent-b.percent||(b.elapsed||0)-(a.elapsed||0))
  return `<div class="meters">${lanes.map(r=>{
    const timing=r.state==='running'&&r.estimate?' · 预计总耗时 '+elapsed(r.estimate):''
    const pieces=`${r.count} / ${r.parts} ${r.unit==='rows'?'批':'段'}${r.reused?' · 复用 '+r.reused+' 段':''}`
    const name=laneName(r,lanes),status=laneStatus(r),duration=used(r)
    const label=[name,speechLabel(r),pieces,status,duration+timing,r.message].filter(Boolean).join(' · ')
    return `<button class="meter" type="button" aria-label="${esc(label)}" ${attr('laneInfo',t.id+','+r.lane)}>
      <span class="wrap"><i class="swatch lane${r.lane-1}"></i>${esc(name)}</span>
      <span class="meterTrack" role="progressbar" aria-label="${esc(name)}" aria-valuenow="${r.percent}" aria-valuemin="0" aria-valuemax="100"><i class="lane${r.lane-1}" style="width:${r.percent}%"></i></span>
      <b>${r.predicted?'约 ':''}${r.percent}%</b>
      <span class="laneTime"><span class="${r.state==='failed'?'laneFail':''}">${status}</span>${r.state==='skipped'?'':' · '+duration}</span>
    </button>`
  }).join('')}</div>`
}
function timeDetail(r){
  const stamp=s=>esc(new Date(s).toLocaleString('zh-CN',{hour12:false}))
  return `<div>${r.started?'开始 '+stamp(r.started):'开始未记录'} · ${r.ended?'结束 '+stamp(r.ended):active(r)?'进行中':'结束未记录'}</div>`
}
function laneDetail(r, rows){
  const unit=r.unit==='rows'?'批':'段'
  const count=r.verified==null?'已处理 '+r.count:'已校验 '+r.verified
  return `<div class="paper stack tight wrap"><strong>${esc(laneName(r,rows))}</strong>
    <div>${laneStatus(r)} · ${used(r)}${r.state==='running'&&r.estimate?' · 预计总耗时 '+elapsed(r.estimate):''}</div>
    <small>${esc(speechLabel(r))} · ${esc(r.model)} · ${count} / ${r.parts} ${unit} · 复用 ${r.reused||0} ${unit}</small>
    ${timeDetail(r)}
    ${r.calls!=null?`<div>调用 ${r.calls} 次${r.repairs?' · 其中局部修复 '+r.repairs+' 次':''}</div>`:''}
    ${r.problemPart?`<div>问题${unit} ${r.problemPart}${r.unit!=='rows'?' · '+time(r.problemAt):''}${r.overrun?' · 越界 '+r.overrun.toFixed(2)+' 秒':''}</div>`:''}
    ${r.billingUnknown?info('发送结果待核，可能已计费。'):''}
    ${r.message?info(r.message):''}</div>`
}
handlers.laneInfo=value=>{
  const [id,no]=value.split(','),t=tasks.find(x=>x.id===id)
  const r=t?.lanes.find((row,i)=>(row.lane||i+1)===Number(no))
  if(r)popup('服务进度',laneDetail(r,t.lanes)+'<small>标“约”的百分比按当前速度估算，最终以通过校验的结果为准。</small>')
}
function attemptDetail(t,source=canRecover(t)?t:null){
  return `<div class="stack tight wrap">${timeDetail(t)}
    <small>任务 ${esc(t.id)}${t.parentTask?' · 接续 '+esc(t.parentTask):''}</small>
    ${(t.stages||[]).map(s=>`<div class="between"><span>${esc(stageLabels[s.name]||s.name)}</span><span>${used(s)}</span></div>`).join('')}
    ${(t.lanes||[]).map(r=>laneDetail(r,t.lanes)).join('')}
    ${t.message&&!t.lanes?.some(r=>r.message===t.message)?info(t.message,t.state==='done'):''}
    ${source?linkBtn('recovery','查看恢复计划',source.id):''}
    ${t.logIssue?info('日志未完整保存，请检查资料库空间。'):''}</div>`
}
function canRecover(t){
  return t.event!=='task_end'&&t.episode&&['failed','cancelled'].includes(t.state)&&
    (t.plan?.kind==='online'||(t.lanes?.length===1&&t.lanes[0].provider==='local'))
}
function confirmServiceRecovery(plan,task){
  const {uid,version,ticket}=plan
  const allCached=plan.lanes.every(l=>l.done===l.parts)
  popup('恢复多路转写',`<p>将沿用原服务和时间轴。已核验的分段直接复用。</p>
    ${plan.lanes.map((c,i)=>`<div class="paper wrap stack tight">
      <strong>第 ${i+1} 路 · ${esc(c.name)} · ${esc(c.model)}</strong>
      <span>可复用 ${c.done} / ${c.parts} 段 · ${c.provider==='local'?'本机补算 '+(c.parts-c.done)+' 段':'还需 '+c.requests+' 次在线请求'}</span>
      ${c.endpoint?`<small>${esc(c.endpoint)}</small>`:''}
      ${c.requestParts?.length?`<details><summary>待请求段号</summary>${esc(c.requestParts.join('、'))}</details>`:''}
      ${c.pendingParts.length?info('可能已经计费的段号 · '+c.pendingParts.join('、')):''}
    </div>`).join('')}
    ${plan.requests?info('将发送 '+plan.requests+' 次在线请求，每路可能分别计费。'):info(allCached?'回执已齐全，只需重新合成或保存。':'仅在本机补算和合成。',true)}
    ${plan.pending?repeatWarning():''}`,plan.requests?'确认发送':'继续处理',async()=>{
      await api('send',{uid,version,ticket,parentTask:task,acknowledge:checkAck(plan)})
      await queued()
    })
}
handlers.recovery=async task=>{
  const t=tasks.find(row=>row.id===task)
  if(!t)return say('该任务已不在最近记录中，请从资料详情重新选择转写方式。')
  if(!queueGroups().some(group=>recoverySource(group)===t))return say('任务状态已更新，请查看最新进度。')
  say('正在核验原设置与已保存的结果…')
  let p
  try{p=await api('recovery',{task})}
  catch(error){
    popup('暂时无法续转',info(error.message)+linkBtn('ordinary','打开资料，另选转写方式',t.episode))
    return
  }
  if(p.kind==='online')return confirmServiceRecovery(p,task)
  const issues=p.problems||[]
  popup('恢复计划',`<h3 class="wrap">${esc(t.title)}</h3>
    <small>本机 Whisper ${esc(p.model)} · ${p.language==='auto'?'自动检测语言':esc(p.language)} · 共 ${p.parts} 段</small>
    <div class="paper stack tight"><div class="between">可复用 <b>${p.reusable} 段</b></div>
      <div class="between">待修复 <b>${issues.length} 段</b></div>
      <div class="between">未处理 <b>${p.missing} 段</b></div></div>
    ${issues.map(x=>`<div class="between"><span>第 ${x.part} 段 · ${time(x.begin)}–${time(x.end)}${x.overrun?' · 越界 '+x.overrun.toFixed(2)+' 秒':' · 字幕待核'}</span>
      <div>${linkBtn('listenJoin','回听本段',[p.uid,x.begin,x.end].join(','))}
      ${linkBtn('listenJoin','回听接缝',[p.uid,Math.max(0,x.end-6),x.end+5].join(','))}</div></div>`).join('')}
    ${issues.length?'<audio controls id="joinAudio" hidden></audio>':''}
    ${info('沿用原切点，仅处理未通过的部分。只在本机运行，不发送音频。文字会另存，之后可重新分人。',true)}
    ${issues.length&&p.reusable&&!p.missing?linkBtn('recoveryDraft','另存带待核标记的草稿',[task,p.signature,issues.length].join(',')):''}
    ${p.ordinary?linkBtn('resumeOrdinary','另开普通转写，查看重算范围',
        [task,p.ordinary.signature,p.ordinary.parts,p.ordinary.reusable].join(',')):
        p.ordinaryError?info(p.ordinaryError):linkBtn('ordinary','打开本机处理，另选转写方式',p.uid)}`,
    p.reusable===p.parts?'用现有结果生成稿件':'继续未完成部分',async()=>{
      await api('resume',{task,signature:p.signature})
      await queued()
    })
}
handlers.resumeOrdinary=value=>{
  const [task,signature,parts,reusable]=value.split(',')
  popup('普通转写的重算范围',`<div class="paper stack tight">
    <strong>整期 ${Number(parts)} 段 · 可复用 ${Number(reusable)} 段</strong>
    <div>预计需处理 ${Number(parts)-Number(reusable)} 段</div></div>
    ${info('保持原本机模型与语言，改按每 10 分钟切分。原停顿分片仍保留，不能直接用于新切点。稿件另存。')}`,
    '按新切点处理',async()=>{
      await api('resumeOrdinary',{task,signature})
      await queued()
    })
}
handlers.recoveryDraft=value=>{
  const [task,signature,n]=value.split(',')
  popup('另存待核草稿',info('共 '+Number(n)+' 段无法可靠识别。草稿会在相应时间留下待核标记，保留原任务和已选稿件。本次不调用识别模型。'),
    '保存草稿',async()=>{
      await api('recoveryDraft',{task,signature})
      await queued()
    })
}
handlers.listenJoin=async value=>{
  const [uid,start,end]=value.split(','),audio=$('#joinAudio')
  $('#player')?.pause()
  audio.src=fileUrl(uid,'voice')
  audio.hidden=false
  audio.currentTime=Number(start)
  audio.ontimeupdate=()=>{if(audio.currentTime>=Number(end))audio.pause()}
  await audio.play()
}
handlers.ordinary=async uid=>{
  shutdownModal()
  await openView('detail',{uid})
  handlers.local()
  if($("#mode [value=local]")){
    $('#mode').value='local'
    if($('#split'))$('#split').checked=false
    $('#mode').onchange()
  }
}
handlers.taskInfo=id=>{
  const group=queueGroups().find(rows=>rows[0].id===id)
  if(group)popup('本次用时',`<b>${taskTiming(group[0])}</b>`+attemptDetail(group[0],recoverySource(group))+linkBtn('diagnosis','导出脱敏诊断摘要',id))
}
handlers.diagnosis=async task=>{
  const data=await api('diagnosis',{task})
  const a=document.createElement('a')
  a.download='任务诊断-'+task+'.json'
  a.href=URL.createObjectURL(new Blob([JSON.stringify(data,null,2)],{type:'application/json'}))
  a.click()
  setTimeout(()=>URL.revokeObjectURL(a.href),10000)
}
function attemptList(rows){
  const sources=new Map(queueGroups().map(group=>[group[0].id,recoverySource(group)]))
  return rows.map((t,i)=>`<details class="paper wrap" ${!i?'open':''}>
    <summary>${esc(date(t.created||t.at))} · ${esc(t.interrupted?'已中断':t.state==='failed'?'失败':jobStates[t.state]||'待核')} · ${taskTiming(t)}</summary>
    ${attemptDetail(t,sources.get(t.id)||null)}
    ${t.event==='task_end'?'':linkBtn('diagnosis','导出脱敏诊断摘要',t.id)}</details>`).join('')
}
handlers.taskAttempts=id=>{
  const group=queueGroups().find(rows=>rows[0].id===id)
  if(group)popup('执行记录',attemptList(group))
}
handlers.historyTimes=async uid=>{
  const rows=await api('attempts',{uid})
  popup('历次处理记录',rows.length?attemptList(rows):info('暂无本期处理记录。',true))
}
handlers.retryLogs=async()=>{
  const r=await api('retryLogs')
  say(r.remaining?'仍有日志未保存，请检查空间或写入权限。':r.damaged?'旧日志有损坏行，已保留原文件。请备份资料库后核对。':'已重试保存可恢复的日志。')
  await poll()
}
