// No browser or download helper is needed for these checks.
import {test} from 'node:test'
import assert from 'node:assert/strict'
import {archivePath,cleanName,helperAudio,HELPER_ID,localAudioType,lookUpPublic,
  OFFICIAL,titleParts,typedCopy} from '../chrome/podcast.mjs'

test('relative two-level Windows-safe folder and episode, including Unicode and long names',()=>{
  assert.equal(archivePath('午后故事','第 12 期：从 0 到 1','m4a'),'小宇宙/午后故事/第 12 期：从 0 到 1.m4a')
  assert.equal(archivePath('听 / 见','01: 今天? 你|我.mp3','m4a'),'小宇宙/听 - 见/01： 今天？ 你 - 我.m4a')
  for (const token of ['CON','nul','COM1','AUX.txt','CONIN$','LPT¹']) {
    assert.equal(cleanName(token,48),'_'+token)
    assert.equal(cleanName(' ..'+token+' .',48),'_'+token)
  }
  for (const title of ['../a/../../b','C:\\D\\E\\Z','/etc/file','标题\u202e.exe\u2066','有\n换行\t<>~*']) {
    const p = archivePath(title,title,'mp3')
    assert.equal(p.split('/').length,3)
    assert.ok(p.startsWith('小宇宙/'))
    assert.ok(!p.split('/').some(s=>!s || s === '..' || /[\\<>:"|?*\t\r\n\u202e\u2066]/u.test(s)))
  }
  for (const input of ['..','...  ',null,'\0','/"','   ']) {
    assert.equal(archivePath(input,'a','mp3'),'')
    assert.equal(archivePath('b',input,'mp3'),'')
  }
  for (const ext of ['.mp3','../mp3','exe','webm','mp4','constructor','__proto__',undefined])
    assert.equal(archivePath('1','2',ext),'')
  assert.equal(cleanName('e\u0301',48),'é')
  const [root,show,episode] = archivePath('中'.repeat(47)+'🍃','文'.repeat(95)+'🎙️','flac').split('/')
  assert.equal(root,'小宇宙')
  assert.equal(show,'中'.repeat(47))
  assert.equal(episode,'文'.repeat(95)+'.flac')
})

test('preserve issue and subtitle, infer only conventional podcast prefixes',()=>{
  assert.deepEqual(titleParts('Vol.102 午后故事 - 当时的风.MP3'),{show:'午后故事',title:'Vol.102 午后故事 - 当时的风'})
  assert.equal(titleParts('第009期 海边 散步 — 听见海浪.m4a').show,'海边 散步')
  for (const name of ['c781738f.mp3','普通标题 - 副标题','Vol.123 哇','第5期 · 雨'])
    assert.equal(titleParts(name).show,'')
})

test('only accept an unambiguous audio download from the expected helper',()=>{
  const item = {id:51,byExtensionId:HELPER_ID,filename:'subfolder/hash.MP3',mime:'audio/mpeg; charset=utf-8'}
  assert.equal(helperAudio(item),'mp3')
  assert.equal(helperAudio({...item,filename:'audio.m4a',mime:'audio/mp4'}),'m4a')
  for (const patch of [{id:undefined},{id:-1},{id:'51'},{incognito:true},{byExtensionId:'other'},
    {byExtensionId:undefined},{mime:'text/html'},{mime:'video/mp4'},{mime:'audio/mp4'},
    {filename:'recording.mp3.exe'},{filename:'audio.mp3.crdownload'},{filename:'movie.mp4'}])
    assert.equal(helperAudio({...item,...patch}),'')
})

test('read headers instead of the selected file suffix and do not modify its bytes',async()=>{
  const bytes = new Uint8Array(417*4+10)
  bytes.set([73,68,51,4,0,0,0,0,0,0])
  for(let i=10;i<bytes.length;i+=417) bytes.set([255,251,144,0],i)
  const input = new File([bytes],'wrong.m4a',{type:'audio/mp4'})
  assert.equal(await localAudioType(input),'mp3')
  const copy = typedCopy(input,'mp3')
  assert.equal(copy.type,'audio/mpeg')
  assert.deepEqual(new Uint8Array(await copy.arrayBuffer()),bytes)
  assert.equal(input.type,'audio/mp4')
  assert.equal(input.name,'wrong.m4a')
  for (const name of ['blocked.exe','hidden.mp3.tmp']) assert.equal(await localAudioType(new File([bytes],name)),'')
  for (const content of ['','ID3.........','<html>login.html</html>','\0\0\0\x18ftypisom....',
    '\0\0\0\x08ftyp\0\0\0\x08moof','\0\0\0\x08ftyp\x7f\xff\xff\xffmoov','OggS'+' '.repeat(80)])
    assert.equal(await localAudioType(new File([content],'fake.mp3')),'')
})

test('look up only an exact matching episode without credentials and refuse redirects or large responses',async()=>{
  const id = '1234567890abcdef12345678'
  const signal = new AbortController().signal
  const page = {matched:true,id}
  let calls = 0
  const get = async(url,options)=>{
    calls++
    assert.equal(url,OFFICIAL+'/episode/'+id)
    assert.equal(options.credentials,'omit')
    assert.equal(options.referrerPolicy,'no-referrer')
    assert.equal(options.redirect,'error')
    assert.equal(options.cache,'no-store')
    const response = new Response(new Uint8Array(2*1024*1024+1),{headers:{'Content-Type':'text/html'}})
    return {url,status:200,redirected:calls===1,headers:response.headers,body:response.body}
  }
  for (const altered of [{matched:false},{id:id+'?param'},{id:'../episode/'+id},{id:''}])
    await assert.rejects(lookUpPublic({...page,...altered},signal,get),/公开音频/)
  assert.equal(calls,0)
  await assert.rejects(lookUpPublic(page,signal,get),/公开音频/)
  await assert.rejects(lookUpPublic(page,signal,get),/公开音频/)
  assert.equal(calls,2)
})
