import {archivePath,audioSuffix,helperAudio,ORIGINS,PUBLIC_AUDIO,readEpisode,publicOffer,
  titleParts,localAudioType,typedCopy,lookUpPublic,OFFICIAL} from './podcast.mjs'
import {AudioProblem,fetchTrack,verifyTrack} from './audio.mjs'
import {classify} from './candidates.mjs'

const $ = id=>document.getElementById(id)
const waitMs = 180000
const wait = ms=>new Promise(resolve=>setTimeout(resolve,ms))
const downloads = {permissions:['downloads']}

function status(message,warn=false) {
  $('podcastStatus').textContent = message
  $('podcastStatus').classList.toggle('warn',warn)
}

export function podcastUI(tab) {
  let view, busy, revealId, selection
  const files = $('podcastFile')
  const path = ext=>archivePath($('showName').value,$('episodeName').value,ext)
  const fileType = ()=>selection?.file === files.files[0] ? selection?.ext : ''
  function draw() {
    if (!view?.data) return
    const preview = path('mp3').slice(0,-4)
    const ext = fileType()
    $('route').textContent = preview || '请填写播客名和单集标题'
    $('copyPath').textContent = ext ? path(ext) : ''
    $('sourceChoice').disabled = $('sourceChoice').hidden || !!busy
    $('fileName').disabled = !!busy
    $('showName').disabled = $('episodeName').disabled = files.disabled = !!busy
    $('receive').disabled = !!busy || !preview || !view.pick?.title
    $('openRights').disabled = !!busy
    $('published').disabled = (!!busy && !busy.waiting) || !preview ||
      !(view.direct || $('openRights').checked && view.data.url)
    $('saveCopy').disabled = !!busy || !preview || !ext
    $('receive').hidden = !$('cancelReceive').hidden
    $('reveal').hidden = !Number.isInteger(revealId) || !!busy
  }
  function edit(event) {
    if (busy || !view) return
    if (event) view.edited = true
    revealId = null
    $('openRights').checked = false
    status('')
    draw()
  }
  $('showName').oninput = $('episodeName').oninput = edit
  $('openRights').onchange = draw
  function useFile() {
    if (!selection || busy) return
    const {title,show} = titleParts(selection.file.name)
    $('episodeName').value = title
    if (show) $('showName').value = show
    edit()
    status('已按文件名填写，请核对副本路径。')
  }
  $('fileName').onclick = useFile
  files.onchange = async () => {
    const file = files.files[0]
    const choice = selection = file ? {file} : null
    $('fileName').hidden = true
    $('fileHint').textContent = ''
    edit()
    if (!file) return
    $('fileHint').textContent = '正在核对音频格式…'
    const ext = await localAudioType(file).catch(()=>'')
    if (selection !== choice) return
    const original = audioSuffix(file.name)
    choice.ext = ext
    $('fileName').hidden = !ext
    $('fileHint').classList.toggle('warn',!ext || original !== ext)
    $('fileHint').textContent = !ext ? '无法识别为支持的音频，请检查文件是否完整。' :
      original !== ext ? '原后缀为 .'+original+'，内容识别为 '+ext.toUpperCase()+'。副本改用 .'+ext+'，不转码。' :
      '已识别 '+ext.toUpperCase()+'，保留原始音频。'
    if (ext && !$('episodeName').value && titleParts(file.name).show) useFile()
    draw()
  }

  async function probe(v,mode) {
    const target = {tabId:tab,documentIds:[v.doc]}
    const runScript = async (func,args)=>{
      const [entry] = await chrome.scripting.executeScript({target,func,args})
      return entry?.documentId === v.doc && entry.frameId === 0 ? entry.result : null
    }
    const result = await runScript(readEpisode,[mode,v.ticket])
    if (!v.light && result?.id && mode !== 'clear') {
      const offer = await runScript(publicOffer,[result.id])
      if (offer && offer.title === result.title && offer.show === result.show) Object.assign(result,offer)
    }
    return result
  }
  function live(op) {
    return busy === op && view === op.view && !op.signal.aborted
  }
  async function unchanged(op) {
    const result = await probe(op.view,'check').catch(()=>null)
    return live(op) && result && !result.ambiguous && result.title === op.view.data.title &&
      result.show === op.view.data.show && result.url === op.view.data.url &&
      result.minutes === op.view.data.minutes
  }
  function clear() {
    const previous = view
    view = null
    busy?.controller.abort()
    busy = null
    if (previous) probe(previous,'clear').catch(()=>{})
    revealId = null
    selection = null
    $('podcast').hidden = true
    $('showName').value = $('episodeName').value = files.value = ''
    $('sourceChoice').hidden = $('sourceChoice').disabled = $('fileName').hidden = true
    $('fromPage').checked = $('fromPlayer').checked = false
    $('playerTitle').textContent = $('pageTitle').textContent = ''
    $('fileHint').textContent = $('copyPath').textContent = ''
    $('copyOption').open = false
    $('official').removeAttribute('href')
    $('official').hidden = $('stopPublic').hidden = $('cancelReceive').hidden = true
    $('openRights').checked = false
    $('route').textContent = ''
    status('')
  }
  function choose(pick) {
    if (!view || busy) return
    view.pick = pick
    const guessed = pick?.show ? '' : titleParts(pick?.title).show
    $('showName').value = pick?.show || guessed
    $('episodeName').value = pick?.title || ''
    $('basisName').textContent = pick?.basis || (view.data.other ? '请选择' : '手动整理')
    $('official').hidden = true
    $('official').removeAttribute('href')
    if (view.light && /^[a-f0-9]{24}$/i.test(pick?.id)) {
      $('official').href = OFFICIAL+'/episode/'+pick.id
      $('official').hidden = false
    }
    edit()
    if (!pick && view.data.other) return
    if (!pick?.title) status('请选择目标节目再刷新，或填写名称整理本地文件。',true)
    else if (guessed) status('从标题推测了播客名，请核对文件夹名称。')
    else if (!pick.show) status('未读到播客名，请补充文件夹名称。')
  }
  $('fromPage').onchange = ()=>choose(view.data.other)
  $('fromPlayer').onchange = ()=>choose(view.data)
  async function open(scope,initial) {
    if (!ORIGINS.includes(scope.origin)) return false
    const v = view = {doc:scope.documentId,ticket:crypto.randomUUID(),light:scope.origin === ORIGINS[0]}
    const data = await probe(v,'scan')
    if (v !== view || !data) {
      if (v === view) clear()
      return false
    }
    v.data = data
    v.direct = data.matched && !/试听|私房课|付费|会员|专享|解锁|购买/.test(data.title+data.show)
    $('publicOption').hidden = !data.url && !v.direct
    $('publicConsent').hidden = !!v.direct
    $('publicHint').textContent = v.direct ? '改用官网时会结束接收。只查本集公开信息，不使用账号。' :
      '仅核对官网公开音频，不使用登录账号。'
    if (data.other) {
      $('sourceChoice').hidden = false
      $('playerTitle').textContent = data.title
      $('pageTitle').textContent = data.other.title
    }
    $('podcast').hidden = false
    choose(data.other ? null : data)
    if (initial && data.matched && path('mp3')) {
      const granted = await chrome.permissions.contains(downloads).catch(()=>false)
      if (view === v && !busy && !v.edited && !selection) {
        if (granted) run(receive,downloads,true)
        else status('播放与详情一致。首次点接收允许下载权限，以后打开助手即可接收。')
      }
    }
    return true
  }

  // Query only the single id owned or claimed by this operation. Never read
  // download history in bulk or expose absolute paths, origins or blob URLs.
  async function receipt(op,id,filename) {
    const until = Date.now()+120000
    while (live(op) && Date.now()<until) {
      const [item] = await chrome.downloads.search({id})
      if (!live(op)) return
      if (!item || item.state === 'interrupted') {
        status('下载已中断或已移除，请在 Chrome 下载列表核对。',true)
        return
      }
      if (item.state === 'complete') {
        revealId = id
        const parts = item.filename.replaceAll('\\','/').split('/').slice(-3)
        const expected = filename.split('/')
        const suffix = expected[2].lastIndexOf('.')
        const unique = parts[2]?.replace(/ \(\d+\)(?=\.[^.]+$)/,'')
        const renamed = unique === expected[2] && parts[2]?.slice(0,suffix) === expected[2].slice(0,suffix)
        if (item.exists && parts[0] === expected[0] && parts[1] === expected[1] &&
            (parts[2] === expected[2] || renamed)) status('已保存至 '+parts.join('/'))
        else status('Chrome 完成了下载，但路径与预览不同。请在下载列表核对。',true)
        return
      }
      await wait(450)
    }
    if (live(op)) status('仍在等待浏览器完成保存，请到下载列表核对。',true)
  }

  function run(action,permissions=downloads,grantedBefore=false) {
    const previous = busy
    if (previous && !(previous.waiting && action === published) || !view || !path('mp3')) return
    if (previous) {
      previous.controller.abort()
      $('cancelReceive').hidden = true
    }
    const controller = new AbortController()
    const op = busy = {view,controller,signal:controller.signal}
    revealId = null
    draw()
    status('正在确认下载权限…')
    // Must start inside the original button gesture. Keep the filename
    // listener out of the service worker and out of all idle panels.
    const grant = grantedBefore ? Promise.resolve(true) : chrome.permissions.request(permissions)
    op.done = grant.then(async granted=>{
      if (previous) await previous.done
      if (!live(op)) return
      if (!granted) return status('未获授权。没有接收下载或保存副本。',true)
      return navigator.locks.request('podcast-file',{ifAvailable:true},lock=>{
        if (!live(op)) return
        if (!lock) return status('另一个窗口正在整理音频，请先结束那次操作。',true)
        return action(op)
      })
    }).catch(e=>{
      if (live(op)) status(e instanceof AudioProblem ? e.message : '操作未完成。请检查权限、文件和下载列表。',true)
    }).finally(()=>{
      if (op !== busy) return
      busy = null
      $('cancelReceive').hidden = $('stopPublic').hidden = true
      $('openRights').checked = false
      draw()
    })
  }
  function stop() {
    if (!busy) return
    busy.controller.abort()
    status('已取消，不再接收。')
  }
  $('cancelReceive').onclick = $('stopPublic').onclick = stop
  $('copyOption').ontoggle = ()=>{
    if ($('copyOption').open && busy?.waiting) stop()
  }
  $('reveal').onclick = () => {
    if (Number.isInteger(revealId) && chrome.downloads) chrome.downloads.show(revealId)
  }

  async function receive(op) {
    const source = await chrome.tabs.get(tab)
    if (!source.active || source.incognito || !await unchanged(op)) {
      if (live(op)) status('原标签页或单集已变，请回到原页重新打开助手。',true)
      return
    }
    const sameTab = async ()=>{
      const current = await chrome.tabs.get(tab).catch(()=>null)
      return current?.active && current.windowId === source.windowId && unchanged(op)
    }
    const started = Date.now(), deadline = started+waitMs
    const event = chrome.downloads.onDeterminingFilename
    op.waiting = true
    $('cancelReceive').hidden = false
    draw()
    const result = await new Promise(resolve=>{
      let done = false, deciding = false, checking = false, timer, interval
      const cleanup = ()=>{
        event.removeListener(candidate)
        chrome.tabs.onActivated.removeListener(activated)
        clearInterval(interval)
        clearTimeout(timer)
        op.signal.removeEventListener('abort',cancel)
      }
      const end = (value,message)=>{
        if (done) return
        done = true
        op.waiting = false
        cleanup()
        if (message && live(op)) status(message,true)
        resolve(value)
      }
      const cancel = ()=>end(null)
      const changed = ()=>end(null,'标签页、单集或权限已变，已结束等待。请刷新后重选。')
      const activated = ({tabId,windowId})=>{
        if (windowId === source.windowId && tabId !== tab) changed()
      }
      function candidate(item,suggest) {
        const ext = helperAudio(item)
        if (!ext || !live(op) || done || deciding || Date.now()>=deadline ||
            (item.startTime && Date.parse(item.startTime)<started-1000)) {
          suggest()
          return
        }
        deciding = true
        op.waiting = false
        draw()
        const filename = path(ext)
        // A missing reply would stall a download. Limit revalidation to 1.5 s
        // and respond exactly once, including cancellation or navigation.
        Promise.race([sameTab(),wait(1500).then(()=>false)]).then(ok=>{
          if (!ok || !filename || !live(op) || done || Date.now()>=deadline) {
            suggest()
            changed()
            return
          }
          suggest({filename,conflictAction:'uniquify'})
          end({id:item.id,filename})
        },()=>{suggest();changed()})
        return true
      }
      const tick = async ()=>{
        if (!live(op)) return cancel()
        const left = Math.ceil((deadline-Date.now())/1000)
        if (left<=0 || Date.now()<started) return end(null,'等待结束。需要时请重新点接收。')
        status('请在 Video DownloadHelper 下载这一集。仅接下一份音频，剩余 '+left+' 秒。')
        if (checking || deciding) return
        checking = true
        if (!await sameTab()) changed()
        checking = false
      }
      event.addListener(candidate)
      chrome.tabs.onActivated.addListener(activated)
      op.signal.addEventListener('abort',cancel,{once:true})
      timer = setTimeout(()=>end(null,'三分钟内未收到，已停止等待。'),waitMs)
      interval = setInterval(tick,1000)
      tick()
    })
    if (result && live(op)) {
      $('cancelReceive').hidden = true
      draw()
      status('已提交名称，正在核对下载结果…')
      await receipt(op,result.id,result.filename)
    }
  }
  $('receive').onclick = ()=>run(receive)

  async function save(op,blob,ext) {
    if (!live(op)) return
    const filename = path(ext)
    if (!filename) throw new AudioProblem('请核对目录、标题和音频格式。')
    const url = URL.createObjectURL(blob)
    try {
      status('正在保存，请勿关闭窗口…')
      const id = await chrome.downloads.download({url,filename,conflictAction:'uniquify',saveAs:false})
      await receipt(op,id,filename)
    } finally {URL.revokeObjectURL(url)}
  }
  $('saveCopy').onclick = ()=>{
    const file = files.files[0], ext = fileType()
    if (file?.size && ext) run(op=>save(op,typedCopy(file,ext),ext))
  }
  async function published(op) {
    const changed = new AudioProblem('单集或公开音频已变化，请刷新。')
    if (!await unchanged(op)) throw changed
    $('stopPublic').hidden = false
    const timer = setTimeout(()=>op.controller.abort(),180000)
    try {
      status('正在核对官网公开单集…')
      const offer = op.view.direct ? await lookUpPublic(op.view.data,op.signal) : op.view.data
      const row = {url:offer.url,kind:'audio'}
      Object.assign(row,classify(PUBLIC_AUDIO,row))
      if (row.problem || !await unchanged(op)) throw changed
      const file = await fetchTrack(PUBLIC_AUDIO,row,op.signal,n=>{
        if (live(op)) status('已读取 '+(n/1048576).toFixed(1)+' MiB，正在检查…')
      })
      const seconds = await verifyTrack(file,row,op.signal)
      if (Math.abs(seconds-offer.minutes*60)>60)
        throw new AudioProblem('时长与官网标注不符，可能是试听，未保存文件。')
      if (!await unchanged(op)) throw changed
      clearTimeout(timer)
      $('stopPublic').hidden = true
      await save(op,file.blob,row.ext)
    } finally {
      clearTimeout(timer)
      if (busy === op && op.signal.aborted) status('已取消或读取超时，未另存音频。',true)
    }
  }
  $('published').onclick = ()=>{
    if (!(view?.direct || view?.data?.url && $('openRights').checked)) return
    const origins = ['https://media.xyzcdn.net/*']
    if (view.direct) origins.push(OFFICIAL+'/*')
    run(published,{...downloads,origins})
  }
  return {clear,open}
}
