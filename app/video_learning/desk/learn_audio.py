"""Local PCM receipts. Never accept an audio path or a cut point from the browser."""
from contextlib import contextmanager
import wave

from .. import jobs
from ..core import Problem, child, digest, read, require

MAX_SECONDS = 600


@contextmanager
def opened(folder, *, verify=False):
    if verify:
        path, meta = jobs.sound(folder)
    else:
        path = child(folder, "audio.wav")
        meta = read(child(folder, "audio.json"))
        require(meta["media"] == read(child(folder, "media.json"))["sha256"], "原音与资料不符")
    try:
        with wave.open(str(path), "rb") as wav:
            require(wav.getsampwidth() == 2 and wav.getnchannels() in (1,2)
                    and 1000 <= wav.getframerate() <= 96000, "学习样本需要本机 PCM 音轨")
            yield wav, meta["sha256"]
    except (EOFError, wave.Error):
        raise Problem("无法读取原音，请先核对本机音轨") from None


def pcm(wav, start, end):
    size = (end-start)*wav.getnchannels()*2
    require(0 <= start < end <= wav.getnframes() and end-start <= MAX_SECONDS*wav.getframerate()
            and size <= 40_000_000, "请核对片段范围，单段最长 10 分钟")
    wav.setpos(start)
    raw = wav.readframes(end-start)
    require(len(raw)==size, "学习片段原音不完整")
    return raw


def capture(folder, row):
    with opened(folder, verify=True) as (source, audio):
        rate, channels = source.getframerate(), source.getnchannels()
        left, right = (round(row[k]*rate) for k in ("start","end"))
        if 0 < right-source.getnframes() <= round(rate*.001):
            right = source.getnframes()
        raw = pcm(source,left,right)
        return dict(audio=audio, rate=rate, channels=channels, left=left, right=right,
                    sha=digest(raw))


def reference(home, item):
    ref = item["clip"]
    folder = jobs.directory(home,item["episode"])
    with opened(folder) as (src, sha):
        require((sha,src.getframerate(),src.getnchannels()) ==
                (ref["audio"],ref["rate"],ref["channels"]), "学习样本原音已变化")
        raw = pcm(src,ref["left"],ref["right"])
        require(digest(raw)==ref["sha"], "学习样本原音校验失败")
        return raw
