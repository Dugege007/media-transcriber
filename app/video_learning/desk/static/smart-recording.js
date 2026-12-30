'use strict'
// Explicit, per-recording opt-in. The service owns time, checkpoints and file identities.
const smartRecording=(()=>{
  let view=null, margin=15000, probe=null
  const volumeTip='尽量保持每次录音的音量一致。先试录并回听，确保人声清楚，声音太轻可能无法自动匹配。'
  const requestId=()=>Array.from(crypto.getRandomValues(new Uint8Array(12)),n=>n.toString(16).padStart(2,'0')).join('')
  const clock=ms=>ms==null?'—':digits(ms/3600000)+':'+digits(ms/60000%60)+':'+digits(ms/1000%60)
  const format=ms=>ms==null?'':clock(ms)+(ms%1000?'.'+String(ms%1000).padStart(3,'0'):'')
  function parse(text) {
    const input=text.trim().replaceAll('：',':')
    if(!input)return null
    if(!/^(?:\d{1,3}:)?(?:\d{1,3}:)?\d{1,6}(?:\.\d{1,3})?$/.test(input))throw Error('时间请填写 分:秒、时:分:秒 或秒数。')
    const fields=input.split(':').map(Number)
    if(fields.slice(1).some(n=>n>=60))throw Error('冒号后的分、秒需要小于 60。')
    return Math.round(fields.reduce((sum,v)=>sum*60+v,0)*1000)
  }
  function anchorFields(pos=null,total=null,rate=1) {
    return `<div class="recAnchors">
      ${field('当前节目位置',`<input id="smPosition" placeholder="如 45:20" value="${format(pos)}">`)}
      ${field('节目总长',`<input id="smDuration" placeholder="如 1:58:35" value="${format(total)}">`)}
      ${field('播放倍速',`<input id="smRate" type="number" step="0.01" min="0.1" max="8" value="${esc(rate??'')}">`)}
    </div>`
  }
  const readAnchor=()=>({position:parse($('#smPosition').value),duration:parse($('#smDuration').value),
    rate:$('#smRate').value===''?null:$('#smRate').valueAsNumber})
  function chooser(replay) {
    return `<div class="between"><label class="recToggle"><input type="checkbox" id="smEnabled" ${replay?'checked disabled':''}>智能录音</label>
      ${linkBtn('smHistory','录音历史与补录')}</div>`
  }
  function setupFields(replay) {
    return `<fieldset class="smBox stack tight" id="smFields" hidden disabled><legend>${replay?'核对补录范围':'节目进度'}</legend>
      <div class="between"><b>手动校准</b>${linkBtn('smProbe','探测系统进度')}</div>
      <div id="smProbeResult" class="stack tight" data-replay="${replay?'1':''}" hidden></div>
      ${replay?`<div class="notice">请定位到 <b>${format(replay.position)}</b>，先开始采集，看到“可以播放”后再重播。
        ${replay.until!=null?'建议录至 '+format(replay.until)+'。':''}重复部分稍后比对。</div>`:''}
      ${anchorFields(replay?.position,replay?.duration,replay?.rate??1)}
      <small>${volumeTip}</small>
      <small>未知时间可留空。按实际录入的音频推算位置，暂停或拖动后请重新校准。每 5 秒保存一次，录后先核对范围。</small>
      ${replay?'<label class="recToggle"><input type="checkbox" id="smSame" required>已确认播放应用和原录音为同一期节目</label>':''}
    </fieldset>`
  }
  function prepare(replay) {
    const toggle=$('#smEnabled')
    $('#recTarget').onchange=()=>{
      probe=null
      $('#smProbeResult').replaceChildren()
      $('#smProbeResult').hidden=true
    }
    toggle.onchange=()=>{
      $('#smFields').hidden=$('#smFields').disabled=!toggle.checked
      $('#accept').textContent=replay?'开始补录':toggle.checked?'开始智能录音':'开始录音'
    }
    toggle.onchange()
    if(replay){
      $('#recTitle').value=replay.title
      $('#recTitle').disabled=true
      $('#recMode').value='save'
      $('#recMode').disabled=true
    }
  }
  function values(replay,request) {
    if(!$('#smEnabled').checked)return null
    const params={...readAnchor(),request}
    if(replay)Object.assign(params,{record:replay.id,revision:replay.revision,confirmed:$('#smSame').checked})
    if($('#smBind')?.checked){
      if(!probe||probe.target!==$('#recTarget').value)throw Error('所选应用已变更，请重新探测。')
      Object.assign(params,{binding:probe.binding,follow:$('#smFollow').checked,
        finish:$('#smFinish').checked,replay:!!$('#smSeek')?.checked})
    }
    return params
  }
  handlers.smProbe=async()=>{
    const target=$('#recTarget').value, box=$('#smProbeResult')
    if(!target)throw Error('请先选择要录制的应用。')
    probe=null
    box.hidden=false
    box.textContent='正在读取所选应用的播放状态…'
    const r=await api('recordProbe',{target})
    if(!box.isConnected||target!==$('#recTarget').value)return
    if(r.error){box.innerHTML=info(r.message);return}
    const c=r.clock,available=r.controls
    const canSeek=box.dataset.replay&&available.seek&&available.play&&c.state==='paused'
    const state={playing:'播放中',paused:'已暂停',stopped:'已停止'}[c.state]||'状态未知'
    probe={target,binding:r.binding}
    box.innerHTML=`<div class="smReceipt"><b class="wrap">${esc(r.title)}</b>
      <small>${state} · ${clock(c.position)} / ${clock(c.duration)} · ${c.rate?c.rate+'×':'倍速未知'}</small>
      <small>${['read','seek','play','pause'].map((k,i)=>['读进度','定位','播放','暂停'][i]+(available[k]?' ✓':' —')).join('　')}</small></div>
      ${c.stale||!available.read?info('系统进度已过期或不可用，请手动校准。'):`
        <label class="recToggle"><input id="smBind" type="checkbox">已核对应用、标题和位置，使用本次系统读数</label>
        <div id="smLinks" class="stack tight" hidden>
          <label class="recToggle"><input id="smFollow" type="checkbox">录音跟随播放器暂停与恢复</label>
          <label class="recToggle"><input id="smFinish" type="checkbox">收到同一节目结束信号后停止录音</label>
          ${canSeek?'<label class="recToggle"><input id="smSeek" type="checkbox">仅本次允许定位到填写的位置并重播</label>':''}
          <small>系统按应用标识匹配，无法区分同名节目，请核对后再授权。本次有效，手动暂停或校准将解除联动。${box.dataset.replay&&!canSeek?'自动回退需播放器暂停且允许定位与播放。':''}</small>
        </div>`}`
    if($('#smBind'))$('#smBind').onchange=e=>{$('#smLinks').hidden=!e.target.checked}
  }
  function visualPanel(r) {
    if(r.visual)return `<div class="smReceipt"><b>局部识别 · 仅供参考</b>
      <div id="smVisual" role="status"></div>${linkBtn('smVisualOff','关闭时间识别')}</div>`
    return `<details><summary>从播放器局部识别时间</summary>
      <div class="stack tight">
        <small>仅本次、仅在本机内存读取两个时间框。不会保存或上传图像，也不会自动定位、停录或改变断点。</small>
        ${field('第二个时间框显示','<select id="smLayout"><option value="">请先选择</option><option value="total">节目总长</option><option value="remaining">剩余时间或倒计时</option></select>')}
        <small>开启后请在 10 秒内切到所选播放器，依次框选当前位置和第二个时间。只框数字及符号，四周稍留空白。按 Esc 取消，切换窗口后自动关闭。</small>
        ${btn('smVisualOn','仅本次允许框选并识别','','tiny')}
      </div></details>`
  }
  handlers.smVisualOn=()=>{
    const layout=$('#smLayout').value
    if(!layout)throw Error('请先确认第二个时间框显示的是节目总长还是剩余时间。')
    return recorder.control('readClock',{layout,confirmed:true})
  }
  handlers.smVisualOff=()=>recorder.control('stopClock')
  function live(r) {
    if(r.state==='starting'||r.state==='stopping')return ''
    const paused=r.state==='paused'
    return `<div class="smControls stack tight"><div class="between"><small id="smSaved"></small>
      ${paused?'':btn('smPause','暂停录音','','tiny')}</div>
      ${r.tracking?linkBtn('smDetach',r.following?'解除跟随并保持暂停':'解除联动，改为手动校准'):''}
      <details ${paused?'open':''}><summary>${paused?'核对播放器后继续':'重新校准节目进度'}</summary>
        ${anchorFields(paused?r.point:null,r.clock?.duration,r.clock?.rate)}
        <div class="between"><small>位置不确定时请留空，之后可回听定位。</small>
        ${paused?btn('smResume','继续录音','','primary tiny'):btn('smCalibrate','从这里校准','','tiny')}</div>
      </details>${paused||r.tracking?'':visualPanel(r)}</div>`
  }
  function update(r) {
    const c=r.clock
    if(!c)return
    const source=({manual:'手动校准 · 估算',system:'系统进度',ocr:'局部识别'}[c.source]||'待核对')+
      (c.stale?' · 待更新':c.state==='paused'?' · 暂停':'')
    const stamp=c.updated?new Date(c.updated).toLocaleTimeString('zh-CN',{hour12:false}):''
    const timing=c.eta==null?'':` · 预计还需 ${clock(c.eta)}`
    const end=c.finish==null?'':` · 预计 ${new Date(c.finish).toLocaleTimeString('zh-CN',{hour12:false})} 结束`
    $('#programmeClock').innerHTML=`<div class="between"><span>节目进度</span><span>${source} ${stamp}</span></div>
      <div class="between"><strong>${clock(c.position)} / ${clock(c.duration)}</strong><b>${c.percent==null?'—':c.percent+'%'}</b></div>
      <div class="smBar"><i style="width:${c.percent??0}%"></i></div>
      <div>剩余 ${clock(c.remaining)} · ${c.rate?c.rate+'×':'倍速未知'}${timing}${end}</div>`
    if($('#smSaved'))$('#smSaved').textContent='已保存 '+clock(r.saved*1000)+' · 断点 '+clock(r.point)
    if($('#smVisual')&&r.visual){
      const v=r.visual.clock
      $('#smVisual').textContent=v?`${clock(v.position)} / ${clock(v.duration)} · 剩余 ${clock(v.remaining)} · ${new Date(v.updated).toLocaleTimeString('zh-CN',{hour12:false})}`:
        r.visual.state==='selecting'?'请在 10 秒内切到播放器，依次框选两个时间。按 Esc 可取消。':'正在核对连续三个读数，请保持播放器在前台。'
    }
  }
  handlers.smPause=()=>recorder.control('pause')
  handlers.smDetach=()=>recorder.control('detach')
  handlers.smResume=()=>recorder.control('resume',readAnchor())
  handlers.smCalibrate=()=>recorder.control('calibrate',readAnchor())
  handlers.smHistory=async()=>{
    const rows=await api('recordHistory')
    popup('录音历史与补录',`<div id="recDialog" class="stack">
      ${rows.map(r=>`<article class="smBox"><div class="between"><b class="wrap">${esc(r.title)}</b>
        ${r.state==='readonly'?pill('只读','neutral'):btn('smOpen','打开','','tiny',r.id)}</div>
        <small>${esc(r.updated.replace('T',' ').slice(0,19))} · ${clock(r.seconds*1000||0)} · ${esc(r.reason)}</small></article>`).join('')||
        '<p>还没有智能录音。录制时打开「智能录音」，即可在这里找回断点和原始片段。</p>'}
      <div class="between"><small>普通录音仍在资料库的「录音」目录中。</small>${linkBtn('smOriginals','从普通录音复制')}</div></div>`,'',null,false,btn('recAgain','新录音','','primary'))
  }
  handlers.smOriginals=async()=>{
    const files=await api('recordOriginals')
    if(!files.length)throw Error('当前资料库没有可复制的普通录音。')
    const request=requestId()
    popup('从普通录音复制',`<div id="recDialog" class="stack">
      ${field('选择录音',`<select id="smOriginal" required>${option('','请选择文件')}${files.map(f=>option(f.id,f.label)).join('')}</select>`)}
      ${anchorFields()}
      <small>复制为独立片段，原文件保持不变。位置未知时请留空，之后可回听校准。</small></div>`,'复制并核对',async()=>{
      view=await api('recordCopy',{original:$('#smOriginal').value,request,...readAnchor()})
      draw()
      return false
    },false,btn('smHistory','返回'))
  }
  function audio(record,id,label) {
    return `<audio controls preload="none" aria-label="${esc(label)}" src="${fileUrl(record,'piece-'+id)}"></audio>`
  }
  function runView(r,i) {
    const end=r.position!=null&&r.rate?r.position+Math.round(r.frames*r.rate/48):null
    return `<details class="smPart" ${i===view.runs.length-1?'open':''}>
      <summary>片段 ${i+1} · ${r.position==null?'位置未知':format(r.position)+' – '+(format(end)||'待核')}
        · ${(r.frames/48000).toFixed(2)} 秒${r.excluded?' · 已排除':r.uncertain?' · 待核':''}</summary>
      <small>${esc(r.reason)} ${r.rate?r.rate+'×':''} · ${r.parts.length} 个原始文件</small>
      <div class="smPieces">${r.parts.map((p,j)=>btn('smListen','第 '+(j+1)+' 段 · '+(p.frames/48000).toFixed(1)+' 秒','','tiny',p.id)).join('')}</div>
      <div class="smListen"></div>
      <div class="row">${btn('smTail','回听末尾 5 秒','','tiny',r.parts.at(-1).id)}
        ${btn('smPlace','校准位置','','tiny',r.id)}
        ${btn('smExclude',r.excluded?'重新纳入':'排除片段','','tiny',r.id)}
        ${r.excluded?'':btn('smSingle','仅处理此段','','tiny',r.id)}</div>
    </details>`
  }
  function planView(d) {
    const {plan}=d
    return `<article class="smBox stack tight"><div class="between"><b>待补范围</b>
      <label>交叠 <input id="smMargin" type="number" min="1" max="120" value="${margin/1000}" aria-label="交叠秒数"> 秒</label></div>
      ${plan.unplaced.length?info('有 '+plan.unplaced.length+' 个片段位置待核。请先回听校准，避免重复录制。'):''}
      ${plan.holes.map((h,i)=>`<div class="between smHole"><div>${format(h.start)} – ${format(h.end)||'节目末尾'}
        <small>建议从 ${format(h.rewind)} 录至 ${format(h.until)||'末尾'}</small></div>
        ${btn('smReplay','开始补录','','tiny',String(i))}</div>`).join('')||'<small>按当前标记没有已知缺口。仍需回听和核对边界。</small>'}
      ${plan.overlaps.length?`<small>有 ${plan.overlaps.length} 处时间重叠，须核对实际声音。</small>`:''}
    </article>`
  }
  function draw() {
    const d=view
    popup('核对录音',`<div id="recDialog" class="stack">
      <div><div class="between"><h3 class="wrap">${esc(d.title)}</h3>${pill(d.state==='interrupted'?'已中断':'已保存','neutral')}</div>
        <small>${esc(d.reason)} · 共保存 ${clock(d.seconds*1000)} · ${d.count} 个片段</small></div>
      <div class="smSummary"><div>最后定位点<b>${format(d.plan.last)||'待核对'}</b></div>
        <div>节目覆盖（估算）<b>${clock(d.plan.coveredMs)} / ${clock(d.duration)}</b></div></div>
      ${recordReview.versions(d)}
      ${planView(d)}
      ${d.runs.some(r=>!r.excluded)?btn('smPreview','比对并核对录音','sound','primary'):''}
      <section class="stack tight"><b>原始录音</b>${d.runs.map(runView).join('')||'<small>没有已落盘的音频，请重新录制。</small>'}</section>
    </div>`,'',null,true,btn('smHistory','录音历史')+btn('recAgain','新录音'))
    recordReview.bind()
    $('#smMargin').onchange=async e=>{
      const value=e.target.valueAsNumber
      if(!Number.isInteger(value)||value<1||value>120){fail(Error('交叠请填写 1 至 120 秒。'));return}
      margin=value*1000
      try{await detail(d.id)}catch(err){fail(err)}
    }
  }
  async function detail(id) {
    const result=await api('recordDetail',{record:id,margin})
    view=result
    draw()
  }
  handlers.smOpen=detail
  handlers.smReplay=id=>{
    const h=view.plan.holes[Number(id)]
    const rate=view.runs.find(r=>r.rate)?.rate??1
    recorder.setup({id:view.id,revision:view.revision,title:view.title,position:h.rewind,until:h.until,duration:view.duration,rate})
  }
  function listen(id,b,tail) {
    const area=b.closest('.smPart').querySelector('.smListen')
    for(const prior of modal.querySelectorAll('audio'))prior.pause()
    area.innerHTML=audio(view.id,id,'回听片段')
    const node=area.querySelector('audio')
    node.onerror=()=>fail(Error('无法回听。请确认录音文件仍在原位且未被修改。'))
    if(tail)node.onloadedmetadata=()=>{node.currentTime=Math.max(0,node.duration-5)}
    node.play().catch(()=>{})
  }
  handlers.smListen=(id,b)=>listen(id,b,false)
  handlers.smTail=(id,b)=>listen(id,b,true)
  return {requestId,chooser,setupFields,prepare,values,live,update,detail,clock,format,anchorFields,volumeTip,
    readAnchor,audio,current:()=>view,show:d=>{view=d;draw()}}
})()
