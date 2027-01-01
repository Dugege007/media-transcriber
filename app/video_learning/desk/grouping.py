"""Episode-local voice groups. Keep inference, user constraints and confirmed people separate."""
from collections import Counter

from .. import jobs, speakers, tracks
from ..core import digest, encoded, require
from . import identity, reconcile, timing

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
            clips = identity.select_clips(dict(rows=data["turns"]), spread=True,
                                          blocked=data["settings"].get("overlaps",[]))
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


def _turns(data, source, target):
    """Union overlapping pieces of one group, keeping conflicts out of reference clips."""
    turns = []
    previous = None
    blocked = list(data["settings"].get("overlaps",[]))
    for original in data["turns"]:
        if original["speaker_id"] not in (source,target):
            turns.append(original)
            continue
        item = dict(original,speaker_id=target)
        if previous and item["start"]<previous["end"]:
            blocked.append([item["start"],min(item["end"],previous["end"])])
            previous["end"] = max(previous["end"],item["end"])
        else:
            previous = item
            turns.append(item)
    return turns,blocked


def _merge(folder, tid, rev, base, version, source, target):
    require(type(rev) is int and base.get("diarization")==version and version,
            "请从本期当前分人版本合并编号")
    require(isinstance(source,str) and isinstance(target,str) and source!=target,
            "请选择两个不同的声音编号")
    data = speakers.load(folder,version)
    ids = {t["speaker_id"] for t in data["turns"]}
    require({source,target}<=ids,"只能合并本期同一分段中的编号")
    labels = dict(base.get("labels",{}))
    current = [labels.pop(k,None) for k in (source,target)]
    confirmed = [v for v in current if v and not v.get("automatic")]
    if len(confirmed)==2:
        first,last = confirmed
        require(first.get("person") and first["person"]==last.get("person"),
                "两个编号已确认不同身份，请核对并先清除冲突标注")
    if confirmed:
        labels[target] = confirmed[-1]
    rows,lines = [],[]
    issues = 0
    for n,original in enumerate(base["rows"],1):
        row = dict(original)
        if row.get("speaker_id")==source:
            row["speaker_id"] = target
            lines.append(n)
        elif source in row.get("candidates",[]):
            row["candidates"] = sorted(({*row["candidates"]}-{source})|{target})
            lines.append(n)
            issues += 1
        rows.append(row)
    turns,blocked = _turns(data,source,target)
    settings = dict(decision="merge",policy="merge-v1",parent=version,source=source,target=target,
                    overlaps=blocked)
    result = dict(affected=len(lines),examples=lines[:8],pending=issues,
                  overlaps=len(blocked)-len(data["settings"].get("overlaps",[])),
                  confirmed=labels.get(target,{}).get("name",""),
                  automatic=sum(bool(x and x.get("automatic")) for x in current),
                  before=len(ids),after=len(ids)-1)
    result["signature"] = digest(encoded([folder.name,tid,rev,settings,result]))
    return result,rows,labels,turns,settings


def preview_merge(catalog, uid, tid, rev, version, source, target):
    from .catalog import choose
    folder = jobs.directory(catalog.home,uid)
    db = catalog.load()
    require(rev==db["rev"] and tid and tid==choose(folder,db["episodes"].get(uid,{}))[0],
            "当前稿件已改变，请重新打开本期")
    _,base = tracks.load(folder,tid)
    return _merge(folder,tid,rev,base,version,source,target)[0]


def commit_merge(catalog, uid, tid, rev, version, source, target, signature, confirm=False):
    require(confirm is True and type(rev) is int,"请先试听并确认合并")
    with catalog.current(uid,tid,rev) as (folder,_,ep,base):
        plan,rows,labels,turns,settings = _merge(folder,tid,rev,base,version,source,target)
        require(signature==plan["signature"],"合并范围已改变，请重新预览")
        reconcile.inspect(folder,base)
        version,_ = speakers.store(folder,turns,"manual",settings=settings)
        notes = [*base.get("speaker_notes",[]),
                 f"本期编号 {source} 合并至 {target}，保留 {plan['pending']} 行待核，"
                 f"撤回 {plan['automatic']} 项自动标注。"]
        result = tracks.register(folder,rows,"本期编号合并",parent=tid,diarization=version,
                                 labels=labels,speaker_notes=notes,changes=base.get("changes"))
        matches = {k:v for k,v in ep.get("matches",{}).items() if k not in (source,target)}
        catalog.activate(folder,ep,result["track"],matches)
    return dict(track=result["track"],parent=tid,diarization=version)
