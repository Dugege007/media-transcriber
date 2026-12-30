"""Programme time is integer milliseconds. Device time is seconds, PCM time is frames."""
import math
import re
import time

from ..core import require
from .wasapi import RATE

MAX_MS = 7 * 24 * 3600 * 1000
MAX_STALE_MS = 5000


def milliseconds(value, *, optional=True):
    if optional and value is None:
        return None
    require(type(value) is int and 0 <= value <= MAX_MS, "请核对节目时间（最多 7 天）")
    return value


def speed(rate):
    if rate is not None:
        require(type(rate) in (int, float) and .1 <= rate <= 8, "倍速应在 0.1 到 8 之间")
    return rate


def anchor(position=None, rate=None, duration=None):
    position, duration = milliseconds(position), milliseconds(duration)
    require(duration is None or duration > 0, "节目总长需大于零")
    require(position is None or duration is None or position <= duration, "当前位置不能超过节目总长")
    return dict(position=position, duration=duration, rate=speed(rate))


def at_frame(run, frame):
    if run["position"] is None or (frame and run["rate"] is None):
        return None
    return run["position"] + round(frame * 1000 * (run["rate"] or 1) / RATE)


def reading(position=None, duration=None, rate=None, *, source="manual", state="playing",
            stale=False, updated=None):
    """Never convert a missing observation to zero or an ETA to an end signal."""
    known = position is not None and duration is not None and duration > 0
    remaining = max(0, duration - position) if known else None
    eta = None
    if known and rate and state == "playing" and not stale:
        eta = math.ceil(remaining / rate)
    return dict(position=position, duration=duration, rate=rate, source=source,
                state=state, stale=stale, updated=updated, remaining=remaining,
                percent=round(min(position / duration, 1) * 100, 1) if known else None,
                eta=eta, finish=round(time.time() * 1000) + eta if eta is not None else None)


def timeline(row, now):
    """Normalize a Windows timeline without conflating start, zero and unknown."""
    start, end, position = (row.get(k) for k in ("start", "end", "position"))
    duration = end - start if None not in (start, end) and end > start else None
    if duration is not None and duration > MAX_MS:
        duration = None
    position = position - start if None not in (start, position) else None
    if position is not None and not 0 <= position <= (duration or MAX_MS):
        position = None
    rate = row.get("rate")
    if type(rate) not in (float, int) or not .1 <= rate <= 8:
        rate = None
    updated = row.get("updated")
    state = row.get("state", "unknown").lower()
    stale = not updated or not -1000 <= now - updated <= MAX_STALE_MS
    return reading(position, duration, rate, source="system", state=state, stale=stale, updated=updated)


def gaps(runs, duration, *, margin=15000, start=0):
    """Union of mapped half-open ranges. Evidence for the seams is checked separately."""
    milliseconds(margin, optional=False)
    require(1000 <= margin <= 120000, "交叠请设置为 1 至 120 秒")
    ranges, unplaced, overlaps = [], [], []
    for run in runs:
        if run.get("excluded") or not run["frames"]:
            continue
        right = at_frame(run, run["frames"])
        if right is None or run.get("uncertain"):
            unplaced.append(run["id"])
        else:
            ranges.append((run["position"], right))
    upper = duration if duration is not None else math.inf
    covered, holes = [], []
    cursor = start

    def hole(left, right):
        holes.append(dict(start=left, end=right, rewind=max(start, left - margin),
                          until=min(upper, right + margin) if right is not None else None))

    for left, right in sorted(ranges):
        left, right = max(start, left), min(upper, right)
        if right <= left:
            continue
        if left > cursor:
            hole(cursor, left)
        elif left < cursor:
            overlaps.append([left, min(cursor, right)])
        if covered and left <= covered[-1][1]:
            covered[-1][1] = max(covered[-1][1], right)
        else:
            covered.append([left, right])
        cursor = max(cursor, right)
    if cursor < upper:
        hole(cursor, duration)
    return dict(holes=holes, covered=covered, overlaps=overlaps, unplaced=unplaced,
                coveredMs=sum(b - a for a, b in covered),
                last=covered[-1][1] if covered else None)


def clock_digits(text):
    """Return magnitude and countdown sign. Unknown/extra glyphs invalidate the whole read."""
    require(isinstance(text, str) and len(text) <= 32, "未读到时钟")
    text = re.sub(r"\s+", "", text).replace("：", ":").replace("−", "-")
    m = re.fullmatch(r"(-?)(?:([0-9]{1,3}):)?([0-9]{1,3}):([0-5][0-9])", text)
    require(m and (m[2] is None or len(m[3]) == 2 and int(m[3]) < 60), "时间读数不完整")
    seconds = int(m[2] or 0) * 3600 + int(m[3]) * 60 + int(m[4])
    return milliseconds(seconds * 1000), bool(m[1])
