'use strict'
function termScope(t){
  const p=t.person?(db.people[t.person]?.name||'已移除的人物'):''
  return !t.series?'整个资料库':seriesName(t.series)+(p?' · '+p:'')
}
function termHints(row){
  const options=detail.termHints?.[row.line]||[]
  return !options.length?'':`<div class="paper stack tight">
    <b>用词建议</b><small>选择一处写法后，请结合上下文核对再保存。</small>
    ${options.map(t=>`<div class="between wrap"><span>${esc(t.before)} → <b>${esc(t.after)}</b>
    <br><small>${esc(termScope(t))}</small></span>
    ${btn('tryTerm','采用写法','','tiny pale',row.line+','+t.id)}</div>`).join('')}</div>`
}
handlers.tryTerm=id=>{
  const [line,term]=id.split(',')
  const t=detail.termHints[line].find(t=>t.id===term)
  const row=detail.rows.find(r=>r.line===+line),area=$('#after')
  const offset=Array.from(row.text).slice(0,t.at).join('').length
  if(area.value.slice(offset,offset+t.before.length)!==t.before)throw new Error('此处文字已改变，请直接校对。')
  area.setRangeText(t.after,offset,offset+t.before.length,'select')
  if(!$('#basis').value.trim())$('#basis').value='核对词条 · '+t.before+' → '+t.after
  area.focus()
}
function termInputs(before='',after=''){
  return `<div class="fieldgrid">
    ${field('原读法',`<input id="termBefore" maxlength="64" required value="${esc(before)}" placeholder="例如，森海">`)}
    ${field('正确写法',`<input id="termAfter" maxlength="64" required value="${esc(after)}" placeholder="例如，深海">`)}
  </div>`
}
function recordTerm(row,gap){
  if(gap||nonSpeech(row.sound_kind))return ''
  const label=detail.labels[row.speaker_id],p=db.people[label?.person]
  const personal=p?.active&&label.automatic===false&&label.series===detail.series&&p.series.includes(detail.series)&&!row.speaker_issue
  return `<div class="paper stack tight">
    ${check('saveTerm','同时记住常错词或专名')}
    <div id="termEntry" class="stack tight" hidden>
      <small class="wrap">从原话「${esc(row.text)}」和校对后的文字中各选一个词。以后只提示写法。</small>
      ${termInputs()}
      ${field('提示范围',`<select id="termScope">
      ${detail.series?option('series','仅本系列 · '+seriesName(detail.series)):''}
      ${personal?option('person','仅本系列的 '+p.name):''}
      ${option('library','整个资料库')}</select>`)}
    </div></div>`
}
function bindTerm(row,event){
  const toggle=$('#saveTerm')
  if(!toggle)return
  const on=toggle.checked&&!event
  $('#termEntry').hidden=!on
  $('#termBefore').disabled=$('#termAfter').disabled=!on
  toggle.onchange=()=>{
    if(toggle.checked&&!$('#termBefore').value&&!$('#termAfter').value){
      const after=$('#after').value.trim()
      if(row.text!==after){
        if(row.text.length<=12)$('#termBefore').value=row.text
        if(after.length<=12)$('#termAfter').value=after
      }
    }
    bindTerm(row,nonSpeech($('#soundKind').value))
  }
}
function termChoice(event){
  if(event||!$('#saveTerm')?.checked)return
  return {before:$('#termBefore').value,after:$('#termAfter').value,scope:$('#termScope').value}
}
function termRow(t){
  return `<article class="learnRow"><div class="learnBody">
    <div class="actions">${t.state==='active'?pill('提示中'):studyState(t)}
      <small>${esc(termScope(t))} · ${date(t.updated)}</small></div>
    <h3 class="wrap">${esc(t.before)} → ${esc(t.after)}</h3></div>
    <div class="actions">${t.state!=='withdrawn'?btn('editTerm','修改','edit','tiny',t.id):''}
      ${stateButtons('terms',t)}</div></article>`
}
handlers.editTerm=id=>{
  const t=study.terms.find(t=>t.id===id)
  const rev=study.rev
  popup(t?'修改词条':'添加词条',`${termInputs(t?.before,t?.after)}
    ${field('提示范围',`<select id="termSeries">${option('','整个资料库',t?.series)}
    ${Object.entries(db.series).map(([k,s])=>option(k,s.title,t?.series)).join('')}</select>`)}
    <div id="termPeople"></div>
    <small>写法仅供人工确认。限定人物时，须在同一系列中手动确认发言人。</small>`,
    '保存词条',async()=>{
      await api('learnTerm',{rev,term:t?.id||'',before:$('#termBefore').value,after:$('#termAfter').value,
        series:$('#termSeries').value,person:$('#termPerson')?.value||''})
      ui.kind='terms'
      await updated('词条已保存')
    })
  function people(){
    const series=$('#termSeries').value
    const rows=Object.entries(db.people).filter(([,p])=>p.active&&p.series.includes(series))
    const pid=t?.series===series?t?.person:''
    const absent=pid&&!rows.some(([k])=>k===pid)
    $('#termPeople').hidden=!series
    $('#termPeople').innerHTML=!series?'':field('常驻人物（可选）',`<select id="termPerson">
      ${absent?option(pid,'原人物不可用，请重选',pid):''}${option('','本系列所有人',pid)}
      ${rows.map(([k,p])=>option(k,p.name,pid)).join('')}</select>`)
  }
  $('#termSeries').onchange=people
  people()
}
