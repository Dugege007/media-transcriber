"""Non-destructive review and rendering from verified source ranges."""
import hashlib
import time

from ..core import Problem, digest, encoded, require
from . import programme, wave_match
from .record_store import (FRAME, RATE, STALE, audio, checked, describe, find, flush, header,
                           reserve, space, stamp)


def _keep_going(stop):
    require(not stop.is_set(), "已取消，原片段和上个版本不变")


def blocks(folder, run, first, last, stop):
    """Half-open frame slice across any number of 60-second pieces."""
    require(0 <= first < last <= run["frames"], "保留范围超出片段")
    cursor = 0
    for piece in run["parts"]:
        _keep_going(stop)
        a, b = max(0, first - cursor), min(piece["frames"], last - cursor)
        if b > a:
            with audio(folder, piece) as src:
                src.seek(44 + a * FRAME)
                remaining = (b - a) * FRAME
                while remaining:
                    _keep_going(stop)
                    data = src.read(min(remaining, 1024 * 1024))
                    require(data, "原始片段缺少音频帧")
                    yield data
                    remaining -= len(data)
        cursor += piece["frames"]
        if cursor >= last:
            return
    raise Problem("保留范围超过已保存的声音")


def _analyse(folder, left, right, stop):
    end = programme.at_frame(left, left["frames"])
    start = right["position"]
    if any(r["uncertain"] or r["position"] is None or not r["rate"] for r in (left, right)):
        return dict(automatic=False, reason="节目位置或断点待核，请先回听并校准")
    if left["rate"] != right["rate"]:
        return dict(automatic=False, reason="倍速不同，不能自动去重")
    if end <= start:
        reason = "没有可验证的交叠" if end == start else "中间仍有缺口，请补录"
        return dict(automatic=False, reason=reason)
    a = max(0, left["frames"] - wave_match.WINDOW)
    b = min(right["frames"], wave_match.WINDOW)
    lpcm = b"".join(blocks(folder, left, a, left["frames"], stop))
    rpcm = b"".join(blocks(folder, right, 0, b, stop))
    _keep_going(stop)
    result = wave_match.match(lpcm, rpcm)
    if result["automatic"]:
        actual = round(result["frames"] * 1000 * right["rate"] / RATE)
        # An implausible jump is not explained just by finding one matching phrase.
        if abs(end - start - actual) > 5000 or result["frames"] >= right["frames"]:
            result.update(automatic=False, reason="重叠与节目位置冲突或片段完全重复，请确认保留范围")
    return result


def _runs(doc, selected):
    available = [r for r in doc["runs"] if r["frames"] and not r.get("excluded")]
    if selected is not None:
        require(isinstance(selected, list) and selected and len(selected) <= len(available)
                and all(isinstance(k, str) for k in selected) and len(set(selected)) == len(selected),
                "请选择不重复的片段")
        available = [find(available, k) for k in selected]
    require(available, "没有可用的录音片段")
    return sorted(available, key=lambda r: (r["position"] is None, r["position"] or 0, r["frames"]))


def preview(folder, doc, stop, selected=None, cuts=None):
    runs = _runs(doc, selected)
    cuts = {} if cuts is None else cuts
    require(isinstance(cuts, dict) and set(cuts) <= {r["id"] for r in runs[1:]}, "定点与片段不匹配")
    keep = [dict(run=r["id"], first=0, last=r["frames"],
                 parts=[dict(id=p["id"], sha256=p["sha256"]) for p in r["parts"]]) for r in runs]
    seams = []
    for i, (left, right) in enumerate(zip(runs, runs[1:])):
        choice = cuts.get(right["id"])
        if choice is not None:
            require(isinstance(choice, dict) and set(choice) == {"leftEnd", "rightStart"} and
                    all(type(v) is int for v in choice.values()), "请按帧核对两个剪接点")
            a, b = choice["leftEnd"], choice["rightStart"]
            require(keep[i]["first"] < a <= left["frames"] and 0 <= b < right["frames"],
                    "人工定点不能超出片段，也不能抹去整段内容")
            keep[i]["last"], keep[i+1]["first"] = a, b
            result = dict(automatic=False, manual=True, reason="已按人工定点保留，仍需回听")
        else:
            result = _analyse(folder, left, right, stop)
            if result["automatic"]:
                keep[i+1]["first"] = result["frames"]
        seams.append(dict(result, left=left["id"], right=right["id"],
                          leftEnd=keep[i]["last"], rightStart=keep[i+1]["first"]))
    allowed = all(s["automatic"] or s.get("manual") for s in seams)
    clock = runs[0]["position"]
    count = 0
    exact = allowed and clock == 0 and doc["duration"] is not None
    for i, (run, edit) in enumerate(zip(runs, keep)):
        if run["uncertain"] or run["position"] is None or run["rate"] is None:
            exact = False
        if i and seams[i-1].get("manual"):
            # A manual cut cannot by itself turn a real gap into a complete episode.
            exact = exact and programme.at_frame(run, edit["first"]) == clock
        edit.update(output=count, position=clock, rate=run["rate"])
        length = edit["last"] - edit["first"]
        count += length
        if clock is not None and run["rate"]:
            clock += round(length * 1000 * run["rate"] / RATE)
        else:
            clock = None
        if i < len(seams):
            seams[i]["output"] = count
    gaps = programme.gaps(runs, doc["duration"])
    complete = bool(exact and not gaps["holes"] and not gaps["unplaced"] and clock == doc["duration"])
    result = dict(keep=keep, seams=seams, frames=count, ready=allowed, whole=complete,
                  start=runs[0]["position"], end=clock, revision=doc["revision"])
    result["proof"] = digest(encoded(result))
    return result


