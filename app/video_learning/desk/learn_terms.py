"""User-maintained spelling suggestions. Never infer an identity from a word match."""
import re

from .. import sounds, speakers
from ..core import require
from . import learning
from .catalog import key, now, text


def person_for(db,series,track,row):
    label = track.get("labels",{}).get(row.get("speaker_id"),{})
    pid = label.get("person")
    person = db["people"].get(pid)
    if (not row.get("speaker_issue") and label.get("automatic") is False
            and person and person["active"] and label.get("series")==series
            and series in person["series"]):
        return pid
    return ""


def validate(db,before,after,series="",person="",*,restoring=False):
    require(type(series) is str and (not series or series in db["series"]),"请核对词条系列")
    p = db["people"].get(person) if type(person) is str else None
    require(person=="" or (p and (p["active"] or restoring) and series and series in p["series"]),
            "请核对本系列的常驻人物")
    before,after = (speakers.note(text(s,64)) for s in (before,after))
    require(before!=after and all(re.search(r"\w",s) and "段待核，请回听原音" not in s
                                 for s in (before,after)), "请填写不同的原读法与正确写法")
    return dict(before=before,after=after,series=series,person=person)


def put(db,fields,term=""):
    items = learning.library(db,True)["terms"]
    require(isinstance(term,str) and (not term or term in items), "找不到词条，请刷新")
    require(not any(k!=term and other["state"]!="withdrawn" and
                    all(other[f]==v for f,v in fields.items()) for k,other in items.items()),
            "已记录相同词条，请在学习库核对")
    stamp = now()
    if term:
        entry = items[term]
        require(entry["state"]!="withdrawn","请先恢复词条")
        entry.update(fields,updated=stamp)
    else:
        term = key()
        items[term] = dict(fields,id=term,state="active",created=stamp,updated=stamp)
    return term


def save(catalog,rev,before,after,series="",person="",term=""):
    require(type(rev) is int,"请刷新后再保存")
    with catalog.edit(rev) as db:
        ident = put(db,validate(db,before,after,series,person),term)
    return dict(term=ident)


def from_edit(db,ep,base,row,value,kind,sid,term):
    require(kind in sounds.SPEECH and not sounds.event(row) and isinstance(term,dict)
            and set(term)=={"before","after","scope"} and term["scope"] in ("series","person","library"),
            "请核对用词和适用范围")
    scope = term["scope"]
    series = learning.scope_for(db,ep,"series" if scope=="person" else scope)
    pid = ""
    if scope=="person":
        pid = person_for(db,series,base,row)
        require(pid and (not sid or sid==row.get("speaker_id")), "请先核实本行发言人与常驻人物")
    fields = validate(db,term["before"],term["after"],series,pid)
    require(fields["before"] in row["text"] and fields["after"] in value and row["text"]!=value,
            "请从本行原文与校对后内容分别选取词语")
    return put(db,fields)


def position(row,term):
    before,after = term["before"],term["after"]
    if before not in row:
        return
    # ASCII names should not match longer identifiers. Keep CJK substring matching.
    def guard(c):
        return c.isascii() and (c.isalnum() or c=="_")
    pattern = (r"(?<![A-Za-z0-9_])" if guard(before[0]) else "")+re.escape(before)
    if guard(before[-1]):
        pattern += r"(?![A-Za-z0-9_])"
    for match in re.finditer(pattern,row):
        if before in after and after in row[max(0,match.end()-len(after)):match.start()+len(after)]:
            continue
        return match.start()


def suggestions(db,ep,track):
    data = learning.library(db)
    series = ep.get("series")
    terms = [e for e in data["terms"].values() if e["state"]=="active"
             and (not e["series"] or e["series"]==series)]
    if not data["enabled"] or not terms:
        return {}
    terms.sort(key=lambda t:(bool(t["person"]),bool(t["series"]),len(t["before"])),reverse=True)
    found = {}
    for line,row in enumerate(track["rows"],1):
        if sounds.event(row) or "段待核，请回听原音" in row["text"]:
            continue
        pid = person_for(db,series,track,row)
        for term in terms:
            if term["person"] and term["person"]!=pid:
                continue
            at = position(row["text"],term)
            if at is not None:
                hint = {k:term[k] for k in ("id","before","after","series","person")}
                found.setdefault(str(line),[]).append(dict(hint,at=at))
    return found
