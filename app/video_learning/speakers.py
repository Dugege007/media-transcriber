"""Speaker turns, cue alignment and evidence. Never infer identity from a voice."""
from __future__ import annotations

from collections import Counter, defaultdict
import json
import os
from pathlib import Path
import re
import sys

from . import jobs
from .core import (child, digest, encoded, fingerprint, immutable, number, read, require,
                   run, seconds, stamp)


def speaker_id(value):
    require(isinstance(value, (str, int)) and not isinstance(value, bool)
            and re.fullmatch(r"[\w][\w. -]{0,47}", str(value)) and str(value) == str(value).strip(),
            "请使用有效的说话人编号")
    return str(value)


def fields(row):
    """Also support integer zero and speakers imported from a service JSON."""
    sid = row.get("speaker_id", row.get("speaker"))
    if "speaker_id" in row and "speaker" in row:
        require(str(row["speaker"]) == str(sid), "同一句的说话人字段相互冲突")
    if (("speaker" in row or "speaker_id" in row) and not row.get("speaker_issue")
            and (sid is None or str(sid).strip().casefold() in ("-1", "", "unknown", "none", "null"))):
        return {"speaker_issue": "unmatched", "candidates": []}
    data = {} if sid is None else {"speaker_id": speaker_id(sid)}
    if row.get("speaker_issue"):
        issue = row["speaker_issue"]
        require(issue in ("overlap", "transition", "unmatched", "weak") and sid is None,
                "存疑发言不应同时指定确定说话人")
        data["speaker_issue"] = issue
        candidates = row.get("candidates", [])
        require(isinstance(candidates, list), "待核的说话人编号应为列表")
        data["candidates"] = sorted({speaker_id(x) for x in candidates})
    return data


def normalize_turns(raw, duration):
    require(isinstance(raw, list) and raw, "没有检测到有效发言，保留未分人的文字")
    turns = []
    for item in raw:
        start = round(seconds(item["start"]), 3)
        end = round(seconds(item["end"]), 3)
        require(start < end and start < duration and end <= duration + .5, "发言时间超出原始录音")
        turns.append({"start": start, "end": min(end, duration),
                      "speaker_id": speaker_id(item.get("speaker_id", item.get("speaker")))})
    turns.sort(key=lambda x: (x["start"], x["end"], x["speaker_id"]))
    return turns


def store(folder, rows, engine, *, settings=None, canonical=False):
    audio = read(child(folder, "audio.json"))
    media = read(child(folder, "media.json"))
    require(audio["media"] == media["sha256"], "音频与原件不一致")
    turns = normalize_turns(rows, media["duration"])
    if canonical:
        names = {}
        for t in turns:
            t["speaker_id"] = names.setdefault(t["speaker_id"], f"S{len(names)+1}")
    data = {"engine": engine, "audio": audio["sha256"], "media": media["sha256"],
            "settings": settings or {}, "turns": turns}
    version = digest(encoded(data))[:16]
    immutable(child(folder, "diarizations", version + ".json"), data)
    return version, data


def load(folder, version):
    require(re.fullmatch("[a-f0-9]{16}", version), "分段编号无效")
    data = read(child(folder, "diarizations", version + ".json"))
    require(version == digest(encoded(data))[:16] and
            data["media"] == read(child(folder, "media.json"))["sha256"] and
            data["audio"] == read(child(folder, "audio.json"))["sha256"], "分段内容或所属录音有变化")
    return data


def summary(version, data, reused=False):
    totals = Counter()
    for turn in data["turns"]:
        totals[turn["speaker_id"]] += turn["end"] - turn["start"]
    requested = data["settings"].get("count")
    return {"diarization": version, "engine": data["engine"], "count": len(totals),
            "requested": requested or "auto", "count_mismatch": bool(requested and requested != len(totals)),
            "seconds": {k: round(v, 3) for k, v in totals.items()},
            "brief": [k for k, v in totals.items() if v < 2],
            "segments": len(data["turns"]), "reused": reused}


def model_path(engine):
    if engine == "pyannote":
        configured = os.getenv("VIDEO_LEARNING_PYANNOTE")
        return Path(configured).expanduser().resolve() if configured else None
    extras = os.getenv("MEDIA_TRANSCRIBER_COMPONENTS")
    if extras:
        path = child(Path(extras), "speakers")
        if path.is_dir() or os.getenv("MEDIA_TRANSCRIBER_INHERIT") == "0":
            return path
    base = Path(os.getenv("LOCALAPPDATA") or Path.home()/".local"/"share")
    return Path(os.getenv("VIDEO_LEARNING_SPEECH") or base/"CodeXVideo"/"speaker-tools").resolve()


