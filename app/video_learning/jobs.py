"""Durable full-video intake with independent, idempotent checkpoints."""
from __future__ import annotations

from pathlib import Path
import os
import re
import shutil
from uuid import uuid4

from . import media, sources
from .core import child, fingerprint, immutable, lock, number, read, require
from .desk import storage_dir


def home():
    configured = os.getenv("VIDEO_LEARNING_HOME")
    if configured:
        return Path(configured).resolve()

    documents = Path.home() / "Documents"
    current = documents / "音视频转写"
    previous = documents / "视频学习"
    # Do not adopt an unrelated folder or split an existing library on upgrade.
    if not current.exists() and previous.is_dir():
        if (storage_dir(previous) / "catalog.json").is_file() or any(
            re.fullmatch(r"[0-9a-f]{24}", path.parent.name) and path.is_file()
            for path in (previous / "items").glob("*/source.json")
        ):
            return previous.resolve()
    return current.resolve()


def directory(root, uid):
    require(re.fullmatch(r"[0-9a-f]{24}", uid), "任务编号无效")
    return child(root, "items", uid)


def source_media(folder, *, recheck=True):
    meta = read(child(folder, "media.json"))
    path = child(folder, "source", meta["file"])
    require(path.is_file() and path.stat().st_size == meta["bytes"], "原片缺失或大小变化")
    if recheck:
        require(fingerprint(path) == meta["sha256"], "原片已变化，请按新版本重新导入")
    return path, meta


def sound(folder):
    meta = read(child(folder, "audio.json"))
    path = child(folder, "audio.wav")
    require(meta["media"] == read(child(folder, "media.json"))["sha256"]
            and fingerprint(path) == meta["sha256"], "音频与原片的核对失败")
    return path, meta


def _intake(folder, source, local, expected, browser, downloader):
    target = child(folder, "source")
    target.mkdir(exist_ok=True)
    checkpoint = child(folder, "intake.json")
    if checkpoint.is_file():
        info = read(checkpoint)
        file = child(target, info["file"])
        require(fingerprint(file) == info["sha256"], "下载缓存已变化，请先核对成片")
    else:
        if local:
            stem = "recording" if local.suffix.lower() in media.AUDIO else "video"
            # A mislabeled first import must not poison the content-addressed
            # checkpoint for a later import under the correct media type.
            media.probe(local, audio_index=source["audio_index"])
            file = child(target, stem + local.suffix.lower())
            if not file.exists():
                require(shutil.disk_usage(target).free > local.stat().st_size, "保存完整视频的空间不足")
                tmp = child(target, uuid4().hex + ".part")
                shutil.copyfile(local, tmp)
                require(fingerprint(tmp) == source["identity"], "复制期间源文件发生变化")
                tmp.replace(file)
            checksum = fingerprint(file)
            require(checksum == source["identity"], "本地缓存与原件指纹不一致")
            info = {"title": local.stem, "author": "作者不详", "date": "日期不详",
                    "expected": None}
        else:
            file, info = downloader(source, target, browser=browser, expected=expected)
            require(file.parent.resolve() == target.resolve() and not file.is_symlink()
                    and file.suffix.lower() in media.SUFFIXES, "下载器返回了工作目录外的来源")
            require(number(info.get("expected")) > 0, "无法核实来源片长")
            checksum = fingerprint(file)
        info.update(file=file.name, bytes=file.stat().st_size, sha256=checksum)
        immutable(checkpoint, info)
    meta = media.probe(file, info["expected"], audio_index=source["audio_index"])
    media.verify(file, meta)
    if expected is not None:
        require(media.duration_ok(meta["duration"], number(expected)), "不符合指定时长，请检查试看和缺段")
    info.update(meta)
    immutable(child(folder, "media.json"), info)
    return file, info


