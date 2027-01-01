"""Convert, compare and correct timestamped transcripts without losing the original."""
from __future__ import annotations

from contextlib import contextmanager, ExitStack, nullcontext
from difflib import SequenceMatcher
import html
import json
import os
from pathlib import Path
import re
import shutil
from tempfile import TemporaryDirectory
import wave
from uuid import uuid4

from . import jobs, speakers, windows
from .core import (checkpoint, child, digest, encoded, fingerprint, immutable, read, require,
                   run, seconds, stamp, tool, tools_dir)

CUE = re.compile(r"^((?:\d+:)?\d+:\d{2}(?:[.,]\d+)?)\s*-->\s*((?:\d+:)?\d+:\d{2}(?:[.,]\d+)?)(?:\s+.*)?$")
CHUNK = 600


def parse(content):
    """SRT, WebVTT or a JSON array of {start,end,text} in seconds."""
    content = content.lstrip("\ufeff").strip()
    if content.startswith(("[", "{")):
        rows = json.loads(content)
        if isinstance(rows, dict):
            rows = rows.get("segments") or rows.get("rows")
        require(isinstance(rows, list) and all(isinstance(r, dict) for r in rows), "字幕 JSON 结构无效")
        return rows
    rows = []
    for block in re.split(r"\n[ \t]*\n", content.replace("\r\n", "\n")):
        lines = block.strip().splitlines()
        if not lines or lines[0].startswith(("WEBVTT", "NOTE", "STYLE", "REGION")):
            continue
        idx = 0 if "-->" in lines[0] else 1
        m = CUE.match(lines[idx].strip()) if len(lines) > idx else None
        require(m, f"第 {len(rows)+1} 段字幕缺少有效起止时间")
        raw = " ".join(lines[idx+1:])
        voices = list(dict.fromkeys(re.findall(r"<v(?:\.[\w-]+)*\s+([^>]+)>", raw)))
        value = html.unescape(re.sub("<[^>]+>", "", raw)).strip()
        if value:
            item = {"start": seconds(m[1]), "end": seconds(m[2]), "text": value}
            if len(voices) == 1:
                item["speaker_id"] = speakers.speaker_id(voices[0].strip())
            elif voices:
                item.update(speaker_issue="transition", candidates=voices)
            rows.append(item)
    return rows


def normalize(rows, duration):
    require(rows, "没有有效字幕，仍可按画面分析")
    clean = []
    for i, item in enumerate(rows):
        start = round(seconds(item.get("start")), 3)
        end = item.get("end")
        require(end is not None, "字幕缺少结束时间，不能据此核实覆盖范围")
        end = round(seconds(end), 3)
        require(start < end and start < duration and end <= duration + .5
                and (not clean or start >= clean[-1]["start"]), f"第 {i+1} 条字幕倒序或越界")
        text = item.get("text")
        require(isinstance(text, str) and text.strip() and "\0" not in text, "字幕包含空行或无效文字")
        clean.append({"start": start, "end": min(duration, end), "text": " ".join(text.split()),
                      **speakers.fields(item)})
    if any("speaker_id" in row or "speaker_issue" in row for row in clean):
        for row in clean:
            if "speaker_id" not in row and "speaker_issue" not in row:
                row.update(speaker_issue="unmatched", candidates=[])
    return clean


def register(folder, rows, engine, *, parent=None, changes=None, diarization=None, labels=None,
             speaker_notes=None, online=None):
    media = read(child(folder, "media.json"))
    require(re.fullmatch(r"[\w. -]{1,50}", engine), "字幕来源名称无效")
    track = {"engine": engine, "media": media["sha256"], "rows": normalize(rows, media["duration"]),
             "parent": parent, "changes": changes or []}
    # Derivatives retain the same segment order. Store references to the original
    # independent readings, never an account ID, a service URL or a credential.
    if parent and online is None:
        online = load(folder, parent)[1].get("online")
    if online:
        track["online"] = dict(online)
        if online.get("sources") and changes:
            reviewed = set(online.get("reviewed", []))
            reviewed.update(x["line"] for x in changes if "after" in x)
            track["online"]["reviewed"] = sorted(reviewed)
    if diarization:
        track["diarization"] = diarization
    if labels:
        track["labels"] = labels
    if speaker_notes:
        track["speaker_notes"] = speaker_notes
    tid = digest(encoded(track))[:16]
    immutable(child(folder, "tracks", tid + ".json"), track)
    return {"track": tid, "engine": engine, "lines": len(rows), "gaps": gaps(track, media["duration"]),
            **speakers.stats(track)}


def load(folder, tid=None):
    if not tid:
        ids = [p.stem for p in child(folder, "tracks").glob("*.json") if p.is_file()]
        require(len(ids) == 1, "请指定一份字幕编号，或先导入字幕、转写")
        tid = ids[0]
    require(re.fullmatch("[0-9a-f]{16}", tid), "字幕编号无效")
    track = read(child(folder, "tracks", tid + ".json"))
    require(digest(encoded(track))[:16] == tid and
            track["media"] == read(child(folder, "media.json"))["sha256"], "字幕内容或所属视频已变化")
    return tid, track


