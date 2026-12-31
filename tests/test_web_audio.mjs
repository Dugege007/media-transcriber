// node --test tests/test_web_audio.mjs — no real website, audio device or account.
import {test} from 'node:test'
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import {candidates,classify,observed,sourceFor} from '../chrome/candidates.mjs'
import {AudioProblem,MAX_BYTES,fetchTrack,inspect,durationOK,readSeconds,verifyTrack} from '../chrome/audio.mjs'
import {limit} from '../chrome/take.mjs'
import {OFFICIAL,PUBLIC_AUDIO} from '../chrome/podcast.mjs'

const read = name => JSON.parse(readFileSync(new URL('../chrome/'+name,import.meta.url),'utf8'))
const sites = read('sources.json')
const origin = 'https://www.nasa.gov'
const source = sourceFor(sites,origin)
const prefix = origin+'/wp-content/uploads/'
const row = {kind:'audio',url:prefix+'lesson.mp3',host:'www.nasa.gov',ext:'mp3',lang:'zh'}
const request = {tabId:11,documentId:'document-one',initiator:origin,url:row.url,
  method:'GET',frameId:0,timeStamp:150,type:'media'}
const scope = {tab:11,documentId:'document-one',origin,source,start:100,stop:200}
const signal = new AbortController().signal

function frames(n=12) {
  const data = new Uint8Array(417*n)
  for (let i=0;i<n;i++) data.set([255,251,144,0],417*i)
  return data
}

function response({status=200,url=row.url,redirected=false,headers={},chunks=[frames()]}={}) {
  const h = new Headers({'Content-Type':'audio/mpeg','Content-Length':'5004'})
  for (const [k,v] of Object.entries(headers)) v === null ? h.delete(k) : h.set(k,v)
  const body = new ReadableStream({
    start(controller) {
      for (const chunk of chunks) controller.enqueue(chunk)
      controller.close()
    }
  })
  return {status,url,redirected,headers:h,body}
}

test('permissions are narrow, optional origins exactly cover the table',() => {
  const manifest = read('manifest.json')
  assert.equal(manifest.manifest_version,3)
  assert.deepEqual(manifest.permissions.slice().sort(),['activeTab','offscreen','scripting','tabCapture'])
  assert.deepEqual(manifest.optional_permissions,['webRequest','downloads'])
  for (const field of ['host_permissions','content_scripts','externally_connectable','web_accessible_resources'])
    assert.equal(manifest[field],undefined)
  const origins = new Set(Object.keys(sites))
  assert.deepEqual(Object.keys(PUBLIC_AUDIO.audio),['media.xyzcdn.net'])
  assert.equal(OFFICIAL,'https://www.xiaoyuzhoufm.com')
  origins.add(new URL(OFFICIAL).hostname)
  origins.add('media.xyzcdn.net')
  for (const {audio} of Object.values(sites))
    for (const host of Object.keys(audio)) origins.add(host)
  assert.deepEqual(manifest.optional_host_permissions.slice().sort(),
    Array.from(origins,h=>'https://'+h+'/*').sort())
  assert.equal(MAX_BYTES,limit)
  assert.equal(limit,256*1024*1024)
})

test('canonical, uncredentialed origin and path only',() => {
  assert.ok(source)
  for (const url of [origin+'/',origin+'/any','http://www.nasa.gov',origin+':404',
    'https://u@www.nasa.gov','https://www.nasa.gov.bad.invalid','data:,dummy'])
    assert.equal(sourceFor(sites,url),null)
  assert.equal(classify(source,row).ext,'mp3')
  for (const url of ['http://www.nasa.gov/wp-content/uploads/a.mp3',prefix+'a.mp3?signature=1',
    prefix+'a.mp3#fragment',prefix+'private/a.mp3',prefix+'ads.m4a',prefix+'trial.mp3',
    prefix+'audio.MPD',prefix+'audio.m3u8',prefix+'voice.webm',prefix+'music.mp4',
    prefix+'x%2fy.mp3',prefix+'a;b.mp3',prefix+'sub/../a.mp3',prefix+'//a.m4a',
    'https://name@www.nasa.gov/wp-content/uploads/clip.mp3',
    'https://upload.wikimedia.org/wikipedia/commons/x.mp3',origin+'/other/file.mp3',
    'https://unknown.invalid/episode.mp3','blob:https://invalid/abc','data:audio/mpeg;base64,AA=='])
    assert.ok(classify(source,{...row,url}).problem,url)
  assert.ok(classify(source,{...row,kind:'video'}).problem)
  assert.ok(classify(source,{...row,problem:'restricted'}).problem)
  const cross = sourceFor(sites,'https://commons.wikimedia.org')
  assert.equal(classify(cross,{url:'https://upload.wikimedia.org/wikipedia/commons/a%20b.mp3'}).ext,'mp3')
})

test('observation is bound to the top document and the exact request window',() => {
  assert.equal(observed(request,scope,151).url,row.url)
  for (const difference of [{tabId:-1},{tabId:12},{documentId:'two'},{documentId:undefined},
    {frameId:1},{method:'POST'},{initiator:'null'},{initiator:undefined},{type:'main_frame'},
    {timeStamp:NaN},{timeStamp:99},{timeStamp:201},{url:row.url+'?ticket=1'},
    {url:'https://unrelated.invalid/one.mp3'}])
    assert.equal(observed({...request,...difference},scope,151),null)
  assert.equal(observed(request,scope,201),null)
  assert.equal(observed(request,{...scope,documentId:''},151),null)
  const repeated = [1,2,3].map(()=>observed(request,scope,151))
  const result = candidates(source,repeated)
  assert.equal(result.length,1)
  assert.equal(result[0].count,3)
})

