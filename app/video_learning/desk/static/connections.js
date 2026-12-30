'use strict'
globalThis.extraAI=()=>`
  <section class="sheet">
    <div class="between"><h2>按需授权</h2>${pill('可随时撤销')}</div>
    <p>为 Codex、WorkBuddy 或其他本机客户端单独创建连接。可限制为一期节目，或授权指定文件夹，让 AI 提交批量转写。</p>
    <div class="actions">${btn('grantNew','创建连接','link','primary')}${btn('grantList','管理连接')}${btn('grantTest','测试默认连接')}</div>
    <small>仅本节创建的连接可在这里撤销。通用配置需在客户端自行移除。</small>
  </section>
  <section class="sheet"><h2>添加操作说明 · Skill</h2>
    <p>技能帮助客户端选择工具，不额外授予权限。Codex 可安装到当前用户的技能目录。WorkBuddy 可在技能管理中导入本地技能包。</p>
    <div class="actions">${btn('installSkill','安装到 Codex')}${btn('skillFile','下载 Skill 压缩包')}</div>
    <small>安装后试问「找出上一期访谈，列出前三句的原文和时间」。只有另行授权后才可写入或转写。</small>
  </section>`

handlers.grantNew=()=>{
  const entries=db.items.map(r=>option(r.id,r.title+' · '+r.id.slice(-6),'')).join('')
  popup('创建 AI 连接',`<div class="stack">
    ${field('连接名称','<input id="connName" required maxlength="48" placeholder="例：Codex 访谈整理">')}
    ${field('可读取的文字范围','<select id="connEpisode" required><option value="">请选择授权范围</option><option value="incoming">仅本连接提交的节目（含重复素材的旧稿和笔记）</option><option value="*">整个资料库，含未来新增节目</option>'+entries+'</select>')}
    ${info('请仅连接受信任的客户端。AI 可能将选定范围内的原文和笔记发送给模型服务商。')}
    ${check('analysis','比较模型评分、读取订正记录和导出文字')}
    ${check('allow_correction','允许本机全文订正并另存，包含评分和导出权限')}
    ${check('allow_notes','允许追加笔记')}
    <div id="newSources" class="stack tight">
      ${field('可选 · 授权导入素材的文件夹','<input id="connFolder" placeholder="输入本机完整目录路径">','允许读取该目录及子目录中的音视频，留空不授权。')}
      ${check('allow_links','允许下载支持的公开视频链接和 BV 号并本机处理')}
    </div>
    <small>不会向 AI 提供服务密钥、付费提交、升级或卸载权限。客户端具有的其他系统权限须在客户端单独管理。</small>
  </div>`,'生成配置',async()=>{
    const episode=$('#connEpisode').value
    const config=await api('newConnection',{name:$('#connName').value.trim(),episode,
      folder:$('#newSources').hidden?'':$('#connFolder').value.trim(),analysis:$('#analysis').checked,
      allow_correction:$('#allow_correction').checked,allow_notes:$('#allow_notes').checked,
      allow_links:!$('#newSources').hidden&&$('#allow_links').checked})
    showGrant(config)
    return false
  })
  $('#connEpisode').onchange=e=>$('#newSources').hidden=e.target.value.length===24
}
function showGrant(grant){
  const id=grant.id
  const json=JSON.stringify(grant.config,null,2)
  const flags=grant.flags
  const scope=flags.episode.length?'节目 '+flags.episode[0]:flags.incoming?'本连接导入的节目（最近 100 项任务）':'全库，含未来新增节目'
  const permissions=[scope,...flags.allow_input,flags.allow_links?'链接下载':'',flags.analysis||flags.allow_correction?'评分和导出':'',flags.allow_correction?'自动订正':'',flags.allow_notes?'追加笔记':''].filter(Boolean)
  popup(grant.name,`<div class="stack">
    ${info(permissions.map(esc).join(' · '),true)}
    <p>在客户端新增本地 stdio 服务并重载。只添加此项，保留其他连接。</p>
    <div class="between"><b>Codex · TOML</b>${btn('grantCopy','复制','copy','tiny','grantToml')}</div>
    <pre id="grantToml">${esc(grant.toml)}</pre>
    <div class="between"><b>WorkBuddy · 自定义连接器</b>${btn('grantCopy','复制','copy','tiny','grantJSON')}</div>
    <pre id="grantJSON">${esc(json)}</pre>
    <div class="actions">${btn('grantTest','测试本机连接','link','primary',id)}${btn('grantRevoke','撤销授权','','',id)}</div></div>`,null,null,true)
}
handlers.grantCopy=id=>copy($('#'+id).textContent)
handlers.grantList=async()=>{
  const records=await api('connections')
  popup('管理连接',records.length?records.map(row=>`<div class="settingrow"><b class="grow wrap">${esc(row.name)}</b>
    ${btn('grantOpen','配置','','tiny',row.id)}${btn('grantRevoke','撤销','','tiny',row.id)}</div>`).join(''):
    info('还没有创建受管连接。默认只读连接请在客户端管理。',true))
}
handlers.grantOpen=async profile=>showGrant(await api('getConnection',{profile}))
handlers.grantTest=async profile=>{
  const result=await api('testConnection',{profile:profile||null})
  popup('本机连接可用',info('本机服务返回 '+result.tools.length+' 个工具。请再到 AI 客户端发起一次实际查询。',true)+
    '<pre>'+esc(result.tools.join('\n'))+'</pre>')
}
handlers.grantRevoke=profile=>popup('撤销这条连接',info('撤销后，客户端无法再用这条授权调用工具。已提交任务继续运行，停止任务请到「处理任务」。客户端中的配置需单独移除。'),
  '撤销授权',async()=>{await api('revokeConnection',{profile});say('已撤销授权')})
handlers.installSkill=()=>popup('安装操作说明',info('在当前用户的 .agents/skills/media-transcriber 下安装 Skill，已有同名目录会保留。不会修改服务配置。',true),
  '确认安装',async()=>{await api('installSkill');say('已安装，请在 Codex 中重新加载技能',5200)})
handlers.skillFile=async()=>{
  const {data}=await api('skillPackage')
  const a=document.createElement('a')
  a.href=URL.createObjectURL(new Blob([Uint8Array.from(atob(data),v=>v.charCodeAt(0))],{type:'application/zip'}))
  a.download='media-transcriber-skill.zip'
  a.click()
  setTimeout(()=>URL.revokeObjectURL(a.href),30000)
}
