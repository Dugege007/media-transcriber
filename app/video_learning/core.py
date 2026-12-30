"""Shared process and storage primitives. Jobs contain data, never commands."""
from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
from contextlib import contextmanager
from contextvars import ContextVar
from uuid import uuid4


class Problem(ValueError):
    """Short, user-facing error without process output, cookies or source URLs."""


progress = ContextVar("progress", default=None)


def checkpoint(message):
    callback = progress.get()
    if callback:
        callback(message)


def require(ok, why):
    if not ok:
        raise Problem(why)


def number(value, why="时间码无效"):
    require(not isinstance(value, bool), why)
    try:
        n = float(value)
    except (TypeError, ValueError):
        raise Problem(why) from None
    require(math.isfinite(n) and n >= 0, why)
    return n


def digest(data):
    return hashlib.sha256(data).hexdigest()


def fingerprint(path):
    require(path.is_file() and not path.is_symlink(), "文件缺失或为链接，请核对原件")
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def read(path):
    require(path.is_file() and not path.is_symlink(), f"找不到有效的 {path.name}")
    return json.loads(path.read_text(encoding="utf-8-sig"))


def encoded(obj):
    return (json.dumps(obj, ensure_ascii=False, sort_keys=True, indent=2,
                       allow_nan=False) + "\n").encode()


def save(path, obj):
    data = obj if isinstance(obj, bytes) else encoded(obj)
    require(not path.is_symlink(), "拒绝替换链接")
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name("." + uuid4().hex + ".tmp")
    with tmp.open("xb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    tmp.replace(path)


def immutable(path, content):
    data = content if isinstance(content, bytes) else encoded(content)
    if path.exists():
        require(not path.is_symlink() and path.read_bytes() == data,
                f"已有不同的 {path.name}，保留原件")
    else:
        save(path, data)


def child(root, *parts):
    """Reject escapes, Windows junctions outside the root and linked job files."""
    p = root
    for part in parts:
        require(isinstance(part, str) and part not in ("", ".", "..") and
                not re.search(r'[\\/:*?"<>|\x00-\x1f]', part), "目录或编号无效")
        p = p / part
        require(not p.is_symlink() and p.resolve().parent == p.parent.resolve(),
                "工作路径不能指向其他目录")
    return p


@contextmanager
def lock(root):
    """OS lock, released even if interrupted. Never infer failure from a timestamp."""
    root.mkdir(parents=True, exist_ok=True)
    with child(root, ".lock").open("a+b") as stream:
        stream.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise Problem("该任务正在处理或无法独占，请稍后查状态") from None
        yield


def tools_dir():
    local = Path(os.getenv("LOCALAPPDATA") or Path.home() / ".local" / "share")
    return Path(os.getenv("VIDEO_LEARNING_TOOLS") or local / "CodeXVideo" / "tools").resolve()


def tool(name, required=True):
    extras = os.getenv("MEDIA_TRANSCRIBER_COMPONENTS")
    if extras:
        group = {"ffmpeg": "ffmpeg", "ffprobe": "ffmpeg", "whisper-cli": "whisper", "yt-dlp": "downloader"}
        if name in group:
            candidate = child(Path(extras), group[name], name + (".exe" if os.name == "nt" else ""))
            if candidate.is_file():
                return str(candidate)
            if os.getenv("MEDIA_TRANSCRIBER_INHERIT") == "0":
                require(not required, f"缺少 {name}，可前往设置安装")
                return None
    file = tools_dir() / (name + (".exe" if os.name == "nt" else ""))
    if file.is_file():
        return str(file)
    path = shutil.which(name)
    require(path or not required, f"未找到 {name}，请检查工具目录")
    return path


def run(argv, *, timeout, label, cwd=None, stdin=None, success=(0,)):
    """Never forward unfiltered stderr or shell-expand an input as a command."""
    checkpoint(label)
    try:
        proc = subprocess.run(list(map(str, argv)), input=stdin, cwd=cwd,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              timeout=timeout, check=False,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except subprocess.TimeoutExpired:
        raise Problem(f"{label}超时，已保留此前完成的材料") from None
    except OSError:
        raise Problem(f"{label}无法启动，请检查程序和目录权限") from None
    if proc.returncode not in success:
        err = proc.stderr.lower()
        for token, why in ((b"sign in", "需要本人登录或核实访问权限"),
                           (b"connectionreseterror", "连接被重置，请核对站点和网络"),
                           (b"video is unavailable", "视频不可用，请核对原链接"),
                           (b"not available", "请求内容或格式不可用"),
                           (b"unsupported url", "该链接暂不支持，可导入本地成片"),
                           (b"no space left", "磁盘空间不足"),
                           (b"429", "请求受限，请暂停并稍后重试"),
                           (b"403", "访问被拒绝，请核对权限"),
                           (b"certificate verify", "无法核实站点证书")):
            if token in err:
                raise Problem(f"{label}失败，{why}")
        raise Problem(f"{label}失败（退出码 {proc.returncode}）")
    return proc.stdout


def stamp(seconds):
    ms = round(number(seconds) * 1000)
    return f"{ms//60000:02d}:{ms//1000%60:02d}.{ms%1000:03d}"


def seconds(value):
    if isinstance(value, str) and ":" in value:
        parts = value.replace(",", ".").split(":")
        require(len(parts) in (2, 3) and all(i.isdigit() for i in parts[:-1])
                and all(number(i) < 60 for i in parts[1:]), "时间码应为 分:秒 或 时:分:秒")
        return sum(number(p) * 60 ** i for i, p in enumerate(reversed(parts)))
    return number(value)
