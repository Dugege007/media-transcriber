import {candidates, observed, readPage, sourceFor} from './candidates.mjs'
import {AudioProblem, durationOK, readSeconds, fetchTrack, verifyTrack} from './audio.mjs'
import {guard} from './guard.mjs'
import {takeUI} from './take-ui.mjs'
import {podcastUI} from './podcast-ui.mjs'

const $ = id => document.getElementById(id)
const launch = /^#(\d+)\/([a-f0-9-]{32,36})$/i.exec(location.hash)
const tab = launch ? Number(launch[1]) : -1
history.replaceState(null, '', location.pathname)
const take = takeUI(tab)
const podcast = podcastUI(tab)
const sites = await (await fetch('sources.json')).json()
let scope, selected, observer, timer, ended = false, extra = []
let job, result
function note(text, warning=false) {
  $('message').textContent = text
  $('message').classList.toggle('warn', warning)
}
function stopWatch() {
  clearTimeout(timer)
  if (observer) chrome.webRequest?.onBeforeRequest.removeListener(observer)
  observer = null
  $('watch').textContent = '观察重播 30 秒'
}
function reset() {
  job?.abort()
  job = null
  if (result) {
    $('listen').pause()
    $('listen').removeAttribute('src')
    $('listen').load()
    URL.revokeObjectURL(result.href)
    result = null
  }
  $('cancel').hidden = $('meter').hidden = true
  selected = null
  $('consent').checked = false
  $('get').disabled = true
  $('choice').hidden = $('result').hidden = true
}
function invalidate(text) {
  podcast.clear()
  take.scope(null,null)
  ended = true
  stopWatch()
  reset()
  scope = null
  extra = []
  $('watch').hidden = true
  $('scan').disabled = true
  $('list').replaceChildren()
  note(text, true)
}
const expired = () => invalidate('页面已切换或授权已失效。请回到目标页面，重新点击扩展。')
chrome.tabs.onRemoved.addListener(id => {if (id === tab) expired()})
chrome.tabs.onReplaced.addListener((added, removed) => {if (removed === tab) expired()})
chrome.tabs.onUpdated.addListener((id, change) => {
  if (id === tab && (change.status === 'loading' || change.url || change.discarded)) expired()
})
chrome.permissions.onRemoved.addListener(expired)
window.addEventListener('pagehide', () => invalidate('本次操作已结束。'))

async function read() {
  if (!launch || ended) throw Error()
  const target = {tabId:tab,documentIds:[launch[2]]}
  const [entry] = await chrome.scripting.executeScript({target,func:readPage,args:[Object.keys(sites)]})
  const page = entry?.result
  if (ended || !page || entry.frameId !== 0 || !entry.documentId ||
      scope && (entry.documentId !== scope.documentId || scope.origin !== page.origin)) throw Error()
  return {...page, documentId:entry.documentId, tab, source:sourceFor(sites,page.origin)}
}

function choose(row) {
  stopWatch()
  reset()
  selected = row
  note('已选：' + (row.leaf || row.title) + '。尚未传输。')
  $('choice').hidden = false
  $('site').textContent = row.host + ' · ' + row.ext.toUpperCase() + ' · 不含视频 · 需允许此域名'
  $('choice').scrollIntoView({block:'nearest'})
}
function show() {
  if (ended) return
  reset()
  const rows = candidates(scope.source, [...scope.rows, ...extra])
  let available = 0
  const list = $('list')
  list.replaceChildren()
  for (const row of rows) {
    const label = document.createElement('label')
    const radio = document.createElement('input')
    const description = document.createElement('div')
    const heading = document.createElement('b')
    const detail = document.createElement('small')
    radio.type = 'radio'
    radio.name = 'track'
    radio.disabled = !!row.problem
    if (!radio.disabled) available++
    label.className = row.problem ? 'item blocked' : 'item'
    const kind = {link:'下载链接', request:'重播请求', audio:'音频',video:'视频'}[row.kind]
    heading.textContent = row.title || row.leaf || kind + (row.slot ? ' ' + row.slot : '')
    const hints = [kind, row.ext?.toUpperCase(), row.lang || '语种待核',
      row.duration ? (row.duration / 1000).toFixed(1) + ' 秒' : '时长待核',
      row.playing ? '播放中' : '', row.count > 1 ? '已合并 ' + row.count + ' 次' : '']
    detail.textContent = row.problem || hints.filter(Boolean).join(' · ')
    if (!radio.disabled) radio.onchange = () => choose(row)
    description.append(heading, detail)
    label.append(radio, description)
    list.append(label)
  }
  note((rows.length ? '共 ' + rows.length + ' 条，可选 ' + available + ' 条。请自行核对节目和语种。' :
    '未发现独立音频。可先播放再刷新，或短时观察重播请求。') +
    (scope.limited ? '已达到检查上限。' : ''))
}

