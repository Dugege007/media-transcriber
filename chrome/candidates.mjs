// This function runs in an isolated world in the top document only. Never copy
// page text, query strings, credentials or arbitrary links into the panel.
export function readPage(hosts) {
  if (location.protocol !== 'https:' || location.port || location.username || location.password)
    return null
  if (!hosts.includes(location.hostname))
    return {origin:location.origin,rows:[],video:!!document.querySelector('video')}
  const rows = []
  const limit = 120
  function add(raw, node, kind, lang, protectedAudio = false, slot = '') {
    if (rows.length >= limit) return
    let url = '', problem = ''
    if (!raw) problem = '还没有地址，播放后刷新'
    else if (raw.startsWith('blob:')) problem = '临时音源，可尝试观察重播'
    else {
      try {
        const u = new URL(raw, document.baseURI)
        if (u.protocol !== 'https:' || u.username || u.password || u.port ||
            u.href.length > 2048 || /[?#]/.test(u.href)) problem = '地址受限或含临时参数'
        else url = u.href
      } catch { problem = '地址无法识别' }
    }
    if (protectedAudio) problem = '存在保护标记，不能获取'
    const title = String(node?.getAttribute('aria-label') || node?.title ||
      (kind === 'link' ? node?.textContent : '') || '').trim().slice(0, 92)
    const label = title.replace(/[\x00-\x1f\u202a-\u202e\u2066-\u2069]/gi,' ')
    const duration = Number.isFinite(node?.duration) && node.duration > 0 ?
      Math.round(node.duration * 1000) : null
    if (!problem && /(?:试看|试听|预览|广告|仅限|付费|会员|\b(?:ad|ads|advert|preview|sample|teaser|trailer|promo|drm)\b)/i.test(
      [label, node?.className, node?.id, url.replace(/[_-]/g,' ')].join(' ')))
      problem = '可能是广告、试听或受限内容'
    rows.push({url, problem, kind, title:/[?&=]|https?:|www\.|@/.test(label) ? '' : label,
      lang: /^[a-z]{2,3}(-[a-z]{2,4})?$/i.test(lang) ? lang.toLowerCase() : '',
      duration, playing:node?.paused === false, slot})
  }
  let index = 0
  for (const node of document.querySelectorAll('audio,video')) {
    if (rows.length >= limit) break
    const kind = node.localName, slot = String(++index)
    const language = node.lang || ''
    const active = node.currentSrc || node.getAttribute('src')
    const sources = Array.from(node.querySelectorAll('source[src]')).slice(0, limit)
    if (active || !sources.length) {
      const selected = sources.find(source => source.src === active)
      add(active, node, kind, selected?.lang || language, !!node.mediaKeys, slot)
    }
    for (const s of sources) {
      if (s.src !== active) add(s.getAttribute('src'), node, kind, s.lang || language, !!node.mediaKeys, slot)
    }
  }
  for (const a of document.querySelectorAll('a[href]')) {
    if (rows.length >= limit) break
    if (/\.(?:mp3|m4a)(?:$|[?#])/i.test(a.getAttribute('href')) && a.getClientRects().length)
      add(a.href, a, 'link', a.hreflang || a.lang || '')
  }
  return {origin:location.origin, rows, limited:rows.length >= limit,
    protectedAudio: /试听|试看|仅限会员|付费|会员专享|\b(?:preview|trial|drm|premium)\b/i.test(document.title) ||
      Array.from(document.querySelectorAll('audio,video')).some(n => !!n.mediaKeys)}
}

export function sourceFor(sites, origin) {
  try {
    const u = new URL(origin)
    if (u.protocol === 'https:' && u.origin === origin && !u.port && Object.hasOwn(sites,u.hostname))
      return sites[u.hostname]
  } catch {}
  return null
}

export function classify(source, row) {
  if (!source) return {problem:'此页面暂未获支持'}
  if (row.problem) return {problem:row.problem}
  let u
  try { u = new URL(row.url) } catch { return {problem:'没有有效地址'} }
  const blocked = {problem:'地址受限或域名未获支持'}
  if (u.protocol !== 'https:' || u.href !== row.url || u.href.length > 2048 ||
      u.username || u.password || u.port || /[?#]/.test(u.href) ||
      !Object.hasOwn(source.audio,u.hostname) ||
      !source.audio[u.hostname].some(prefix=>u.pathname.startsWith(prefix)) ||
      /%(?!20)|\/\/|[;@=]/i.test(u.pathname)) return blocked
  if (/\.(?:m3u8|mpd)$/i.test(u.pathname)) return {problem:'仅发现清单，暂不支持分片'}
  if (row.kind === 'video' || /\.(?:mp4|webm|mov)$/i.test(u.pathname))
    return {problem:'含画面的视频会增加流量。如有授权，可录制此标签页或导入完整文件。'}
  const ext = /\.(mp3|m4a)$/i.exec(u.pathname)?.[1].toLowerCase()
  if (!ext) return {problem:'暂只支持独立 MP3 或 M4A'}
  if (/(?:^|[\/_. -])(ad|ads|advert|preview|trial|sample|teaser|trailer|promo|drm|private|token|signature)(?:[\/_. -]|$)/i.test(u.pathname))
    return {problem:'可能是广告、试听或受限内容'}
  return {host:u.hostname, ext, leaf:u.pathname.split('/').pop().replaceAll('%20',' ').slice(-86)}
}

export function candidates(source, rows) {
  const found = new Map()
  for (const row of rows) {
    const id = row.url || '#' + found.size
    const old = found.get(id)
    const check = classify(source, row)
    if (!old) found.set(id, {...row, ...check, count:1})
    else {
      old.count++
      old.playing ||= row.playing
      old.title ||= row.title
      if (row.lang && old.lang && row.lang !== old.lang) old.problem = '同一地址标有不同语种，需人工核对'
      if (old.duration && row.duration && Math.abs(old.duration - row.duration) > 650)
        old.problem = '同一地址标有不同时长，需人工核对'
      old.lang ||= row.lang
      old.duration ||= row.duration
      // Another link or Range request must never remove a restriction.
      if (check.problem) old.problem = check.problem
    }
  }
  return Array.from(found.values())
}

export function observed(request, scope, now) {
  if (request.tabId !== scope.tab || !scope.documentId ||
      request.documentId !== scope.documentId || request.frameId !== 0 ||
      request.initiator !== scope.origin || request.method !== 'GET' ||
      !['media','xmlhttprequest'].includes(request.type) ||
      !Number.isFinite(request.timeStamp) || request.timeStamp < scope.start || request.timeStamp > scope.stop ||
      now > scope.stop || !/\.(mp3|m4a|mp4|m3u8|mpd)(?:$|[?#])/i.test(request.url)) return null
  const row = {kind:'request',url:request.url, lang:'', title:'', playing:false, duration:null}
  if (classify(scope.source,row).problem) return null
  return row
}
