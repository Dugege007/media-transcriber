// Episode metadata is separate from download authorization. No account APIs.
import {AudioProblem,inspectLocalM4a} from './audio.mjs'

export const HELPER_ID = 'lmjnegcaeklhafolokijcfjliaokphfk'
export const PUBLIC_AUDIO = {audio:{'media.xyzcdn.net':['/']}}
export const OFFICIAL = 'https://www.xiaoyuzhoufm.com'
export const ORIGINS = ['https://xyz.sorosliu.xyz','https://www.xiaoyuzhoufm.com','https://xiaoyuzhoufm.com']
const types = {
  mp3:['audio/mpeg','audio/mp3'], m4a:['audio/mp4','audio/x-m4a','audio/m4a'],
  aac:['audio/aac','audio/x-aac'], wav:['audio/wav','audio/x-wav','audio/wave'],
  flac:['audio/flac','audio/x-flac'], ogg:['audio/ogg','application/ogg'],
  opus:['audio/opus','audio/ogg']
}
export function audioSuffix(name,mime) {
  const ext = /\.([a-z0-9]{2,5})$/i.exec(name || '')?.[1].toLowerCase()
  const type = String(mime || '').split(';')[0].trim().toLowerCase()
  if (!Object.hasOwn(types,ext)) return ''
  return !type || type === 'application/octet-stream' || types[ext].includes(type) ? ext : ''
}

export function helperAudio(item) {
  if (item.byExtensionId !== HELPER_ID || item.incognito || !Number.isInteger(item.id) || item.id < 0) return ''
  return audioSuffix(item.filename,item.mime)
}

export function titleParts(name) {
  const title = String(name || '').trim().replace(/\.(?:mp3|m4a|aac|wav|flac|ogg|opus)$/i,'').trim()
  const show = /^(?:vol\.?\s*\d+|第\s*\d+\s*期)\s+(.{2,40}?)\s+[-–—]\s+\S/iu.exec(title)?.[1] || ''
  return {title,show}
}

// Selecting a file never grants access to its parent directory. Identify formats
// by header, not the MIME inferred by Windows from a possibly wrong suffix.
export async function localAudioType(file) {
  if (!file || !audioSuffix(file.name) || file.size < 12) return ''
  const bytes = async (start,n)=>new Uint8Array(await file.slice(start,start+n).arrayBuffer())
  const head = await bytes(0,12)
  const chars = String.fromCharCode(...head)
  if (chars.slice(4,8) === 'ftyp') {
    try {return await inspectLocalM4a(file) > 0 ? 'm4a' : ''} catch {return ''}
  }
  if (chars.startsWith('RIFF') && chars.endsWith('WAVE') && file.size > 44) return 'wav'
  if (chars.startsWith('fLaC') && file.size > 42) return 'flac'
  if (chars.startsWith('OggS') && file.size >= 36) {
    const page = await bytes(0,27)
    const packet = String.fromCharCode(...await bytes(27+page[26],8))
    if (packet === 'OpusHead') return 'opus'
    if (packet.startsWith('\x01vorbis')) return 'ogg'
    return ''
  }
  let at = 0
  if (chars.startsWith('ID3')) {
    if (![2,3,4].includes(head[3]) || head.slice(6,10).some(b=>b>=128)) return ''
    at = 10+head.slice(6,10).reduce((v,b)=>v*128+b,0)+(head[3]===4 && head[5]&16 ? 10 : 0)
  }
  if (at+7 > file.size) return ''
  const frame = await bytes(at,7)
  if (frame[0] !== 255) return ''
  if ((frame[1]&246) === 240 && (frame[2]&60) !== 60) {
    const length = ((frame[3]&3)<<11) + (frame[4]<<3) + (frame[5]>>5)
    return length > 7 && at+length <= file.size ? 'aac' : ''
  }
  if ((frame[1]&230) === 226 && (frame[1]&24) !== 8 && (frame[2]&12) !== 12 &&
      frame[2]>>4 && (frame[2]>>4) !== 15 && file.size-at >= 24) return 'mp3'
  return ''
}

export function typedCopy(file,ext) {
  return file.slice(0,file.size,types[ext][0])
}

