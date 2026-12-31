import {append,begin,finish,limit} from './take.mjs'

// Offscreen document. Only the worker can request a tab stream. No microphone,
// video track, network endpoint or playback through a second media element.
let active
async function startup(promise) {
  let timer
  try {
    return await Promise.race([promise,new Promise((_,reject) => {
      timer = setTimeout(() => reject(Error()),12000)
    })])
  } finally {clearTimeout(timer)}
}
const notify = (item,op) => chrome.runtime.sendMessage({
  to:'worker',op,id:item.id,tab:item.tab,documentId:item.documentId
})
const age = item => item.started ? Math.round(performance.now()-item.started) : 0
function snapshot(item) {
  if (!item) return {}
  let peak = 0
  if (item.analyser) {
    const data = new Float32Array(item.analyser.fftSize)
    item.analyser.getFloatTimeDomainData(data)
    for (const n of data) peak = Math.max(peak,Math.abs(n))
  }
  return {live:true,id:item.id,elapsed:item.elapsed ?? age(item),peak,
    stopping:!!item.reason,bytes:item.row.bytes,count:item.row.count}
}
function release(item) {
  if (item.released) return
  item.released = true
  clearInterval(item.clock)
  item.stream?.getTracks().forEach(track => track.stop())
  item.context?.close().catch(() => {})
}
function stop(item,reason) {
  if (item !== active || item.reason) return
  item.beforeStop = item.events
  item.reason = reason
  item.elapsed = age(item)
  clearInterval(item.clock)
  if (item.recorder?.state === 'recording') {
    item.recorder.stop()
    release(item)
  }
}
async function sealed(item) {
  release(item)
  await item.pending
  const reason = item.failure || (item.row.count > item.beforeStop ? item.reason : null) || 'interrupted'
  try {await finish(item.id,reason,item.elapsed ?? age(item))} catch {
    // The last atomic counters remain readable as an interrupted take.
  }
  if (item === active) active = null
  notify(item,'finished').catch(() => {})
}
function store(item,blob) {
  if (!blob.size || item.failure) return
  if (item.total + blob.size > limit || item.backlog >= 8) {
    item.failure = 'capacity'
    stop(item,'capacity')
    return
  }
  item.total += blob.size
  item.backlog++
  const elapsed = age(item)
  item.pending = item.pending.then(async () => {
    if (!item.writeFailed) item.row = await append(item.id,blob,elapsed)
  }).catch(() => {
    item.writeFailed = true
    item.failure = 'capacity'
    stop(item,'capacity')
  }).finally(() => {item.backlog--})
}
function supervise(item) {
  let last = Date.now(), checked = last, waiting = false
  item.clock = setInterval(async () => {
    const now = Date.now()
    const gap = now-last
    last = now
    if (gap < 0 || gap > 7000 || now-checked > 7000) return stop(item,'gap')
    if (age(item) >= 3*3600*1000) return stop(item,'capacity')
    if (item.stream.getAudioTracks()[0]?.readyState !== 'live' || item.context.state !== 'running')
      return stop(item,'lost')
    if (waiting) return
    waiting = true
    const result = await notify(item,'check').catch(() => null)
    if (!result?.valid) return stop(item,'changed')
    checked = Date.now()
    waiting = false
  },1000)
}
async function start({id,tab,documentId,streamId}) {
  if (active) return {error:'occupied'}
  const row = {id,count:0,bytes:0,elapsed:0}
  const item = active = {id,tab,documentId,row,pending:Promise.resolve(),backlog:0,total:0}
  try {
    const mimeType = 'audio/webm;codecs=opus'
    if (!MediaRecorder.isTypeSupported(mimeType)) throw Error()
    item.stream = await startup(navigator.mediaDevices.getUserMedia({
      video:false,audio:{mandatory:{chromeMediaSource:'tab',chromeMediaSourceId:streamId}}
    }).then(stream => {
      if (active === item && !item.reason) return stream
      stream.getTracks().forEach(track => track.stop())
      throw Error()
    }))
    if (item.stream.getTracks().length !== 1 || item.stream.getAudioTracks().length !== 1)
      throw Error()
    item.context = new AudioContext()
    item.analyser = item.context.createAnalyser()
    item.source = item.context.createMediaStreamSource(item.stream)
    item.source.connect(item.analyser).connect(item.context.destination)
    await startup(item.context.resume())
    const recorder = item.recorder = new MediaRecorder(item.stream,{mimeType,audioBitsPerSecond:96000})
    if (item.reason || !(await startup(notify(item,'check')))?.valid) throw Error()
    await begin(row)
    if (item.reason) throw Error()
    recorder.ondataavailable = e => {
      item.events++
      store(item,e.data)
    }
    item.events = 0
    recorder.onstop = () => sealed(item)
    recorder.onerror = () => stop(item,'lost')
    item.stream.getAudioTracks()[0].onended = () => stop(item,'lost')
    item.started = performance.now()
    recorder.start(1000)
    supervise(item)
    return snapshot(item)
  } catch {
    release(item)
    active = null
    return {error:'failed'}
  }
}
chrome.runtime.onMessage.addListener((msg,sender,respond) => {
  if (msg?.to !== 'capture' || sender.id !== chrome.runtime.id || sender.tab ||
      sender.url && sender.url !== chrome.runtime.getURL('open.js')) return
  if (msg.op === 'start') {
    start(msg).then(respond,() => respond({error:'failed'}))
    return true
  }
  if (msg.op === 'stop' && active && (msg.tab === undefined || msg.tab === active.tab) &&
      (!msg.id || msg.id === active.id) && (!msg.documentId || msg.documentId === active.documentId)) {
    stop(active,msg.reason)
  }
  respond(snapshot(active))
})
