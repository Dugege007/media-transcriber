'use strict'
function studySummary(){
  const {total,correct,wrong,unchecked}=study.stats
  const data=[['自动填录',total],['已核正确',correct],['标记有误',wrong],['尚未核实',unchecked]]
  return `<div class="studySummary">${data.map(([label,value])=>
    `<div><small>${label}</small><strong>${value}</strong></div>`).join('')}</div>`
}
function studySettings(){
  return `<div class="actions">
    ${btn('studyEnable',study.enabled?'暂停学习库':'启用学习库',study.enabled?'pause':'play','tiny')}
    ${btn('studyBackup','导出记录','save','tiny')}
    ${btn('studyRestore','导入记录','','tiny')}
    ${btn('refresh','刷新','','tiny')}</div>`
}
handlers.studyEnable=()=>{
  const {rev,enabled}=study
  popup(enabled?'暂停学习库':'启用学习库',info(enabled?
    '今后的本机转写、相似原音和用词建议都会暂停引用学习记录。原有稿件保留，仍可手动校对和收录。':
    '启用后，只会自动复用已授权且原音相同的样本。已暂停或撤回的单条记录仍然停用。'),enabled?'暂停':'启用',async()=>{
      await api('learnEnable',{rev,enabled:!enabled})
      await updated(enabled?'学习库已暂停':'学习库已启用')
    })
}
handlers.studyEdit=id=>{
  const s=sampleAt(id),rev=study.rev
  const series=db.items.find(it=>it.id===s.episode)?.series
  const same=series&&(!s.series||s.series===series)
  $('#sample')?.pause()
  popup('修改学习样本',`<div class="actions">${btn('playStudy','回听原音','play','tiny',id)}
    <small>${partRange(s)} · ${esc(itemName(s.episode))}</small></div><audio id="sample" controls hidden></audio>
    ${soundField({sound_kind:s.kind})}
    <div id="studySpeech">${field('已核实原话',`<textarea id="studyText" rows="3" required maxlength="6000">${nonSpeech(s.kind)?'':esc(s.text)}</textarea>`)}</div>
    ${field('校对依据',`<input id="studyBasis" required maxlength="320" value="${esc(s.basis)}">`)}
    ${field('适用范围',`<select id="studyScope">
      ${s.series&&!same?option('','原系列已变更，请重选',''):''}
      ${series?option('series','仅本系列 · '+seriesName(series),same&&s.series?'series':''):''}
      ${option('library','整个资料库',s.series?'':'library')}</select>`)}
    ${check('studyAuto','允许相同录音自动复用',s.auto)}
    <small>修改内容会保留旧记录并另存样本。历史稿件不变。静音、不足 1 秒及已暂停的样本不能自动复用。</small>`,
    '保存设置',async()=>{
      const kind=$('#soundKind').value
      await api('learnRevise',{rev,sample:id,kind,after:nonSpeech(kind)?'':$('#studyText').value,
        basis:$('#studyBasis').value.trim(),scope:$('#studyScope').value,auto:$('#studyAuto').checked})
      await updated('学习样本已更新，原有稿件未改变')
    })
  const refresh=()=>{
    const kind=$('#soundKind').value,event=nonSpeech(kind)
    $('#studySpeech').hidden=$('#studyText').disabled=event
    $('#soundResult').hidden=!event
    $('#soundResult').textContent='将填入【'+cfg.soundKinds[kind]+'】。若有对白，请选「音乐中讲话」。'
    $('#studyAuto').disabled=s.state!=='active'||s.end-s.start<.9999||kind==='silence'
    if($('#studyAuto').disabled)$('#studyAuto').checked=false
  }
  $('#soundKind').onchange=refresh
  refresh()
}
function feedbackLabel(u){
  return u.feedback==='correct'?pill('已核正确'):u.feedback==='wrong'?pill('有误','fail'):pill('尚未核实','wait')
}
function feedbackActions(u){
  if(!u)return ''
  return `<div class="stack tight">
    <div class="actions">${feedbackLabel(u)}
      ${u.feedback!=='correct'?btn('studyFeedback','核实正确','check','tiny pale',u.id+',correct'):''}
      ${u.feedback!=='wrong'?btn('studyFeedback','标记有误','','tiny',u.id+',wrong'):''}
      ${u.feedback?linkBtn('studyFeedback','撤销反馈',u.id+','):''}</div>
    <small>标记有误会暂停来源样本，稿件保持原样。撤销反馈后需手动重新授权。</small></div>`
}
function usageRow(u){
  const s=sampleAt(u.sample)
  return `<article class="learnRow">
    <div class="learnBody"><div class="actions">${feedbackLabel(u)}<small>${esc(itemName(u.episode))} · ${partRange(u)}</small></div>
      <h3 class="wrap">${esc(s.text)}</h3>
      <small>来源 · ${esc(itemName(s.episode))} · 第 ${s.line} 行</small></div>
    ${btn('studyReview','核对填录','right','tiny pale',u.id)}</article>`
}
handlers.studyReview=id=>{
  const u=study.uses.find(v=>v.id===id),s=sampleAt(u.sample)
  popup('核对自动填录',`<div class="stack tight wrap"><b>${esc(itemName(u.episode))}</b>
    <small>${partRange(u)} · 第 ${u.line} 行 · ${date(u.when)}</small>
    <div class="actions">${btn('listen','回听本段','play','tiny',[u.episode,u.start,u.end].join(','))}
      ${linkBtn('useOpen','查看填录稿',u.id)}</div></div>
    ${feedbackActions(u)}
    <h3>来源样本</h3>${sampleDetail(s)}`)
}
handlers.useOpen=async id=>{
  const u=study.uses.find(v=>v.id===id)
  shutdownModal()
  await openView('detail',{uid:u.episode,at:u.start})
  const row=detail.rows.find(r=>r.start===u.start&&r.end===u.end&&r.learned===u.sample)
  if(row)return
  handlers.pane('versions')
  say('自动填录保存在版本 '+u.track+'，当前选用的稿件未变。')
}
handlers.studyFeedback=async id=>{
  const [ident,value]=id.split(',')
  await api('learnFeedback',{rev:study.rev,ident,value})
  shutdownModal()
  await updated(value==='wrong'?'已标记有误，来源样本已停用':value?'已核实这次填录':'已撤销本次反馈')
}
handlers.studyBackup=()=>{
  popup('导出学习记录',info('JSON 文件含校对前后文字、原音位置、词条、反馈和撤回历史。请妥善保管，不要公开分享。')+
    '<p>文件不含音频、声纹和自动复用许可。更换设备时还需备份完整资料库和原始音轨。</p>',
    '保存到本机',async()=>{
      const value=await api('learnExport')
      const a=document.createElement('a')
      a.download='本地校对学习库-'+new Date().toISOString().slice(0,10)+'.json'
      a.href=URL.createObjectURL(new Blob([JSON.stringify(value)],{type:'application/json'}))
      a.click()
      setTimeout(()=>URL.revokeObjectURL(a.href),60000)
    })
}
handlers.studyRestore=()=>{
  const rev=study.rev
  popup('导入学习记录',field('选择本机 JSON 备份','<input type="file" id="studyFile" accept=".json" required>')+
    info('会核对本机原音与稿件。只补入缺少的记录，新导入的样本与词条默认停用，已有记录和稿件保持原样。',true),
    '核对并导入',async()=>{
      const file=$('#studyFile').files[0]
      if(file.size>8000000)throw new Error('请使用不超过 8 MB 的学习记录')
      let archive
      try{archive=JSON.parse(await file.text())}catch{throw new Error('请选择有效的 JSON 文件')}
      const r=await api('learnImport',{rev,archive})
      await updated()
      popup('导入完成',info(`已补入 ${r.samples} 条样本、${r.terms} 条词汇和 ${r.uses} 条填录记录，跳过已有记录 ${r.skipped} 条。`,true))
      return false
    })
}
