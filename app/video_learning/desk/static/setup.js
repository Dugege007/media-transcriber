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
const diagnosticLabels={ready:'已就绪',missing:'未安装',damaged:'已损坏',incompatible:'版本不符',unverified:'待验证',external:'外部',legacy:'旧版'}
const installSources={auto:'优先离线，缺少时下载',offline:'仅使用离线文件',online:'仅联网下载，保留并忽略离线文件'}
function settingsLocal(){
  const models=Object.keys(cfg.models), quick=cfg.tutorial==='cloud'||cfg.tutorial==='subtitle'
  const needed=quick?['ffmpeg']:cfg.tutorial==='ai'?[]:['ffmpeg','whisper',...(!models.length?['tiny']:[])]
  const pickModel=models.length?`<div class="row">${field('当前本地模型',`<select id="model">${models.map(k=>option(k,'Whisper '+k,cfg.model)).join('')}</select>`)}
    <div class="grow stack tight"><small>模型文件</small><code id="modelFile">${esc(cfg.models[cfg.model])}</code></div></div>`:''
  const row=k=>{
    const pack=cfg.packages[k],{status,message,code}=cfg.diagnostics[k], ok=cfg.ready[k]
    const warn=['damaged','incompatible','unverified'].includes(status)
    return `<div class="settingrow">
      <label class="row grow ${ok?'':'choose'}">
        ${ok?icon('check',17):`<input type="checkbox" name="install" value="${k}" ${needed.includes(k)?'checked':''}>`}
        <span class="grow"><b>${esc(pack.label)}</b><small>${esc(tips[k])} · ${pack.mb} MB</small>
        ${['ready','missing'].includes(status)?'':`<small class="${warn?'warn':''}">${esc(code+' · '+message)}</small>`}</span>
      </label>
      <div class="stack tight">${pill(diagnosticLabels[status],ok?'':warn?'fail':'neutral')}
        ${cfg.available&&(!ok||status==='legacy')?btn('onePackage',warn||status==='legacy'?'修复':'单独安装','','tiny',k):''}</div>
    </div>`
  }
  const presets=[['light','轻量'],['full','访谈与播客'],['cloud','仅导入 / 在线']]
  const state=cfg.local?'本地转写已就绪':cfg.ready.ffmpeg?'已可导入文件':'导入待配置'
  return `<div class="sheet">
    <div class="between"><div class="row">${ill('device')}<div><h2>本机检测</h2><small>${esc(cfg.platform)} · Python ${esc(cfg.python)}</small></div></div>
      ${pill(state,cfg.ready.ffmpeg?'':'wait')}</div>
    ${pickModel}
    ${!cfg.available?info('当前自动安装支持 Windows x64 和 Python 3.14。建议使用 Windows 便携包。'):''}
    <div class="actions">${btn('verifyComponents','深度检测','','tiny')}${btn('componentReport','查看脱敏报告','','tiny')}
      ${cfg.ready.ffmpeg?btn('nav','返回资料库','library','tiny pale','library'):''}</div>
    <small>深检仅在本机核对文件，用静音样例检测已验证来源的组件。处理任务正在使用组件时，请稍后再试。</small>
    </div>
    <div class="sheet"><div class="between"><h2>按需安装</h2><small>组件磁盘可用 ${cfg.free_mb===null?'未知':cfg.free_mb+' MB'}</small></div>
    <div class="actions"><small>快速选择</small>${presets.map(([k,t])=>btn('preset',t,'','tiny',k)).join('')}</div>
    <div>${['ffmpeg','downloader','whisper','tiny','base','small','speakers'].map(row).join('')}</div>
    ${field('安装来源',`<select id="installSource">${choices(installSources,'auto')}</select>`)}
    <div class="between"><small id="total"></small>${btn('install','安装所选组件','save','primary')}</div>
    <details><summary>离线安装清单与下载地址</summary><p class="muted">按下列名称保存原始文件，复制到离线目录并选择「仅使用离线文件」。文件名须与清单完全一致，安装时会核对 SHA-256。要忽略损坏的离线包，可主动选择「仅联网下载」。</p>
    <pre>${esc(cfg.offline+'\n\n'+Object.values(cfg.packages).map(v=>v.label+'\n'+Object.entries(v.sources).map(([name,[url,hash]])=>[name,url,'SHA-256 '+hash].join('\n')).join('\n\n')).join('\n\n'))}</pre></details>
    <details><summary>链接下载与外部工具</summary><p>部分网站另需 JavaScript 运行时。只从 Node.js 或 Deno 官方网站获取，安装后重启工作台。也可以导入合法取得的文件。</p>
    <pre>nodejs.org · ${cfg.checks.node?'已发现，未执行':'未检测到'}\ndeno.com · ${cfg.checks.deno?'已发现，未执行':'未检测到'}</pre></details></div>
    <div class="sheet"><h2>文件位置</h2><div>${Object.entries(paths()).map(([k,v])=>`<div class="settingrow"><span class="grow"><b>${esc(k)}</b><small>${esc(v||'未检测到')}</small></span>
      ${v?tool('copyPath','复制路径','copy',k):''}</div>`).join('')}</div>
    <small>资料和个人配置与程序分开保存。分享便携包时，请勿附上这些目录。</small></div>`
}
handlers.verifyComponents=async()=>{
  popup('深度检测',info('正在核对文件并运行本机样例。大型模型可能需要几分钟。'))
  try{
    await api('verifyComponents')
    await updated()
    if(modal.open && $('#modalTitle')?.textContent==='深度检测') {
      shutdownModal()
      say('检测结束，请查看每个组件的状态')
    }
  }catch(err){fail(err)}
}
handlers.componentReport=()=>{
  const text=JSON.stringify(cfg.report,null,2)
  popup('脱敏诊断报告',`<p>仅包含各组件的状态和错误码，不含目录、文件名、配置或资料。内容不会自动上传。</p><pre>${esc(text)}</pre>`,
    '复制报告',()=>copy(text))
}
function settingsAI(){
  const server=boot.platform.mcpServers['media-transcriber']
  return `${globalThis.extraAI?.()??''}<div class="sheet"><details><summary>高级手工连接 · 只读整个资料库</summary><div class="row">${ill('link')}<div><h2>连接 AI 平台</h2><small>可选 · 本机 MCP 标准输入输出</small></div></div>
    <p>在支持本地 MCP 的客户端里添加服务，使用下面的命令和参数。默认可查找节目、按时间读逐字稿和查看笔记。关闭网页后也能使用。</p>
    ${info('只把配置交给你信任的客户端。连接后，客户端可以读取本机资料库的文字，可能将文字发送给它使用的模型。')}
    <div><div class="between"><b>本机配置</b>${btn('copyAI','复制配置','copy','tiny')}</div><pre id="connection">${esc(JSON.stringify(boot.platform,null,2))}</pre></div>
    <details><summary>平台只提供命令和参数两个输入框</summary>
    <p class="muted">传输方式选 stdio。参数按下列顺序逐个添加，包含空格的路径作为一个参数。</p>
    <pre>${esc('命令\n'+server.command+'\n\n参数\n'+server.args.join('\n'))}</pre></details></details></div>
    <section class="sheet"><h2>直接分享整理结果</h2><p>无需安装 AI 客户端。在详情里导出 Markdown 文件或 SRT 字幕，按需交给其他平台。导出前请核对发言人并检查笔记中是否有隐私。</p></section>`
}
renderers.settings=()=>{
  const extras=globalThis.extraSettings||{}
  const labels=Object.fromEntries(Object.entries(extras).map(([id,c])=>[id,c.title]))
  const content=extras[ui.config]?.render?.()??(ui.config==='ai'?settingsAI():ui.config==='cloud'?settingsCloud():settingsLocal())
  page.innerHTML=`<div class="settings">${heading('设置与连接','按需选择本地处理、在线转写或其他 AI 工具。',btn('refresh','重新检测','','tiny'))}
    ${tabs('config',{local:'本机组件',cloud:'转写服务',ai:'连接 AI',...labels},ui.config)}<div class="stack section">${content}</div></div>`
  extras[ui.config]?.bind?.()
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
handlers.onePackage=k=>installPackages([k])
handlers.install=()=>installPackages(selectedPackages())
async function installPackages(groups){
  const mode=$('#installSource').value
  const plan=await api('componentPlan',{groups,mode})
  if(!plan.groups.length){await updated('所选项均已就绪');return}
  const repair=!!plan.repairs.length
  const details=plan.files.map(f=>f.file+' · '+({offline:'离线目录',network:new URL(f.url).hostname,missing:'缺失'})[f.source]).join('\n')
  const low=plan.free_mb!==null&&plan.free_mb<plan.required_mb
  popup(repair?'确认修复':'确认安装',`<div>${plan.groups.map(k=>`<div class="settingrow">${icon('check',16)}<span class="grow">${esc(cfg.packages[k].label)}</span>${cfg.packages[k].mb} MB</div>`).join('')}</div>
    ${info(installSources[mode]+'。每份文件必须通过 SHA-256 校验后才能安装。',mode!=='online')}
    ${repair?info('以下旧组件整组移至组件目录的 preserved 子目录保留，再换入通过检测的版本。'+plan.repairs.map(k=>cfg.packages[k].label).join('、')):''}
    <p class="wrap">组件与暂存共用 ${esc(plan.volume)}，预计下载不超过约 ${plan.download_mb} MB，建议预留 ${plan.required_mb} MB，可用 ${plan.free_mb??'未知'} MB。</p>
    ${low?info('可用空间可能不足，建议分组安装。'):''}
    <div><small>组件目录</small><pre>${esc(cfg.directory)}</pre><small>所需文件和来源</small><pre>${esc(details)}</pre></div>
    ${plan.missing.length?info('离线目录缺文件，请先补齐或单独安装已有组。'+cfg.offline):''}`,
    plan.missing.length?'':repair?'确认修复':'确认安装',async()=>{
      await api('install',{groups,mode,repair})
      await queued()
    })
}
async function copy(value){
  try{await navigator.clipboard.writeText(value);say('已复制')}
  catch{popup('手动复制',`<textarea id="copyValue" readonly rows="7">${esc(value)}</textarea>`);$('#copyValue').select()}
}
handlers.copyAI=()=>copy($('#connection').textContent)
handlers.copyPath=k=>copy(paths()[k])
