# 开发与构建

[返回首页](../README.md) · [使用指南](guide.md)

## 本地运行

在仓库根目录执行下列命令。源码包不含 Python 运行时。建议使用 Windows x64 的 Python 3.14。运行包下可将以下 `python` 替换为 `.\runtime\python.exe`。模型和自动安装以 Windows x64 为验证目标。声音特征保护依赖 Windows。

```powershell
python -B -X utf8 app/studio.py --isolated doctor
python -B -X utf8 app/studio.py --isolated open
python -B -X utf8 app/studio.py --isolated config
python -B -X utf8 app/studio.py --isolated list
python -B -X utf8 app/studio.py --isolated import "节目.m4a" --lang zh --speakers auto
python -B -X utf8 app/studio.py --isolated batch "圆桌" --preview --speakers 4-8
```

## 按模块调用

全局选项放在子命令之前。先运行 `python -B -X utf8 app/studio.py --isolated modules` 查询本版本命令、操作和授权选项。独立入口和示例见[使用指南](guide.md#批量处理文件夹和视频链接)与[技能说明](media-transcriber/SKILL.md)。

| 目的 | CLI | MCP 工具后缀 |
|---|---|---|
| 检查环境、组件安装和修复 | `doctor`、`rpc componentPlan`、`rpc verifyComponents`、`rpc install --confirm` | 扩展连接可用 `status`，安装由用户控制 |
| 批量导入与本机转写 | `batch --preview`、`batch`、`rpc tasks`、`rpc cancel` | `scan`、`batch`、`task`、`cancel` |
| 查阅与笔记 | `list`、`call detail`、`call note` | `find`、`lines`、`notes`、`add_note` |
| 比较、自动订正与导出 | `scores`、`rpc autoCorrect --confirm`、`changes`、`export` | `scores`、`correct`、`changes`、`export` |
| 多路在线转写或文本审校 | `rpc plan`、`rpc send --confirm`、`rpc reviewPlan`、`rpc sendReview --confirm` | 不代用户发送付费请求 |

`call` 与 `rpc` 接受标准输入中的 UTF-8 JSON 对象。批量任务与长操作共用本机工作台，`open` 可进入并退出服务。MCP 工具前缀为 `media_transcriber_`。受管连接可跨进程复查仍在历史中的自有任务，手工配置的导入连接只在当前会话内识别自己提交的任务。

### 转写计划和计时

`speakers` 缺省或为空时关闭分人，`0` 为自动，`1`～`100` 为固定人数。`speakerRange` 的 `min`、`max` 为同一范围内的两个整数，不能同时指定非空 `speakers`。同步导入、批量预检、工作台及受管连接共用校验。受管连接只能查询自己提交的任务，不能读取完整诊断日志。

用 `rpc recovery` 传入 `task` 预览旧任务。本机续转用 `rpc resume` 提交 `task` 和原计划的 `signature`。已有可用文字、无缺失但仍有问题段时直接从缓存生成待核稿。保留 `rpc recoveryDraft --confirm` 供旧调用方显式另存。另开普通转写用 `rpc resumeOrdinary --confirm` 和 `ordinary.signature`。在线恢复用返回的新票据和 `parentTask`，仍需按原有发送流程确认费用。切点和身份由本机复算。

本机单路整期任务启用 `allow_draft`。只有局部识别输出不合格时才可保留标记，取消、存储错误、缺片或无可用文字不算完成。多路合成和在线识别维持原有检查。`rpc detail` 的 `pendingParts` 给出行号、分段编号和时间。`rpc retryPart --confirm` 提交 `uid, tid, rev, line, model, language`，后端只取待核稿原始标记对应的时段，写入前再次核对所选版本和原文。每种本机识别策略独立缓存。

任务的 `elapsed` 与 `wait` 分别表示执行秒数和排队秒数。各路 `lanes` 单独记录 `elapsed`、`verified`、`reused` 和 `calls`。`calls` 包含局部修复时实际发生的调用。旧版 `count` 只代表处理数。时间戳按 UTC 写入，间隔用单调时钟测量，异常退出不补算停机时长。

`rpc tasks` 仍按执行倒序返回独立编号。工作台用 `parentTask` 关联前一次执行，`attemptKind` 为 `resume`（续转）、`part`（单段补转）或 `retry`（录后重试）时在原卡片展示最新进度。`pendingCount` 记录本次交付时的待核数，`currentPending` 反映当前选用的关联稿件。`ordinary`（另开普通转写）和 `draft`（另存草稿）单独展示。0.7.0 的关联记录按当时的固定标题前缀区分，缺少关联编号时保留独立卡片。

### 本地校对学习库

工作台通过 `desk/learning.py` 与 `Catalog.edit` 读写可选的 `learning` 索引。未启用的旧库可直接读取。人工确认使用服务端原行，校验当前版本和原文，并保留原音校验值及采样区间。`sounds.py` 区分人声、混合声和无对白事件，导入字幕不能指定已学来源。词条、校对音频与人物声纹分别管理。

- `learn_audio.py` 用非静音字节定位，按完整 PCM 摘要确认，排除多处命中、重叠和冲突。`fragments.Plan.overlay` 只在本机单路叠加已核片段。未改变的切点使用原缓存，其他区间以原计划、起点和终点单独建键。学习结果不写入模型缓存。恢复签名覆盖命中内容和样本编号，写稿与登记使用记录时复查权限。外部连接的批处理、多路和在线请求不走此路径。
- `learn_hints.py` 按需对比相同采样格式、时长接近的候选，优先完整相同的样本，再按更新时间检查，最多比较 24 条并展示 3 条。用短窗相关性和音量变化给出试听提示。`learn_terms.py` 按系列和已手工确认的发言人筛选词条。两种建议都需要人工保存。
- `learn_backup.py` 只接受版本匹配、本机来源可核实的 JSON，导入不覆盖本机决定。摘要用于检测文件损坏，不能证明文件来自可信人员。学习库接口仅供本机工作台，外部连接不能访问样本记录和原音引用。

## 测试与自检

```powershell
python -B -X utf8 -m unittest discover -s tests
python -B -X utf8 tools/smoke.py
python -B -X utf8 tools/transcription_checks.py --browser "本机 Chromium 可执行文件"
python -B -X utf8 tools/learning_checks.py --browser "本机 Chromium 可执行文件"
```

测试使用临时目录、合成素材和模拟服务。媒体集成测试需要 FFmpeg 与 FFprobe，可将它们加入 PATH，或设置 `VIDEO_LEARNING_TOOLS` 指向包含两个程序的目录。缺少工具时对应测试会跳过。

学习库浏览器检查需要 Python Playwright。使用三个本机隔离样例，验证 360 和 1280 像素下的收录、试听、词条、精确复用、反馈、撤回与备份。可用 `--screens` 保存界面截图。模型调用使用替身，结果不代表模型识别准确率。

### 网页音轨和单标签录音

扩展代码在 `chrome/`。修改来源需同步核对来源表、可选域名、扩展页面连接策略、封装限制和测试。工作台版本与扩展清单版本须一致。构建时只打包固定文件，安装器不写浏览器设置。用 Chrome 的 [tabCapture](https://developer.chrome.com/docs/extensions/reference/api/tabCapture) 在服务工作线程取得一次性流标识，离屏页只请求该标签页的声音。分块和计数在同一笔 IndexedDB 事务中提交，用户清除暂存后方可开始下一段。

在独立开发环境补做以下检查。第一条使用 Node.js 的内建测试工具。第二条使用 Python Playwright 以及支持扩展测试接口的 Chrome for Testing，另需 FFmpeg、FFprobe 和可用的 VP8、Opus、AAC、MP3 编码器。可用 `--browser` 指定测试用浏览器可执行文件，缺省使用 Playwright 的完整 Chromium。

```powershell
node --test tests/test_web_audio.mjs tests/test_podcast.mjs
python -B -X utf8 tools/browser_checks.py
python -B -X utf8 tools/podcast_checks.py
```

浏览器检查使用临时配置、合成信号和本地拦截的网页响应。下载样例在临时副本预授清单列出的域名，拒绝提示与时钟跳变分别模拟。录音、关闭面板、切换标签、换源、重启回读和中断恢复使用独立测试配置。导入表单在空白工作台中模拟 FFmpeg 就绪和上传失败，检查换文件后重新确认、已解决的提示消失、其他错误仍可见。这个用例不提交转写任务。

播客检查使用临时下载目录。验证光锥详情、播放器、单集切换、暂停、标签切换、超时、未授权、同名保护、错误后缀、公开单集核对以及试听拒绝。可给第三条命令指定 `--screens` 保存合成样本界面。固定测试无需第三方下载器，交接联调需另用全新配置及获准使用的下载器和合成素材。

`chrome/podcast.mjs` 只按受支持的页面结构提取名称和公开编号。播放器地址留在隔离环境内。官网路径只允许规范单集链接、对应播客的静态音频地址和符合限制的独立音轨。`chrome/podcast-ui.mjs` 用同源窗口锁限制一次接收一份，按实际保存路径核对结果。只在接收下一份音频或为自己创建的确切 Blob 命名时绑定 [onDeterminingFilename](https://developer.chrome.com/docs/extensions/reference/api/downloads#event-onDeterminingFilename)。先答复再解绑，不在后台常驻。下载器报告的文件名可能是随机串，甚至空建议也可能改变其原名。

多扩展联调要调换首次安装顺序，记录原始音频字节、最终路径、命名冲突提示和下一次普通下载。自动化检查还会插入同扩展的无关下载、模拟不同的下载回执，并用临时浏览器私有存储检查[文件夹写入](https://developer.chrome.com/docs/capabilities/web-apis/file-system-access)。只有用户点击专门按钮时才请求文件夹，拒绝选错的目录。检查目标文件是否存在，同名另存。测试用的目录选择器替身不验证真实授权对话框。

测试不接触个人浏览器。另行实测公开来源、真实设备、不同声音的串音对照与一小时录音。不要把模拟停顿写成电脑真实休眠。

标签录音只走工作台带会话授权的上传入口。核对 WebM 文档类型和单条 Opus 流，在本机将音频包复制到 Ogg，按解码采样帧数与 PCM 摘要复核。支持带前导采样的编码器时需要 FFmpeg 的 `setts` 滤镜支持 `prescale`。核对不通过请保留 WebM 并检查组件。入库资料以 Ogg 的内容识别，原始 WebM 和派生 Ogg 的摘要关系记录在资料目录的 `tab-<摘要>.json`。普通视频导入仍核对画面。

### 内录验证

系统内录只通过带会话授权的工作台提供。默认测试使用合成 PCM 帧。在有播放设备的 Windows 11 上，可设置 `$env:MT_TEST_AUDIO_DEVICE='1'` 后运行上述测试，额外播放数秒低音量测试音，分别采集发声和静音测试进程。不会打开麦克风。

从源码运行时，普通录音与手动补录可直接使用。若要验证 Windows 播放器联动和局部识别，先执行下列命令。编译输出在忽略的 `build/` 中，源码包只带构建材料。

```powershell
python -B -X utf8 tools/player.py
python -B -X utf8 tools/player.py --check-clocks
```

第二条命令只在内存绘制合成数字，分别记录正确、拒绝和误读的数量。退出码 0 表示该环境的全部样例符合预期，1 表示存在差异，2 表示识别组件不可用。实机须另测窗口绑定、框选、遮挡、切集和取消。只有唯一匹配并经确认的系统会话才可以取得单次控制权限。局部识别不控制播放器或录音，不参与自动剪接。

智能录音用 48 kHz 双声道 PCM 帧定位，节目时间为毫秒，定时按单调时钟的秒数计算。验收应分开检查程序退出前的最后一次清单提交、恢复后的音频序列、接缝与处理回执。合成样本的整段摘要、真实重播的重叠偏差、低音量和单声道变化的拒绝结果分别记录。

## 构建

仅制作源码包可在仓库根目录运行 `python -B -X utf8 tools/build.py --out dist`。构建 Windows 三包还需以下条件。

- Windows x64、Python 3.14、用于绘制图标的 Pillow，以及未经改动的[官方 Python 3.14.11 嵌入式包](https://www.python.org/ftp/python/3.14.11/python-3.14.11-embed-amd64.zip)。脚本会核对嵌入式包的 SHA-256。
- Visual Studio 或 Build Tools 的 Roslyn C# 编译器，以及 .NET Framework 的 Windows Forms、System.Web.Extensions 和压缩库等引用程序集。脚本在 Visual Studio 的 `MSBuild\Current\Bin\Roslyn` 下查找 `csc.exe`。自定义安装位置可将 `MEDIA_TRANSCRIBER_CSC` 设为该编译器的完整路径。终端用户无需安装编译器。
- Windows 10 或 11 SDK 的 Windows.winmd 与 .NET Framework 4.8 目标包。三包构建同时编译 tools/player.cs 和 tools/clocks.cs，仅将助手程序放入 Windows 运行包。

以下 PowerShell 示例假定嵌入式包位于当前目录，`dist` 为本次构建的独立输出目录。已有同名但内容不同的文件时脚本会停止，请换用新目录。

```powershell
$packages = python -B -X utf8 tools/build.py --out dist --runtime python-3.14.11-embed-amd64.zip | ConvertFrom-Json
if ($LASTEXITCODE -ne 0 -or $packages.Count -ne 3) { throw "三包构建未完成" }
$packages | Format-Table file, bytes, sha256
```

| 同一版本的产物 | 内容 |
|---|---|
| `media-transcriber-<版本>-源码.zip` | 应用、可选 Chrome 扩展、帮助、测试与构建脚本，含 `tools/installer.py` 和 `tools/installer.cs` |
| `media-transcriber-<版本>-Windows-x64.zip` | 应用、可选 Chrome 扩展、帮助、私有 Python、启动脚本、图标和维护器 |
| `media-transcriber-<版本>-Windows-x64-Setup.exe` | 用户级安装向导，嵌入本次生成的完整 Windows 便携 ZIP |

两份 ZIP 按文件清单构建，内含 `SHA256.json`。三包均不打入个人配置、资料库、语音模型或其他按需下载的工具。应用版本来自 `app/video_learning/desk/version.json`。构建命令不创建标签或发布 Release。

同一目录下还会生成 `SHA256SUMS.txt` 和 `release.json`。在已核实的干净提交上构建时追加 `--commit (git rev-parse HEAD)`，省略时清单的提交字段为空。可用 `python -B -X utf8 tools/build.py --out dist --verify` 复核三个文件和清单的一致性，也可指定预期 `--commit`。此清单记录本地未签名候选，不能用来证明来源。

发布前在独立环境验收安装、维护和升级，按发布方流程完成签名并重新核对最终摘要。获准发布后，将已核验的三包作为同一个 `v<版本>` 正式 Release 的附件，保留上述文件名，另附最终校验表和发布说明。不要用自动生成的仓库归档代替项目源码包。缺包时客户端不会将该版本提示为可升级。

### 检查安装包与便携包

接续上述命令，使用新目录解压并验证。两个 EXE 的 `--verify` 都会执行文件校验，成功退出码为 `0`，不会启动安装或卸载。Setup 自检另核对嵌入的 ZIP 摘要。

```powershell
$setup = $packages | Where-Object { $_.file.EndsWith("-Setup.exe") }
$portable = $packages | Where-Object { $_.file.EndsWith("-Windows-x64.zip") }
$checkDir = Join-Path "dist" ("check-" + [guid]::NewGuid().ToString("N"))
Expand-Archive -LiteralPath $portable.file -DestinationPath $checkDir
$root = Join-Path $checkDir ([IO.Path]::GetFileNameWithoutExtension($portable.file))
foreach ($exe in @($setup.file, (Join-Path $root "维护音视频转写助手.exe"))) {
    $check = Start-Process -FilePath (Resolve-Path -LiteralPath $exe).Path -ArgumentList "--verify" -WindowStyle Hidden -PassThru -Wait
    if ($check.ExitCode -ne 0) { throw "文件校验失败 $exe" }
}
```

校验通过仅说明文件与包内清单一致。发布者身份、签名、真实安装与卸载仍需分别核验。安装验收应在隔离的 Windows 普通账户下完成，使用含中文和空格的自选目录、测试库和测试配置。核对安装登记、快捷方式、升级修复和重装。维护器应默认选中前六类，资料库仍未选中。测试资料清理时仅使用可丢弃样本，并覆盖取消确认、目录被替换、文件占用和回收站不可用。

## 代码结构

- `desk/recorder.py` 管理本次授权和录音。分段写入与恢复由 `smart_recorder.py`、`record_store.py` 负责。时间映射与观测在 `programme.py`、`player.py`、`local_clock.py`。接缝核对、版本及独立回执在 `wave_match.py`、`record_edit.py`、`record_delivery.py`。

- `app/video_learning/sources.py` 处理站点地址、身份和下载。增加新站点需实现来源检查及唯一标识，核对成片后交给 `jobs.py`、`media.py`。不要将任意网页传给通用下载器。
- `tracks.py`、`speakers.py` 处理文字及分人。`desk/identity.py` 负责样本选择与保守比对，`desk/catalog.py` 维护系列和版本。
- `desk/components.py` 管理本机环境，`credentials.py` 与 `providers.py` 分开处理凭据和接口。`online.py` 执行转写计划，`timing.py` 记录进度，`reconcile.py` 对齐，`review.py` 校验与采纳建议。网页由 `desk/server.py` 和 `desk/static` 提供，`desk/bridge.py` 独立提供 MCP。

## 许可与分发

本仓库尚未指定开源许可证。运行包包含原版 Python 运行时及 `runtime/LICENSE.txt`。可选组件分别从 FFmpeg 发行站、yt-dlp、whisper.cpp、Hugging Face、sherpa-onnx 和 PyPI 等上游获取，使用前查看其条款和模型说明。
