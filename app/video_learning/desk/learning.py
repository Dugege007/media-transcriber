"""Human decisions bound to local immutable tracks. No model output is enrolled implicitly."""
from .. import jobs, sounds, speakers, tracks
from ..core import Problem, digest, encoded, require
from . import learn_audio
from .catalog import key, now, text


def library(db, write=False):
    data = db.get("learning")
    if data is None:
        data = dict(version=1, enabled=True, samples={}, terms={}, uses={})
        if write:
            db["learning"] = data
    require(data.get("version")==1, "学习库版本不兼容，请核对应用版本")
    return data


def scope_for(db, ep, scope):
    require(scope in ("library","series"), "请选择学习范围")
    if scope=="series":
        require(ep.get("series") in db["series"], "请先为资料选择系列")
        return ep["series"]
    return ""


def content(kind, after):
    require(isinstance(kind,str) and kind in sounds.KINDS, "请选择声音类型")
    if kind in sounds.EVENTS:
        return sounds.label(kind)
    value = " ".join(text(after,6000).split())
    require("段待核，请回听原音" not in value and value not in
            {sounds.label(k) for k in sounds.EVENTS}, "请填写核实后听到的话，或选择无对白的类型")
    return value


def prepare(db, ep, folder, base, tid, line, kind, after, basis, auto, scope):
    row = base["rows"][line-1]
    series = scope_for(db, ep, scope)
    try:
        clip = learn_audio.capture(folder, row)
    except (OSError, ValueError, KeyError) as exc:
        raise Problem("无法核对本段音轨，未保存。可取消收录，只保存校对。"+str(exc if isinstance(exc,Problem) else "")) from None
    require(not auto or (kind!="silence" and clip["right"]-clip["left"]>=clip["rate"]),
            "静音和不足 1 秒的样本仅供参考，请取消自动复用")
    stamp = now()
    return dict(id=key(),episode=folder.name,source=tid,line=line,start=row["start"],end=row["end"],
                before=row["text"],engine=base["engine"],kind=kind,text=after,basis=basis,clip=clip,
                created=stamp,updated=stamp,series=series,auto=auto,state="active")


def enroll(db, folder, item, new):
    samples = library(db,True)["samples"]
    rowset = tracks.load(folder,new)[1]
    row = rowset["rows"][item["line"]-1]
    item.update(track=new,who=speakers.who(rowset,row) if row.get("speaker_id") else "")
    # A later confirmation of the same source interval supersedes its predecessor.
    for old in samples.values():
        if (old["episode"]==item["episode"] and old["clip"]==item["clip"]
                and old["state"]!="withdrawn"):
            old.update(state="withdrawn",auto=False,updated=item["created"])
    samples[item["id"]] = item


def confirm(catalog, uid, tid, rev, line, before, after, basis, *, kind, sid="", confirm=False,
            remember=False, auto=False, scope="library", term=None):
    require(type(rev) is int and type(remember) is bool and type(auto) is bool
            and (not auto or remember) and type(confirm) is bool, "请重新确认校对和复用设置")
    value = content(kind, after)
    if kind in sounds.EVENTS:
        require(not sid, "无对白的片段不指定发言人")
        basis = basis or "回听确认 · "+sounds.KINDS[kind]
    added = {}
    def record(db,ep,folder,base):
        if term is not None:
            from . import learn_terms
            added["term"] = learn_terms.from_edit(db,ep,base,base["rows"][line-1],value,kind,sid,term)
        if remember:
            return prepare(db,ep,folder,base,tid,line,kind,value,speakers.note(basis),auto,scope)
    saved = catalog._correct(uid,tid,rev,line,before,value,sid,basis,confirm,kind,record)
    return {**saved,**added}


def listing(catalog):
    db = catalog.load()
    data = library(db)
    samples = [{k:v for k,v in item.items() if k!="clip"} for item in data["samples"].values()]
    uses = sorted(data["uses"].values(),key=lambda u:u["when"],reverse=True)
    correct = sum(u["feedback"]=="correct" for u in uses)
    wrong = sum(u["feedback"]=="wrong" for u in uses)
    return dict(rev=db["rev"],enabled=data["enabled"],kinds=sounds.KINDS,
                uses=uses,stats=dict(total=len(uses),correct=correct,wrong=wrong,
                                    unchecked=len(uses)-correct-wrong),
                terms=sorted(data["terms"].values(),key=lambda x:x["updated"],reverse=True),
                samples=sorted(samples,key=lambda x:x["updated"],reverse=True))


def change(catalog,rev,group,ident,state):
    require(type(rev) is int and group in ("terms","samples") and type(ident) is str
            and state in ("active","paused","withdrawn"), "请核对记录或操作")
    with catalog.edit(rev) as db:
        item = library(db)[group].get(ident)
        require(item,"记录不存在，请刷新")
        if group=="samples":
            item["auto"]=False
        elif state=="active":
            from . import learn_terms
            fields = learn_terms.validate(db,**{k:item[k] for k in ("before","after","series","person")})
            require(not any(t["id"]!=ident and t["state"]=="active" and all(t[k]==v for k,v in fields.items())
                            for t in library(db)["terms"].values()),"已有相同词条生效")
        item.update(state=state,updated=now())
    return dict(saved=True)


def enable(catalog,rev,enabled):
    require(type(rev) is int and type(enabled) is bool, "请核对学习库开关")
    with catalog.edit(rev) as db:
        library(db,True)["enabled"]=enabled
    return dict(enabled=enabled)


