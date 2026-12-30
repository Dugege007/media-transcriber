"""Plan contiguous ASR windows from independent speaker turns. All samples stay in scope."""
from bisect import bisect_left, bisect_right


def pauses(turns, frames, rate, limit_seconds):
    """Return sample offsets including 0 and EOF. A nested speaker cannot create false silence."""
    if frames <= 0 or rate <= 0 or limit_seconds < 30:
        raise ValueError("无效的转写区间")
    candidates = []
    active_end = None
    for turn in turns:
        start = round(turn["start"] * rate)
        end = round(turn["end"] * rate)
        if active_end is not None and start - active_end >= .3 * rate:
            cut = (active_end + start) // 2
            if 0 < cut < frames:
                candidates.append(cut)
        active_end = max(active_end or 0, end)
    # Prefer breaks below the Whisper analysis window. Leave a short sentence's
    # worth of audio at each end. Never force a cut in an overlap just to fit.
    offsets = [0]
    minimum = 7 * rate
    target = 27 * rate
    limit = limit_seconds * rate
    while frames - offsets[-1] > target:
        left = offsets[-1]
        lo = bisect_left(candidates, left + minimum)
        hi = bisect_right(candidates, min(left + target, frames - minimum))
        if hi > lo:
            offsets.append(candidates[hi - 1])
        elif lo < len(candidates) and candidates[lo] <= min(left + limit, frames - minimum):
            offsets.append(candidates[lo])
        elif frames - left > limit:
            offsets.append(left + limit)
        else:
            break
    return offsets + [frames]
