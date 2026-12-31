// Executed in the isolated world. Keep the DOM reference and the precise
// (potentially signed) player URL there. The extension receives only a verdict.
export function guard(mode, id, ticket) {
  const key = '__transcriberGuard'
  const previous = globalThis[key]
  if (mode === 'clear') {
    if (previous?.id === id) previous.clear()
    return true
  }
  if (mode === 'check') return previous?.id === id && previous.check()
  if (location.protocol !== 'https:' || location.port || location.username || location.password ||
      /(^|\.)xiaoyuzhoufm\.com$/i.test(location.hostname)) return 'restricted'
  const players = Array.from(document.querySelectorAll('video,audio'))
  const playing = players.filter(n => !n.paused && !n.ended)
  const blocked = /付费|仅限会员|会员专享|试看|试听|私房课|广告中|\b(?:preview|trial|drm|premium|teaser|trailer|ad|ads|advert)\b/i
  if (players.some(n => n.mediaKeys) || blocked.test(document.title)) return 'restricted'
  if (playing.length !== 1) return 'player'
  const node = playing[0]
  if (blocked.test([node.title,node.id,node.className,node.getAttribute('aria-label'),
    node.currentSrc.split(/[?#]/)[0].replace(/[_-]/g,' ')].join(' '))) return 'restricted'
  if (node.muted || !node.volume || node.error || !node.currentSrc ||
      !/^(?:blob:)?https:\/\//i.test(node.currentSrc)) return 'player'
  const page = location.href, source = node.currentSrc
  const identity = () => navigator.mediaSession?.metadata?.title || document.title
  const title = identity()
  if (blocked.test(title)) return 'restricted'
  // Bind consent to the player and episode seen during the scan, including
  // players which change episode in place without a top-level navigation.
  const choice = key+'Selection'
  if (mode === 'query') {
    const expires = performance.now()+300000
    globalThis[choice] = {ticket,matches:current => performance.now() < expires &&
      node === current && node.currentSrc === source && page === location.href && identity() === title}
    setTimeout(() => {
      if (globalThis[choice]?.ticket === ticket) delete globalThis[choice]
    },300000)
    return 'ready'
  }
  const seen = globalThis[choice]
  if (mode !== 'arm' || !ticket || seen?.ticket !== ticket || !seen.matches(node)) return 'changed'
  delete globalThis[choice]
  previous?.clear()
  const controller = new AbortController()
  const options = {capture:true,signal:controller.signal}
  function clear() {
    controller.abort()
    if (globalThis[key]?.id === id) delete globalThis[key]
  }
  function stop() {
    clear()
    try {chrome.runtime.sendMessage({to:'worker',op:'boundary',id}).catch(() => {})} catch {}
  }
  function check() {
    return node.isConnected && node.currentSrc === source && location.href === page && identity() === title &&
      !node.error && !node.ended && !node.mediaKeys && !node.muted && node.volume > 0 &&
      !blocked.test(document.title) && !Array.from(document.querySelectorAll('audio,video'))
        .some(n => n !== node && (!n.paused || n.mediaKeys))
  }
  for (const event of ['encrypted','emptied','loadstart','ended','error','abort','seeking'])
    node.addEventListener(event,stop,options)
  for (const event of ['pagehide','popstate','hashchange'])
    window.addEventListener(event,stop,options)
  document.addEventListener('freeze',stop,options)
  document.addEventListener('play',e => {if (e.target !== node) stop()},options)
  globalThis[key] = {id,clear,check}
  return 'ready'
}
