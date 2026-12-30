'use strict'
// One active transcript. Alternative readings stay in the review pane.
let auditFilter='all', auditPage=0, auditKey=''
function auditBanner(){
  const a=detail.audit
  return `<div class="between auditHint"><span>${a.complete?'全文已订正':a.proposal?'审校建议已就绪':a.labels.length+' 路已对齐'} · 已核 ${a.reviewed.length} / ${detail.rows.length} 段</span>
    ${linkBtn('pane',a.complete?'查看依据':'全文审校','audit')}</div>`
}
function diffSpan(current,value){
  if(!value)return '<small>未识别到文字</small>'
  if(current===value)return esc(value)
  const a=Array.from(current),b=Array.from(value)
  let start=0,end=0
  while(start<Math.min(a.length,b.length)&&a[start]===b[start])start++
  while(start+end<Math.min(a.length,b.length)&&a[a.length-end-1]===b[b.length-end-1])end++
  return esc(b.slice(0,start).join(''))+'<mark>'+esc(b.slice(start,b.length-end).join('')||'︙')+'</mark>'+esc(b.slice(b.length-end).join(''))
}
function candidateView(row){
  const a=detail.audit,i=row.line-1,tip=a.advice[row.line]||a.proposal?.rows[i]
  return `<div class="stack tight"><small>点选候选填入下方，可继续修改。标色处与当前文字不同。</small>
    ${a.candidates[i].map((v,n)=>`<button type="button" class="candidate" ${attr('useReading',i+','+n)} ${v?'':'disabled'}>
      <b>${esc(a.labels[n])}</b><span>${diffSpan(row.text,v)}</span></button>`).join('')}
    ${tip?`<button type="button" class="candidate" ${attr('useReading',i+',ai')}><b>审校建议</b><span>${diffSpan(row.text,tip.text)}<br><small>${esc(tip.reason)}</small></span></button>`:''}
    ${linkBtn('heard','已回听，保留当前读法',i)}</div>`
}
handlers.heard=i=>{
  $('#after').value=detail.rows[+i].text
  $('#basis').value='回听原音后确认当前读法'
}
handlers.useReading=value=>{
  const [i,n]=value.split(','),a=detail.audit,tip=a.advice[+i+1]||a.proposal?.rows[+i]
  $('#after').value=n==='ai'?tip.text:a.candidates[i][n]
  $('#basis').value=n==='ai'?'参考全文审校建议':'对照「'+a.labels[n]+'」的转写'
  $('#after').focus()
}
function auditView(){
  const d=detail,a=d.audit
  if(a.matrix!==auditKey){auditKey=a.matrix;auditFilter='all';auditPage=0}
  const checked=new Set(a.reviewed),difference=new Set(a.different)
  const missing=d.rows.length-checked.size
  const filters={all:'全部 '+d.rows.length,todo:'待核 '+missing,diff:'分歧 '+difference.size,same:'一致 '+(d.rows.length-difference.size)}
  const rows=d.rows.filter(r=>auditFilter==='all'||(auditFilter==='todo'?!checked.has(r.line):difference.has(r.line)===(auditFilter==='diff')))
  const count=Math.max(1,Math.ceil(rows.length/20))
  auditPage=Math.min(count-1,auditPage)
  return `<div class="auditSummary"><b>${a.complete?'已订正':'已核 '+checked.size+' / '+d.rows.length}</b>
    <progress aria-label="审校覆盖" value="${checked.size}" max="${d.rows.length}"></progress><small>${a.labels.length} 路</small></div>
    <div class="actions">${btn('assessment','模型评分与订正记录','history','tiny')}
      ${a.complete?'':`${a.proposal?btn('previewReview','预览全文建议','check','tiny primary'):btn('reviewAI','AI 全文审校','edit','tiny primary')}
      ${btn('worksheet','导出审校单','save','tiny')}${btn('receive','导入建议','upload','tiny')}`}</div>
    <div class="seg actions">${Object.entries(filters).map(([id,label])=>`<button class="${auditFilter===id?'sel':''}" aria-pressed="${auditFilter===id}" ${attr('auditFilter',id)}>${esc(label)}</button>`).join('')}</div>
    <div class="scroll stack tight auditRows">
      ${rows.slice(20*auditPage,20*auditPage+20).map(r=>{
        const done=checked.has(r.line),different=difference.has(r.line)
        return `<article class="paper"><div class="between"><div class="actions">
          ${btn('seek',time(r.start),'play','tiny',r.start)}${pill(different?'有分歧':'一致',different?'wait':'neutral')}${done?pill('已核'):''}</div>
          ${linkBtn('correct',done?'查看 / 修改':'回听校对',r.line)}</div>
          <div class="wrap">${esc(r.text)}</div>
          ${a.advice[r.line]?.uncertain&&!done?`<small class="warn">${esc(a.advice[r.line].reason)}</small>`:''}
          ${different?`<details><summary>对照各路文字</summary>${a.candidates[r.line-1].map((v,i)=>`<div class="candidate"><b>${esc(a.labels[i])}</b><span>${diffSpan(r.text,v)}</span></div>`).join('')}</details>`:''}</article>`
      }).join('')||info('这一组已全部检查。',true)}
    </div>${count>1?`<div class="between">${auditPage?linkBtn('auditPage','上一页',auditPage-1):'<span></span>'}<small>${auditPage+1} / ${count}</small>${auditPage+1<count?linkBtn('auditPage','下一页',auditPage+1):'<span></span>'}</div>`:''}`
}
handlers.auditFilter=f=>{auditFilter=f;auditPage=0;reader()}
handlers.auditPage=i=>{auditPage=+i;reader()}
const reviewBase=()=>({uid:detail.id,tid:detail.track})

