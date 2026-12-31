"""Local-only media operations. No knowledge of the agent, website or archive."""
from __future__ import annotations

import json
import math
from io import BytesIO
from pathlib import Path
import wave
from uuid import uuid4

from .core import child, fingerprint, immutable, number, read, require, run, save, seconds, tool

# Do not allow input media to turn into a playlist of arbitrary resources.
FORMATS = "mov,matroska,webm,avi,flv,mpeg,mpegts,asf,ogg,mp4,m4a,3gp,3g2,mj2,mp3,wav,flac,aac,aiff"
LOCAL = ["-protocol_whitelist", "file", "-format_whitelist", FORMATS]
SUFFIXES = {".mp4", ".mkv", ".mov", ".webm", ".avi", ".flv", ".ts", ".m4v", ".wmv", ".mpg"}
AUDIO = {".mp3", ".m4a", ".m4b", ".wav", ".flac", ".aac", ".ogg", ".opus", ".aif", ".aiff"}
LOCAL_SUFFIXES = SUFFIXES | AUDIO
TAB_LIMIT = 256 * 1024**2


def _ff(*args, timeout=120, label="媒体处理"):
    return run([tool("ffmpeg"), "-nostdin", "-v", "error", "-xerror", "-threads", "2",
                *LOCAL, *args], timeout=timeout, label=label)


def duration_ok(actual, expected):
    return abs(actual - expected) <= min(5.0, max(0.65, expected * .015))


def remux_tab(source, dest):
    """Copy one local WebM Opus stream into a private, disposable Ogg target."""
    require(source.suffix.lower() == ".webm" and not source.is_symlink()
            and source.is_file() and 0 < source.stat().st_size <= TAB_LIMIT,
            "标签录音应为不超过 256 MiB 的 WebM 文件")
    require(dest.suffix == ".ogg" and not dest.exists() and not dest.is_symlink(),
            "标签录音的临时目标不可用")
    with source.open("rb") as f:
        header = f.read(128)
    require(header.startswith(b"\x1aE\xdf\xa3") and b"\x42\x82\x84webm" in header,
            "未识别到 WebM 录音，请重新选择，不能只改后缀")
    local = ["-protocol_whitelist", "file", "-format_whitelist", "matroska,webm"]
    raw = run([tool("ffprobe"), "-v", "error", *local, "-count_packets", "-show_entries",
               "stream=codec_type,codec_name,channels,sample_rate,initial_padding,nb_read_packets",
               "-of", "json", source], timeout=120, label="检查标签录音")
    streams = json.loads(raw).get("streams", [])
    require(len(streams) == 1 and streams[0].get("codec_type") == "audio"
            and streams[0].get("codec_name") == "opus" and streams[0].get("channels") in (1, 2)
            and streams[0].get("sample_rate") == "48000",
            "仅接受单条 Opus 音轨的标签录音，含画面请改用本地文件导入")
    packets = int(number(streams[0].get("nb_read_packets"), "无法确认录音包数"))
    skip = int(number(streams[0].get("initial_padding",0), "无法确认录音前导帧"))
    require(packets > 1 and skip <= 65535, "录音包或前导帧异常")

    def decoded(file):
        data = _ff("-i", file, "-map", "0:a:0", "-af", "asetpts=N/SR/TB",
                   "-t", "10806", "-c:a", "pcm_s16le", "-f", "hash", "-hash", "sha256",
                   "-progress", "pipe:1", "-nostats", "pipe:1", timeout=1800, label="逐帧核对标签录音")
        lines = data.splitlines()
        hashes = [line for line in lines if line.startswith(b"SHA256=")]
        stamps = [int(line[12:]) for line in lines if line.startswith(b"out_time_us=")
                  and line[12:].isdigit()]
        require(len(hashes) == 1 and stamps, "无法核对标签录音帧")
        return hashes[0], round(max(stamps)*48000/1_000_000)

    original, frames = decoded(source)
    require(0 < frames <= 10805*48000, "标签录音为空或超过 3 小时，请分段录制")
    # Browser timestamps jitter. Derive Ogg granules from packet durations.
    # Some muxers also round encoder padding to whole milliseconds. In that
    # case recover the last packet length on the actual Opus sample clock.
    timing = r"setts=ts=if(eq(N\,0)\,TS\,PREV_OUTPTS+PREV_OUTDURATION)"
    if skip:
        timing = (rf"setts=ts=if(eq(N\,0)\,-{skip}\,PREV_OUTPTS+PREV_OUTDURATION)"
                  rf":duration=if(eq(N\,{packets-1})\,{frames}-PREV_OUTPTS-PREV_OUTDURATION\,DURATION)"
                  ":time_base=1/48000:prescale=1")
    run([tool("ffmpeg"), "-nostdin", "-v", "error", "-xerror", *local, "-i", source,
         "-map", "0:a:0", "-map_metadata", "-1", "-map_chapters", "-1", "-c:a", "copy",
         "-bsf:a", timing,
         "-fflags", "+bitexact", "-f", "ogg", "-n", dest], timeout=600, label="重封装标签录音")
    info = probe(dest)
    require(0 < info["duration"] <= 10805, "标签录音超过 3 小时，请分段录制")
    signal = _ff("-i", dest, "-vn", "-af",
                 "silenceremove=start_periods=1:start_duration=0.02:start_threshold=-80dB",
                 "-frames:a", "1", "-f", "s16le", "pipe:1", timeout=600, label="检查标签录音电平")
    require(signal, "未检测到有效声音，请核对标签静音、播放器音量和录音电平")

    require((original,frames) == decoded(dest),
            "重封装前后的录音帧不符，请保留原文件核对")
    return info


