"""Pinned optional components. No pip, machine PATH edits or arbitrary installers."""
import importlib.util
import os
from pathlib import Path
import platform
import shutil
import sys
import tarfile
import tempfile
import time
import urllib.request
from zipfile import ZipFile

from .. import core, speakers
from ..core import Problem, child, fingerprint, lock, read, require, save

PACKAGES = read(Path(__file__).with_name("packages.json"))
MODELS = ("small", "base", "tiny")
WHISPER = ("whisper-cli.exe", "ggml-base.dll", "ggml-cpu.dll", "ggml.dll", "whisper.dll", "SDL2.dll")
LIMIT = 650_000_000


class SecureURL(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        require(newurl.startswith("https://"), "下载重定向无效")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def obtain(filename, url, sha, directory, offline, progress):
    src = child(offline, filename)
    if src.is_file():
        require(fingerprint(src) == sha, "离线包未通过校验，请核对 "+filename)
        return src
    dest = directory / filename
    try:
        with urllib.request.build_opener(SecureURL()).open(url, timeout=90) as response, dest.open("xb") as out:
            size = 0
            while data := response.read(1024*1024):
                size += len(data)
                require(size <= LIMIT, "下载文件大小异常")
                out.write(data)
                if size % (8*1024*1024) == 0:
                    progress(f"已下载 {size//1048576} MB · {filename}")
    except OSError:
        raise Problem("下载未完成，请检查联网或放入离线包 "+filename) from None
    require(fingerprint(dest) == sha, "下载校验失败，未使用 "+filename)
    return dest


def copy_member(archive, name, target):
    with archive.open(name) as src, target.open("xb") as dest:
        shutil.copyfileobj(src, dest)


def expand(group, paths, out):
    first = paths[0]
    if group == "speakers":
        for path in paths:
            if path.name.endswith(".whl"):
                with ZipFile(path) as archive:
                    for item in archive.infolist():
                        if not item.is_dir() and ".data/" not in item.filename:
                            archive.extract(item, out)
            elif path.name.endswith(".tar.bz2"):
                with tarfile.open(path) as archive:
                    for f, dest in (("model.onnx", "segmentation.onnx"), ("LICENSE", "LICENSE-reverb")):
                        item = archive.getmember("sherpa-onnx-reverb-diarization-v1/"+f)
                        require(item.isfile(), "分人安装包无效")
                        (out / dest).write_bytes(archive.extractfile(item).read())
            elif path.suffix == ".onnx":
                shutil.copyfile(path, out / "embedding.onnx")
    elif group in ("whisper", "ffmpeg"):
        with ZipFile(first) as archive:
            if group == "whisper":
                for file in WHISPER:
                    copy_member(archive, "Release/"+file, out / file)
            else:
                for file in ("ffmpeg.exe", "ffprobe.exe"):
                    copy_member(archive, "ffmpeg-9.1-essentials_build/bin/"+file, out / file)
    else:
        shutil.copyfile(first, out / first.name)
    hashes = {p.relative_to(out).as_posix(): fingerprint(p) for p in out.rglob("*") if p.is_file()}
    save(out / ".video-learning-files.json", hashes)


class Components:
    def __init__(self, state, *, inherit=True):
        self.state = state.resolve()
        self.path = child(self.state, "components")
        self.offline = child(self.state, "offline")
        self.prefs = child(self.state, "preferences.json")
        self.inherit = inherit
        self.model = None
        self.apply()

    def config(self):
        return read(self.prefs) if self.prefs.exists() else {}

    def available(self):
        return os.name == "nt" and sys.version_info[:2] == (3, 14) and platform.machine().lower() in ("amd64", "x86_64")

    def apply(self):
        # Only the standalone process opts in. Other programs keep their original paths.
        os.environ["MEDIA_TRANSCRIBER_COMPONENTS"] = str(self.path)
        os.environ["MEDIA_TRANSCRIBER_INHERIT"] = "1" if self.inherit else "0"
        self.model = self.config().get("model")
        choices = self.models()
        if self.model not in choices:
            self.model = next(iter(choices), None)

    def models(self):
        result = {}
        for k in MODELS:
            filename = f"ggml-{k}.bin"
            options = [child(self.path, k, filename)]
            if self.inherit:
                options.append(core.tools_dir()/filename)
            for path in options:
                if path.is_file():
                    result[k] = str(path)
                    break
        return result

    def set_model(self, model):
        require(model in self.models(), "请先安装所选模型")
        with lock(self.state):
            save(self.prefs, {**self.config(), "model": model})
            self.apply()

    def inspect(self):
        checks = {k:core.tool(k, False) for k in ("ffmpeg", "ffprobe", "yt-dlp", "whisper-cli", "node")}
        models = self.models()
        voice = speakers.available()
        media = bool(checks["ffmpeg"] and checks["ffprobe"])
        ready = {"ffmpeg": media, "downloader": bool(checks["yt-dlp"]),
                 "whisper": bool(checks["whisper-cli"]), "speakers": voice["sherpa"],
                 **{k: k in models for k in MODELS}}
        return {"platform": platform.system()+" · "+platform.machine(), "python": platform.python_version(),
                "available": self.available(), "checks": checks, "models": models, "model": self.model,
                "voice": voice, "pillow": bool(importlib.util.find_spec("PIL")),
                "local": bool(media and ready["whisper"] and self.model), "ready": ready,
                "directory": str(self.path), "offline": str(self.offline),
                "packages": {k: {"label": v[0], "mb": v[1], "files": list(v[2])} for k,v in PACKAGES.items()}}

    def install(self, groups, progress):
        require(self.available(), "自动安装目前支持 Windows x64 与 Python 3.14")
        require(isinstance(groups, list) and groups and len(groups) == len(set(groups))
                and all(x in PACKAGES for x in groups), "请核对组件选项")
        self.path.mkdir(parents=True, exist_ok=True)
        self.offline.mkdir(parents=True, exist_ok=True)
        with lock(self.path):
            for group in groups:
                title, mb, files = PACKAGES[group]
                dest = child(self.path, group)
                if dest.exists():
                    manifest = read(child(dest, ".video-learning-files.json"))
                    require(manifest and all(fingerprint(child(dest, *k.split("/"))) == v
                                             for k, v in manifest.items()), "已安装组件有变更，保留原状")
                    continue
                require(shutil.disk_usage(self.path).free > (mb*3+250)*1_000_000, "组件安装空间不足")
                progress("准备安装 · "+title)
                with tempfile.TemporaryDirectory(dir=self.path, prefix="tmp-") as tmp:
                    root = Path(tmp)
                    sources = [obtain(k, url, sha, root, self.offline, progress)
                               for k, (url, sha) in files.items()]
                    stage = root/"ready"
                    stage.mkdir()
                    progress("正在核对 · "+title)
                    expand(group, sources, stage)
                    # Windows may briefly hold a freshly scanned executable open.
                    for delay in (0, .15, .35, .7, 1.4, 2.8):
                        if delay:
                            progress("正在等待文件可用 · "+title)
                            time.sleep(delay)
                        try:
                            stage.rename(dest)
                            break
                        except PermissionError:
                            if dest.exists() or delay == 2.8:
                                raise Problem("无法保存组件，请核对当前用户的目录访问权限后重试 · "+title) from None
                self.apply()
        chosen = [x for x in groups if x in MODELS]
        if chosen:
            self.set_model(chosen[-1])
        return self.inspect()
