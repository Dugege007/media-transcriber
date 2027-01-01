"""Local PCM receipts. Never accept an audio path or a cut point from the browser."""
from contextlib import contextmanager
import wave

from .. import jobs
from ..core import Problem, checkpoint, child, digest, read, require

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


ANCHOR_BYTES = 64
SCAN_BYTES = 4*1024*1024


def _anchor(raw, step):
    # A non-silent probe is only a locator. The full PCM digest decides every match.
    width = ANCHOR_BYTES
    stride = max(step,(len(raw)-width)//(32*step)*step)
    probes = ((i,raw[i:i+width]) for i in range(0,len(raw)-width+1,stride))
    offset, probe = max(probes,key=lambda pair:len(set(pair[1])))
    if len(set(probe)) >= 12:
        return offset,probe


def _needles(home, items, rate, channels, frames):
    # Disagreement with an active reference-only label is also a conflict.
    labels, allowed = {}, {}
    for item in items:
        ref = item["clip"]
        if (rate,channels)!=(ref["rate"],ref["channels"]):
            continue
        length = ref["right"]-ref["left"]
        if not rate <= length <= frames:
            continue
        sha = ref["sha"]
        labels.setdefault(sha,set()).add((item["kind"],item["text"]))
        if item["auto"] and item["kind"]!="silence":
            allowed[sha] = item
    for sha,item in allowed.items():
        if len(labels[sha])!=1:
            continue
        checkpoint("核对已授权的学习样本")
        try:
            probe = _anchor(reference(home,item),channels*2)
        except (OSError,ValueError,KeyError):
            continue
        if probe:
            yield item,probe


def _locate(wav, needles):
    # Read the target once in bounded blocks. A probe can straddle two blocks.
    step = wav.getnchannels()*2
    total = wav.getnframes()
    hits = [[] for _ in needles]
    pos, tail = 0,b""
    while pos<total:
        checkpoint("比对本机已核音频")
        data = wav.readframes(min(total-pos,SCAN_BYTES//step))
        require(data, "音轨读取不完整")
        block = tail+data
        origin = pos*step-len(tail)
        for starts,(item,(offset,probe)) in zip(hits,needles):
            if len(starts)>64:
                continue
            length = item["clip"]["right"]-item["clip"]["left"]
            at = block.find(probe)
            while at>=0 and len(starts)<=64:
                begin = origin+at-offset
                if begin%step==0 and 0<=begin//step<=total-length:
                    starts.append(begin//step)
                at = block.find(probe,at+1)
        pos += len(data)//step
        tail = block[-(ANCHOR_BYTES-step):]
    for starts,(item,_) in zip(hits,needles):
        if not starts or len(starts)>64:
            continue
        ref = item["clip"]
        length = ref["right"]-ref["left"]
        matches = []
        for start in starts:
            checkpoint("校验完整的学习片段")
            if digest(pcm(wav,start,start+length)) == ref["sha"]:
                matches.append(start)
                if len(matches)>1:
                    break
        if len(matches)==1:
            yield dict(start=matches[0],stop=matches[0]+length,id=item["id"],
                       text=item["text"],kind=item["kind"])


def match(home, folder, items):
    if not any(item["auto"] for item in items):
        return []
    with opened(folder) as (wav,_):
        total,rate = wav.getnframes(),wav.getframerate()
        needles = list(_needles(home,items,rate,wav.getnchannels(),total))
        if not needles:
            return []
        found = sorted(_locate(wav,needles),key=lambda r:r["start"])
    # Reject every member of a conflicting cluster and never discard a short tail.
    selected, end = [],0
    for i,item in enumerate(found):
        gap = item["start"]-end
        end = max(end,item["stop"])
        following = found[i+1]["start"] if i+1<len(found) else total
        if (gap==0 or gap>=rate*.25) and (following==end or following-end>=rate*.25):
            selected.append(item)
    return selected
