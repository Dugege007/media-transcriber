"""Conservative stereo suffix/prefix alignment. Never infer an edit from elapsed time."""
from math import sqrt, sumprod
from statistics import median

from .record_store import RATE, FRAME

# Fixed before testing on the separate hold-out fixtures. Fail closed on short,
# low-energy, non-unique, or locally inconsistent signals.
WINDOW = 125 * RATE
MINIMUM = 3 * RATE
STEP = RATE // 50
PEAK = .997
DISTANCE = .035
ENERGY = 40
MIN_WINDOWS = 10
QUANTIZATION = 4


def _compare(a, b):
    """Return correlation and relative level only for two usable signals."""
    n = len(a)
    if n == 0 or n != len(b):
        return 0., None
    sa, sb = sum(a), sum(b)
    x = n * sumprod(a, a) - sa * sa
    y = n * sumprod(b, b) - sb * sb
    if min(x, y) <= (ENERGY * n) ** 2:
        return 0., None
    return min(1., (n * sumprod(a, b) - sa * sb) / sqrt(x * y)), sqrt(y / x)


def _envelope(pcm):
    # Sample the envelope only to find possible coarse offsets. The final
    # evidence checks independent windows on the unresampled PCM.
    return [max(map(abs, pcm[i:i+2*STEP:31])) for i in range(0, len(pcm)-2*STEP+1, 2*STEP)]


