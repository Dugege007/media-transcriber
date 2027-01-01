"""Episode-local voice groups. Keep inference, user constraints and confirmed people separate."""
from collections import Counter

from .. import speakers
from . import identity, timing

POLICY = "auto-boundary-v1"


def detect(folder, params, progress):
    settings = speakers.options(params)
    bounds = settings.get("speakerRange")
    count = settings["speakers"]
    if hasattr(progress,"remember"):
        progress.remember(grouping=settings)
    if bounds is None and count is None:
        return None
    progress("正在按指定人数分组" if count else "正在自动分辨声音")
    with timing.stage(progress,"fixed" if count else "speakers"):
        automatic = speakers.diarize(folder,count or 0)
    if not bounds:
        return automatic
    amount = automatic["count"]
    low,high = bounds["min"],bounds["max"]
    fixed = low if amount<low else high if amount>high else 0
    result = automatic
    decision = "within"
    if fixed:
        decision = "lower" if amount<low else "upper"
        progress(f"自动得到 {amount} 组，按{'下限' if amount<low else '上限'} {fixed} 重分")
        with timing.stage(progress,"fixed"):
            result = speakers.diarize(folder,fixed)
    # Raw versions already bind the audio, engine, thresholds, worker and model hashes.
    # Never reuse an old decision without first checking both underlying versions.
    raw = speakers.load(folder,result["diarization"])
    criteria = dict(policy=POLICY,speakerRange=bounds,count=fixed,decision=decision,autoCount=amount,
                    automatic=automatic["diarization"],chosen=result["diarization"])
    version,data = speakers.store(folder,raw["turns"],raw["engine"],settings=criteria)
    result = speakers.summary(version,data,automatic["reused"] and result["reused"])
    result["autoReused"] = automatic["reused"]
    return result


def describe(result):
    return " · ".join(x for x in (result["label"],f"得到 {result['count']} 个声音分组",result["notice"]) if x)


def gallery(folder, versions, track=None):
    """Serve short clip timecodes, never voice vectors or guesses of identity."""
    result = []
    for version in versions:
        try:
            data = speakers.load(folder,version)
            info = speakers.summary(version,data)
            active = bool(track and track.get("diarization")==version)
            labels = track.get("labels",{}) if active else {}
            confirmed = {k for k,v in labels.items() if not v.get("automatic") and k in info["seconds"]}
            counts = Counter(t["speaker_id"] for t in data["turns"])
            clips = identity.select_clips(dict(rows=data["turns"]), spread=True)
            anchors = {}
            for turn in data["turns"]:
                sid = turn["speaker_id"]
                if sid not in clips and sid not in anchors:
                    anchors[sid] = [max(0,turn["start"]-1),min(turn["end"]+1,turn["start"]+12)]
            info.update(active=active,confirmed=len(confirmed),clips=clips,anchors=anchors,turnCounts=dict(counts))
            result.append(info)
        except (ValueError,OSError,KeyError,TypeError):
            result.append(dict(diarization=version,error="分段无法核验，请检查原始文件"))
    return result