export function cleanName(input,limit) {
  // Leave no path syntax for Chrome/Windows. Truncate without splitting surrogates.
  let value = String(input ?? '').normalize('NFC')
    .replace(/[\u0000-\u001f\u007f-\u009f\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]/gu,' ')
    .replace(/[:]/g,'：').replace(/[?]/g,'？').replace(/[|/\\]+/g,' - ')
    .replace(/["*<>~]/g,' ').replace(/\s+/g,' ').trim().replace(/^[ .-]+|[ .-]+$/g,'')
  if (!value) return ''
  if (/^(?:con|prn|aux|nul|conin\$|conout\$|(?:com|lpt)[0-9¹²³]) *(?:\.|$)/iu.test(value)) value = '_'+value
  return value.slice(0,limit).replace(/[\ud800-\udbff]$/,'').replace(/[ .-]+$/,'')
}

export function archivePath(show,title,ext) {
  const folder = cleanName(show,48)
  const name = cleanName(titleParts(title).title,96)
  if (!folder || !name || !Object.hasOwn(types,ext)) return ''
  return '小宇宙/'+folder+'/'+name+'.'+ext
}

// Optional fallback for an already selected file. Never enumerate the library
// or persist a handle. Only check the exact destination and its numbered copies.
export async function writePodcastCopy(root,show,title,ext,file,signal) {
  const [library,folder,filename] = archivePath(show,title,ext).split('/')
  if (!filename || !file?.size) throw new AudioProblem('请核对音频和节目名称。')
  if (root.name !== library) throw new AudioProblem('请选择「小宇宙」文件夹。没有写入文件。')
  signal.throwIfAborted()
  const dir = await root.getDirectoryHandle(folder,{create:true})
  const dot = filename.lastIndexOf('.')
  for (let i=0;i<100;i++) {
    signal.throwIfAborted()
    const name = i ? filename.slice(0,dot)+' ('+i+')'+filename.slice(dot) : filename
    try {
      await dir.getFileHandle(name)
      continue
    } catch (e) {
      if (e.name === 'TypeMismatchError') continue
      if (e.name !== 'NotFoundError') throw e
    }
    signal.throwIfAborted()
    const handle = await dir.getFileHandle(name,{create:true})
    const stream = await handle.createWritable({mode:'exclusive'})
    try {
      // A competing writer may have created the file since the first check.
      if ((await handle.getFile()).size) {
        await stream.abort()
        continue
      }
      signal.throwIfAborted()
      await stream.write(file)
      if ((await handle.getFile()).size) throw new AudioProblem('同名文件已变化，已停止写入。')
      signal.throwIfAborted()
      await stream.close()
    } catch (error) {
      await stream.abort().catch(()=>{})
      throw error
    }
    if ((await handle.getFile()).size !== file.size)
      throw new AudioProblem('副本大小与原件不同。请保留原件并检查目标文件。')
    return [library,folder,name].join('/')
  }
  throw new AudioProblem('同名文件过多，请修改单集标题后再试。')
}

// Also runs in the site's isolated world. Detached HTML is never inserted into
// the panel. Only accept a canonical episode and a static URL for its podcast.
export function publicOffer(id,doc=document) {
  if (!/^[a-f0-9]{24}$/.test(id)) return null
  const single = (root,selector)=>{
    const nodes = root?.querySelectorAll(selector)
    return nodes?.length === 1 ? nodes[0] : null
  }
  const plain = s=>String(s||'').trim().replace(/\s+/g,' ')
  const canonical = single(doc,'link[rel="canonical"]')?.getAttribute('href')
  if (canonical !== 'https://www.xiaoyuzhoufm.com/episode/'+id) return null
  const heading = single(doc,'h1.title')
  const container = heading?.parentElement
  const series = single(container,'.podcast-title a.name')
  const pid = /^\/podcast\/([a-f0-9]{24})\/?$/.exec(series?.getAttribute('href'))?.[1]
  const title = plain(heading?.textContent), show = plain(series?.textContent)
  const info = plain(single(container,':scope > .info')?.textContent)
  const minutes = Number(/(\d+)\s*分钟/.exec(info)?.[1])
  const restricted = /试听|试看|预览|付费|订阅后|解锁|赠送|购买|会员|私房课|专享|登录后|仅限|\b(?:drm|premium|preview|trial|private|teaser)\b/i
  if (!pid || !title || !show || !minutes || minutes>180 ||
      restricted.test([doc.title,show,title,info].join(' ')) ||
      Array.from(doc.querySelectorAll('audio,video')).some(p=>p.mediaKeys || p.controlsList?.contains('nodownload'))) return null
  const url = single(doc,'meta[property="og:audio"]')?.content
  if (!/^https:\/\/media\.xyzcdn\.net\/[a-f0-9]{24}\/[a-zA-Z0-9_-]{10,120}\.(?:mp3|m4a)$/.test(url) ||
      !url.startsWith('https://media.xyzcdn.net/'+pid+'/')) return null
  return {url,minutes,title,show}
}

// Fetch a public listing only on a separate download gesture, never when
// scanning a logged-in page. No app APIs, cookies, redirects, or private URLs.
export async function lookUpPublic(episode,signal,get=fetch) {
  const blocked = new AudioProblem('官网未提供匹配的公开音频，未下载。可整理已获准保存的文件。')
  if (!episode.matched || !/^[a-f0-9]{24}$/.test(episode.id)) throw blocked
  const url = OFFICIAL+'/episode/'+episode.id
  const response = await get(url,{signal,credentials:'omit',referrerPolicy:'no-referrer',redirect:'error',cache:'no-store'})
  const reader = response.body?.getReader()
  try {
    if (!reader || response.url !== url || response.redirected || response.status !== 200 ||
        !/^text\/html(?:\s*;|$)/i.test(response.headers.get('Content-Type'))) throw blocked
    let bytes = 0, page = ''
    const decoder = new TextDecoder()
    while (true) {
      const {done,value} = await reader.read()
      if (done) break
      bytes += value.byteLength
      if (bytes > 2*1024*1024) throw blocked
      page += decoder.decode(value,{stream:true})
    }
    const doc = new DOMParser().parseFromString(page+decoder.decode(),'text/html')
    const offer = publicOffer(episode.id,doc)
    if (!offer || offer.title !== episode.title || offer.show !== episode.show) throw blocked
    return offer
  } finally {await reader?.cancel().catch(()=>{})}
}

// Injected ONLY into the top document of a supported site on a user action.
// Keep the page address and the player's actual media source in its isolated
// world. This function returns only labels and the public episode ID.
export function readEpisode(mode,ticket) {
  const key = '__mediaTranscriberEpisode'
  if (mode === 'clear') {
    if (globalThis[key]?.ticket === ticket) delete globalThis[key]
    return
  }
  if (location.protocol !== 'https:' || location.port || location.username || location.password) return null
  const light = location.hostname === 'xyz.sorosliu.xyz'
  const official = ['www.xiaoyuzhoufm.com','xiaoyuzhoufm.com'].includes(location.hostname)
  const path = /^\/episode\/([a-f0-9]{24})\/?$/i.exec(location.pathname)
  if (!light && !(official && path)) return null
  const plain = value => {
    const label = String(value || '').normalize('NFC').replace(/\s+/g,' ').trim()
    return label.length > 260 || /https?:|www\.|@|[?&][a-z0-9_-]+=|(?:token|signature|credential)=/i.test(label) ? '' : label
  }
  const visible = selector => Array.from(document.querySelectorAll(selector))
    .filter(node=>node.getClientRects().length && getComputedStyle(node).visibility !== 'hidden')
  const text = node => plain(node?.innerText)
  const players = Array.from(document.querySelectorAll('audio,video'))
  const playing = players.filter(n=>!n.paused && !n.ended)
  const player = playing.length === 1 ? playing[0] : players.length === 1 ? players[0] : null
  let title = '', show = '', id = '', basis = '', node, article
  let other, matched = false
  if (light) {
    const links = visible('.player .player__title-link')
    const heads = links.length ? links : visible('.player .player__title')
    const metadata = navigator.mediaSession?.metadata
    if (playing.length > 1 || heads.length > 1) return {ambiguous:true}
    node = heads[0]
    const info = node?.closest('.player__info, .player')
    const series = info?.querySelector('.podcast-link, a[href*="/podcast/"], .player__podcast')
    title = text(node?.querySelector('.marquee__track > .marquee__text')) || text(node)
    show = text(series)
    basis = title ? '播放器' : ''
    if (node?.origin === location.origin)
      id = /^\/episode\/([0-9a-f]{24})\/?$/i.exec(node.pathname)?.[1] || ''
    // A details page can differ from the sticky player. Never transfer its
    // show name to the player unless the two episode identities agree.
    if (path) {
      const titles = visible('.article__head .page-title')
      article = titles.length === 1 ? titles[0] : null
      const shows = visible('.article__head .article__meta a.podcast-link')
        .filter(a=>a.closest('.article__head') === article?.closest('.article__head'))
      const page = {title:text(article),show:shows.length === 1 ? text(shows[0]) : '',
        id:path[1],basis:'单集页'}
      if (page.title) {
        const same = id && id === page.id && title === page.title && (!show || !page.show || show === page.show)
        if (!title || same) {
          const control = node?.closest('.player')?.querySelector('.player__play')
          const active = control ? control.getClientRects().length && control.getAttribute('aria-label') === '暂停' &&
            (!player || playing.includes(player)) : playing.length === 1
          matched = !!(same && active && page.show && !players.some(p=>p.mediaKeys))
          title = page.title
          show = page.show || show
          id = page.id
          basis = matched ? '播放与详情一致' : '单集页'
        } else other = page
      }
    }
    if (metadata && (!title || title === plain(metadata.title))) {
      title ||= plain(metadata.title)
      show ||= plain(metadata.album) || plain(metadata.artist)
      if (!basis && title) basis = '媒体信息'
    }
  } else {
    node = visible('h1.title')[0]
    show = text(visible('.podcast-title a.name, .podcast-title a[href*="/podcast/"]')[0])
    title = text(node)
    id = path[1]
    basis = '单集页'
  }
  const snapshot = {title,show,basis,id,other,matched}
  const href = location.href, source = player?.currentSrc, signature = JSON.stringify(snapshot)
  if (mode === 'check') {
    const last = globalThis[key]
    return last?.ticket === ticket && last.matches(node,article,player,href,source,signature) ? snapshot : null
  }
  if (mode !== 'scan' || !ticket) return null
  globalThis[key] = {ticket,matches:(n,a,p,h,s,v) =>
    n === node && a === article && p === player && h === href && s === source && v === signature}
  setTimeout(()=>{if (globalThis[key]?.ticket === ticket) delete globalThis[key]},15*60*1000)
  return snapshot
}
