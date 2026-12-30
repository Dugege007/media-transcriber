'use strict'
const cfgRef = c=>({id:c.id,revision:c.revision})
const speechLabel = c=>c.provider==='local'?'本机运行':cfg.cloud.services[c.provider].label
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
  const {id:uid,diarizations:versions,title}=detail
  const options=cfg.cloud.options
  if(!options.length)return handlers.settings('cloud')
  popup('选择转写服务',`<div class="between"><small>可选 1 到 4 项，结果合成一份稿。</small>${linkBtn('settings','管理服务','cloud')}</div>
     <div>${options.map(c=>serviceTile(c,true)).join('')}</div>
     ${versions.length?field('发言人分段',`<select id="segmentation">${option('','不关联分段')}${versions.map(v=>option(v,v,versions.length===1?v:'')).join('')}</select>`):''}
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
function elapsed(s){
  return s>=60?time(s):s.toFixed(s<10?1:0)+' 秒'
}
function progressLanes(t){
  const lanes=t.lanes.map((r,i)=>({...r,index:i})).sort((a,b)=>a.percent-b.percent||b.elapsed-a.elapsed)
  return `<div class="meters">${lanes.map(r=>{
    const timing=r.state==='running'&&r.estimate?' · 预计总耗时 '+elapsed(r.estimate):''
    const pieces=`${r.count} / ${r.parts} 段${r.reused?' · 复用 '+r.reused+' 段':''}`
    const label=[r.name,r.provider==='local'?'本机':cfg.cloud.services[r.provider]?.label,r.model,pieces,'已用 '+elapsed(r.elapsed)+timing,r.message].filter(Boolean).join(' · ')
    return `<button class="meter" type="button" aria-label="${esc(label)}" ${attr('laneInfo',t.id+','+r.index)}>
      <span class="truncate"><i class="swatch lane${r.index%4}"></i>${esc(r.name)}</span>
      <span class="meterTrack" role="progressbar" aria-label="${esc(r.name)}" aria-valuenow="${r.percent}" aria-valuemin="0" aria-valuemax="100"><i class="lane${r.index%4}" style="width:${r.percent}%"></i></span>
      <b>${r.predicted?'约 ':''}${r.percent}%</b><span>${r.state==='failed'?'失败':r.state==='cancelled'?'已停':elapsed(r.elapsed)}</span></button>`
  }).join('')}</div>`
}
handlers.laneInfo=value=>{
  const [id,index]=value.split(','),r=tasks.find(x=>x.id===id)?.lanes[index]
  if(!r)return
  popup('服务进度',`<h3>${esc(r.name)}</h3><small>${esc(speechLabel(r))} · ${esc(r.model)}</small>
    <div class="paper stack tight"><b>${esc(jobStates[r.state])} · ${r.predicted?'约 ':''}${r.percent}%</b>
    <div>已完成 ${r.count} / ${r.parts} 段 · 复用 ${r.reused} 段</div>
    <div>用时 ${elapsed(r.elapsed)}${r.state==='running'&&r.estimate?' · 预计总耗时 '+elapsed(r.estimate):''}</div></div>
    ${r.message?info(r.message):''}
    <small>进度按已处理的音频时长或审校行数计算。标「约」的部分根据历史耗时与当前速度估算，实际完成以返回结果为准。</small>`)
}
