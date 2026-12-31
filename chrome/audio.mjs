import {classify} from './candidates.mjs'

export const MAX_BYTES = 256 * 1024 * 1024
const MAX_SECONDS = 3 * 3600
export class AudioProblem extends Error {}
function require(value, reason = '音频容器不完整或不受支持') {
  if (!value) throw new AudioProblem(reason)
}
const ascii = (a,i,n) => String.fromCharCode(...a.subarray(i,i+n))

// Require MPEG layer III frames all the way to EOF, not just an ID3 prefix.
// Skip ID3v2 at the beginning and an optional ID3v1 tag at the end.
function mp3(a) {
  let i = 0, end = a.length, rate = 0, frames = 0, samples = 0
  if (ascii(a,0,3) === 'ID3') {
    require(end >= 10 && [2,3,4].includes(a[3]) && a.slice(6,10).every(v=>v<128))
    i = 10 + a.slice(6,10).reduce((x,y)=>x*128+y,0) + (a[3]===4 && a[5]&16 ? 10 : 0)
  }
  if (end >= 128 && ascii(a,end-128,3) === 'TAG') end -= 128
  const high = [0,32,40,48,56,64,80,96,112,128,160,192,224,256,320]
  const low = [0,8,16,24,32,40,48,56,64,80,96,112,128,144,160]
  while (i < end) {
    require(i+4 <= end && a[i] === 255 && (a[i+1]&230) === 226)
    const version = (a[i+1]>>3)&3
    const hz = [44100,48000,32000][(a[i+2]>>2)&3] / [4,0,2,1][version]
    const bitrate = (version === 3 ? high : low)[a[i+2]>>4]
    require(version !== 1 && hz && bitrate && (!rate || rate === hz))
    rate = hz
    i += Math.floor((version === 3 ? 144000 : 72000)*bitrate/hz) + ((a[i+2]>>1)&1)
    samples += version === 3 ? 1152 : 576
    frames++
    require(samples <= rate*MAX_SECONDS, '此音频超过 3 小时，请用文件导入')
  }
  require(i === end && frames >= 3)
  return samples/rate
}

// A conservative ISO BMFF subset: one self-contained AAC track, one mdat.
// No movie fragments, encrypted samples, URLs, playlists or alternate tracks.
function m4a(a, mediaData) {
  const view = new DataView(a.buffer,a.byteOffset,a.byteLength)
  const uint = pos => view.getUint32(pos)
  function boxes(parent, offset=0) {
    const found = []
    for (let i=parent.start+offset; i<parent.end;) {
      require(i+8 <= parent.end && found.length < 1024)
      const length = uint(i), type = ascii(a,i+4,4)
      require(length >= 8 && i+length <= parent.end && !['moof','mvex','pssh','sinf'].includes(type))
      found.push({type,start:i+8,end:i+length})
      i += length
    }
    return found
  }
  function one(nodes,type,bytes=0) {
    const hits = nodes.filter(item => item.type === type)
    require(hits.length === 1 && hits[0].end-hits[0].start >= bytes,
      '仅支持单条、无保护的独立 M4A 音轨')
    return hits[0]
  }
  const root = boxes({start:0,end:a.length})
  require(mediaData ? root.length === 1 && root[0].type === 'moov' : root[0]?.type === 'ftyp')
  const data = mediaData || one(root,'mdat',1)
  const movie = boxes(one(root,'moov'))
  const track = boxes(one(movie,'trak'))
  const media = boxes(one(track,'mdia'))
  const head = one(media,'mdhd',20)
  require(ascii(a,one(media,'hdlr',12).start+8,4) === 'soun')
  require(a[head.start] === 0)
  const timescale = uint(head.start+12), duration = uint(head.start+16)
  require(timescale && duration)
  const info = boxes(one(media,'minf'))
  const dref = one(boxes(one(info,'dinf')),'dref',8)
  const local = one(boxes(dref,8),'url ',4)
  require(uint(dref.start+4) === 1 && uint(local.start) === 1 && local.end === local.start+4)
  const table = boxes(one(info,'stbl'))
  const descriptions = one(table,'stsd',8)
  require(uint(descriptions.start+4) === 1)
  const sample = one(boxes(descriptions,8),'mp4a',28)
  require(view.getUint16(sample.start+6) === 1 && view.getUint16(sample.start+8) === 0 &&
    [1,2].includes(view.getUint16(sample.start+16)))
  one(boxes(sample,28),'esds',4)
  const sz = one(table,'stsz',12)
  const unit = uint(sz.start+4), n = uint(sz.start+8)
  require(n && n <= 2200000 && sz.end === sz.start+12+(unit ? 0 : n*4))
  let total = n*unit
  if (!unit) for (let i=sz.start+12;i<sz.end;i+=4) total += uint(i)
  require(total === data.end-data.start,'音频样本字节不符，可能缺少数据')
  const offsets = one(table,'stco',8)
  require(uint(offsets.start+4) && offsets.end === offsets.start+8+4*uint(offsets.start+4))
  let previous = -1
  for (let i=offsets.start+8;i<offsets.end;i+=4) {
    const at = uint(i)
    require(at >= data.start && at < data.end && at > previous)
    previous = at
  }
  return duration/timescale
}