def gaps(track, length, tolerance=4.0):
    cursor, missing = 0, []
    for row in track["rows"] + [{"start": length, "end": length}]:
        if row["start"] - cursor > tolerance:
            missing.append([cursor, row["start"]])
        cursor = max(cursor, row["end"])
    return missing


def versions(folder):
    """Describe lineage without exposing transcript text or triggering processing."""
    result = []
    for tid in jobs.status(folder)["tracks"]:
        _, track = load(folder, tid)
        result.append({"track": tid, "engine": track["engine"], "parent": track.get("parent"),
                       "lines": len(track["rows"]), **speakers.stats(track)})
        if track.get("online"):
            result[-1]["source"] = track["online"]["name"]
    parents = {item["parent"] for item in result}
    return [dict(item, latest_in_branch=item["track"] not in parents) for item in result]


def select(track, start=0, end=None, query="", speaker=None):
    found = []
    for i, r in enumerate(track["rows"], 1):
        if r["end"] <= start or (end is not None and r["start"] >= end):
            continue
        label = speakers.who(track, r)
        if speaker is not None:
            key = r.get("speaker_id")
            name = track.get("labels", {}).get(key, {}).get("name")
            if speaker == "?":
                if not r.get("speaker_issue"):
                    continue
            elif key is None or speaker not in (key, name, label):
                continue
        if query.casefold() in (label + " " + r["text"]).casefold():
            found.append({"line": i, **r, **({"speaker_label": label} if label else {})})
    return found


def compare(first, second):
    require(first["media"] == second["media"], "两份字幕不属于同一份音视频")
    other = second["rows"]
    result, seen, pos = [], set(), 0
    def norm(text):
        return re.sub(r"[\s，。,.！？!?]+", "", text.casefold())
    for i, row in enumerate(first["rows"], 1):
        while pos < len(other) and other[pos]["end"] <= row["start"]:
            pos += 1
        j, matches = pos, []
        while j < len(other) and other[j]["start"] < row["end"]:
            if other[j]["end"] > row["start"]:
                matches.append(other[j]["text"])
                seen.add(j)
            j += 1
        a, b = norm(row["text"]), norm(" ".join(matches))
        if a != b:
            result.append({"line": i, "start": row["start"], "base": row["text"],
                           "other": " ".join(matches),
                           "similarity": round(SequenceMatcher(None, a, b).ratio(), 3)})
    result.extend({"line": None, "start": r["start"], "base": "", "other": r["text"]}
                  for j, r in enumerate(other) if j not in seen)
    return sorted(result, key=lambda r: r["start"])


def correct(folder, tid, changes):
    tid, base = load(folder, tid)
    require(isinstance(changes, list) and changes, "缺少逐条校订清单")
    rows = [dict(row) for row in base["rows"]]
    seen = set()
    for change in changes:
        i = change["line"]
        require(isinstance(i, int) and not isinstance(i, bool) and 1 <= i <= len(rows)
                and i not in seen, "校订行号越界或重复")
        seen.add(i)
        row = rows[i-1]
        require(row["text"] == change["before"], "原读法不匹配，请核对字幕版本")
        after = change["after"]
        require(isinstance(after, str) and after == " ".join(after.split()) and
                after and after != row["text"] and isinstance(change["basis"], str)
                and change["basis"].strip(), "校订须有实际差异和依据")
        row["text"] = after
    return register(folder, rows, "corrected", parent=tid, changes=changes,
                    diarization=base.get("diarization"), labels=base.get("labels"))


def embedded(folder, index=0):
    path, media = jobs.source_media(folder)
    require(0 <= index < 100, "内嵌字幕序号无效")
    from .media import _ff
    data = _ff("-i", path, "-map", f"0:s:{index}", "-f", "srt", "pipe:1",
               label="读取内嵌文本字幕")
    return register(folder, parse(data.decode("utf-8-sig")), f"embedded-{index}")


def conversation_plan(segmentation, duration):
    """Keep short requests and single presenters on the existing fast path."""
    if segmentation and duration >= 90 and segmentation["count"] > 1:
        return segmentation["diarization"]
    return None


@contextmanager
def model_argument(model, cache, expected, *, windows):
    """Give a narrow-argv Whisper build a lossless path, even on separate drives."""
    if not windows or str(model).isascii():
        yield str(model)
        return
    if cache.drive.casefold() == model.drive.casefold():
        relative = os.path.relpath(model, cache)
        if relative.isascii():
            yield relative
            return
    # The audio and the absolute working directory may be Unicode. Only the CLI
    # argument needs an ASCII spelling. Keep the alias local to this invocation.
    with TemporaryDirectory(dir=cache, prefix="model-") as scratch:
        alias = Path(scratch) / "whisper.bin"
        try:
            os.link(model, alias)
        except OSError:
            require(shutil.disk_usage(cache).free > model.stat().st_size + 20_000_000,
                    "模型跨盘读取临时空间不足，请检查资料库所在磁盘")
            shutil.copyfile(model, alias)
            require(fingerprint(alias) == expected, "转写模型副本校验失败")
        yield str(alias.relative_to(cache))