def probe(path, expected=None, *, audio_index=0):
    """Inspect containers without trusting suffixes, title metadata or attached covers."""
    path = Path(path).resolve(strict=True)
    raw = run([tool("ffprobe"), "-v", "error", *LOCAL,
               "-show_entries", "format=duration:stream=index,codec_type,duration,width,height:"
               "stream_disposition=attached_pic:stream_tags=language", "-of", "json", path],
              timeout=45, label="检测媒体流")
    data = json.loads(raw)
    streams = data.get("streams", [])
    video = next((s for s in streams if s["codec_type"] == "video"
                  and not s.get("disposition", {}).get("attached_pic")
                  and s.get("width") and s.get("height")), None)
    audio = [s for s in streams if s["codec_type"] == "audio"]
    if path.suffix.lower() in AUDIO:
        require(audio and not video, "音频必须含声音流且没有视频正片，请核对格式")
    else:
        require(video, "没有有效画面，音频或封面不能替代成片")
    length = number(data.get("format", {}).get("duration"), "无法确认片长")
    require(length > 0, "片长为空")
    if expected is not None:
        expect = number(expected)
        require(expect > 0 and duration_ok(length, expect), "片长与来源不符，可能是试看或片段")
    require(isinstance(audio_index, int) and not isinstance(audio_index, bool)
            and (audio_index == 0 or 0 <= audio_index < len(audio)), "音轨序号无效")
    selected = audio[audio_index] if audio else None
    for stream in (video, selected):
        if stream and stream.get("duration") not in (None, "N/A"):
            require(duration_ok(number(stream["duration"]), length), "画面或音轨未覆盖成片时长")
    return {"duration": round(length, 3), "width": video["width"] if video else 0,
            "height": video["height"] if video else 0,
            "video": video["index"] if video else None, "audio": selected["index"] if selected else None,
            "languages": [s.get("tags", {}).get("language", "und") for s in audio]}


def frame(path, info, at, width=960):
    at = seconds(at)
    require(0 <= at < info["duration"], "抽帧位置超出视频范围")
    require(isinstance(width, int) and 128 <= width <= 2048, "抽帧宽度应在 128～2048 之间")
    image = _ff("-ss", max(0, at - .001), "-i", path, "-map", f"0:{info['video']}",
                "-frames:v", "1", "-vf", f"scale='min(iw,{width})':-2",
                "-c:v", "mjpeg", "-threads", "1", "-q:v", "3", "-f", "image2pipe", "pipe:1",
                timeout=35, label="抽取指定画面")
    require(image.startswith(b"\xff\xd8") and image.endswith(b"\xff\xd9"),
            "未解出完整画面，请核对片尾和原片完整性")
    return image


def verify(path, info):
    """Read packet boundaries to EOF and decode actual frames at both ends."""
    if info["video"] is None:
        data = _ff("-i", path, "-map", f"0:{info['audio']}", "-progress", "pipe:1",
                   "-nostats", "-f", "null", "-", timeout=1800, label="核对完整录音")
        stamps = [int(v[12:]) for v in data.splitlines()
                  if v.startswith(b"out_time_us=") and v[12:].isdigit()]
        require(stamps and max(stamps) > 0, "录音中没有可解码的声音")
        length = max(stamps)/1e6
        # Raw ADTS and VBR MP3 durations can be bitrate estimates.
        if path.suffix.lower() in (".aac", ".mp3"):
            info["duration"] = round(length, 3)
        else:
            require(duration_ok(length, info["duration"]), "录音未覆盖标称时长，请核实来源")
        return
    data = _ff("-i", path, "-map", f"0:{info['video']}", "-c", "copy", "-progress",
               "pipe:1", "-nostats", "-f", "null", "-", timeout=900, label="通读视频封装")
    stamps = [int(v[12:]) for v in data.splitlines()
              if v.startswith(b"out_time_us=") and v[12:].isdigit()]
    length = info["duration"]
    require(stamps and max(stamps) / 1e6 >= length - min(5, max(.65, length * .015)),
            "实际视频流提前结束，请保留残片并核对来源")
    frame(path, info, 0, 320)
    frame(path, info, max(0, length - 0.5), 320)


