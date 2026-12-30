"""Local batch discovery. Resolving inputs never downloads or opens a recording."""
from dataclasses import dataclass
import os
from pathlib import Path
import re

from .. import media, sources
from ..core import Problem, digest, encoded, require

LIMIT = 100
SCAN_LIMIT = 10000


def linked(path):
    return path.is_symlink() or path.is_junction()


def checked_path(value, roots):
    """Restrict a connector to paths granted on its command line, never on the wire."""
    require(value and not value.startswith(("\\\\", "//")), "请选择本机路径")
    p = Path(value)
    require(not roots or p.is_absolute(), "请使用授权范围内的绝对路径")
    if not roots:
        p = p.expanduser()
    p = Path(os.path.abspath(p))
    require(not roots or any(p == r or p.is_relative_to(r) for r in roots), "来源超出授权范围")
    require(not any(linked(x) for x in (*reversed(p.parents), p)), "请使用原始文件或目录，不接受链接")
    resolved = p.resolve(strict=True)
    require(not roots or any(resolved == r or resolved.is_relative_to(r) for r in roots), "来源超出授权范围")
    return resolved


@dataclass(frozen=True)
class Input:
    value: Path | str
    index: int
    size: int = 0
    stamp: tuple = ()

    def public(self):
        local = isinstance(self.value, Path)
        return {"input": self.index, "kind": "file" if local else "link",
                "name": self.value.name if local else self.value, "bytes": self.size}

    def verify(self):
        if isinstance(self.value, Path):
            checked_path(str(self.value), (self.value,))
            stat = self.value.stat()
            require(self.stamp == (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns),
                    "预检后文件已变化，请重新选择")


def discover(values, *, recursive=False, roots=None, links=True, exclude=()):
    """roots=None for a local human. Empty connector grants mean links only."""
    require(isinstance(values, list) and 1 <= len(values) <= LIMIT, "每次提供 1 到 100 个来源")
    require(type(recursive) is bool, "请核对子目录选项")
    seen, selected, errors = set(), [], []
    counts = {"duplicates": 0, "skipped": 0}
    scanned = 0

    def include(value, index):
        if isinstance(value, str):
            item = Input(value, index)
        else:
            require(not any(value.is_relative_to(root) for root in exclude), "不能重新扫描资料库或配置目录")
            require(value.suffix.lower() in media.LOCAL_SUFFIXES and value.is_file(),
                    "请选择支持的音视频文件")
            stat = value.stat()
            require(0 < stat.st_size <= 20*1024**3, "文件为空或超过 20 GB")
            item = Input(value, index, stat.st_size, (stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns))
        if value in seen:
            counts["duplicates"] += 1
        else:
            seen.add(value)
            selected.append(item)

    def scan(folder, index):
        nonlocal scanned
        require(not any(folder.is_relative_to(root) for root in exclude), "不能重新扫描资料库或配置目录")
        entries = []
        for path in folder.iterdir():
            scanned += 1
            if scanned > SCAN_LIMIT:
                return
            entries.append(path)
        for path in sorted(entries, key=lambda p: p.name.casefold()):
            if len(selected) > LIMIT or scanned > SCAN_LIMIT:
                return
            if linked(path) or path.name.startswith(".") or path in exclude:
                counts["skipped"] += 1
            elif path.is_dir() and recursive:
                scan(path, index)
            elif path.suffix.lower() in media.LOCAL_SUFFIXES and path.is_file():
                include(path, index)
            else:
                counts["skipped"] += 1

    for index, value in enumerate(values, 1):
        before = len(selected) + counts["duplicates"]
        try:
            require(isinstance(value, str) and 0 < len(value.strip()) <= 4096, "来源格式无效")
            raw = value.strip()
            if "://" in raw or re.fullmatch(sources.BV, raw):
                require(links, "未授权下载链接")
                source, _ = sources.identify(raw)
                require("/cheese/" not in source["url"], "请使用单集公开视频或本地文件")
                include(source["url"], index)
            else:
                require(roots is None or roots, "未授权本地素材")
                path = checked_path(raw, roots)
                if path.is_dir():
                    scan(path, index)
                    require(len(selected) + counts["duplicates"] > before, "目录内没有可用的音视频，可尝试包含子目录")
                else:
                    include(path, index)
        except (ValueError, OSError, RecursionError) as exc:
            errors.append({"input": index, "error": str(exc) if isinstance(exc, Problem)
                           else "来源不存在、不可读或格式不受支持"})
        require(scanned <= SCAN_LIMIT and len(selected) <= LIMIT, "扫描超过一万项或音视频超过 100 项，请分批选择")
    return selected, {**counts, "errors": errors, "items": [item.public() for item in selected],
                      "count": len(selected), "bytes": sum(item.size for item in selected)}


def execute(values, options, submit=None, request_id=None, **scope):
    if request_id is not None:
        require(isinstance(request_id,str) and 1 <= len(request_id) <= 120, "请提供有效的请求编号")
    items, result = discover(values, **scope)
    result.update(preview=submit is None, ok=not result["errors"])
    # A bad path must not cause partial, unannounced downloads.
    if submit is not None and result["ok"]:
        for item, row in zip(items, result["items"]):
            try:
                item.verify()
                params = dict(options)
                if request_id is not None:
                    params["requestId"] = digest(encoded([request_id, str(item.value), item.stamp, params]))
                row.update(submit(item.value, params))
            except (Problem, OSError) as exc:
                row["error"] = str(exc) if isinstance(exc, Problem) else "文件或本机工作台不可用，请先核对任务"
                result["ok"] = False
    return result
