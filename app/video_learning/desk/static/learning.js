'use strict'
// Fetched only when the local learning view is opened.
let study
const nonSpeech=k=>!!k&&k!=='speech'&&k!=='mixed'
function soundField(row,selected){
  const list=cfg.soundKinds
  const current=selected||row.sound_kind||'speech'
  const group=(title,events)=>`<optgroup label="${title}">${Object.entries(list)
    .filter(([k])=>nonSpeech(k)===events).map(([k,v])=>option(k,v,current)).join('')}</optgroup>`
  return field('声音类型',`<select id="soundKind">${group('有对白',false)}${group('无对白',true)}</select>`)+
    '<div id="soundResult" class="notice green" hidden></div>'
}
function studyFields(){
  return `<div class="paper stack tight">
    ${check('learnSample','保存为本地学习样本')}
    <div id="learnOptions" class="stack tight" hidden>
      <small>保留校对记录和原音位置，只在本资料库使用。可随时在校对学习库撤回。</small>
      ${detail.series?field('适用范围',`<select id="learnScope">${option('series','仅本系列 · '+seriesName(detail.series),'series')}${option('library','整个资料库')}</select>`):''}
      ${check('learnAuto','允许遇到完全相同的录音时自动复用')}
    </div></div>`
}
function bindStudy(row){
  const refresh=()=>{
    const kind=$('#soundKind').value, event=nonSpeech(kind)
    bindTerm(row,event)
    $('#spokenFields').hidden=event
    $('#after').disabled=event
    $('#soundResult').hidden=!event
    $('#soundResult').textContent='逐字稿中显示【'+cfg.soundKinds[kind]+'】，摘要将跳过这一段。听到说话声时，请选「音乐中讲话」。'
    $('#basis').required=!event
    $('#basis').placeholder=event?'可选，默认记录回听确认的声音类型':'例如，回听确认人名'
    $('#learnOptions').hidden=!$('#learnSample').checked
    $('#learnAuto').disabled=!$('#learnSample').checked||kind==='silence'||row.end-row.start<.9999
    if($('#learnAuto').disabled)$('#learnAuto').checked=false
    if($('#learnSample').checked)$('#accept').textContent='保存并收录'
    else $('#accept').textContent=event?'确认无对白':detail.audit&&!detail.audit.reviewed.includes(row.line)?'确认本段':'另存校对版'
  }
  $('#soundKind').onchange=refresh
  $('#learnSample').onchange=refresh
  refresh()
}
function sampleAt(id){return study.samples.find(s=>s.id===id)}
handlers.findSounds=line=>findSounds(+line)
async function findSounds(line){
  const host=$('#audioHints')
  host.innerHTML='<small>正在本机核对相似片段…</small>'
  try{
    const {hint,options}=await api('learnHints',{...baseFields(),line})
    if(!host.isConnected)return
    const notice=hint==='silence'?'这一段是数字静音，请先核对起止位置。':hint==='music'?
      '疑似音乐，也可能有歌声或对白。听到说话声时，请选「音乐中讲话」。':''
    host.innerHTML=(notice?info(notice,true):'')+options.map((s,i)=>`<div class="paper stack tight wrap">
      <div class="between">${pill(s.exact?'原音相同':'原音相似','neutral')}<small>${esc(cfg.soundKinds[s.kind])}</small></div>
      <b>${esc(s.text)}</b><small>${esc(itemName(s.episode))} · ${partRange(s)}</small>
      <small>${esc(s.basis)}</small>
      <div class="actions">${btn('playStudy','对听样本','play','tiny',s.id)}
      ${btn('tryStudy','采用建议','','tiny pale',i)}</div></div>`).join('')+
      (options.length?'<small>采用后请核对内容，再保存本段。不会自动收录。</small>':notice?'':'<small>暂无相似样本，请回听原音。</small>')
    host.options=options
  }catch{
    if(host.isConnected)host.innerHTML='<small>暂时无法比对，可回听后手动校对。</small>'
  }
}
handlers.tryStudy=i=>{
  const s=$('#audioHints').options[+i]
  $('#soundKind').value=s.kind
  $('#soundKind').onchange()
  if(!nonSpeech(s.kind))$('#after').value=s.text
  if(!$('#basis').value.trim())$('#basis').value='对听学习样本 · '+cfg.soundKinds[s.kind]
  $('#soundKind').focus()
}
function studyState(s){
  return s.state==='withdrawn'?pill('已撤回','neutral'):s.state==='paused'?pill('已暂停','neutral'):
    s.auto?pill('允许自动复用'):pill('仅供参考','neutral')
}
function studyRow(s){
  return `<article class="learnRow">
    <div class="learnBody">
      <div class="actions">${pill(study.kinds[s.kind],nonSpeech(s.kind)?'wait':'')}${studyState(s)}
        <small>${esc(s.series?seriesName(s.series):'整个资料库')}</small></div>
      <h3 class="wrap">${esc(nonSpeech(s.kind)?itemName(s.episode):s.text)}</h3>
      <small class="wrap">${esc([!nonSpeech(s.kind)&&itemName(s.episode),s.who,partRange(s),date(s.updated)].filter(Boolean).join(' · '))}</small>
    </div>
    <div class="actions">${btn('studyListen','回听','play','tiny',s.id)}${btn('studyDetail','查看记录','right','tiny pale',s.id)}</div>
  </article>`
}
function studyRows(){
  const q=$('#learnFind').value.trim()
  const terms=ui.kind==='terms',used=ui.kind==='uses',state=$('#learnState').value
  const entries=used?study.uses.filter(u=>!q||includes([itemName(u.episode),itemName(sampleAt(u.sample).episode),sampleAt(u.sample).text].join(' '),q)):
    terms?study.terms.filter(t=>!q||includes([termScope(t),t.before,t.after].join(' '),q)):
    study.samples.filter(s=>(ui.kind==='all'||(ui.kind==='sound')===nonSpeech(s.kind))
    &&(!q||includes([itemName(s.episode),study.kinds[s.kind],s.who,s.text,s.before,s.basis,termScope(s)].join(' '),q)))
  const rows=entries.filter(e=>!state||state===(used?e.feedback||'unchecked':e.state))
  const count=rows.length
  const start=(ui.studyPage||0)*30
  $('#learnList').innerHTML=count?rows.slice(start,start+30).map(used?usageRow:terms?termRow:studyRow).join(''):
    state?empty('learning','没有符合条件的记录','可以切换状态或更换搜索词。',''):
    used?empty('learning',q?'没有符合条件的填录':'还没有自动填录','本机单路转写复用已授权的相同原音后，可在这里核实结果。',''):
    terms?empty('learning',q?'没有匹配的词条':'还没有词条','可在逐字稿中记住常错词，或在这里手动添加。',btn('editTerm','添加词条','plus','pale')):
    empty('learning',q?'没有匹配的记录':'还没有收录样本',q?'换个关键词试试。':'在逐字稿点校对，回听并确认内容，勾选「保存为本地学习样本」。',btn('nav','去资料库','library','pale','library'))
  $('#learnPages').innerHTML=count>30?`<small>第 ${start+1}–${Math.min(start+30,count)} 条，共 ${count} 条</small><div class="actions">
    ${start?btn('studyPage','上一页','','tiny',ui.studyPage-1):''}
    ${start+30<count?btn('studyPage','下一页','','tiny',(ui.studyPage||0)+1):''}</div>`:''
}
function drawStudy(){
  const voice=study.samples.filter(s=>!nonSpeech(s.kind)).length
  const groups={all:'全部样本 · '+study.samples.length,voice:'语音 · '+voice,sound:'非语音 · '+(study.samples.length-voice),terms:'人物与词汇 · '+study.terms.length}
  groups.uses='填录记录 · '+study.uses.length
  const states=ui.kind==='uses'?{unchecked:'尚未核实',correct:'已核正确',wrong:'有误'}:{active:'已启用',paused:'已暂停',withdrawn:'已撤回'}
  page.innerHTML=heading('校对学习库','仅在本机保存。已授权的相同录音可自动填录，相似内容由你核实。',studySettings())+
    (study.enabled?'':info('学习库已暂停。暂不自动填录，也不提供样本和词条建议。'))+
    `<div class="studyPanel panel">
      ${studySummary()}
      <div class="learnTools">${tabs('studyFilter',groups,ui.kind)}
      <div class="actions learnSearch">
      <label class="search">${icon('search',16)}<input type="search" id="learnFind" placeholder="${ui.kind==='terms'?'搜索写法、人物或系列':'搜索节目、原话或类型'}" aria-label="搜索学习记录"></label>
      <select id="learnState" aria-label="记录状态">${option('','全部状态')}${choices(states,'')}</select>
      ${ui.kind==='terms'?btn('editTerm','添加词条','plus','tiny pale'):''}</div></div>
      <div id="learnList"></div><div id="learnPages" class="between"></div></div>`
  ui.studyPage=0
  $('#learnFind').oninput=$('#learnState').onchange=()=>{ui.studyPage=0;studyRows()}
  studyRows()
}
renderers.learning=drawStudy
handlers.studyFilter=kind=>{ui.kind=kind;drawStudy()}
function stateButtons(group,s){
  const key=group+','+s.id+','
  return btn('studyChange',s.state==='active'?'暂停':s.state==='withdrawn'?'恢复':'启用','','tiny',key+(s.state==='active'?'paused':'active'))+
    (s.state!=='withdrawn'?btn('studyChange','撤回','','tiny',key+'withdrawn'):'')
}
handlers.studyChange=async id=>{
  const [group,ident,state]=id.split(',')
  const apply=async()=>{
    await api('learnState',{rev:study.rev,group,ident,state})
    await updated(state==='withdrawn'?'记录已撤回，历史稿件未改变':state==='active'?'记录已启用':'记录已暂停')
  }
  if(state==='withdrawn')popup('撤回学习记录',info('这条记录将停止参与识别和建议，已保存的稿件不变。之后可在学习库恢复。'),'撤回',apply)
  else{shutdownModal();await apply()}
}
handlers.studyPage=n=>{ui.studyPage=Number(n);studyRows();page.scrollIntoView()}
function sampleDetail(s){
  return `<div class="stack tight"><b class="wrap">${esc(itemName(s.episode))}</b>
    <small>${partRange(s)} · 第 ${s.line} 行 · ${esc(study.kinds[s.kind])}</small>
    <div class="actions">${btn('playStudy','回听原音','play','tiny',s.id)}${studyState(s)}</div>
    <audio id="sample" controls hidden></audio></div>
    <div class="paper stack tight wrap"><small>收录前 · ${esc(s.engine)}</small><span>${esc(s.before)}</span>
    <small>核实后${s.who?' · '+esc(s.who):''}</small><b>${esc(s.text)}</b></div>
    <div class="stack tight wrap"><small>校对依据</small>${esc(s.basis)}
    <small>${esc(s.series?seriesName(s.series):'整个资料库')} · ${esc(date(s.updated))}</small></div>
    <div class="actions">${linkBtn('studyOpen','打开原资料',s.id)}</div>`
}
handlers.studyDetail=id=>{
  const s=sampleAt(id)
  const count=study.uses.filter(u=>u.sample===id).length
  popup('样本记录',sampleDetail(s)+`<small>自动填录 ${count} 处 · 暂停或撤回后需重新授权</small>
    <div class="actions">${s.state!=='withdrawn'?btn('studyEdit','修改与授权','edit','tiny pale',id):''}
    ${stateButtons('samples',s)}</div>`)
}
handlers.learnSource=async line=>{
  const row=detail.rows.find(r=>r.line===+line)
  study=await api('learning')
  const s=sampleAt(row.learned)
  if(!s)return popup('学习库填录',info('原样本不在当前学习库，已保留稿件。'))
  const u=study.uses.find(u=>u.sample===s.id&&u.episode===detail.id&&u.start===row.start&&u.end===row.end)
  $('#player')?.pause()
  popup('学习库填录',`<div class="actions">${btn('listen','回听本段','play','tiny',[detail.id,row.start,row.end].join(','))}
    ${linkBtn('correct','校对本段',row.line)}</div>${feedbackActions(u)}<h3>来源样本</h3>${sampleDetail(s)}`)
}
handlers.studyListen=async id=>{
  handlers.studyDetail(id)
  await handlers.playStudy(id,$('#modal [data-op=playStudy]'))
}
handlers.playStudy=async (sample,b)=>{
  const cue=await api('learnListen',{sample})
  if(b.isConnected&&modal.open)await handlers.listen([cue.episode,cue.start,cue.end].join(','),b)
}
handlers.studyOpen=id=>{
  const s=sampleAt(id)
  shutdownModal()
  return openView('detail',{uid:s.episode,at:s.start})
}
