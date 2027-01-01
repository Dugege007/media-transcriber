'use strict'
function seriesField(selected='') {
  return `<div class="stack tight">${field('所属系列',`<select id="groupSelect">${option('','未分系列',selected)}${Object.entries(db.series).map(([k,v])=>option(k,v.title,selected)).join('')}${option('+','＋ 新建系列',selected)}</select>`)}
    <input id="newGroup" aria-label="新系列名称" maxlength="48" placeholder="新系列名称" hidden></div>`
}
function bindGroup() {
  $('#groupSelect').onchange=e=>{
    const create=e.target.value==='+'
    $('#newGroup').hidden=!create
    $('#newGroup').required=create
    if(create)focusField('#newGroup')
    if($('#split') && !$('#split').dataset.manual)$('#split').checked=!!e.target.value
    if($('#split'))$('#mode').onchange()
  }
}
async function currentGroup() {
  if($('#groupSelect').value!=='+')return $('#groupSelect').value
  const title=$('#newGroup').value
  const {series}=await api('newSeries',{title})
  db=await api('list')
  $('#groupSelect').add(new Option(title,series,true,true))
  $('#newGroup').hidden=true
  $('#newGroup').required=false
  return series
}
function processFields(inDetail=false) {
  const can=cfg.ready.speakers
  const modes={}
  const selected=cfg.cloud.options.find(c=>c.id===cfg.cloud.default)
  const model=selected?.provider==='local'?selected.model:cfg.model
  if(cfg.local) modes.local='本地转写 · Whisper '+model
  if(inDetail&&detail.track&&can)modes.align='沿用当前文字，重新分人'
  modes.only='仅保存原件与音轨'
  const onlineDefault=cfg.api&&!cfg.cloud.default.startsWith('local-')
  const defaultMode=inDetail&&detail.track&&can?'align':!inDetail&&onlineDefault?'only':cfg.local?'local':'only'
  return `<div class="fieldgrid">
    ${field('处理方式',`<select id="mode" data-model="${esc(model)}">${choices(modes,defaultMode)}</select>`)}
    ${field('音频语言',`<select id="lang">${choices({auto:'自动检测',zh:'中文',en:'英语',ja:'日语',ko:'韩语',fr:'法语',de:'德语',es:'西班牙语'},'auto')}</select>`)}
    </div>
    ${can?`<div class="between">${check('split','分辨说话人',defaultMode==='align'||!!ui.series)}
      <select id="count" aria-label="发言人数">${option(0,'自动判断人数',0)}${option('range','预计人数范围')}${Array.from({length:16},(_,i)=>option(i+1,(i+1)+' 人',0)).join('')}${option('more','指定更多人数')}</select>
      <input type="number" id="countExtra" min="17" max="100" placeholder="17 到 100" aria-label="更多人数" hidden></div>
      <div id="speakerLimits" class="stack tight" hidden>
        <div class="fieldgrid">${field('最少人数','<input type="number" id="speakerMin" min="1" max="100" step="1" placeholder="1 到 100">')}
        ${field('最多人数','<input type="number" id="speakerMax" min="1" max="100" step="1" placeholder="1 到 100">')}</div>
        <small id="rangeHelp">先自动分组，超出范围时按最近的边界重分。上下限相同按固定人数处理。</small>
      </div>`:`<small>需要多人分段？${linkBtn('settings','安装分人组件','local')}</small>`}
    <small id="processTip"></small>`
}
function bindProcess(){
  function sync(){
    const mode=$('#mode').value
    $('#lang').disabled=mode!=='local'
    if($('#split')){
      if(mode==='align') $('#split').checked=true
      $('#split').disabled=mode==='align'
      $('#count').disabled=!$('#split').checked
      $('#countExtra').hidden=!$('#split').checked||$('#count').value!=='more'
      $('#countExtra').required=!$('#countExtra').hidden
      $('#countExtra').disabled=$('#countExtra').hidden
      const range=$('#split').checked&&$('#count').value==='range'
      $('#speakerLimits').hidden=!range
      for(const input of [$('#speakerMin'),$('#speakerMax')]){
        input.disabled=!range
        input.required=range
        input.oninput=()=>{
          const min=$('#speakerMin').valueAsNumber,max=$('#speakerMax').valueAsNumber
          $('#speakerMax').setCustomValidity(min>max?'最少人数不能超过最多人数':'')
        }
      }
    }
    $('#processTip').textContent=mode==='align'?'保留底稿，生成新的分人版本。已命名的稿件请先切换到未命名的版本。':
      mode==='only'?'导入后打开资料，选择「转写服务」可单选或混选本机与在线模型。不会自动上传。':
      '处理在本机完成。多人节目建议勾选分辨说话人，同系列可比对已确认的样本。'
  }
  $('#mode').onchange=sync
  if($('#split')){$('#split').onchange=e=>{e.target.dataset.manual='1';sync()};$('#count').onchange=sync}
  sync()
}
function processing(){
  const params={mode:$('#mode').value,model:$('#mode').dataset.model,speakers:null,lang:$('#lang').value}
  if(!$('#split')?.checked)return params
  const setting=$('#count').value
  if(setting==='range'){
    const min=$('#speakerMin').valueAsNumber,max=$('#speakerMax').valueAsNumber
    if(![min,max].every(n=>Number.isInteger(n)&&n>=1&&n<=100))throw new Error('最少和最多人数均须为 1 到 100 的整数')
    if(min>max)throw new Error('最少人数不能超过最多人数')
    if(min===max)params.speakers=min
    else params.speakerRange={min,max}
  }else params.speakers=Number(setting==='more'?$('#countExtra').value:setting)
  return params
}
let chosen=[],inflight=null,shouldAbort=false,skipped=0
const missingFile='请先选择音视频文件'
const invalidTabFile='请只选择一个不超过 256 MiB 的 WebM 录音'
const unconfirmedTab='请先核对录音，再按片段导入'
function validTabFile(){
  return chosen.length===1 && chosen[0].size>0 && chosen[0].size<=256*1024**2 && /[.]webm$/i.test(chosen[0].name)
}
// Only dismiss the warning for the input that was corrected, never an upload error.
function dismissImportWarning(text){
  const message=$('#message')
  if(message?.textContent===text)message.hidden=true
}
function listFiles() {
  $('#filesList').innerHTML=chosen.map(f=>`<div class="split"><span class="truncate">${esc(f.webkitRelativePath||f.name)}</span><small>${(f.size/1048576).toFixed(1)} MB</small></div>`).join('')
  $('#fileHint').textContent=chosen.length?`已选 ${chosen.length} 个文件${skipped?'，跳过 '+skipped+' 个其他文件':''}，点击重新选择`:
    $('#tabFile')?'选择或拖入一段标签页录音':'点击选择或拖入音频、视频'
}
function upload(file,options,i,total){
  return new Promise((resolve,reject)=>{
    const req=new XMLHttpRequest()
    inflight=req
    req.open('POST','/upload')
    req.setRequestHeader('Authorization','Bearer '+token)
    req.setRequestHeader('X-Name',encode(file.name))
    req.setRequestHeader('X-Options',encode(JSON.stringify(options)))
    req.upload.onprogress=e=>{
      $('#progress').value=(i+e.loaded/file.size)/total
      $('#uploadName').textContent=`${i+1} / ${total}　${file.name}`
    }
    req.onload=()=>{
      try{
        const r=JSON.parse(req.responseText)
        if(r.error||!r.result) reject(new Error(r.error||'导入失败'))
        else resolve(r.result)
      }catch{reject(new Error('本机服务已断开'))}
    }
    req.onerror=()=>reject(new Error('传输中断，请核对本机可用空间和服务状态'))
    req.onabort=()=>reject(new Error('已停止传输，已导入的文件会保留'))
    req.send(file)
  })
}
handlers.abortUpload=()=>{shouldAbort=true;inflight?.abort()}
handlers.pick=()=>($('#tabFile')||$('#incoming')).click()
const directory=document.createElement('input')
directory.type='file'
directory.multiple=true
directory.setAttribute('webkitdirectory','')
directory.onchange=()=>{
  const files=[...directory.files],extensions=$('#incoming').accept.split(',')
  const media=files.filter(f=>extensions.some(s=>f.name.toLowerCase().endsWith(s)) &&
    !f.webkitRelativePath.split('/').some(name=>name.startsWith('.')))
  directory.value=''
  if(!media.length||media.length>100)return fail(new Error('请选含 1 到 100 个音视频的文件夹，过多时可选择子目录。'))
  receive(media,files.length-media.length)
}
handlers.pickFolder=()=>directory.click()
handlers.import=(source='')=>{
  if(modal.open)shutdownModal()
  if(source!=='dropped')chosen=[]
  const fromURL=source==='url'
  const fromTab=source==='tab'||(source==='dropped'&&chosen.length===1&&/^标签录音-待核片段-.*\.webm$/i.test(chosen[0].name))
  if(!cfg.ready.ffmpeg || (fromURL&&!cfg.ready.downloader)){
    popup('准备导入',info(!cfg.ready.ffmpeg?'缺少 FFmpeg。请在本机组件里选择音视频处理，按需添加本地转写或分人模型。':'链接导入需要 yt-dlp。也可以直接导入已下载的完整文件。'),
      '配置组件',()=>handlers.settings('local'),false,fromURL&&cfg.ready.ffmpeg?btn('import','改用文件','file','tiny'):'')
    return
  }
  popup('导入音视频',`${tabs('import',{files:'本地文件',url:'视频链接',tab:'标签页录音'},fromURL?'url':fromTab?'tab':'files')}
    ${fromURL?field('视频链接或 BV 号 · 每行一条','<textarea id="url" rows="4" required autofocus placeholder="https://…" maxlength="204900"></textarea>','支持哔哩哔哩、YouTube。每批最多 100 条，重复单集将合并。仅下载有权使用的内容。'):
      fromTab?`<input id="tabFile" type="file" accept=".webm" hidden>
        <button class="dropzone" type="button" ${attr('pick')}>${icon('upload',28)}<b id="fileHint"></b><small>WebM / Opus 纯音频 · 最多 256 MiB</small></button>
        <div id="filesList"></div>${check('tabChecked','我已回听并核对录音范围，按片段导入')}`:
      `<button class="dropzone" type="button" ${attr('pick')}>${icon('upload',28)}<b id="fileHint"></b><small>支持多选 · MP3、M4A、WAV、MP4、MKV 等</small></button><div class="row">${btn('pickFolder','选择文件夹','folder','tiny')}<small>含子目录 · 每批最多 100 个音视频</small></div><div id="filesList"></div>`}
    ${seriesField(ui.series)}${processFields()}
    <div class="notice green">${fromTab?'原始 WebM 请自行保留。资料库将保存无损重封装的 Ogg 和音轨。中断的录音可能缺少首尾。':
      '原件将保存到本机资料库，随后提取音轨。'+(fromURL?'网站限制可能导致下载失败，可改用合法获取的完整文件。':'批量文件将使用相同配置。')}</div>
    <div id="uploading" hidden><p id="uploadName" class="wrap"></p><progress id="progress" value="0" max="1"></progress>${linkBtn('abortUpload','停止后续传输')}</div>`,'开始导入',async()=>{
      if(!fromURL && !chosen.length)throw new Error(missingFile)
      if(fromTab){
        if(!validTabFile())throw new Error(invalidTabFile)
        if(!$('#tabChecked').checked)throw new Error(unconfirmedTab)
      }
      const options={...processing(),series:await currentGroup()}
      if(fromTab)options.tabRecording=true
      if(fromURL){
        const urls=$('#url').value.split(/\r?\n/).map(v=>v.trim()).filter(Boolean)
        const result=await api('links',{urls,options})
        say(`已提交 ${result.tasks.length} 项，合并 ${result.duplicates} 条重复链接`)
      }
      else{
        shouldAbort=false
        $('#uploading').hidden=false
        const files=[...chosen],errors=[]
        const failed=[]
        try{
          for(const [i,f] of files.entries()){
            if(shouldAbort){failed.push(...files.slice(i));break}
            try{await upload(f,options,i,files.length)}
            catch(err){failed.push(f);errors.push(f.name+' · '+err.message)}
          }
        } finally{inflight=null;$('#uploading').hidden=true}
        chosen=failed
        listFiles()
        if(errors.length||shouldAbort){
          schedule(400)
          throw new Error('已提交 '+(files.length-failed.length)+' 项，未传完的文件已保留在选择列表。'+errors.slice(0,3).join('。'))
        }
      }
      await queued()
    },true)
  if(!fromURL) listFiles()
  if(fromTab){
    $('#tabFile').onchange=e=>{receive(e.target.files);e.target.value=''}
    $('#tabChecked').onchange=e=>{if(e.target.checked)dismissImportWarning(unconfirmedTab)}
    $('#mode').value='only'
    $('#mode').selectedOptions[0].textContent='仅保存 Ogg 和音轨'
    if($('#split'))$('#split').checked=false
  }
  bindGroup()
  bindProcess()
}
function receive(files,ignored=0) {
  if(!files.length || modal.hasAttribute('aria-busy'))return
  skipped=ignored
  chosen=[...files]
  dismissImportWarning(missingFile)
  if($('#tabChecked')){
    $('#tabChecked').checked=false
    if(validTabFile())dismissImportWarning(invalidTabFile)
  }
  if(modal.open && $('#fileHint'))listFiles()
  else handlers.import('dropped')
}
$('#incoming').onchange=e=>{receive(e.target.files);e.target.value=''}
modal.addEventListener('close',()=>{if(!modal.open)chosen=[]})
window.addEventListener('dragover',e=>{
  if(!e.dataTransfer.types.includes('Files'))return
  e.preventDefault()
  if(!modal.open&&!closing)$('#drop').hidden=false
})
window.addEventListener('dragleave',e=>{if(!e.relatedTarget)$('#drop').hidden=true})
window.addEventListener('drop',e=>{
  e.preventDefault()
  $('#drop').hidden=true
  if(!closing && (!modal.open||$('#fileHint')))receive(e.dataTransfer.files)
})
handlers.local=()=>{
  const uid=detail.id,track=detail.track
  popup('本机处理',processFields(true)+info('新一轮转写将另存为新版本。已校对的文字和原件会保留。',true),'开始处理',async()=>{
    await api('local',{uid,options:{track,...processing()}})
    await queued()
  })
  bindProcess()
}