async function scan(initial=false) {
  podcast.clear()
  $('scan').disabled = true
  take.scope(null,null)
  stopWatch()
  extra = []
  reset()
  try {
    scope = await read()
    if (scope.protectedAudio) return invalidate('播放器带有保护标记，已停止。')
    const ticket = crypto.randomUUID()
    const [result] = await chrome.scripting.executeScript({
      target:{tabId:tab,documentIds:[scope.documentId]},func:guard,args:['query',null,ticket]
    })
    if (ended || result.documentId !== scope.documentId || result.frameId !== 0) throw Error()
    take.scope(scope.documentId,result.result,ticket)
    const archive = await podcast.open(scope,initial)
    if (ended) return
    $('scan').disabled = false
    if (!scope.source) {
      $('page').textContent = new URL(scope.origin).hostname
      if (archive) return note('归档只负责命名和分类，不判断是否已购买或已取得整期。')
      if (result.result === 'restricted') return note('仅使用获准的官方导出或本地文件。')
      return note(scope.video ?
        '此页没有已支持的独立音轨。可在上方录制获准的标签页声音。导入完整视频会同时传输画面和声音。' :
        '该网站不支持直接下载。可手动导入允许使用的本地文件。')
    }
    $('page').textContent = scope.source.name + ' · ' + new URL(scope.origin).hostname
    $('scan').disabled = false
    $('watch').hidden = false
    show()
  } catch {
    $('page').textContent = '无法检查页面'
    invalidate('请在普通的 HTTPS 网页上点击扩展，并允许读取当前页。')
  }
}

async function watch() {
  if (observer) {stopWatch();show();return}
  const initial = scope
  const urls = Object.keys(scope.source.audio).map(domain => 'https://' + domain + '/*')
  const rights = {permissions:['webRequest'], origins:[...new Set([scope.origin + '/*',...urls])]}
  try {
    if (!await chrome.permissions.request(rights))
      return note('未获观察权限，未监听请求。可以继续使用可见候选。',true)
    if (ended || scope !== initial) return
    const current = await read()
    if (current.protectedAudio) return invalidate('播放器带有保护标记，已停止。')
    if (ended || scope !== initial || observer) return
    reset()
    $('list').replaceChildren()
    const start = Date.now(), interval = {...scope, start, stop:start + 30000}
    extra = []
    observer = detail => {
      if (ended || scope !== initial || extra.length >= 120) return
      const match = observed(detail,interval,Date.now())
      if (match) extra.push(match)
    }
    chrome.webRequest.onBeforeRequest.addListener(observer,
      {tabId:tab,urls,types:['media','xmlhttprequest']})
    $('watch').textContent = '结束观察'
    note('请在原页面重新播放，30 秒后自动停止。只观察此页的媒体请求。')
    timer = setTimeout(() => {stopWatch();show()},30000)
  } catch {
    stopWatch()
    note('无法观察重播，请重新确认来源和权限。',true)
  }
}
$('watch').onclick = watch
$('scan').onclick = ()=>scan()
$('revoke').onclick = async () => {
  invalidate('已结束检查。')
  try {
    await take.revoke()
    const {optional_host_permissions:origins,optional_permissions:permissions} = chrome.runtime.getManifest()
    await chrome.permissions.remove({origins,permissions})
    note('已撤销可选权限。请关闭此窗口，离开原网站后当前页临时权限失效。')
  } catch { note('请在扩展管理中核对可选权限是否已撤销。',true) }
}
$('consent').onchange = () => {
  if (!$('consent').checked) job?.abort()
  $('get').disabled = !$('consent').checked || !selected || !!job
}
$('cancel').onclick = () => job?.abort()

async function currentSource(initial, row) {
  const latest = await read()
  if (ended || latest.protectedAudio || scope !== initial || row !== selected) throw new AudioProblem('请刷新并重新选择音轨')
  const signature = rows => JSON.stringify(rows.map(x => [x.kind,x.slot,x.title,x.url,x.lang,x.problem]))
  const before = signature(initial.rows)
  const after = signature(latest.rows)
  const match = candidates(latest.source,[...latest.rows,...extra]).find(x => x.url === row.url)
  if (before !== after || !match || match.problem || match.host !== row.host ||
      match.ext !== row.ext || match.lang !== row.lang ||
      (row.duration && match.duration && !durationOK(row.duration/1000,match.duration/1000)))
    throw new AudioProblem('播放来源已变化，请刷新并重新选择')
  return match
}

