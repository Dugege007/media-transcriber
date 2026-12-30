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
```

## 测试与自检

```powershell
python -B -X utf8 -m unittest discover -s tests
python -B -X utf8 tools/smoke.py
```

测试使用临时目录、合成素材和模拟服务。媒体集成测试需要 FFmpeg 与 FFprobe，可将它们加入 PATH，或设置 `VIDEO_LEARNING_TOOLS` 指向包含两个程序的目录。缺少工具时对应测试会跳过。

## 构建

制作源码包可直接运行 `python tools/build.py --out dist`。要构建运行包，构建环境另需 Pillow 绘制图标和 [官方 Python 3.14.11 嵌入式包](https://www.python.org/ftp/python/3.14.11/python-3.14.11-embed-amd64.zip)。执行 `python tools/build.py --out dist --runtime python-3.14.11-embed-amd64.zip`。构建校验运行时摘要，按清单选文件，压缩包内带 `SHA256.json`。源码与运行包均不含个人配置、资料库或语音模型。

## 代码结构

- `app/video_learning/sources.py` 处理站点地址、身份和下载。增加新站点需实现来源检查及唯一标识，核对成片后交给 `jobs.py`、`media.py`。不要将任意网页传给通用下载器。
- `tracks.py`、`speakers.py` 处理文字及分人。`desk/identity.py` 负责样本选择与保守比对，`desk/catalog.py` 维护系列和版本。
- `desk/components.py` 管理本机环境，`credentials.py` 与 `providers.py` 分开处理凭据和接口。`online.py` 执行转写计划，`timing.py` 记录进度，`reconcile.py` 对齐，`review.py` 校验与采纳建议。网页由 `desk/server.py` 和 `desk/static` 提供，`desk/bridge.py` 独立提供 MCP。

## 许可与分发

本仓库尚未指定开源许可证。运行包包含原版 Python 运行时及 `runtime/LICENSE.txt`。可选组件分别从 FFmpeg 发行站、yt-dlp、whisper.cpp、Hugging Face、sherpa-onnx 和 PyPI 等上游获取，使用前查看其条款和模型说明。
