"""Read-only listening aids. Never used to skip inference or to classify a transcript row."""
from math import log10, sqrt, sumprod

from .. import jobs, tracks
from ..core import digest, require
from . import learn_audio, learning
from .catalog import choose


def _cosine(a,b):
    return sumprod(a,b)/sqrt(max(.001,sumprod(a,a)*sumprod(b,b)))


def character(raw,rate,channels):
    """Steady tonal structure over time is a listening hint, including for music under speech."""
    if not raw.strip(b"\0"):
        return "silence"
    voice = memoryview(raw).cast("h")[::channels]
    if len(voice)<2*rate:
        return ""
    stride = max(1,round(rate/4000))
    span = round(.067*rate/stride)
    limit = round(rate/(stride*60))
    def profile(start):
        x = voice[start:start+span*stride:stride].tolist()
        mean = sum(x)//len(x)
        x = [v-mean for v in x]
        power = sumprod(x,x)
        return (10*log10(1+power/span),
                [sumprod(x[k:],x[:-k])/max(1,power) for k in range(1,limit)])
    levels,similarity,variation,tonal = [],[],[],[]
    extent = len(voice)-round(rate*.22)
    count = min(64,extent//(stride*span))
    for i in range(count):
        a = round((i+.5)*extent/count)
        level,x = profile(a)
        following,y = profile(a+round(rate*.14))
        levels.append(level)
        variation.append(abs(level-following))
        similarity.append(_cosine(x,y))
        tonal.append(sum(map(abs,x))/len(x))
    levels.sort()
    def mean(values):
        return sum(values)/count
    if (levels[count//2]>40 and levels[-1-count//10]-levels[count//10]<20 and
            mean(similarity)>.60 and mean(tonal)>.18 and mean(variation)<5.5):
        return "music"
    return ""


def likeness(a,b,rate):
    """Seek a common offset, then compare separated windows with normalized amplitudes."""
    shorter = min(len(a),len(b))
    width = min(384,round(rate*.024))
    def aligned(shift):
        left = max(0,-shift)
        length = min(len(a),len(b)-shift)-left
        if length<shorter*.8:
            return 0
        scores = []
        for i in range(16):
            x = left+round((length-width)*(i+.5)/16)
            y = x+shift
            m,n = a[x:x+width], b[y:y+width]
            if max(map(abs,m))>50 and max(map(abs,n))>50:
                scores.append(_cosine(m,n))
        return sum(scores)/len(scores) if len(scores)>=9 else 0

    delta = len(b)-len(a)
    best = max(aligned(k) for k in {0,delta,delta//2})
    if best>.85:
        return best
    # A short, high-energy probe is only a locator. A single peak is not a match.
    start = max((shorter*i//10 for i in range(3,8)),
                key=lambda i:sum(map(abs,a[i:i+64])))
    probe = a[start:start+64]
    radius = min(round(rate*.4),8000,shorter//5)
    shifts = range(-radius,radius+1)
    offset = max(shifts,key=lambda k:_cosine(probe,b[start+k:start+k+64]))
    return max(best,aligned(offset))


def candidates(home,items,uid,row,raw,rate,channels):
    sha = digest(raw)
    items = [s for s in items if (s["clip"]["rate"],s["clip"]["channels"])==(rate,channels)
             and (s["episode"]!=uid or s["start"]!=row["start"] or s["text"]!=row["text"])]
    items.sort(key=lambda s:(s["clip"]["sha"]==sha,s["updated"]),reverse=True)
    found = []
    attempts = 0
    for item in items:
        ref = item["clip"]
        length = (ref["right"]-ref["left"])*channels*2
        exact = ref["sha"]==sha
        if not exact and (min(length,len(raw))<rate*channels*2 or abs(length-len(raw))>len(raw)*.2):
            continue
        if attempts>=24:
            break
        attempts += 1
        try:
            sample = learn_audio.reference(home,item)
        except (ValueError,OSError,KeyError):
            continue
        if exact:
            score = 1.
        else:
            score = likeness(memoryview(raw).cast("h")[::channels],
                             memoryview(sample).cast("h")[::channels],rate)
        if score>=.70:
            data = {k:item[k] for k in ("id","episode","kind","text","start","end","basis")}
            found.append((score,dict(data,exact=exact)))
    found.sort(key=lambda x:x[0],reverse=True)
    return [entry for _,entry in found[:3]]


def hints(catalog,uid,tid,rev,line):
    db = catalog.load()
    folder = jobs.directory(catalog.home,uid)
    require(type(rev) is int and rev==db["rev"] and choose(folder,db["episodes"].get(uid,{}))[0]==tid,
            "稿件已变化，请重新打开")
    rows = tracks.load(folder,tid)[1]["rows"]
    require(type(line) is int and 1<=line<=len(rows), "请核对行号")
    row = rows[line-1]
    with learn_audio.opened(folder) as (wav,_):
        rate,channels = wav.getframerate(),wav.getnchannels()
        raw = learn_audio.pcm(wav,round(row["start"]*rate),min(wav.getnframes(),round(row["end"]*rate)))
    hint = character(raw,rate,channels)
    options = [] if hint=="silence" else candidates(catalog.home,learning.eligible(db,uid),uid,row,raw,rate,channels)
    return dict(hint=hint,options=options)