def compose(folder, doc, stop, plan, scope):
    require(scope in ("whole", "excerpt") and plan["ready"], "有未核对接缝，不能生成版本")
    require(scope != "whole" or plan["whole"], "节目边界或覆盖未核对，请先补录或仅处理选段")
    frames = plan["frames"]
    header(frames)
    space(folder, 44 + frames * FRAME)
    label = ("整期" if scope == "whole" else "片段") + " " + doc["title"][:36]
    entry, stream = reserve(folder, label)
    sha, count = hashlib.sha256(), 0
    file_sha = hashlib.sha256(header(frames))
    with stream:
        for edit in plan["keep"]:
            run = find(doc["runs"], edit["run"])
            for block in blocks(folder, run, edit["first"], edit["last"], stop):
                stream.write(block)
                sha.update(block)
                file_sha.update(block)
                count += len(block)
        require(count == frames * FRAME, "合并后的帧数不符，保留上个版本")
        _keep_going(stop)
        flush(stream, entry, frames, sha, final=True)
    with audio(folder, entry):
        pass
    _keep_going(stop)
    entry.update(plan, scope=scope, created=stamp(), confirmed=True, fileHash=file_sha.hexdigest())
    doc["versions"].append(entry)
    doc["current"] = entry["id"]
    return entry


def _edit(doc, op, data):
    if op == "select":
        version = data["version"]
        if version is not None:
            find(doc["versions"], version)
        doc["current"] = version
        return
    run = find(doc["runs"], data["run"])
    if op == "exclude":
        require(type(data["excluded"]) is bool, "请确认片段是否保留")
        run["excluded"] = data["excluded"]
        return
    require(op == "place" and data.get("confirmed") is True, "请回听后确认片段起点")
    point = programme.anchor(data.get("position"), data.get("rate"), data.get("duration", doc["duration"]))
    require(point["position"] is not None and point["rate"], "校准需填写位置和倍速")
    run.setdefault("previous", []).append({k: run[k] for k in ("position", "rate", "source", "uncertain", "updated")})
    run.update(position=point["position"], rate=point["rate"], uncertain=False, source="confirmed",
               updated=round(time.time() * 1000))
    doc["duration"] = point["duration"]


def review(store, record, revision, request, op, stop, **data):
    with store.writer():
        doc = store.load(record)
        folder = store.folder(record)
        require(doc["state"] != "recording", "请先打开中断的录音并核对保存点")
        token = digest(encoded([op, revision, data]))
        if request in doc["actions"]:
            require(doc["actions"][request] == token, "操作编号已使用，不能改变内容")
            return describe(doc)
        require(type(revision) is int and doc["revision"] == revision, STALE)
        if op in ("preview", "compose"):
            plan = preview(folder, doc, stop, data.get("selected"), data.get("cuts"))
            if op == "preview":
                return plan
            require(data.get("confirmed") is True and data.get("proof") == plan["proof"],
                    "请先回听并确认当前接缝、节目和范围")
            compose(folder, doc, stop, plan, data.get("scope"))
        else:
            require(op in ("select", "place", "exclude"), "不支持的录音操作")
            _edit(doc, op, data)
        doc["actions"][checked(request)] = token
        _keep_going(stop)
        store.commit(doc)
        return describe(doc)