def revise(catalog,rev,sample,kind,after,basis,scope,auto=False):
    require(type(rev) is int and type(auto) is bool and isinstance(sample,str), "请核对样本与复用许可")
    value = content(kind,after)
    basis = speakers.note(basis)
    with catalog.edit(rev) as db:
        samples = library(db)["samples"]
        item = samples.get(sample)
        require(item and item["state"]!="withdrawn", "请先恢复样本")
        series = scope_for(db,db["episodes"].get(item["episode"],{}),scope)
        if auto:
            require(item["state"]=="active","请先启用样本再授权")
            ref = item["clip"]
            require(kind!="silence" and ref["right"]-ref["left"]>=ref["rate"],
                    "静音和不足 1 秒的样本仅供参考")
            learn_audio.reference(catalog.home,item)
        stamp = now()
        if (kind,value,basis)!=(item["kind"],item["text"],item["basis"]):
            # Keep the specific decision used in historical transcripts addressable.
            new = dict(item,id=key(),previous=sample,text=value,kind=kind,basis=basis,created=stamp)
            item.update(state="withdrawn",auto=False,updated=stamp)
            item = samples[new["id"]] = new
        item.update(auto=auto,series=series,updated=stamp)
    return dict(sample=item["id"])


def feedback(catalog,rev,ident,value):
    require(type(rev) is int and type(ident) is str and value in ("correct","wrong",""),"请核对反馈内容")
    with catalog.edit(rev) as db:
        data = library(db)
        use = data["uses"].get(ident)
        require(use,"找不到填录记录，请刷新")
        use.update(feedback=value,checked=now())
        if value=="wrong":
            sample = data["samples"][use["sample"]]
            if sample["state"]=="active":
                sample.update(state="paused",auto=False,updated=now())
    return dict(saved=True)


def listen(catalog, sample):
    item = library(catalog.load())["samples"].get(sample)
    require(item, "样本不存在，请刷新")
    try:
        learn_audio.reference(catalog.home,item)
    except (OSError, KeyError, ValueError):
        raise Problem("无法核对样本原音，请检查源资料") from None
    return {k:item[k] for k in ("episode","start","end")}


def eligible(db, uid):
    data = library(db)
    if not data["enabled"]:
        return []
    series = db["episodes"].get(uid,{}).get("series")
    return [s for s in data["samples"].values() if s["state"]=="active" and
            (not s["series"] or (s["series"]==series and series in db["series"]
             and db["episodes"].get(s["episode"],{}).get("series")==series))]


def matches(catalog, folder):
    return learn_audio.match(catalog.home,folder,eligible(catalog.load(),folder.name))


def inputs(catalog,folder):
    if not catalog:
        return {}
    choices = eligible(catalog.load(),folder.name)
    found = learn_audio.match(catalog.home,folder,choices)
    if not found:
        return {}
    def guard():
        require(choices==eligible(catalog.load(),folder.name), "学习库或适用范围已变化，请重新核对后转写")
    return dict(learned=found,guard=guard)


def usage_key(uid,row):
    return digest(encoded([uid,row["learned"],row["start"],row["end"]]))[:18]


def record_uses(db,folder,tid,*,only=None):
    uid = folder.name
    allowed = {s["id"]:s for s in eligible(db,uid) if s["auto"]}
    uses = library(db,True)["uses"]
    for i,row in enumerate(tracks.load(folder,tid)[1]["rows"],1):
        if not row.get("learned") or (only and only!=i):
            continue
        s = allowed.get(row["learned"])
        require(s and (s["kind"],s["text"])==(row["sound_kind"],row["text"]),
                "学习样本已变化，请重新核对后转写")
        ident = usage_key(uid,row)
        uses.setdefault(ident,dict(id=ident,sample=s["id"],episode=uid,track=tid,line=i,
                                   start=row["start"],end=row["end"],when=now(),feedback=""))


def invalidate(db,uid,row):
    data = library(db)
    if row.get("learned"):
        use = data["uses"].get(usage_key(uid,row))
        if use:
            use.update(feedback="wrong",checked=now())
    for item in data["samples"].values():
        if item["state"]=="active" and (item["id"]==row.get("learned") or
                (item["episode"]==uid and (item["start"],item["end"])==(row["start"],row["end"]))):
            item.update(state="paused",auto=False,updated=now())


def attach(catalog,uid,tid,result,update,**options):
    count = result.get("learned_chunks",0)
    chosen = catalog.attach(uid,tid,learned=bool(count),**options)
    if count and hasattr(update,"remember"):
        update.remember(learnedCount=count,learnedTrack=tid)
    return chosen


def fill_slot(catalog,uid,tid,rev,slot):
    folder = jobs.directory(catalog.home,uid)
    found = matches(catalog,folder)
    if not found:
        return
    with learn_audio.opened(folder,verify=True) as (wav,_):
        rate = wav.getframerate()
        hit = next((h for h in found if round(h["start"]/rate,3)==slot["start"]
                    and round(h["stop"]/rate,3)==slot["end"]),None)
    if not hit:
        return
    with catalog.current(uid,tid,rev) as (folder,db,ep,base):
        line = slot["line"]
        rows = [dict(r) for r in base["rows"]]
        row = rows[line-1]
        change = dict(line=line,before=row["text"],after=hit["text"],basis="学习库 · 原音相同")
        row.update(text=hit["text"],learned=hit["id"],sound_kind=hit["kind"])
        new = tracks.register(folder,rows,"本机学习库",parent=tid,changes=[change],
                              diarization=base.get("diarization"),labels=base.get("labels"),
                              speaker_notes=base.get("speaker_notes"))["track"]
        record_uses(db,folder,new,only=line)
        catalog.activate(folder,ep,new)
    return new