def available():
    root, community = model_path("sherpa"), model_path("pyannote")
    try:
        required = ["segmentation.onnx", "embedding.onnx"]
        extras = os.getenv("MEDIA_TRANSCRIBER_COMPONENTS")
        if extras and root == Path(extras)/"speakers":
            required.extend(("numpy/__init__.py", "sherpa_onnx/__init__.py"))
        ready = all((root/name).is_file() and not (root/name).is_symlink() and (root/name).stat().st_size > 0
                    for name in required)
    except OSError:
        ready = False
    return {"sherpa": ready,
            "directory": str(root),
            "pyannote_configured": bool(community and (community/"config.yaml").is_file())}


def diarize(folder, count=0, engine="sherpa", threshold=0.66):
    require(engine in ("sherpa", "pyannote"), "未知的说话人分段引擎")
    require(isinstance(count, int) and not isinstance(count, bool) and 0 <= count <= 100,
            "人数应为 auto 或 1～100 的整数")
    require(0 < number(threshold) < 2, "聚类阈值无效")
    wav, audio = jobs.sound(folder)
    root = model_path(engine)
    worker = Path(__file__).with_name("diarizer.py")
    exe = sys.executable
    if engine == "sherpa":
        require(available()["sherpa"], "本机缺少 sherpa-onnx 说话人组件，可先转写或导入已有分段")
        assets = [root/"segmentation.onnx", root/"embedding.onnx"]
        if (root/".video-learning-files.json").is_file():
            assets.append(root/".video-learning-files.json")
    else:
        require(available()["pyannote_configured"], "需要本地 Community-1 模型目录和 pyannote.audio 环境")
        exe = os.getenv("VIDEO_LEARNING_PYANNOTE_PYTHON") or exe
        assets = [root/"config.yaml"] + sorted(p for p in root.rglob("*") if p.suffix in
                                               (".bin", ".ckpt", ".safetensors", ".pt"))
    settings = {"engine": engine, "count": count, "threshold": threshold if not count and engine == "sherpa" else None,
                "audio": audio["sha256"], "worker": fingerprint(worker),
                "models": [fingerprint(p) for p in assets]}
    cache = child(folder, "speaker-cache", digest(encoded(settings)) + ".json")
    if cache.is_file():
        version = read(cache)["diarization"]
        data = load(folder, version)
        require(data["settings"] == settings, "缓存与当前模型设置不同")
        return summary(version, data, True)
    raw = run([exe, "-I", "-B", "-X", "utf8", worker, engine, root, wav, count, threshold],
              timeout=max(300, round(audio["seconds"]*5)), label="本机说话人分段")
    version, data = store(folder, json.loads(raw), engine, settings=settings, canonical=True)
    immutable(cache, {"diarization": version})
    return summary(version, data)


def assign(rows, turns):
    """Do not split text by guessing a character offset or force a winner in mixed speech."""
    active, index = [], 0
    for original in rows:
        start, end = original["start"], original["end"]
        while index < len(turns) and turns[index]["start"] < end:
            active.append(turns[index])
            index += 1
        active = [t for t in active if t["end"] > start]
        row = {k: original[k] for k in ("start", "end", "text")}
        scores = Counter()
        windows = []
        for t in active:
            a, b = max(start, t["start"]), min(end, t["end"])
            if b > a:
                scores[t["speaker_id"]] += b-a
                windows.append((a, b, t["speaker_id"]))
        if not scores:
            row.update(speaker_issue="unmatched", candidates=[])
        else:
            best, size = scores.most_common(1)[0]
            other = sum(scores.values())-size
            overlap = any(min(b, d)-max(a, c) >= min(.12, (end-start)*.25)
                          for a, b, x in windows for c, d, y in windows if x != y)
            weak = size < max(min(.22, (end-start)*.4), (end-start)*.25)
            if overlap or other > min(.42, .17 * size) or weak:
                issue = "overlap" if overlap else "transition" if other else "weak"
                row.update(speaker_issue=issue, candidates=sorted(scores))
            else:
                row["speaker_id"] = best
        yield row


def roster(track):
    people = set(track.get("labels", {}))
    for row in track["rows"]:
        if "speaker_id" in row:
            people.add(row["speaker_id"])
        people.update(row.get("candidates", []))
    return people


def display(track, sid):
    label = track.get("labels", {}).get(sid, {}).get("name")
    return f"{label}（{sid}）" if label else f"说话人 {sid}"


def who(track, row):
    if "speaker_id" in row:
        return display(track, row["speaker_id"])
    return {"overlap": "重叠发言待核", "transition": "换人位置待核",
            "weak": "语音依据不足待核", "unmatched": "发言人待核"}.get(row.get("speaker_issue"), "")