function scoreRate(value){return value==null?'—':value+'%'}
function scoreRow(r){
  const status=r.locked?'已核':r.risks.length?'待回听':r.current===r.proposed?'可确认':'可订正'
  const changes=r.history.map(h=>`<p>${esc(h.before)} → ${esc(h.after)}<br><small>${esc(h.reason)} · ${esc(h.track)}</small></p>`).join('')
  return `<details class="paper wrap"><summary>${r.line} · ${time(r.start)} · ${status} · ${esc(r.current)}</summary>
    <p>初稿　${esc(r.original)}</p>
    ${r.candidates.map((s,i)=>`<div class="candidate"><b>第 ${i+1} 路</b><span>${diffSpan(r.current,s)}</span></div>`).join('')}
    ${changes}
    ${r.advice?`<p>审校意见　${esc(r.advice.text)}<br><small>${esc(r.advice.reason)}</small></p>`:''}
    ${r.locked?'':`<p>本机预判　${diffSpan(r.current,r.proposed)}<br><small>${esc(r.reason)}</small></p>`}
    ${linkBtn('scoreListen','回到此段校对',r.line)}</details>`
}
handlers.scoreListen=id=>{shutdownModal();handlers.correct(id)}
handlers.assessment=async()=>{
  const base=baseFields(),versions=detail.versions.filter(v=>v.track!==base.tid)
  async function show(reference=null){
    const args={uid:base.uid,tid:base.tid,reference}
    const data=await api('assessment',args)
    if(ui.view!=='detail'||detail.id!==base.uid||detail.track!==base.tid)return
    const s=data.summary, labels=detail.audit.labels
    const canRun=s.eligible>0&&!detail.audit.proposal
    const choose=versions.length?`<div class="actions">${field('参考稿 · 需要同时间轴',
      `<select id="scoreRef">${option('','不使用参考稿',reference||'')}${versions.map(v=>option(v.track,v.engine+' · '+v.track,reference)).join('')}</select>`)}
      ${btn('recalculate','重新比较','','tiny')}</div>`:''
    const lanes=data.lanes.map(l=>`<article class="paper wrap">
      <div class="between"><b>${l.lane} · ${esc(labels[l.lane-1])} · ${esc(l.model)}</b>
        ${pill(l.score==null?'缺少对照':l.score+' 分',l.score==null?'neutral':'')}</div>
      <p>非空 ${l.nonempty}/${s.total} 段 · 覆盖 ${scoreRate(l.coverage)} · 非空时长 ${scoreRate(l.durationCoverage)}</p>
      <small>文字一致 ${scoreRate(l.agreement)}（${l.comparisons} 对） · 数字一致 ${scoreRate(l.numberAgreement)}（${l.numberComparisons} 对）</small>
      ${reference?`<p>参考稿字符错误率 ${scoreRate(l.cer)} · ${l.errors} 处增删改</p>`:''}</article>`).join('')
    const warning=detail.audit.proposal?'已有审校建议，请先预览处理。':canRun?
      `本机可自动确认 ${s.eligible} 段，其中 ${s.proposedChanges} 段会改字。另存新版本，保留已确认行，存疑仍待回听。不会联网或按参考稿改写。`:
      s.remaining?'其余段落请回听或交由 AI 审校。':'当前版本已全部确认。'
    popup('模型评分与订正记录',`<div class="stack tight"><b>${s.independent} 个独立模型 · ${s.total} 段 · ${s.different} 段有分歧</b>
      <small>${esc(data.method)}</small></div>${choose}${lanes}
      <div class="between"><b>与初稿不同 ${s.changed} 段 · 待核 ${s.remaining} 段</b>
        <div class="actions">${btn('scoreSave','导出 Markdown','save','tiny','md')}${btn('scoreSave','导出 JSON','save','tiny','json')}</div></div>
      <small>报告包含各路原文和修改依据，请先核对隐私。下方逐段列出订正记录和本机预判。</small>
      ${info(warning,canRun)}
      <div class="stack tight">${data.rows.map(scoreRow).join('')}</div>`,
      canRun?'本机自动订正并另存':null,async()=>{
        const result=await api('autoCorrect',base)
        ui.pane='audit'
        auditPage=0
        auditFilter=result.remaining?'todo':'all'
        await updated(result.remaining?'已另存，仍有 '+result.remaining+' 段需回听':'已另存本机订正稿')
      },true)
    handlers.recalculate=()=>show($('#scoreRef').value||null)
    handlers.scoreSave=async fmt=>{
      const {content}=await api('assessmentExport',{...args,fmt})
      const a=document.createElement('a')
      a.href=URL.createObjectURL(new Blob([content],{type:fmt==='md'?'text/markdown;charset=UTF-8':'application/json'}))
      a.download='模型评分与订正记录-'+base.tid+'.'+fmt
      a.click()
      setTimeout(()=>URL.revokeObjectURL(a.href),60000)
    }
  }
  return show()
}
handlers.worksheet=()=>{
  const base=reviewBase()
  popup('交给 Codex 或其他 AI',`<p>下载完整的 JSON 审校单，交给你信任的 AI 平台，要求按文件中的说明逐段核对，返回 JSON 文件。然后回到这里「导入建议」。</p>
    ${info('包含整期分段时间、各路文字和当前稿。下载只在本机完成，向其他平台发送前请核对隐私。')}
    <small>已经人工确认的内容会锁定。即使各路一致，也要让 AI 逐段返回审校结论。</small>`,'下载审校单',async()=>{
      const value=await api('worksheet',base)
      const a=document.createElement('a')
      a.download='音视频转写助手-审校单-'+base.tid+'.json'
      a.href=URL.createObjectURL(new Blob([JSON.stringify(value,null,2)],{type:'application/json'}))
      a.click()
      setTimeout(()=>URL.revokeObjectURL(a.href),60000)
    })
}
handlers.receive=()=>{
  const base=reviewBase()
  popup('导入审校建议',field('AI 返回的 JSON 文件','<input id="adviceFile" type="file" accept=".json" required>')+
    info('将核对版本、行号、完整性和已确认文字。通过后只生成预览，不直接改稿。',true),'核对文件',async()=>{
      const file=$('#adviceFile').files[0]
      if(file.size>8000000)throw new Error('请使用小于 8 MB 的审校文件')
      await api('receiveReview',{...base,content:await file.text()})
      await updated()
      handlers.previewReview()
      return false
    })
}
handlers.reviewAI=()=>{
  const reviewers=cfg.cloud.profiles.filter(c=>c.provider==='review'),base=reviewBase()
  if(!reviewers.length){
    popup('选择全文审校方式',`<p>已有 Codex 或其他 AI 平台时，可以导出审校单，在平台完成后导入建议。想在这里直接处理，可添加一个兼容的文本模型。</p>
      ${btn('worksheet','导出审校单','save','pale')}${btn('settings','配置审校模型','settings','','cloud')}`)
    return
  }
  popup('选择审校模型',field('文字审校服务',`<select id="reviewer">${reviewers.map(c=>option(c.id,c.name+' · '+c.model)).join('')}</select>`)+
    info('逐段检查所有读法，包括各路一致的部分。未听原音的模型可能判断错误，建议回听重要引用。',true),'查看发送范围',async()=>{
      const c=configById($('#reviewer').value)
      const plan=await api('reviewPlan',{...base,choice:cfgRef(c)})
      popup('确认全文审校',`<div class="paper wrap"><b>${esc(c.name)} · ${esc(plan.model)}</b><div class="destination">${esc(plan.endpoint)}</div></div>
        <p>共 ${plan.count} 段 · 本次 ${plan.requests} 次模型请求。</p>
        ${info(plan.requests?'将发送分段时间、各路文字和当前底稿，可能计费。不会发送音频、笔记或声纹。':'已有完整回执，无需外发。',!plan.requests)}
        ${plan.pending?repeatWarning():''}`,plan.requests?'确认发送':'复用回执',async()=>{
          await api('sendReview',{...base,ticket:plan.ticket,acknowledge:checkAck(plan)})
          await queued()
        })
      return false
    })
}
handlers.previewReview=()=>{
  const a=detail.audit,p=a.proposal,base=baseFields(),checked=new Set(a.reviewed)
  const pending=p.rows.filter(x=>x.uncertain&&!checked.has(x.line))
  const edits=p.rows.filter(x=>x.text!==detail.rows[x.line-1].text&&!x.uncertain)
  popup('确认全文建议',`<div><h3>${esc(p.model)} · 已检查 ${p.rows.length} 段</h3>
    <small>建议修改 ${edits.length} 段 · ${pending.length} 段仍需回听 · ${checked.size} 段已锁定</small></div>
    ${info('确认后生成一份订正稿。存疑、数字不一致或候选中没有的读法会保留当前文字，转入待核。请先核对下方建议。',true)}
    <div class="stack tight">${p.rows.map(item=>{
      const r=detail.rows[item.line-1],different=item.text!==r.text
      return `<details class="paper" ${different||item.uncertain?'open':''}><summary>${time(r.start)} · ${checked.has(item.line)?'已锁定':item.uncertain?'待回听':different?'建议修改':'保留原文'}</summary>
        <p class="wrap">${esc(r.text)}</p>${different?`<p class="wrap">${diffSpan(r.text,item.text)}</p>`:''}<small>${esc(item.reason)}</small></details>`
    }).join('')}</div>`,'采纳明确建议',async()=>{
      const result=await api('applyReview',{...base,signature:p.hash})
      ui.pane=result.remaining?'audit':'text'
      auditFilter=result.remaining?'todo':'all'
      auditPage=0
      await updated(result.remaining?'仍有 '+result.remaining+' 段需回听确认':'已完成全文订正')
    },true)
}
