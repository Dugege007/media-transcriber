"""Human decisions bound to local immutable tracks. No model output is enrolled implicitly."""
from .. import sounds, speakers, tracks
from ..core import Problem, require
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
            remember=False, auto=False, scope="library"):
    require(type(rev) is int and type(remember) is bool and type(auto) is bool
            and (not auto or remember) and type(confirm) is bool, "请重新确认校对和复用设置")
    value = content(kind, after)
    if kind in sounds.EVENTS:
        require(not sid, "无对白的片段不指定发言人")
        basis = basis or "回听确认 · "+sounds.KINDS[kind]
    def record(db,ep,folder,base):
        return prepare(db,ep,folder,base,tid,line,kind,value,speakers.note(basis),auto,scope)
    return catalog._correct(uid,tid,rev,line,before,value,sid,basis,confirm,kind,
                            record if remember else None)


def listing(catalog):
    db = catalog.load()
    data = library(db)
    samples = [{k:v for k,v in item.items() if k!="clip"} for item in data["samples"].values()]
    return dict(rev=db["rev"],enabled=data["enabled"],kinds=sounds.KINDS,
                samples=sorted(samples,key=lambda x:x["updated"],reverse=True))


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
