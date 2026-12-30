"""One working transcript and an immutable matrix of candidate readings for every interval."""
from collections import Counter
import re

from .. import speakers, tracks
from ..core import child, digest, encoded, immutable, read, require


def votes(values, models):
    # Key rotation or multiple quotas on the same model should not manufacture a majority.
    groups = {}
    for value, model in zip(values, models):
        groups.setdefault(model.casefold(), set()).add(value)
    return {model: next(iter(group)) if len(group) == 1 else "" for model, group in groups.items()}


def _choose(values, models):
    groups = votes(values, models)
    counts = Counter(v for v in groups.values() if v)
    if counts:
        winner, count = counts.most_common(1)[0]
        if count > len(groups)/2:
            return winner
    return next((x for x in values if x), "〔本段未识别出文字〕")


def draft(folder, cuts, configs, results, version):
    require(all(len(r) == len(cuts) for r in results), "服务回执未覆盖整期，暂不合成")
    labels = [c["name"] for c in configs]
    models = [c["model"] for c in configs]
    multiple = len(configs) > 1
    rows, candidates = [], []
    for (a, b), column in zip(cuts, zip(*results)):
        values = [" ".join(x.split()) for x in column]
        if not multiple and not values[0]:
            continue
        text = _choose(values, models)
        rows.append(dict(start=a, end=b, text=text))
        candidates.append(values)
    meta = {"name": f"{len(labels)} 路综合稿" if multiple else labels[0]+" · "+models[0]}
    if multiple:
        media = read(child(folder, "media.json"))
        timeline = [[row["start"],row["end"]] for row in tracks.normalize(rows, media["duration"])]
        matrix = {"cuts": timeline, "labels": labels, "models": models, "candidates": candidates}
        key = digest(encoded(matrix))
        immutable(child(folder, "remote-asr", key, "readings.json"), matrix)
        meta.update(matrix=key, sources=labels, reviewed=[])
    if version:
        rows = list(speakers.assign(rows, speakers.load(folder, version)["turns"]))
    return tracks.register(folder, rows, "joint-asr" if multiple else "speech-asr",
                           diarization=version, online=meta)


def inspect(folder, base):
    meta = base.get("online", {})
    if not meta.get("matrix"):
        return None
    key = meta["matrix"]
    require(re.fullmatch("[a-f0-9]{64}", key), "缺少有效的对照记录")
    matrix = read(child(folder, "remote-asr", key, "readings.json"))
    require(digest(encoded(matrix)) == key and len(matrix["candidates"]) == len(base["rows"])
            and matrix["cuts"] == [[x["start"], x["end"]] for x in base["rows"]], "对照记录与底稿不一致")
    checked = set(meta.get("reviewed", []))
    different = [i for i, vals in enumerate(matrix["candidates"], 1)
                 if len(set(vals)) > 1 or not any(vals)]
    return dict(labels=matrix["labels"], models=matrix["models"], candidates=matrix["candidates"],
                reviewed=sorted(checked), different=different, advice=meta.get("advice", {}),
                complete=len(checked) == len(base["rows"]), matrix=key)
