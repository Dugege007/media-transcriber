"""Within-series matching. Explicit reference clips only. No raw audio or vectors in RPC."""
from collections import Counter, defaultdict
import base64
import ctypes
from ctypes import wintypes
import json
import math
import os
from pathlib import Path
import sys

from .. import jobs, sounds, speakers
from ..core import encoded, fingerprint, require, run


def protect(raw, decrypt=False):
    """Bind reference vectors to this Windows user. No unprotected fallback."""
    require(os.name == "nt", "长期保存声音特征目前需要 Windows 用户加密服务，可只标本期")

    class Blob(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("data", ctypes.c_void_p)]

    src = ctypes.create_string_buffer(raw)
    inp, out = Blob(len(raw), ctypes.addressof(src)), Blob()
    service = ctypes.windll.crypt32
    operation = service.CryptUnprotectData if decrypt else service.CryptProtectData
    ok = operation(ctypes.byref(inp), None, None, None, None, 1, ctypes.byref(out))
    require(ok, "当前账户无法访问声音样本，请在原账户操作或重新标定")
    try:
        return ctypes.string_at(out.data, out.size)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.c_void_p(out.data))


def select_clips(track, folder=None, *, spread=False, blocked=()):
    """Choose separate non-overlapping excerpts. Adjacent rows of one turn count once."""
    runs = []
    rows = track["rows"]
    if folder is not None and track.get("diarization"):
        # Use actual speech turns, not sentence boundaries inferred by ASR.
        # Ambiguous text is deliberately left pending even when a voice matches.
        data = speakers.load(folder, track["diarization"])
        rows,blocked = data["turns"],data["settings"].get("overlaps",())
    blocked = [*blocked, *((r["start"],r["end"]) for r in track["rows"] if sounds.event(r))]
    for row in rows:
        who = row.get("speaker_id")
        a, b = row["start"], row["end"]
        if runs and who and runs[-1][2] == who and 0 <= a - runs[-1][1] <= .25:
            runs[-1][1] = b
        else:
            runs.append([a, b, who])
    choices = defaultdict(list)
    previous_end = 0
    for i, (a, b, who) in enumerate(runs):
        next_start = runs[i+1][0] if i+1 < len(runs) else math.inf
        if (who and a >= previous_end and b <= next_start and b-a >= 2.8 and
                not any(a<right and b>left for left,right in blocked)):
            start = a + .22
            choices[who].append([round(start, 3), round(min(b-.22, start+12), 3)])
        previous_end = max(previous_end, b)
    if spread:
        # Sample distinct periods across the episode as well as the clearest long clip.
        def periods(v):
            indices = {0,len(v)//2,len(v)-1,max(range(len(v)),key=lambda i:round(v[i][1]-v[i][0],3))}
            return [v[i] for i in sorted(indices)]
        return {k:periods(v) for k,v in choices.items()}
    return {k: sorted(sorted(v, key=lambda p: p[0]-p[1])[:4]) for k, v in choices.items()}


def extract(folder, selections):
    root = speakers.model_path("sherpa")
    model = root / "embedding.onnx"
    require(speakers.available()["sherpa"], "请先安装分人组件")
    engine = fingerprint(model)
    audio, _ = jobs.sound(folder)
    worker = Path(__file__).with_name("vectors.py")
    result = run([sys.executable, "-I", "-B", "-X", "utf8", worker, root, audio],
                 stdin=encoded(selections), timeout=900, label="提取本机说话人特征")
    data = json.loads(result)
    require(set(data) == set(selections), "声音特征不完整，请重新选择片段")
    return engine, data


def sealed(vectors):
    return base64.b64encode(protect(encoded(vectors))).decode("ascii")


def unseal(text):
    return json.loads(protect(base64.b64decode(text), True))


def similarity(a, b):
    """Cosine of two unit vectors, not a probability."""
    require(len(a) == len(b) and len(a) > 0, "声纹模型维度不匹配")
    return sum(x*y for x, y in zip(a, b))


def decide(queries, references, *, occupied=()):
    """Open-set, multiple-vote policy. An unfamiliar speaker may win no match."""
    answers = {}
    for sid, vectors in queries.items():
        if not references or not vectors:
            answers[sid] = {"status": "unknown"}
            continue
        by_person = {}
        for pid, refs in references.items():
            # Each reference is a confirmed clip from this series.
            by_person[pid] = [max(similarity(q, v) for v in refs) for q in vectors]
        ranking = sorted(((sum(scores)/len(scores), pid) for pid, scores in by_person.items()),
                         reverse=True)
        best, pid = ranking[0]
        gap = best - (ranking[1][0] if len(ranking) > 1 else 0)
        if best < .49:
            answers[sid] = {"status": "unknown"}
            continue
        decisive = all(score >= .57 and all(
            score-other[i] >= .07 for k, other in by_person.items() if k != pid)
            for i, score in enumerate(by_person[pid]))
        confident = (len(vectors) >= 2 and best >= .67 and gap >= .12 and decisive
                     and pid not in occupied)
        answers[sid] = {"status": "auto" if confident else "review", "person": pid,
                        "score": round(best, 3), "samples": len(vectors)}
    votes = Counter(row.get("person") for row in answers.values())
    for row in answers.values():
        if "person" in row and votes[row["person"]] > 1:
            row["status"] = "review"
    return answers


def references(catalog, series, engine, uid, outside=False):
    refs = defaultdict(list)
    for pid, p in catalog["people"].items():
        if not p["active"]:
            continue
        for sample in p["samples"]:
            if sample["episode"] == uid or sample["model"] != engine:
                continue
            if (sample["series"] != series) == outside:
                refs[pid].extend(unseal(sample["value"]))
    return refs


def match(folder, track, catalog, series, cross=False):
    choices = select_clips(track, folder)
    labels = track.get("labels", {})
    people = speakers.roster(track)
    valid = {sid: spans for sid, spans in choices.items() if sid in people and sid not in labels}
    if not valid or not any(p["active"] and p["samples"] for p in catalog["people"].values()):
        return {}
    engine, data = extract(folder, valid)
    refs = references(catalog, series, engine, folder.name)
    taken = {x.get("person") for x in labels.values()}
    result = decide(data, refs, occupied=taken)
    if cross:
        others = references(catalog, series, engine, folder.name, True)
        candidates = decide({k: v for k, v in data.items() if result[k]["status"] == "unknown"},
                            others)
        for sid, row in candidates.items():
            if row["status"] in ("auto", "review"):
                result[sid] = {**row, "status": "review", "cross": True}
    return result