def extract_audio(path, info, dest):
    """Derive the common uncompressed ASR input from the verified local file."""
    require(info["audio"] is not None, "没有音轨，可继续做画面分析")
    dest = Path(dest)
    require(not dest.is_symlink(), "音频目标不能为链接")
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(uuid4().hex + ".part.wav")
    _ff("-i", path, "-map", f"0:{info['audio']}", "-vn", "-ac", "1",
        "-ar", "16000", "-c:a", "pcm_s16le", "-n", tmp,
        timeout=max(120, math.ceil(info["duration"])), label="提取本地音轨")
    with wave.open(str(tmp), "rb") as wav:
        length = wav.getnframes() / wav.getframerate()
        require(duration_ok(length, info["duration"]), "提取音频与成片时长不符")
    tmp.replace(dest)
    return {"seconds": round(length, 3), "sha256": fingerprint(dest)}


def excerpt(path, info, dest, start, end):
    """A bounded listening copy from the same PCM used for alignment. No ASR."""
    start, end = round(seconds(start), 3), round(seconds(end), 3)
    require(0 <= start < end <= info["seconds"] and end-start <= 120,
            "回听范围须在音轨内，每次最多两分钟")
    data = BytesIO()
    with wave.open(str(path), "rb") as src, wave.open(data, "wb") as out:
        hz = src.getframerate()
        lo, hi = round(start*hz), min(round(end*hz), src.getnframes())
        require(lo < hi, "回听范围为空")
        src.setpos(lo)
        out.setparams(src.getparams())
        out.writeframes(src.readframes(hi-lo))
    target = child(dest, f"{lo}-{hi}-{info['sha256'][:16]}.wav")
    immutable(target, data.getvalue())
    return {"audio": str(target), "start": start, "end": end, "sha256": fingerprint(target)}


def preview(path, info, folder):
    """Build a seekable browser copy with precisely the selected audio stream."""
    key = {"media": info["sha256"], "video": info["video"], "audio": info["audio"]}
    audio_only = info["video"] is None
    ext = ".m4a" if audio_only else ".mp4"
    dest = child(folder, "preview" + ext)
    side = child(folder, "preview.json")
    if dest.is_file() and side.is_file():
        require(read(side) == {**key, "sha256": fingerprint(dest)}, "回看副本有变化，保留原状")
        return dest
    require(not dest.exists() and not side.exists(), "上次回看副本未完成，请核对")
    tmp = child(folder, uuid4().hex + ".part" + ext)
    args = ["-i", path, "-vn"] if audio_only else ["-i", path, "-map", f"0:{info['video']}", "-vf",
            "scale='min(1280,ceil(iw/2)*2)':-2,format=yuv420p",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-threads", "4"]
    if info["audio"] is not None:
        args.extend(["-map", f"0:{info['audio']}", "-c:a", "aac", "-ac", "2", "-b:a", "128k"])
    _ff(*args, "-map_metadata", "-1", "-map_chapters", "-1", "-movflags", "+faststart", "-n", tmp,
        timeout=max(180, math.ceil(info["duration"]*3)), label="制作兼容回看副本")
    outcome = probe(tmp, info["duration"])
    require((outcome["audio"] is None) == (info["audio"] is None), "回看副本音轨不一致")
    verify(tmp, outcome)
    tmp.rename(dest)
    save(side, {**key, "sha256": fingerprint(dest)})
    return dest


def sample(path, info, dest, times, *, width=960):
    points = list(dict.fromkeys(round(seconds(t), 3) for t in times))
    require(1 <= len(points) <= 24, "单次核图请指定 1～24 个时间点")
    dest.mkdir(parents=True, exist_ok=True)
    items = []
    for point in points:
        target = child(dest, f"{round(point*1000):010d}-{width}.jpg")
        side = target.with_suffix(".json")
        if not (target.is_file() and side.is_file() and
                read(side) == {"sha256": fingerprint(target), "media": info["sha256"]}):
            save(target, frame(path, info, point, width))
            save(side, {"sha256": fingerprint(target), "media": info["sha256"]})
        items.append({"at": point, "image": str(target)})
    return items


def overview(length, count=8):
    n = min(count, max(1, math.ceil(length)))
    return [min(max(0, length - .45), (i+.5)*length/n) for i in range(n)]
