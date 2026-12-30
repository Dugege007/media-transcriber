'use strict'
const tips={
  ffmpeg:'导入原件、提取音轨和制作播放副本时需要。',
  downloader:'先下载完整单集，再提取音频。部分 YouTube 页面另需可用的 JavaScript 运行时。',
  whisper:'本地语音转文字。另选一个语言模型。',
  tiny:'安装体积小，适合先试用。',
  base:'在速度和识别精度间取平衡。',
  small:'适合中文访谈，处理时间通常更长。',
  speakers:'多主持人、嘉宾分段及系列内声音比对。'
}
const paths=()=>({'资料库':cfg.home,'组件目录':cfg.directory,'离线安装包':cfg.offline,
  '说话人模型':cfg.voice.directory,...cfg.models,...cfg.checks})
function settingsLocal(){
  const missing=Object.keys(cfg.packages).filter(k=>!cfg.ready[k])
  const models=Object.keys(cfg.models)
  const standard=['ffmpeg','whisper',...(!models.length?['base']:[]),'speakers']
  const needed=standard.filter(k=>!cfg.ready[k])
  const pickModel=models.length?`<div class="row">${field('当前本地模型',`<select id="model">${models.map(k=>option(k,'Whisper '+k,cfg.model)).join('')}</select>`)}
    <div class="grow stack tight"><small>模型文件</small><code id="modelFile">${esc(cfg.models[cfg.model])}</code></div></div>`:''
  const row=k=>{
    const pack=cfg.packages[k],ok=cfg.ready[k]
    return `<label class="settingrow ${ok?'':'choose'}">
      ${ok?icon('check',17):`<input type="checkbox" name="install" value="${k}" ${needed.includes(k)?'checked':''}>`}
      <span class="grow"><b>${esc(pack.label)}</b><small>${esc(tips[k])}</small></span>
      ${ok?pill('已就绪'):pill(pack.mb+' MB','neutral')}</label>`
  }
  const presets=[['light','轻量'],['full','访谈与播客'],['cloud','仅导入 / 在线']]
  return `<div class="sheet">
    <div class="between"><div class="row">${ill('device')}<div><h2>本机检测</h2><small>${esc(cfg.platform)} · Python ${esc(cfg.python)}</small></div></div>
      ${cfg.local?pill('本地转写已就绪'):pill('转写待配置','wait')}</div>
    ${pickModel}
    ${!cfg.available?info('当前自动安装支持 Windows x64 和 Python 3.14。建议使用 Windows 便携包。'):''}
    </div>
    <div class="sheet"><div class="between"><h2>按需安装</h2><small>安装前会列出所选文件</small></div>
    ${missing.length?`<div class="actions"><small>快速选择</small>${presets.map(([k,t])=>btn('preset',t,'','tiny',k)).join('')}</div>`:''}
    <div>${['ffmpeg','downloader','whisper','tiny','base','small','speakers'].map(row).join('')}</div>
    ${missing.length?`<div class="between"><small id="total"></small>${btn('install','安装所选组件','save','primary')}</div>`:''}
    <details><summary>已下载组件或网络受限？</summary><p class="muted">把所选的原始文件放入下面的离线目录，再选择安装。会优先校验本地包，缺少的包才会联网获取。每个文件须匹配当前版本。</p>
    <pre>${esc(cfg.offline+'\n\n'+Object.entries(cfg.packages).map(([k,v])=>v.label+'\n'+v.files.join('\n')).join('\n\n'))}</pre></details></div>
    <div class="sheet"><h2>文件位置</h2><div>${Object.entries(paths()).map(([k,v])=>`<div class="settingrow"><span class="grow"><b>${esc(k)}</b><small>${esc(v||'未检测到')}</small></span>
      ${v?tool('copyPath','复制路径','copy',k):''}</div>`).join('')}</div>
    <small>资料和个人配置与程序分开保存。分享便携包时，请勿附上这些目录。</small></div>`
}
function settingsAI(){
  const server=boot.platform.mcpServers['media-transcriber']
  return `<div class="sheet"><div class="row">${ill('link')}<div><h2>连接 AI 平台</h2><small>可选 · 本机 MCP 标准输入输出</small></div></div>
    <p>在支持本地 MCP 的客户端里添加服务，使用下面的命令和参数。默认可查找节目、按时间读逐字稿和查看笔记。关闭网页后也能使用。</p>
    ${info('只把配置交给你信任的客户端。连接后，客户端可以读取本机资料库的文字，可能将文字发送给它使用的模型。')}
    <div><div class="between"><b>本机配置</b>${btn('copyAI','复制配置','copy','tiny')}</div><pre id="connection">${esc(JSON.stringify(boot.platform,null,2))}</pre></div>
    <details><summary>平台只提供命令和参数两个输入框</summary>
    <p class="muted">传输方式选 stdio。参数按下列顺序逐个添加，包含空格的路径作为一个参数。</p>
    <pre>${esc('命令\n'+server.command+'\n\n参数\n'+server.args.join('\n'))}</pre></details></div>
    <section class="sheet"><h2>直接分享整理结果</h2><p>无需安装 AI 客户端。在详情里导出 Markdown 文件或 SRT 字幕，按需交给其他平台。导出前请核对发言人并检查笔记中是否有隐私。</p></section>`
}
renderers.settings=()=>{
  const content=ui.config==='ai'?settingsAI():ui.config==='cloud'?settingsCloud():settingsLocal()
  page.innerHTML=`<div class="settings">${heading('设置与连接','按需选择本地处理、在线转写或其他 AI 工具。',btn('refresh','重新检测','','tiny'))}
    ${tabs('config',{local:'本机组件',cloud:'转写服务',ai:'连接 AI'},ui.config)}<div class="stack section">${content}</div></div>`
  if($('#model')) $('#model').onchange=async e=>{
    try{await api('selectModel',{model:e.target.value});await updated('已切换本地模型')}
    catch(err){fail(err);e.target.value=cfg.model}
  }
  all('[name=install]').forEach(c=>c.onchange=()=>sizeTotal(c))
  sizeTotal()
}
handlers.config=config=>{ui.config=config;renderers.settings()}
function selectedPackages(){return all('[name=install]:checked').map(c=>c.value)}
function sizeTotal(ctrl){
  if(!$('#total'))return
  const models=['tiny','base','small']
  if(ctrl?.checked&&models.includes(ctrl.value)){
    all('[name=install]').forEach(c=>{if(c!==ctrl && models.includes(c.value))c.checked=false})
  }
  const ids=selectedPackages()
  $('#total').textContent=ids.length?`已选 ${ids.length} 项 · 约 ${ids.reduce((s,id)=>s+cfg.packages[id].mb,0)} MB`:'按需勾选组件'
  $('[data-op=install]').disabled=!ids.length||!cfg.available
}
handlers.preset=id=>{
  const model=cfg.model?[]:[id==='light'?'tiny':'base']
  const want=id==='cloud'?['ffmpeg']:['ffmpeg','whisper',...model,...(id==='full'?['speakers']:[])]
  all('[name=install]').forEach(c=>c.checked=want.includes(c.value))
  sizeTotal()
}
handlers.install=()=>{
  const groups=selectedPackages()
  popup('确认安装',`<div>${groups.map(k=>`<div class="settingrow">${icon('check',16)}<span class="grow">${esc(cfg.packages[k].label)}</span>${cfg.packages[k].mb} MB</div>`).join('')}</div>
    ${info('优先使用离线包，其余从项目发行站、GitHub、Hugging Face 或 PyPI 下载。文件会校验后安装，仅供当前用户使用。',true)}
    <div><small>组件目录</small><pre>${esc(cfg.directory)}</pre></div>`,'确认安装',async()=>{
      await api('install',{groups})
      await queued()
    })
}
async function copy(value){
  try{await navigator.clipboard.writeText(value);say('已复制')}
  catch{popup('手动复制',`<textarea id="copyValue" readonly rows="7">${esc(value)}</textarea>`);$('#copyValue').select()}
}
handlers.copyAI=()=>copy($('#connection').textContent)
handlers.copyPath=k=>copy(paths()[k])