function completeness() {
  const full = readSeconds($('length').value.trim())
  const lengthOK = result && result.expected && full && durationOK(result.seconds,full)
  $('complete').disabled = !lengthOK
  if (!lengthOK) $('complete').checked = false
  const whole = Boolean(lengthOK && $('complete').checked)
  $('basis').textContent = whole ? '按你核对的整期保存。' : !result?.expected ?
    '服务器未声明长度，只能按片段保存。' : full && !lengthOK ?
    '与填写的节目时长不一致，只能按片段保存。' :
    '已验证独立文件。缺少整期依据时按片段保存。'
  $('save').textContent = whole ? '保存已核对整期' : '保存为片段'
  return whole
}
$('length').oninput = $('lang').onchange = () => {
  $('complete').checked = false
  completeness()
}
$('complete').onchange = completeness
for (const button of document.querySelectorAll('[data-point]')) {
  button.onclick = async () => {
    if (!result) return
    const player = $('listen')
    const pos = Number(button.dataset.point)
    player.currentTime = pos === 1 ? Math.max(0,result.seconds-5) : pos*result.seconds
    try {await player.play()} catch {note('回听未能开始，请检查浏览器音频支持。',true)}
  }
}
function ready(file, row, seconds, elapsed) {
  const href = URL.createObjectURL(file.blob)
  result = {...file, href, seconds, row}
  $('listen').src = href
  $('details').textContent = row.ext.toUpperCase() + ' · ' + seconds.toFixed(2) + ' 秒 · ' +
    file.received.toLocaleString('zh-CN') + ' 字节 · 用时 ' + elapsed.toFixed(1) + ' 秒'
  $('length').value = ''
  $('lang').value = row.lang.split('-')[0]
  if (!$('lang').value) $('lang').value = 'auto'
  $('complete').checked = false
  completeness()
  $('choice').hidden = true
  $('result').hidden = false
  $('result').scrollIntoView({block:'nearest'})
  note('已在本机核对音频文件，未发送到其他服务。')
}
$('save').onclick = async () => {
  if (!result || ended || $('save').disabled) return
  const pending = result
  $('save').disabled = true
  try {
    await currentSource(scope,selected)
    if (ended || pending !== result) return
    const link = document.createElement('a')
    link.href = result.href
    link.download = (completeness() ? '已核对整期' : '片段') + '-' + $('lang').value +
      '-' + crypto.randomUUID().slice(0,8) + '.' + result.row.ext
    link.click()
    note('已交给浏览器保存。请在下载列表确认。')
  } catch {
    if (!ended && pending === result) invalidate('来源或权限变化，未保存。请回原页重新检查。')
  } finally {
    $('save').disabled = false
  }
}
$('get').onclick = async () => {
  if (job || !selected || !$('consent').checked || ended || result) return
  const source = scope, row = selected
  const operation = job = new AbortController()
  const {signal} = operation
  const rights = {origins:['https://' + row.host + '/*']}
  $('get').disabled = true
  $('cancel').hidden = false
  let timeout
  try {
    if (!await chrome.permissions.request(rights)) throw new AudioProblem('未获资源域授权，未下载')
    signal.throwIfAborted()
    await navigator.locks.request('web-audio',{ifAvailable:true}, async lock => {
      if (!lock) throw new AudioProblem('已有音轨正在处理，请稍后再试')
      const match = await currentSource(source,row)
      signal.throwIfAborted()
      const start = performance.now()
      timeout = setTimeout(() => operation.abort('timeout'), 180000)
      note('正在读取所选音频…')
      const bar = $('meter')
      bar.removeAttribute('value')
      bar.hidden = false
      const file = await fetchTrack(source.source,match,signal,(n,total) => {
        if (total && !signal.aborted) {bar.max = total;bar.value = n}
      })
      signal.throwIfAborted()
      note('正在本机核对封装、解码时长和声音…')
      const seconds = await verifyTrack(file,match,signal)
      await currentSource(source,row)
      if (!await chrome.permissions.contains(rights)) throw new AudioProblem('授权已变化，请重新选择')
      signal.throwIfAborted()
      ready(file, match, seconds, (performance.now()-start)/1000)
    })
  } catch (error) {
    if (job === operation && !ended) note(signal.aborted ?
      (signal.reason === 'timeout' ? '处理超时，已停止。' : '已取消，未保存。') :
      error instanceof AudioProblem ? error.message : '无法获取或解码。请核对网络、重定向和音频格式。', true)
  } finally {
    clearTimeout(timeout)
    if (job === operation) {
      job = null
      $('cancel').hidden = $('meter').hidden = true
      $('get').disabled = !$('consent').checked || !selected
    }
  }
}
await scan(true)
