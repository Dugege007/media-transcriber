"""Local learning records only. Restore against managed originals, never trust backup permissions."""
from datetime import datetime
from functools import lru_cache
import json
import re

from .. import jobs, speakers, tracks
from ..core import Problem, digest, encoded, require
from . import learn_audio, learn_terms, learning

FORMAT = "media-transcriber-learning/1"
INVALID = "学习记录无效或与本机的音轨、稿件不一致"
GROUPS = ("samples","terms","uses")
LIMIT = 8_000_000


def export(catalog):
    data = learning.library(catalog.load())
    archived = {k:list(data[k].values()) for k in GROUPS}
    # Permissions stay in the live catalog.
    archived["samples"] = [{k:v for k,v in s.items() if k!="auto"} for s in archived["samples"]]
    # A browser round trip serializes whole seconds such as 10.0 as 10.
    for group in ("samples","uses"):
        for i,row in enumerate(archived[group]):
            archived[group][i] = {k:(int(v) if isinstance(v,float) and v.is_integer() else v)
                                  for k,v in row.items()}
    result = dict(format=FORMAT,records=archived,checksum=digest(encoded(archived)))
    require(len(json.dumps(result,ensure_ascii=False,separators=(",",":")).encode())<=LIMIT,
            "学习记录超过 8 MB，请备份整个资料库")
    return result


def stamp(value):
    require(isinstance(value,str) and len(value)<=40 and datetime.fromisoformat(value).tzinfo,INVALID)


def check(entry,fields,optional=()):
    required = set(fields.split())
    require(isinstance(entry,dict) and required<=entry.keys()<=required.union(optional),INVALID)
    require(re.fullmatch("[a-f0-9]{18}",entry["id"]),INVALID)
    if "state" in entry:
        require(entry["state"] in ("active","paused","withdrawn"),INVALID)
        stamp(entry["created"])
        stamp(entry["updated"])


def verify(catalog,db,archive):
    require(set(archive)=={"format","records","checksum"} and archive["format"]==FORMAT,
            "请选择本应用导出的学习记录文件")
    records = archive["records"]
    require(set(records)==set(GROUPS) and all(isinstance(records[k],list) for k in GROUPS)
            and len(json.dumps(archive,ensure_ascii=False,separators=(",",":")).encode())<=LIMIT
            and digest(encoded(records))==archive["checksum"],"学习记录不完整或已被修改")
    checked = {k:{} for k in GROUPS}

    @lru_cache(maxsize=512)
    def folder(uid):
        path = jobs.directory(catalog.home,uid)
        jobs.source_media(path,recheck=False)
        jobs.sound(path)
        return path

    @lru_cache(maxsize=8)
    def track(uid,tid):
        require(isinstance(tid,str) and tid,INVALID)
        return tracks.load(folder(uid),tid)[1]

    def row(s,field):
        rows = track(s["episode"],s[field])["rows"]
        require(type(s["line"]) is int and 1<=s["line"]<=len(rows),INVALID)
        r = rows[s["line"]-1]
        require(all(type(s[k]) in (int,float) and r[k]==s[k] for k in ("start","end")),INVALID)
        return r

    for s in records["samples"]:
        check(s,"id episode source track line start end before engine kind text basis clip created updated series state who",
              ("previous",))
        uid = s["episode"]
        source = row(s,"source")
        saved = row(s,"track")
        base = track(uid,s["track"])
        who = speakers.who(base,saved) if saved.get("speaker_id") else ""
        require(s["before"]==source["text"] and s["engine"]==track(uid,s["source"])["engine"]
                and s["who"]==who and (s["series"]=="" or s["series"] in db["series"])
                and s["basis"]==speakers.note(s["basis"]) and s["text"]==learning.content(s["kind"],s["text"]),INVALID)
        if "previous" not in s:
            require(saved["text"]==s["text"] and saved.get("sound_kind","speech")==s["kind"],INVALID)
        ref = s["clip"]
        require(set(ref)=={"left","right","rate","channels","sha","audio"}
                and all(type(ref[k]) is int for k in ("rate","channels","left","right")),INVALID)
        with learn_audio.opened(folder(uid)) as (wav,_):
            require(round(s["start"]*ref["rate"])==ref["left"] and
                    min(round(s["end"]*ref["rate"]),wav.getnframes())==ref["right"],INVALID)
        learn_audio.reference(catalog.home,s)
        checked["samples"][s["id"]] = dict(s,auto=False,state="withdrawn" if s["state"]=="withdrawn" else "paused")

    for s in checked["samples"].values():
        seen = set()
        while "previous" in s:
            prior = checked["samples"][s["previous"]]
            require(prior["id"] not in seen and all(prior[k]==s[k] for k in
                    ("episode","source","track","line","clip")),INVALID)
            seen.add(prior["id"])
            s = prior

    for t in records["terms"]:
        check(t,"id state before after series person created updated")
        values = learn_terms.validate(db,t["before"],t["after"],t["series"],t["person"],restoring=True)
        require(all(t[k]==v for k,v in values.items()),INVALID)
        checked["terms"][t["id"]] = dict(t,state="withdrawn" if t["state"]=="withdrawn" else "paused")

    for u in records["uses"]:
        check(u,"id sample episode track line start end when feedback",("checked",))
        stamp(u["when"])
        require(u["feedback"] in ("correct","wrong","") and (not u["feedback"] or "checked" in u),INVALID)
        if "checked" in u:
            stamp(u["checked"])
        result = row(u,"track")
        sample = checked["samples"][u["sample"]]
        require(result.get("learned")==u["sample"] and result["sound_kind"]==sample["kind"] and
                result["text"]==sample["text"] and u["id"]==learning.usage_key(u["episode"],result),INVALID)
        checked["uses"][u["id"]] = u
    require(all(len(checked[k])==len(records[k]) for k in GROUPS),INVALID)
    return checked


def restore(catalog,rev,archive):
    db = catalog.load()
    require(type(rev) is int and db["rev"]==rev,"请刷新后再导入")
    try:
        verified = verify(catalog,db,archive)
    except (ValueError,OverflowError,TypeError,KeyError,IndexError,AttributeError,RecursionError,OSError):
        raise Problem("学习记录未导入，请核对文件完整性、本机原音、稿件、系列和人物") from None
    data = learning.library(db)
    changes = {k:{} for k in GROUPS}
    skipped = 0
    for group in GROUPS:
        for ident,record in verified[group].items():
            old = data[group].get(ident)
            if old:
                if group=="samples":
                    require(all(old[k]==record[k] for k in ("episode","source","track","line","clip","kind","text")),INVALID)
                skipped += 1
            elif group=="terms" and any(all(t[k]==record[k] for k in ("before","after","person","series"))
                                        for t in data[group].values()):
                skipped += 1
            else:
                changes[group][ident]=record
    if any(changes.values()):
        with catalog.edit(rev) as target:
            data = learning.library(target,True)
            for group in GROUPS:
                data[group].update(changes[group])
    return dict(skipped=skipped,**{k:len(v) for k,v in changes.items()})