// Files chosen for a local copy may have an incorrect suffix. Reuse the
// container checks without reading the AAC payload or allocating a second
// full-size buffer. Offsets in stco still refer to the original file.
export async function inspectLocalM4a(file) {
  let movie, data, count = 0
  for (let at=0;at<file.size;) {
    require(++count <= 256 && at+8 <= file.size)
    const head = new Uint8Array(await file.slice(at,at+8).arrayBuffer())
    const length = new DataView(head.buffer).getUint32(0), type = ascii(head,4,4)
    require(length >= 8 && at+length <= file.size && (at || type === 'ftyp'))
    if (type === 'mdat') {
      require(!data && length > 8)
      data = {start:at+8,end:at+length}
    } else if (type === 'moov') {
      require(!movie && length <= 16*1024*1024)
      movie = file.slice(at,at+length)
    } else require(['ftyp','free','skip','wide'].includes(type))
    at += length
  }
  require(movie && data)
  return m4a(new Uint8Array(await movie.arrayBuffer()),data)
}

export function inspect(bytes, ext) {
  require(bytes.length > 0 && bytes.length <= MAX_BYTES && ['m4a','mp3'].includes(ext))
  const seconds = (ext === 'mp3' ? mp3 : m4a)(bytes)
  require(seconds > 0 && seconds <= MAX_SECONDS, '此音频时长异常或超过 3 小时')
  return seconds
}

export function durationOK(actual, expected) {
  return Number.isFinite(actual) && Number.isFinite(expected) && actual > 0 && expected > 0 &&
    Math.abs(actual-expected) <= Math.min(5,Math.max(.65,expected*.015))
}

export function readSeconds(value) {
  if (!/^(?:\d{1,2}:[0-5]\d:[0-5]\d|[0-5]?\d:[0-5]\d|\d{1,5})(?:\.\d{1,3})?$/.test(value)) return null
  const seconds = value.split(':').reduce((n,v) => 60*n+Number(v),0)
  return seconds > 0 && seconds <= MAX_SECONDS ? seconds : null
}

export async function fetchTrack(source, row, signal, progress, get=fetch) {
  const check = classify(source,row)
  require(!check.problem && check.ext === row.ext && check.host === row.host,
    '地址不在允许的音频来源中')
  const response = await get(row.url, {signal, credentials:'omit', redirect:'error',
    referrerPolicy:'no-referrer', cache:'no-store'})
  const reader = response.body?.getReader()
  try {
    require(response.status !== 429,'来源暂时限流，请稍后手动重试')
    require(![401,403].includes(response.status),'来源限制访问，请使用获准的官方导出')
    require(reader,'没有音频响应')
    require(response.status === 200 && !response.redirected && response.url === row.url &&
      !response.headers.has('Content-Range'), '响应不完整或需要登录，请使用已获准的文件')
    const mime = (response.headers.get('Content-Type') || '').split(';')[0].trim().toLowerCase()
    require((row.ext === 'mp3' ? ['audio/mpeg','audio/mp3'] : ['audio/mp4','audio/x-m4a','audio/m4a']).includes(mime),
      '返回类型与所选音频不符')
    require(!response.headers.has('Content-Encoding') || response.headers.get('Content-Encoding') === 'identity',
      '不支持压缩传输，请使用完整文件')
    const size = response.headers.get('Content-Length')
    require(size === null || /^[1-9]\d*$/.test(size),'文件长度异常')
    const expected = Number(size)
    require(expected <= MAX_BYTES, '音频超过 256 MiB')
    const chunks = []
    let received = 0
    while (true) {
      signal.throwIfAborted()
      const {done,value} = await reader.read()
      if (done) break
      received += value.length
      require(received <= MAX_BYTES && (!expected || received <= expected),'超出文件大小限制或声明长度')
      chunks.push(value)
      progress(received,expected)
    }
    require(received && (!expected || received === expected),'文件传输提前结束')
    const blob = new Blob(chunks,{type:mime})
    return {blob, expected, received}
  } finally {
    await reader?.cancel().catch(()=>{})
  }
}

export async function verifyTrack(file, row, signal) {
  const bytes = await file.blob.arrayBuffer()
  signal.throwIfAborted()
  const seconds = inspect(new Uint8Array(bytes),row.ext)
  require(!row.duration || durationOK(seconds,row.duration/1000), '文件与播放器时长不符，可能是试听或片段')
  // Decode only after container and duration checks. No output device, microphone
  // or autoplay. The encoded Blob, not the resampled buffer, is saved.
  const audio = await new OfflineAudioContext(1,1,8000).decodeAudioData(bytes)
  signal.throwIfAborted()
  require(durationOK(audio.duration,seconds) && audio.numberOfChannels <= 2,
    '解码时长与封装不符，或音轨不受支持')
  let audible = false
  for (let c=0;c<audio.numberOfChannels && !audible;c++) {
    audible = audio.getChannelData(c).some(x => Math.abs(x) > 5/32768)
  }
  require(audible,'没有检测到有效声音')
  return audio.duration
}