def _exact(left, right):
    """Fast and frame-exact, including overlaps that are not integral seconds."""
    offsets = set()
    for first in (RATE//5, RATE, RATE*2, RATE*4, RATE*7):
        anchor = right[first*FRAME:(first+RATE//8)*FRAME]
        if len(anchor) < RATE//8 * FRAME or max(map(abs, memoryview(anchor).cast("h"))) < ENERGY:
            continue
        pos = left.find(anchor)
        # An identical excerpt occurring twice is weak evidence even if an
        # unambiguous time was typed by the user.
        if pos != -1 and left.find(anchor, pos+FRAME) >= 0:
            return set(), True
        if pos >= first * FRAME and not pos % FRAME:
            frames = (len(left)-pos)//FRAME + first
            if MINIMUM <= frames <= len(right)//FRAME:
                offsets.add(frames)
    return offsets, False


def _candidates(a, b):
    """Energy lags at 20 ms resolution, then a frame-resolution waveform search."""
    left, right = _envelope(a), _envelope(b)
    span = MINIMUM // STEP
    if min(len(left), len(right)) < span:
        return set(), False
    ref = right[:span]
    if max(ref) - min(ref) < ENERGY:
        return set(), False
    peaks = []
    for lag in range(span, min(len(left), len(right)) + 1):
        index = len(left) - lag
        score, _ = _compare(left[index:index+span], ref)
        if score >= .45:
            peaks.append((score, index))
    best = []
    for score, index in sorted(peaks, reverse=True):
        if all(abs(i-index) > 3 for i in best):
            best.append(index)
        if len(best) == 5:
            break
    if not best:
        return set(), False
    # Two different time slices must support the same offset. Use the more
    # energetic stereo channel to refine, both channels to verify the result.
    channel = max(range(2), key=lambda c:sum(map(abs, b[c:2*MINIMUM:94])))
    ref = list(b[channel:2*MINIMUM:1538])
    candidates = set()
    for index in best:
        scores = []
        first = max(0, len(a)//2 - len(b)//2, index * STEP - STEP)
        last = min(len(a)//2 - MINIMUM, index * STEP + STEP)
        for k in range(first, last+1):
            sample = list(a[2*k+channel:2*(k+MINIMUM):1538])
            score, _ = _compare(sample, ref)
            if score > .89:
                scores.append((score, k))
        if scores:
            high, offset = max(scores)
            if any(high-v < DISTANCE and abs(offset-k) > 8 for v, k in scores):
                return set(), True
            candidates.add(len(a)//2 - offset)
    return candidates, False


def _evidence(a, b, frames):
    """Check the entire overlap in small windows, never just a familiar intro."""
    left = a[len(a)-2*frames:]
    right = b[:2*frames]
    blocks, levels = [], []
    gains = [[], []]
    quiet = [[], []]
    for begin in range(0, frames, RATE//5):
        end = min(frames, begin + RATE//5)
        # Check both channels independently and every sample of this block.
        # A shared loud track must not conceal a replacement on the other side.
        evidence = []
        level = 0
        for channel in (0, 1):
            x = list(left[begin*2+channel:end*2:2])
            y = list(right[begin*2+channel:end*2:2])
            if not x:
                continue
            peak = max(map(abs, x))
            level = max(level, peak)
            if max(peak, max(map(abs, y))) < ENERGY * 2:
                continue
            if len(x) < 12:
                if x != y:
                    return 0., len(blocks), "尾部声音不一致"
                continue
            value, gain = _compare(x, y)
            if gain is None:
                # Weak audio cannot locate a cut. Recheck an apparent mismatch
                # against the independent, clear windows of this channel.
                if x != y and any(abs(u - v) > QUANTIZATION for u, v in zip(x, y)):
                    quiet[channel].append(slice(begin*2+channel, end*2+channel, 2))
                continue
            if value < PEAK:
                return value, len(blocks), "声道局部波形不一致，可能有漂移或内容替换"
            gains[channel].append(gain)
            evidence.append(value)
        levels.append(level)
        if evidence:
            blocks.append(min(evidence))
    if len(blocks) < MIN_WINDOWS or max(levels) < 4*ENERGY:
        return 0., len(blocks), "有效声音不足，不能用静音定位"
    for channel, regions in enumerate(quiet):
        if not regions:
            continue
        if len(gains[channel]) < MIN_WINDOWS:
            return 0., len(blocks), "该声道可核对的声音太轻，请回听或重新补录"
        # Predict the louder side in its original integer PCM units. Derive
        # one gain per channel, never from the disputed samples themselves.
        gain = median(gains[channel])
        soft, loud = (left, right) if gain >= 1. else (right, left)
        scale = max(gain, 1. / gain)
        for region in regions:
            if any(abs(round(u * scale) - v) > QUANTIZATION for u, v in zip(soft[region], loud[region])):
                return 0., len(blocks), "轻声部分与其他位置的音量变化不符，请回听核对"
    if max(levels) - min(levels) < max(levels) * .015:
        # Distinguish broadband material from repeated tones and steady noise.
        sample = list(left[:2*RATE:43])
        if len(set(sample)) < len(sample)//3:
            return 0., len(blocks), "持续单音或重复波形，不能唯一定位"
    return min(blocks), len(blocks), ""


def match(left, right):
    """Return evidence, never a replacement asset. Input is bounded 48 kHz stereo PCM16."""
    def refuse(message, candidates=None):
        return dict(automatic=False, reason=message, candidates=candidates or [])

    if min(len(left), len(right)) < MINIMUM*FRAME:
        return refuse("可比对的声音短于 3 秒")
    left, right = left[-WINDOW*FRAME:], right[:WINDOW*FRAME]
    a, b = memoryview(left).cast("h"), memoryview(right).cast("h")
    offsets, repeated = _exact(left, right)
    if not offsets and not repeated:
        offsets, repeated = _candidates(a, b)
    if not offsets and not repeated and any(
            not any(abs(v) >= 4*ENERGY for v in channel) for channel in (a, b)):
        return refuse("可比对的声音太轻或没有声音，请回听后补录或手动定点")
    if repeated:
        return refuse("存在重复片头、循环或相邻峰值，无法唯一定位")
    evidence = []
    for offset in sorted(offsets):
        score, blocks, reason = _evidence(a, b, offset)
        evidence.append(dict(frames=offset, score=round(score, 6), windows=blocks, reason=reason))
    accepted = [e for e in evidence if not e["reason"]]
    if len(accepted) != 1:
        return refuse(("有多个匹配位置" if accepted else
                       evidence[0]["reason"] if evidence else "没有找到唯一、稳定的重叠声音"), evidence)
    best = accepted[0]
    distance = best["score"] - max((v["score"] for v in evidence if v is not best), default=0.)
    if distance < DISTANCE:
        return refuse("两个匹配位置过于接近，请人工定点", evidence)
    return dict(automatic=True, frames=best["frames"], score=best["score"], windows=best["windows"],
                distance=round(distance, 6), candidates=evidence, reason="多段波形一致，匹配位置唯一")
