import {listen} from './take.mjs'
const $ = id => document.getElementById(id)
const call = (op,fields={}) => chrome.runtime.sendMessage({to:'worker',op,...fields})
const messages = {
  rescan:'下一次录音前请刷新候选，重新核对播放器和集次。',
  player:'先在原页面播放一个有声的音频或视频，再刷新。只支持主页面上的单个播放器。',
  restricted:'此页面可能包含受限内容，已停用录音。',
  changed:'播放来源、进度或页面已变化，下一次录音前请刷新候选。',
  failed:'无法录制或访问暂存。请检查浏览器版本、可用空间和授权，再从原页点击扩展。',
  occupied:'已有录音，请先核对并清除上一段。',
  interrupted:'录音中断或缺少末块，暂存可能不完整。',
  gap:'系统休眠或长时间无响应，已停止。',
  capacity:'达到时长或存储上限，已停止。',
  closed:'原标签页已关闭。',
  lost:'失去媒体流或设备连接。',
  revoked:'权限已撤销。',
  manual:'录音已停止，已收到末块。'
}
function clock(ms) {
  const n = Math.floor(ms/1000)
  return [Math.floor(n/3600),Math.floor(n/60)%60,n%60].map(i=>String(i).padStart(2,'0')).join(':')
}
export function takeUI(tab) {
  let available, doc, ticket, pending = false, error = '', state = {}, tick, url, loaded
  let lastSignal = 0
  const clear = () => {
    if (url) {
      $('replay').pause()
      $('replay').removeAttribute('src')
      $('replay').load()
      URL.revokeObjectURL(url)
    }
    url = loaded = null
  }
  function render() {
    const mode = state.live ? 'live' : state.id ? 'review' : 'arm'
    const ready = available === 'ready' && !!doc && !pending && !state.busy
    $('take').hidden = !available && !error && !state.id && !state.busy
    $('take').dataset.mode = mode
    $('take-title').textContent = {arm:'录制当前标签页',live:'标签页录音中',review:'待核对的录音'}[mode]
    for (const id of ['arm','live','review']) $(id).hidden = id !== mode
    $('arm').hidden ||= !ready && !pending
    $('clock').textContent = state.id ? clock(state.elapsed) : ''
    $('record').disabled = !ready || !$('rights').checked
    $('stop').disabled = pending || !!state.stopping
    $('level').value = Math.min(1,Math.sqrt(state.peak || 0))
    $('export').disabled = !url || pending
    $('discard').disabled = pending
    $('replay').hidden = !url
    const text = $('take-note')
    const quiet = state.live && state.elapsed - lastSignal > 6500
    text.classList.toggle('warn',!!error || !!quiet || mode === 'review' && state.reason !== 'manual')
    if (error) text.textContent = messages[error] || messages.failed
    else if (state.busy || pending) text.textContent = '正在处理录音，请稍候…'
    else if (mode === 'arm') text.textContent = ready ?
      '只取所选标签内的全部声音。关闭本窗口仍会录制，再点扩展可停止。换页、拖动进度或切换节目会停录。' :
      messages[available] || ''
    else if (mode === 'live') text.textContent = state.stopping ? '正在保存最后一块声音…' :
      quiet ? '最近未检测到明显声音。请核对原标签的音量和播放状态。' :
      (state.bytes/1048576).toFixed(2) + ' MiB · 原标签仍在录制。请在结束时手动停止。'
    else text.textContent = (messages[state.reason] || messages.interrupted) + (state.bytes ?
      ' 共 ' + state.bytes.toLocaleString('zh-CN') + ' 字节，请回听并核对首尾。' : ' 没有可保存的声音。')
  }
  async function refresh() {
    clearTimeout(tick)
    if (pending) return
    try {
      const row = await call('state')
      if (pending) return
      if (row.error) throw Error()
      if (row.id && row.id !== state.id) {
        error = ''
        lastSignal = row.elapsed
        $('rights').checked = false
      }
      if (row.peak > 5/32768) lastSignal = row.elapsed
      state = row
      if (loaded !== state.id) clear()
      if (!state.live && state.bytes && !url) {
        const file = await listen(state.id)
        loaded = state.id
        url = URL.createObjectURL(file)
        $('replay').src = url
      }
    } catch {error = 'failed'}
    render()
    if (!pending) tick = setTimeout(refresh,state.live || state.busy ? 600 : 2000)
  }
  async function request(op,fields) {
    if (pending) return
    pending = true
    clearTimeout(tick)
    $('rights').checked = false
    render()
    try {
      error = (await call(op,fields)).error || ''
    } catch {error = 'failed'}
    pending = false
    await refresh()
  }
  $('rights').onchange = render
  $('record').onclick = () => {
    if (doc && ticket && available === 'ready' && $('rights').checked) {
      available = 'rescan'
      request('start',{tab,documentId:doc,ticket})
    }
  }
  $('stop').onclick = () => request('stop',{id:state.id})
  $('discard').onclick = () => {
    if (confirm('清除这段录音的浏览器暂存？尚未下载的录音将无法恢复。')) request('discard',{id:state.id})
  }
  $('export').onclick = () => {
    if (!url || loaded !== state.id || state.live) return
    const a = document.createElement('a')
    a.href = url
    a.download = '标签录音-待核片段-' + state.id.slice(0,8) + '.webm'
    a.click()
  }
  window.addEventListener('pagehide',() => {clearTimeout(tick);clear()})
  refresh()
  return {
    scope(documentId,status,selection) {
      doc = documentId
      ticket = selection
      available = status
      error = ''
      $('rights').checked = false
      render()
    },
    revoke:() => call('revoke')
  }
}