def prepare(root, raw, *, expected=None, browser=None, extra=(), audio_index=0,
            with_audio=True, downloader=None, expected_hash=None):
    """Validate before deriving audio. Same content under another local name reuses the job."""
    source, local = sources.identify(raw, extra=extra, audio_index=audio_index)
    if expected_hash is not None:
        require(local is not None and source["identity"] == expected_hash, "录音版本已变化，请重新核对")
    folder = directory(root, source["id"])
    with lock(folder):
        immutable(child(folder, "source.json"), source)
        reused = child(folder, "media.json").is_file()
        if reused:
            file, info = source_media(folder)
            if local:
                require((local.suffix.lower() in media.AUDIO) == (info.get("video", 0) is None),
                        "文件的音视频类型与已验证的原件不符，请核对后缀")
            if expected is not None:
                require(media.duration_ok(info["duration"], number(expected)), "已存音视频与指定时长不符")
        else:
            file, info = _intake(folder, source, local, expected, browser, downloader or sources.download)
        if with_audio and info["audio"] is not None:
            if child(folder, "audio.json").is_file():
                sound(folder)
            else:
                audio = media.extract_audio(file, info, child(folder, "audio.wav"))
                audio["media"] = info["sha256"]
                immutable(child(folder, "audio.json"), audio)
        return {**status(folder), "reused": reused}


def status(folder):
    source = read(child(folder, "source.json"))
    require(source["id"] == folder.name, "任务来源登记不匹配")
    result = {"id": folder.name, "directory": str(folder), "url": source["url"],
              "site": source["site"], "stage": "待取材", "audio_index": source["audio_index"]}
    if child(folder, "intake.json").is_file():
        result["stage"] = "待核片"
    if child(folder, "media.json").is_file():
        _, info = source_media(folder, recheck=False)
        audio_only = info.get("video", 0) is None
        result.update(title=info["title"], duration=info["duration"], languages=info["languages"],
                      medium="audio" if audio_only else "video",
                      stage="可看画面" if info["audio"] is None else "已核片")
    if child(folder, "audio.json").is_file():
        result.update(stage="已提取音轨")
    tracks = child(folder, "tracks")
    result["tracks"] = sorted(s.stem for s in tracks.glob("*.json") if s.is_file())
    result["diarizations"] = sorted(s.stem for s in child(folder, "diarizations").glob("*.json"))
    if result["tracks"]:
        result.update(stage="字幕待审阅")
    reports = child(folder, "reports")
    result["reports"] = sorted(s.stem for s in reports.glob("*.json") if s.is_file())
    if result["reports"]:
        result.update(stage="已有整理版本")
    return result


def history(root, query="", *, text=False):
    """Lookup does not create jobs, refresh source URLs or re-run processing."""
    base = child(root, "items")
    for folder in sorted(base.glob("*")):
        if not re.fullmatch(r"[a-f0-9]{24}", folder.name):
            continue
        try:
            result = status(directory(root, folder.name))
            fields = (result.get("title", ""), result["id"], result["url"])
            if not query or any(query.casefold() in f.casefold() for f in fields):
                yield result
            elif text:
                from . import tracks
                for tid in result["tracks"]:
                    file = child(folder, "tracks", tid + ".json")
                    require(fingerprint(file).startswith(tid), "字幕已变化")
                    track = read(file)
                    match = next(iter(tracks.select(track, query=query)), None)
                    if match:
                        yield {**result, "track": tid, "match": match}
                        break
        except (OSError, ValueError, KeyError, TypeError):
            yield {"id": folder.name, "stage": "登记待核，不自动重建"}


def clips(folder, times=(), *, start=0, end=None, count=8, width=960):
    with lock(folder):
        path, info = source_media(folder)
        require(info.get("video", 0) is not None, "纯音频没有画面，请按时间轴回听")
        points = list(times)
        if not points:
            end = info["duration"] if end is None else end
            require(0 <= start < end <= info["duration"] and 1 <= count <= 24, "核图范围或数量无效")
            points = [start + s for s in media.overview(end-start, count)]
        return media.sample(path, info, child(folder, "frames"), points, width=width)


def batch_sources(raw):
    """Explicit list, one URL/path per line (relative to list), or non-recursive folder."""
    path = Path(raw).resolve()
    if path.is_dir():
        files = [str(p) for p in sorted(path.iterdir(), key=lambda x: [
            (0, int(s)) if s.isdigit() else (1, s.casefold()) for s in re.split(r"(\d+)", x.name)])
                 if p.is_file() and p.suffix.lower() in media.LOCAL_SUFFIXES and not p.is_symlink()]
    else:
        require(path.is_file() and path.suffix.lower() in (".txt", ".list"), "批量输入应为目录或纯文本清单")
        files = []
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            item = line.strip()
            if item and not item.startswith("#"):
                files.append(item if "://" in item or re.fullmatch(sources.BV, item)
                             else str(path.parent / item))
    require(files, "清单中没有可处理项目")
    return files