test('conflicting languages, durations or protected duplicates always block selection',() => {
  for (const diff of [{lang:'en'},{duration:3000},{problem:'private'}]) {
    const a = {...row,duration:1000}
    const b = {...a,...diff}
    for (const rows of [[a,b],[b,a]]) {
      const entries = candidates(source,rows)
      assert.equal(entries.length,1)
      assert.ok(entries[0].problem)
    }
  }
})

test('frame boundaries and typed durations, including truncation and fake MP3',() => {
  const bytes = frames()
  assert.equal(inspect(bytes,'mp3'),12*1152/44100)
  for (const bad of [bytes.slice(0,-1),bytes.slice(0,333),new Uint8Array(4096),
    new TextEncoder().encode('ID3<html>sign in</html>')])
    assert.throws(()=>inspect(bad,'mp3'),AudioProblem)
  assert.throws(()=>inspect(bytes,'m4a'),AudioProblem)
  const broken = frames()
  broken[417+2] = 148
  assert.throws(()=>inspect(broken,'mp3'),AudioProblem)
  assert.equal(readSeconds('01:03:05.55'),3785.55)
  assert.equal(readSeconds('02:01'),121)
  for (const bad of ['0','05:60','60:01','04:00:00','Infinity','1e1','-1','01:00.0000'])
    assert.equal(readSeconds(bad),null,bad)
  assert.equal(durationOK(323,323.1),true)
  assert.equal(durationOK(30,1800),false)
  assert.equal(durationOK(Infinity,18),false)
})

test('fetch sends only one request with no cookies, redirection or referrer',async () => {
  let calls = 0, bytes = 0
  const get = async (url,options) => {
    calls++
    assert.equal(url,row.url)
    assert.deepEqual(options,{signal,credentials:'omit',redirect:'error',referrerPolicy:'no-referrer',cache:'no-store'})
    const data = frames()
    return response({chunks:[data.slice(0,123),data.slice(123)]})
  }
  const out = await fetchTrack(source,row,signal,n=>{bytes=n},get)
  assert.equal(calls,1)
  assert.equal(bytes,5004)
  assert.equal(out.expected,out.received)
  assert.deepEqual(new Uint8Array(await out.blob.arrayBuffer()),frames())
  const unknown = await fetchTrack(source,row,signal,()=>{},
    async()=>response({headers:{'Content-Length':null}}))
  assert.equal(unknown.expected,0)
  for (const bad of [{host:'other.invalid'},{ext:'m4a'},{url:row.url+'?session=private'}])
    await assert.rejects(fetchTrack(source,{...row,...bad},signal,()=>{},get),AudioProblem)
  assert.equal(calls,1)
})

test('refuse partial, redirected, denied, oversized, mismatched and HTML responses',async () => {
  for (const spec of [{status:206},{status:401},{status:403},{status:429},{status:302},
    {redirected:true},{url:prefix+'next.mp3'},{headers:{'Content-Type':'text/html'}},
    {headers:{'Content-Type':'video/mp4'}},{headers:{'Content-Encoding':'gzip'}},
    {headers:{'Content-Range':'bytes 0-5003/9000'}},{headers:{'Content-Length':MAX_BYTES+1}},
    {headers:{'Content-Length':'012'}},{headers:{'Content-Length':'10000'}},
    {headers:{'Content-Length':'2'}},{chunks:[]}])
    await assert.rejects(fetchTrack(source,row,signal,()=>{},async()=>response(spec)),AudioProblem)
  const cancelled = new AbortController()
  cancelled.abort()
  await assert.rejects(fetchTrack(source,row,cancelled.signal,()=>{},async()=>response()),{name:'AbortError'})
})

test('stream with no length is bounded before buffering into a Blob',async () => {
  const bank = new Uint8Array(1024*1024)
  const data = {headers:{'Content-Length':null},chunks:Array(257).fill(bank)}
  let bytes = 0
  await assert.rejects(fetchTrack(source,row,signal,n=>{bytes=n},async()=>response(data)),AudioProblem)
  assert.equal(bytes,MAX_BYTES)
})

test('a shorter clip, a silent decode and an interrupted decode cannot pass review',async t => {
  const file = {blob:new Blob([frames()])}
  await assert.rejects(verifyTrack(file,{...row,duration:20000},signal),AudioProblem)
  const old = globalThis.OfflineAudioContext
  t.after(()=>{if (old) globalThis.OfflineAudioContext=old;else delete globalThis.OfflineAudioContext})
  globalThis.OfflineAudioContext = class {
    async decodeAudioData() {
      return {duration:12*1152/44100,numberOfChannels:1,getChannelData:()=>new Float32Array(1000)}
    }
  }
  await assert.rejects(verifyTrack(file,row,signal),/有效声音/)
  const cancel = new AbortController()
  cancel.abort()
  await assert.rejects(verifyTrack(file,row,cancel.signal),{name:'AbortError'})
})
