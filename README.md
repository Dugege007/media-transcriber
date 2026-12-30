# 音视频转写助手

在 Windows 上把访谈、播客和课程转成带时间戳的逐字稿。在浏览器里分辨说话人、逐句回听校对，导出 Markdown 笔记或 SRT 字幕。

可用本机 Whisper 离线转写，也可接入在线服务，对照多份结果。

## 快速开始

使用 Windows x64 和 Python 3.14，在项目根目录运行以下命令。

```powershell
python -B -X utf8 app/studio.py --isolated open
```

1. 在 **设置与连接 → 本机组件** 选择「轻量」，安装 FFmpeg、Whisper 和模型。
2. 回到 **资料库**，导入一段录音或视频，选择本地转写。
3. 打开逐字稿，点击文字回听，校对后导出。

[使用指南](docs/guide.md) · [开发与构建](docs/development.md) · [更新记录](CHANGELOG.md)
