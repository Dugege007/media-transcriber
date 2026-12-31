'use strict'
// A recording belongs to the local server, including its timer. A tab only monitors it.
const recorder = (() => {
  let current={state:'idle'}, timer, pending, changing=false, offline=false
  const live=r=>['starting','recording','paused','stopping'].includes(r.state)
  const ended=r=>['failed','saved'].includes(r.state)
  const shown=()=>modal.open && $('#recDialog')
  const clock=s=>digits(s/3600)+':'+digits((s%3600)/60)+':'+digits(s%60)
  const caption=()=>live(current)?(offline?'连接中断':(current.state==='paused'?'已暂停 ':'')+clock(current.elapsed)):'系统内录'
  function button() {
    return `<button type="button" class="btn recButton${live(current)?' recording':''}" ${attr('recorder')}
      title="系统内录" aria-label="系统内录${live(current)?'，查看或停止录音':''}"><span aria-hidden="true"></span><b>${caption()}</b></button>`
  }
  function updateButton() {
    const node=$('.recButton')
    if(!node)return
    node.classList.toggle('recording',live(current))
    node.setAttribute('aria-label','系统内录'+(live(current)?'，查看或停止录音':''))
    node.lastElementChild.textContent=caption()
  }
  function scheduleStatus(delay) {
    clearTimeout(timer)
    if(closing||changing)return
    const interval=live(current)?(document.hidden?1800:shown()?300:950):15000
    timer=setTimeout(refresh,delay??(offline?3000:interval))
  }
  function refresh() {
    if(changing||closing||pending)return pending
    clearTimeout(timer)
    pending=api('recordStatus').then(result=>{
      if(!changing&&!closing)apply(result)
    }).catch(()=>{
      if(!offline&&live(current))say('录音状态暂时无法读取，请勿重复开始。正在重新连接…')
      offline=true
      updateButton()
      if(shown()&&$('#recLive'))updateLive()
    }).finally(()=>{pending=null;scheduleStatus()})
    return pending
  }
  function apply(result) {
    const previous=current
    offline=false
    current=result
    updateButton()
    const changed=result.id!==previous.id
    if(ended(result)&&(changed||live(previous))){
      if(result.task)schedule(100)
      if(!shown()&&live(previous))say(result.state==='saved'?'录音已保存，点击「系统内录」查看详情。':'录音未完成，请打开「系统内录」查看原因。',6500)
    }
    if(!shown())return
    if(live(result)){
      if(changed||!$('#recLive')||result.state!==previous.state||result.tracking!==previous.tracking||
         !!result.visual!==!!previous.visual)monitor()
      updateLive()
    }else if(ended(result)&&(changed||live(previous)))report()
  }
  async function command(action,data) {
    changing=true
    clearTimeout(timer)
    try {
      if(pending)await pending
      apply(await api(action,data))
    } finally {
      changing=false
      scheduleStatus(200)
    }
    return false
  }
  handlers.recorder=async()=>{
    await refresh()
    if(closing||modal.open)return
    if(live(current)){monitor();updateLive()}
    else if(offline)throw new Error('暂时无法核对录音状态，请稍后重试。')
    else if(ended(current))report()
    else setup()
  }
  handlers.recAgain=()=>setup()
  handlers.recQueue=async()=>{shutdownModal();await queued()}
  const wechatProcess=select=>/^(?:正在播放 · )?(WeChatAppEx|Weixin|WeChat)\.exe（PID \d+）$/i.exec(select.selectedOptions[0]?.textContent||'')
  function sourceAdvice() {
    const select=$('#recTarget'), tip=$('#recSourceAdvice')
    if(!select || !tip)return
    const match=wechatProcess(select)
    tip.hidden=!match || !select.value || select.disabled
    if(tip.hidden)return
    const mini=match[1].toLowerCase()==='wechatappex'
    $('#recSourceText').textContent=(mini?'小程序可能共用此进程。':'微信主进程可能同时录入消息提示。小程序播放时，可刷新查找正在发声的 WeChatAppEx.exe。')+
      '请先排除其他声音，试录回听。换集或重开后需重新核对。'
    $('#recTrial').hidden=$('#recLimit').value==='20' || $('#smEnabled').disabled
  }
  handlers.recTrial=()=>{
    const limit=$('#recLimit')
    limit.value='20'
    limit.onchange()
  }
  handlers.recSources=async()=>{
    const select=$('#recTarget'), start=$('#accept')
    // A shared process can keep its PID while the programme changes.
    const previous=wechatProcess(select)?'':select.value
    select.onchange?.()
    $('#message').hidden=true
    select.disabled=start.disabled=true
    sourceAdvice()
    select.innerHTML=option('','正在查找应用…')
    try {
      const {targets}=await api('recordSources')
      if(!select.isConnected)return
      select.innerHTML=option('',targets.length?'请选择正在播放的应用':'请先播放声音，然后刷新列表')+
        targets.map(t=>option(t.id,t.label,previous)).join('')
      select.disabled=start.disabled=!targets.length
      sourceAdvice()
    }catch(err){
      if(!select.isConnected)return
      select.innerHTML=option('','暂时无法获取应用')
      fail(err)
    }
  }
  function setup(replay=null) {
    const modes={save:'仅保存 WAV 文件'}
    if(cfg.ready.ffmpeg)modes.only='保存并导入资料库'
    if(cfg.local)Object.assign(modes,{local:'导入并本地转写',notes:'本地转写、校对与摘要'})
    const lang={auto:'自动检测',zh:'中文',en:'英语',ja:'日语',ko:'韩语',fr:'法语',de:'德语',es:'西班牙语'}
    const limits={0:'手动停止',20:'试录 20 秒',1800:'30 分钟',3600:'1 小时',5400:'1 小时 30 分钟',7200:'2 小时',custom:'自定义时长'}
    const model=cfg.cloud.options.find(c=>c.id===cfg.cloud.default&&c.provider==='local')?.model||cfg.model
    const request=smartRecording.requestId()
    popup(replay?'补录 · '+replay.title:'系统内录',`<div id="recDialog" class="stack recSetup">
      ${smartRecording.chooser(replay)}
      <div class="stack tight"><div class="between"><label for="recTarget"><b>录制应用</b></label>${linkBtn('recSources','刷新列表')}</div>
        <select id="recTarget" autofocus required></select>
        <small>仅录所选应用及子进程，可能含其他窗口的声音。请只录有权使用的内容。</small>
        <div class="notice" id="recSourceAdvice" hidden role="status"><span id="recSourceText"></span>
          <button id="recTrial" type="button" class="textbtn" data-op="recTrial">设为 20 秒试录</button></div></div>
      <div class="fieldgrid">
        ${field('录音名称','<input id="recTitle" maxlength="50" placeholder="留空自动命名">')}
        ${field('定时停止',`<select id="recLimit">${choices(limits,0)}</select>`)}
      </div>
      ${smartRecording.setupFields(replay)}
      <fieldset id="recCustom" hidden><legend>录制时长</legend><div class="row">
        <input id="recMinutes" type="number" aria-label="分钟" min="0" max="300" value="30" required>分
        <input id="recSeconds" type="number" aria-label="秒" min="0" max="59" value="0" required>秒
      </div></fieldset>
      ${field('录制结束后',`<select id="recMode">${choices(modes,cfg.local?'notes':cfg.ready.ffmpeg?'only':'save')}</select>`)}
      <div class="fieldgrid" id="recOptions">
        ${field('所属系列',`<select id="recSeries">${option('','未分系列',ui.series)}${Object.entries(db.series).map(([key,v])=>option(key,v.title,ui.series)).join('')}</select>`)}
        ${field('音频语言',`<select id="recLang">${choices(lang,'auto')}</select>`)}
      </div>
      <small id="recHint"></small>
      <div class="notice green">WAV 保存在资料库的「录音」目录。不录麦克风，不保存画面，不上传。智能录音可另行开启局部时间识别。关闭页面后仍会录制，最长 5 小时。</div>
      </div>`,'开始录音',()=>{
        const mode=$('#recMode').value
        const limit=$('#recLimit').value
        const custom=$('#recMinutes').valueAsNumber*60+$('#recSeconds').valueAsNumber
        if(limit==='custom'&&(!Number.isInteger(custom)||custom<1||custom>18000))throw new Error('请设置 1 秒至 5 小时的录制时长。')
        if(!$('#recTarget').value)throw new Error('请选择要录制的应用。')
        return command('recordStart',{target:$('#recTarget').value,title:$('#recTitle').value.trim(),
          limit:limit==='custom'?custom:Number(limit),smart:smartRecording.values(replay,request),
          options:{mode,model:model||'',lang:$('#recLang').value,
            series:mode==='save'?'':$('#recSeries').value}})
      })
    smartRecording.prepare(replay)
    $('#recTarget').addEventListener('change',sourceAdvice)
    $('#recLimit').onchange=()=>{
      $('#recCustom').hidden=$('#recCustom').disabled=$('#recLimit').value!=='custom'
      sourceAdvice()
    }
    $('#recMode').onchange=()=>{
      const mode=$('#recMode').value
      $('#recOptions').hidden=mode==='save'
      $('#recLang').parentElement.hidden=mode==='only'
      const tip={save:cfg.ready.ffmpeg?'':'安装 FFmpeg 后可自动导入。',only:cfg.local?'':'安装本地转写组件后可自动转写。',
        local:`使用本机 Whisper · ${model}`,notes:`本机 Whisper · ${model} 转写。规则校对建议和提取式摘要写入学习笔记，保留原稿。`}[mode]
      $('#recHint').textContent=tip
      $('#recHint').hidden=!tip
    }
    $('#recLimit').onchange()
    $('#recMode').onchange()
    handlers.recSources()
  }
  function monitor() {
    const id=current.id
    popup(current.smart?'智能录音':'系统内录',`<div id="recDialog" class="stack">
      <div id="recLive">
        <div class="row">${icon('sound',20)}<b class="truncate">${esc(current.label)}</b></div>
        ${current.smart?'<div id="programmeClock"></div><div class="recSmall">本次实录</div>':''}
        <div id="recClock" role="timer"></div><div id="recRemaining"></div>
        <div class="between"><span>实时音量</span><span id="recPeak"></span></div>
        <div id="recScale" role="meter" aria-label="实时音量" aria-valuemin="-60" aria-valuemax="0"><i></i></div>
      </div>
      <div id="recSignal" role="status"></div>
      ${current.smart?smartRecording.live(current):''}
      <small>收起或关闭页面后仍会录制，最长 5 小时。点击顶栏计时可返回。</small>
      </div>`,current.state==='stopping'?'':'停止并保存',()=>command('recordStop',{id}))
    $('.dialogfoot [data-op="close"]').textContent='收起'
    $('#accept')?.classList.add('recStop')
    if($('#accept'))$('#accept').formNoValidate=true
    scheduleStatus(300)
  }
  function updateLive() {
    const {state,elapsed,limit,level,heard}=current
    const stopping=state==='stopping'
    $('#recClock').textContent=clock(elapsed)
    $('#recRemaining').textContent=limit?'定时停止 · 剩余 '+clock(Math.max(0,Math.ceil(limit-elapsed))):'手动停止'
    const peak=level>0?Math.min(0,Math.round(20*Math.log10(level))):-Infinity
    $('#recPeak').textContent=(peak>=-60?peak:'−∞')+' dBFS'
    $('#recScale').setAttribute('aria-valuenow',Math.max(-60,peak))
    $('#recScale i').style.width=Math.max(0,100+peak*100/60)+'%'
    if(current.smart)smartRecording.update(current)
    const signal=$('#recSignal')
    signal.className='notice'+(offline||current.message||(!heard&&elapsed>=5)?'':' green')
    const message=offline?'状态更新中断，录音可能仍在继续。正在重新连接…':stopping?'正在保存录音…':
      current.locating?'采集已就绪，正在核对回退位置，请等待…':
      current.message||(heard?'已收到应用声音。':current.smart&&state==='recording'?'采集已就绪，可以播放。正在等待应用声音。':
        elapsed>=5?'尚未检测到声音。请确认应用正在播放，或停止后重新选择应用。':'正在等待应用声音…')
    if(signal.textContent!==message)signal.textContent=message
  }
  function report() {
    const r=current
    if(r.smart) {
      smartRecording.detail(r.record).catch(err=>{
        popup('检查录音',info(r.message||err.message),'',null,false,btn('smHistory','录音历史')+btn('recAgain','新录音'))
      })
      return
    }
    popup(r.state==='saved'?'录音已保存':'录音未完成',`<div id="recDialog" class="stack">
        <div class="row">${ill('sound')}<b class="grow wrap">${esc(r.label)}</b>${pill(clock(r.elapsed),'neutral')}</div>
        ${r.message?info(r.message,r.state==='saved'):''}
        ${r.path?`<div class="stack tight"><audio controls preload="metadata" aria-label="回听录音" src="${fileUrl(r.id,'recording')}"></audio>
          <b>录音文件</b><code class="recPath">${esc(r.path)}</code></div>`:''}
      </div>`,'',null,false,btn('recAgain','再录一段','',r.task?'':'primary')+(r.task?btn('recQueue','查看处理任务','queue','primary'):''))
  }
  return {button,refresh,setup,control:(op,data={})=>command('recordControl',{
    id:current.id,generation:current.generation,op,request:smartRecording.requestId(),...data})}
})()
function recorderButton(){return recorder.button()}
function watchRecorder(){
  document.addEventListener('visibilitychange',()=>{if(!document.hidden)recorder.refresh()})
  recorder.refresh()
}
