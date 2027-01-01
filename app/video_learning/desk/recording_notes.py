"""Offline, extractive recording notes. The selected transcript remains immutable."""
from collections import Counter
from math import ceil, sqrt
import re

from .. import jobs, sounds, tracks
from ..core import digest, encoded, require, stamp
from . import partial
from .catalog import now, text


def _suggest(line, previous):
    if len(line) >= 4 and line == previous:
        return "与上一行相同，请回听是否重复转写。"
    if "\ufffd" in line:
        return "含无法识别的字符，请回听补字。"
    # Only propose punctuation edits. Keep the original wording and all numbers.
    spacing = re.search(r" +([，。！？；：、,!?;])", line)
    if spacing:
        return f"建议去掉第 {spacing.start()+1} 字处「{spacing[1]}」前的空格。"
    doubled = re.search(r"([，。、；：,;])\1+", line)
    if doubled:
        return f"第 {doubled.start()+1} 字处标点重复，建议只保留一个「{doubled[1]}」。"
    repeated = re.search(r"([一-鿿]{3,16})\1", line)
    if repeated:
        return f"「{repeated[1]}」连续出现，请回听确认是否应保留两次。"
    if re.search(r"[^，。！？；,.!?;]{100}", line):
        return "连续 100 字未见断句，请按停顿核对标点。"
    return ""


def _terms(value):
    # Word-like tokens for spaced languages, adjacent character pairs for CJK.
    result = set()
    for word in re.findall(r"[一-鿿ぁ-ヿ]+|[^\W_一-鿿ぁ-ヿ]+", value.casefold()):
        if re.match(r"[一-鿿ぁ-ヿ]", word):
            result.update(word[i:i+2] for i in range(len(word)-1))
        elif len(word) > 1:
            result.add(word)
    return result


def _representative(rows, seen):
    # Estimate local topic frequency on a bounded sample, score every excerpt.
    counts = Counter()
    for row in rows[::ceil(len(rows)/256)]:
        counts.update(_terms(row["text"][:160]))
    best, score = None, -1
    for row in rows:
        line = row["text"]
        excerpt = line[:160] + ("…" if len(line) > 160 else "")
        if excerpt in seen:
            continue
        terms = _terms(excerpt)
        rank = sum(1 + min(5, counts[t]) for t in terms) / sqrt(1 + len(terms))
        if rank > score:
            best, score = (row["start"], excerpt), rank
    return best


def _body(rows, tid, missing=()):
    excerpts, advice, seen = [], [], set()
    flagged = 0
    events = 0
    previous = None
    size = ceil(len(rows) / min(6, ceil(sqrt(len(rows)))))
    for start in range(0, len(rows), size):
        block = rows[start:start+size]
        spoken = []
        examples = 0
        for number, row in enumerate(block, start+1):
            if number in missing or sounds.event(row):
                events += int(sounds.event(row))
                previous = None
                continue
            spoken.append(row)
            suggestion = _suggest(row["text"], previous)
            previous = row["text"]
            if suggestion:
                flagged += 1
                if examples < 2:
                    advice.append(f"[{stamp(row['start'])}] 第 {number} 行　{suggestion}")
                    examples += 1
        chosen = _representative(spoken, seen) if spoken else None
        if chosen:
            at, excerpt = chosen
            seen.add(excerpt)
            excerpts.append(f"[{stamp(at)}] {excerpt}")
    count = f"共 {flagged} 行待核" + (f"，列出其中 {len(advice)} 行" if flagged > len(advice) else "")
    body = [f"内录摘要 · 从逐字稿 {tid} 分段摘录"]
    if missing:
        body.append(f"有 {len(missing)} 段未识别，摘要和校对已跳过这些段落，请回听后补齐文字。")
    if events:
        body.append(f"另有 {events} 段已标为无对白，摘要和校对已跳过。")
    body += [*excerpts, "",
             f"本地规则校对 · 已检查 {len(rows) - len(missing) - events} 行，{count}。", *advice,
             "仅检查标点、断句、重复及异常字符。未核听原音，未改动逐字稿。"]
    return text(re.sub(r"[\x00-\x09\x0b-\x1f]", "\ufffd", "\n".join(body)), 20000)


def generate(app, uid, tid, progress):
    """Create one editable note per recording and track, including on retries."""
    require(tid, "尚无逐字稿，无法生成内录笔记")
    progress("正在本地校对和提取摘要")
    folder = jobs.directory(app.home, uid)
    _, track = tracks.load(folder, tid)
    nid = digest(encoded(["recording-notes", uid, tid]))[:18]
    saved = "已保留此版本的内录笔记"
    snapshot = app.catalog.load()
    existing = snapshot["notes"].get(nid)
    if (existing and existing["episode"] == uid and existing["track"] == tid
            and snapshot["episodes"].get(uid, {}).get("track") == tid):
        return saved
    rows = track["rows"]
    missing = {part["line"] for part in partial.pending(folder, tid, track)}
    body = _body(rows, tid, missing)
    progress("正在保存内录笔记")
    # Recheck the active track and preserve manual edits under the catalog lock.
    with app.catalog.current(uid, tid, None) as (_, db, _, _):
        existing = db["notes"].get(nid)
        if existing:
            require((existing["episode"], existing["track"]) == (uid, tid), "笔记编号冲突，请核对资料库")
            return saved
        db["notes"][nid] = dict(id=nid, episode=uid, track=tid, at=rows[0]["start"],
                               body=body, updated=now())
    return "本地校对结果和原句摘要已保存到笔记"