def stats(track):
    people = roster(track)
    if not people and not any(r.get("speaker_issue") for r in track["rows"]):
        return {}
    counts = Counter(r.get("speaker_id") for r in track["rows"])
    return {"speakers": [{"id": s, "name": display(track, s), "lines": counts[s]} for s in sorted(people)],
            "pending": counts[None], "diarization": track.get("diarization")}


def annotate(folder, tid, version):
    from . import tracks
    tid, base = tracks.load(folder, tid)
    data = load(folder, version)
    if base.get("diarization") == version:
        return {"track": tid, **stats(base)}
    require(not base.get("labels"), "要改用其他分段，请选择未命名的底稿，不继承现有身份")
    rows = list(assign(base["rows"], data["turns"]))
    return tracks.register(folder, rows, "speaker-alignment", parent=tid, diarization=version)


def note(value):
    require(isinstance(value, str) and 0 < len(value.strip()) <= 320 and
            len(value.splitlines()) == 1 and not re.search(r"[\x00-\x1f<>]", value),
            "姓名与复核依据须为有效单行文本")
    return value.strip()


def review(folder, tid, edits):
    """Rename, resolve or split lines as a revision with a mandatory evidence trail."""
    from . import tracks
    tid, base = tracks.load(folder, tid)
    require(isinstance(edits, dict) and set(edits) <= {"labels", "decisions"}
            and (edits.get("labels") or edits.get("decisions")), "请给出人物标签或逐行复核记录")
    people = roster(base)
    labels = dict(base.get("labels", {}))
    decisions, notes = {}, []
    for d in edits.get("decisions", []):
        i = d["line"]
        require(isinstance(i, int) and not isinstance(i, bool) and 1 <= i <= len(base["rows"])
                and i not in decisions, "请核对复核行号")
        original = base["rows"][i-1]
        require(d.get("before") == original["text"], "请核实原句和底稿版本")
        basis = note(d["basis"])
        require(("parts" in d) != ("speaker_id" in d), "请选择重新归人或拆句")
        parts = d.get("parts", [{**original, "speaker_id": d.get("speaker_id")}])
        require(isinstance(parts, list) and parts, "拆句格式无效")
        checked = []
        for p in parts:
            sid = speaker_id(p["speaker_id"])
            a, b = round(seconds(p["start"]), 3), round(seconds(p["end"]), 3)
            require(original["start"] <= a < b <= original["end"] and
                    (not checked or a >= checked[-1]["start"]), "拆句时间越界或倒序")
            checked.append({"start": a, "end": b, "text": p["text"], "speaker_id": sid})
            people.add(sid)
        def clean(value):
            return "".join(value.split())
        require(clean("".join(p["text"] for p in checked)) == clean(original["text"]),
                "分人不得改写原话，文字另用 correct 订正")
        decisions[i] = checked
        notes.append(f"第 {i} 行　{stamp(original['start'])}　归属 {', '.join(p['speaker_id'] for p in checked)}　{basis}")
    for sid, label in edits.get("labels", {}).items():
        require(sid in people, "姓名指向不存在的说话人")
        name, basis = note(label["name"]), note(label["basis"])
        require(len(name) <= 48, "人物标签过长")
        labels[sid] = {"name": name, "basis": basis}
        notes.append(f"{sid}　{name}　{basis}")
    require(len({v["name"] for v in labels.values()}) == len(labels), "不同编号的人物标签应可区分")
    rows = [part for i, row in enumerate(base["rows"], 1) for part in decisions.get(i, [row])]
    return tracks.register(folder, rows, "speaker-review", parent=tid, labels=labels,
                           diarization=base.get("diarization"), speaker_notes=notes)


def disagreement(first, second):
    """Infer cross-engine correspondences by shared time. IDs are local to one track."""
    votes = defaultdict(Counter)
    pairs, pending = [], set()
    i = 0
    for n, a in enumerate(first["rows"], 1):
        if "speaker_id" not in a:
            pending.add(n)
            continue
        while i < len(second["rows"]) and second["rows"][i]["end"] <= a["start"]:
            i += 1
        j, found = i, False
        while j < len(second["rows"]) and second["rows"][j]["start"] < a["end"]:
            b = second["rows"][j]
            weight = min(a["end"], b["end"])-max(a["start"], b["start"])
            if weight > .1 and "speaker_id" in b:
                found = True
                votes[a["speaker_id"]][b["speaker_id"]] += weight
                pairs.append((n, a["speaker_id"], b["speaker_id"]))
            elif weight > .1:
                pending.add(n)
            j += 1
        if not found:
            pending.add(n)
    chosen = {s: v.most_common(1)[0][0] for s, v in votes.items()}
    counts = Counter(chosen.values())
    return {"correspondence": chosen,
            "review_lines": sorted(pending | {n for n, a, b in pairs if chosen[a] != b or counts[b] > 1})}
