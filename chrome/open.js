import {guard} from './guard.mjs'
import {current,discard} from './take.mjs'

// No persistent content script. A separate panel survives a return to the player.
chrome.action.onClicked.addListener(async tab => {
  if (Number.isInteger(tab.id)) {
    let target = ''
    try {
      const [frame] = await chrome.scripting.executeScript({
        target:{tabId:tab.id,frameIds:[0]},func:() => location.protocol === 'https:'
      })
      if (frame?.result && frame.documentId) target = '#' + tab.id + '/' + frame.documentId
    } catch {} // Still expose stop and recovery on an unsupported tab.
    chrome.windows.create({
      url: chrome.runtime.getURL('panel.html' + target),
      type: 'popup', width: 506, height: 748, focused: true
    })
  }
})

const page = name => chrome.runtime.getURL(name)
const send = (op,fields={}) => chrome.runtime.sendMessage({to:'capture',op,...fields})
const contexts = () => chrome.runtime.getContexts({
  contextTypes:['OFFSCREEN_DOCUMENT'],documentUrls:[page('capture.html')]
})
let starting
async function probe({tab,documentId,id,ticket},mode) {
  const [entry] = await chrome.scripting.executeScript({
    target:{tabId:tab,documentIds:[documentId]},func:guard,args:[mode,id,ticket || null]
  })
  if (entry?.frameId !== 0 || entry.documentId !== documentId) throw Error()
  return entry.result
}
async function badge(live) {
  if (live) await chrome.action.setBadgeBackgroundColor({color:'#B23128'})
  await chrome.action.setBadgeText({text:live ? 'REC' : ''})
}
async function state() {
  if (starting) return {busy:true}
  if ((await contexts()).length) {
    const running = await send('state')
    if (running?.live) return running
  }
  const row = await current()
  // A killed offscreen document cannot send its normal "finished" message.
  if (row && !row.reason && !starting) await badge(false)
  return row ? {...row,reason:row.reason || 'interrupted'} : {}
}
function stop(reason,fields={}) {
  if (starting && (fields.tab === undefined || fields.tab === starting.tab) &&
      (!fields.id || fields.id === starting.id)) starting.cancelled = true
  return send('stop',{...fields,reason}).catch(() => {})
}
async function start({tab,documentId,ticket}) {
  if (!Number.isInteger(tab) || tab < 0 || typeof documentId !== 'string' || !ticket) return {error:'changed'}
  if ((await state()).id) return {error:'occupied'}
  const item = starting = {tab,documentId,ticket,id:crypto.randomUUID()}
  let active = false
  try {
    const verdict = await probe(item,'arm')
    if (verdict !== 'ready') return {error:verdict || 'changed'}
    if (!(await contexts()).length) {
      await chrome.offscreen.createDocument({
        url:'capture.html',reasons:['USER_MEDIA'],justification:'按用户选择录制一个标签页的声音，并保持原有收听。'
      })
    }
    if (item.cancelled || !await probe(item,'check')) return {error:'changed'}
    const streamId = await chrome.tabCapture.getMediaStreamId({targetTabId:tab})
    if (item.cancelled) return {error:'changed'}
    const result = await send('start',{tab,documentId,id:item.id,streamId})
    active = result?.live
    if (!active) return {error:result?.error || 'failed'}
    await badge(true)
    if (item.cancelled || !await probe(item,'check')) {
      await stop('changed',{id:item.id})
      return {error:'changed'}
    }
    return result
  } catch {
    if (active) await stop('changed',{id:item.id})
    return {error:'failed'}
  } finally {
    starting = null
    if (!active) {
      await probe(item,'clear').catch(() => {})
      if (!(await state().catch(() => ({}))).live && (await contexts()).length)
        await chrome.offscreen.closeDocument().catch(() => {})
    }
  }
}
const exclusive = task => navigator.locks.request('take-control',{ifAvailable:true},
  lock => lock ? task() : {error:'occupied'})
async function panel(msg) {
  if (msg.op === 'start') return exclusive(() => start(msg))
  if (msg.op === 'state') return state()
  if (msg.op === 'revoke') {await stop('revoked');return {}}
  if (typeof msg.id !== 'string') return {error:'changed'}
  if (msg.op === 'stop') {await stop('manual',{id:msg.id});return {}}
  if (msg.op === 'discard') return exclusive(async () => {
    const row = await state()
    if (row.live || row.id !== msg.id) return {error:'changed'}
    await discard(msg.id)
    return {}
  })
  return {error:'changed'}
}
async function monitor(msg) {
  if (msg.op === 'check') return {valid:await probe(msg,'check').catch(() => false)}
  if (msg.op === 'finished') {
    await probe(msg,'clear').catch(() => {})
    await badge(false)
    // A new take cannot begin until the pending take has been acknowledged.
    await navigator.locks.request('take-control',async () => {
      if ((await contexts()).length && !(await send('state'))?.live)
        await chrome.offscreen.closeDocument()
    })
  }
  return {}
}
chrome.runtime.onMessage.addListener((msg,sender,reply) => {
  if (sender.id !== chrome.runtime.id || msg?.to !== 'worker') return
  let task
  if (msg.op === 'boundary' && sender.frameId === 0 && sender.tab && sender.documentId &&
      typeof msg.id === 'string') {
    task = stop('changed',{tab:sender.tab.id,id:msg.id,documentId:sender.documentId})
  } else if (sender.url?.split('#')[0] === page('panel.html')) task = panel(msg)
  else if (sender.url === page('capture.html')) task = monitor(msg)
  if (!task) return
  task.then(result => reply(result || {}),() => reply({error:'failed'}))
  return true
})
chrome.tabs.onRemoved.addListener(tab => stop('closed',{tab}))
chrome.tabs.onReplaced.addListener((added,tab) => stop('changed',{tab}))
chrome.tabs.onUpdated.addListener((tab,change) => {
  if (change.status === 'loading' || change.url || change.discarded) stop('changed',{tab})
})
chrome.permissions.onRemoved.addListener(() => stop('revoked'))
chrome.tabCapture.onStatusChanged.addListener(async ({tabId:tab,status}) => {
  if (status === 'stopped' || status === 'error') {
    await stop('lost',{tab})
    if (!starting && !(await contexts()).length) await badge(false)
  }
})