def transcribe(folder, language="auto", model=None, *, window=None, diarization=None, slices=None, meter=None):
    """Offline Whisper, bounded windows with independent resumable outputs."""
    require(re.fullmatch("[a-z]{2,3}|auto", language), "语言应为 zh、en 或 auto 等")
    exe = tool("whisper-cli")
    model = (Path(model) if model else tools_dir() / "ggml-small.bin").resolve()
    require(model.is_file(), "缺少本地 Whisper 模型")
    path, audio = jobs.sound(folder)
    identity = [audio["sha256"], fingerprint(model), fingerprint(Path(exe)), language, CHUNK]
    offsets = None
    if slices:
        require(not window and not diarization and slices[0][0] == 0 and slices[-1][1] == audio["seconds"],
                "联合转写须覆盖整段音频")
        with wave.open(str(path), "rb") as src:
            offsets = [0] + [round(b*src.getframerate()) for _, b in slices[:-1]] + [src.getnframes()]
        identity.append({"method": "joint-v1", "offsets": offsets})
    if diarization:
        require(window is None, "局部转写不能同时使用整期按停顿切分")
        turns = speakers.load(folder, diarization)["turns"]
        with wave.open(str(path), "rb") as src:
            offsets = windows.pauses(turns, src.getnframes(), src.getframerate(), CHUNK)
        identity.append({"method": "pauses-v1", "offsets": offsets})
    if window:
        require(0 <= window[0] < window[1] <= audio["seconds"] + .5, "转写窗口超出音轨")
        identity.append(window)
    key = digest(encoded(identity))
    cache = child(folder, "asr", key[:20])
    cache.mkdir(parents=True, exist_ok=True)
    model_arg = None
    rows = []
    reused = 0
    clipped = []
    with ExitStack() as aliases, wave.open(str(path), "rb") as wav:
        rate = wav.getframerate()
        left, right = (round(t * rate) for t in window) if window else (0, wav.getnframes())
        right = min(right, wav.getnframes())
        endpoints = offsets or [*range(left, right, CHUNK * rate), right]
        if hasattr(meter, "begin"):
            meter.begin(len(endpoints)-1, endpoints[1]/rate)
        for index, (start, stop) in enumerate(zip(endpoints, endpoints[1:]), 1):
            checkpoint(f"转写 · {index} / {len(endpoints)-1}")
            offset = start / rate
            saved = child(cache, f"{start}.json")
            cached = saved.exists()
            if cached:
                stored = read(saved)
                require(stored["key"] == key and stored["start"] == start and
                        stored["hash"] == digest(encoded(stored["rows"])), "转写分片校验未通过")
                segment = stored["rows"]
                reused += 1
            else:
                token = uuid4().hex[:12]
                clip = child(cache, token + ".wav")
                wav.setpos(start)
                with wave.open(str(clip), "wb") as out:
                    out.setparams(wav.getparams())
                    out.writeframes(wav.readframes(stop-start))
                if model_arg is None:
                    model_arg = aliases.enter_context(model_argument(model,cache,identity[1],windows=os.name=="nt"))
                with meter.call(index,offset,stop/rate) if hasattr(meter,"call") else nullcontext():
                    run([exe, "-m", model_arg, "-f", clip.name, "-t", str(min(6, os.cpu_count() or 2)),
                         "-l", language, "-osrt", "-of", token, "-np"], timeout=3600,
                        cwd=cache, label=f"本地转写 {index}/{len(endpoints)-1} · {stamp(offset)}")
                srt = child(cache, token+".srt")
                require(srt.is_file(), "转写程序没有输出字幕")
                raw = srt.read_text(encoding="utf-8-sig")
                segment = [] if slices and not raw.strip() else parse(raw)
                immutable(saved, {"key": key, "start": start, "rows": segment, "hash": digest(encoded(segment))})
            if meter:
                meter(index, stop/rate, endpoints[min(index+1, len(endpoints)-1)]/rate, cached)
            if slices:
                rows.append(" ".join(item["text"] for item in segment))
                continue
            for row in segment:
                end = row["end"]
                if offsets:
                    span = (stop-start)/rate
                    # Whisper may round its final subtitle up to the next whole
                    # second. Keep the raw checkpoint and never cross the cut.
                    require(row["start"] < span and (end <= span or
                            (row is segment[-1] and end <= span + 1.0)),
                            f"{stamp(offset)} 分段的文字超出语音范围，请核听或改用普通转写")
                    if end > span:
                        clipped.append(len(rows)+1)
                        end = span
                rows.append({"start": row["start"] + offset, "end": end + offset,
                             "text": row["text"]})
    if slices:
        return rows
    if window:
        return {"window": window, "partial": True, "rows": rows, "reused_chunks": reused}
    return {**register(folder, rows, "whisper-" + language + "-" + key[:10]), "reused_chunks": reused,
            "chunks": len(endpoints)-1, "windowing": "pauses" if offsets else "fixed",
            "clipped_ends": clipped}
