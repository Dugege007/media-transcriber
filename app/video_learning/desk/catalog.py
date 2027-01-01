"""One local catalogue. All callers share revision checks and immutable transcript tracks."""
from contextlib import contextmanager
from datetime import datetime, timezone
import threading
from uuid import uuid4

from .. import jobs, sounds, speakers, tracks
from ..core import child, lock, read, require, save
from . import identity, storage_dir


def now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def key():
    return uuid4().hex[:18]


def text(value, limit=72):
    require(isinstance(value, str) and 0 < len(value.strip()) <= limit and
            not any(ord(ch) < 32 and ch not in "\r\n\t" for ch in value), "请填写有效内容并检查字数")
    return value.strip()


def name(value):
    return speakers.note(text(value, 48))


def member_summary(person):
    return {k: v for k, v in person.items() if k != "samples"} | {
        "samples": [{k: s[k] for k in ("episode", "sid", "series", "spans", "date")}
                    for s in person["samples"]]}


def choose(folder, ep):
    versions = tracks.versions(folder)
    tid = ep.get("track")
    if tid:
        require(tid in {t["track"] for t in versions}, "当前版本缺失，请检查资料目录")
    else:
        leaves = [t["track"] for t in versions if t["latest_in_branch"]]
        if len(leaves) == 1:
            tid = leaves[0]
    return tid, versions


def series_of(db, series):
    require(not series or series in db["series"], "请选择已有系列")
    return series or ""


def revise(folder, tid, base, labels, engine, evidence):
    require(len(set(x["name"] for x in labels.values())) == len(labels), "同一期内姓名重复，请用可区分的称呼")
    return tracks.register(folder, base["rows"], engine, parent=tid, labels=labels,
                           diarization=base.get("diarization"), speaker_notes=evidence)["track"]


class Catalog:
    def __init__(self, home):
        self.home = home.resolve()
        self.base = storage_dir(self.home)
        self.file = child(self.base, "catalog.json")
        self.mutex = threading.RLock()

    def load(self):
        # Windows can deny a simultaneous open while position() replaces the index.
        # Queue polls and version changes share this catalog with the player.
        with self.mutex:
            if not self.file.exists():
                return {"format": 1, "rev": 0, "people": {}, "series": {}, "episodes": {}, "notes": {}}
            data = read(self.file)
        require(data.get("format") == 1, "资料索引版本不同，请检查工作台版本")
        return data

    @contextmanager
    def edit(self, rev=None):
        with self.mutex, lock(self.base):
            db = self.load()
            require(rev is None or db["rev"] == rev, "资料已更新，请刷新后再保存")
            yield db
            db["rev"] += 1
            save(self.file, db)

    def listing(self):
        db = self.load()
        inventory = []
        for status in jobs.history(self.home):
            uid = status["id"]
            if "duration" not in status:
                continue
            ep = db["episodes"].get(uid, {})
            item = {k: status[k] for k in ("id", "duration", "title", "site", "medium", "reports", "stage")}
            item.update(series=ep.get("series", ""), track=ep.get("track"), title=ep.get("title") or item["title"],
                        tracks=len(status["tracks"]), updated=ep.get("updated", ""),
                        position=ep.get("position", 0), voices=ep.get("voices", []))
            inventory.append(item)
        return {"rev": db["rev"], "items": sorted(inventory, key=lambda i: i["updated"], reverse=True),
                "series": db["series"], "people": {k: member_summary(v) for k, v in db["people"].items()},
                "notes": sorted(db["notes"].values(), key=lambda n: n["updated"], reverse=True)}

    def detail(self, uid):
        folder = jobs.directory(self.home, uid)
        db = self.load()
        ep = db["episodes"].get(uid, {})
        status = jobs.status(folder)
        _, meta = jobs.source_media(folder, recheck=False)
        tid, versions = choose(folder, ep)
        item = {k: status[k] for k in ("id", "site", "url", "duration", "medium", "reports", "languages")}
        item.update(rev=db["rev"], series=ep.get("series", ""), title=ep.get("title") or meta["title"],
                    position=ep.get("position", 0), versions=versions, track=tid, rows=[], labels={}, clips={},
                    people=[], matches=ep.get("matches", {}) if ep.get("track") == tid else {},
                    notes=[n for n in db["notes"].values() if n["episode"] == uid],
                    source_name=meta["title"], has_audio=meta["audio"] is not None)
        if tid:
            _, base = tracks.load(folder, tid)
            item.update(rows=tracks.select(base), labels=base.get("labels", {}),
                        people=sorted(speakers.roster(base)), clips=identity.select_clips(base, folder),
                        pending=speakers.stats(base).get("pending", 0))
        return item

    def make_series(self, title):
        title = name(title)
        with self.edit() as db:
            require(all(s["title"].casefold() != title.casefold() for s in db["series"].values()),
                    "这个系列已经存在")
            sid = key()
            db["series"][sid] = {"title": title, "cross": False, "updated": now()}
        return {"series": sid}

    def update_series(self, sid, title, cross, rev):
        with self.edit(rev) as db:
            require(sid in db["series"] and isinstance(cross, bool), "系列选项无效")
            title = name(title)
            require(not any(v["title"].casefold() == title.casefold() and k != sid
                            for k, v in db["series"].items()), "同名系列已存在")
            db["series"][sid] = {"title": title, "cross": cross, "updated": now()}
            if not cross:
                for item in db["episodes"].values():
                    if item.get("series") == sid:
                        item["matches"] = {k: v for k, v in item.get("matches", {}).items() if not v.get("cross")}
        return {"series": sid}

    @staticmethod
    def activate(folder, ep, tid, matches=None):
        labels = tracks.load(folder, tid)[1].get("labels", {}) if tid else {}
        ep.update(track=tid, matches=matches or {}, updated=now(), voices=[v["name"] for v in labels.values()])

    def attach(self, uid, tid=None, series="", *, replace=None, learned=False):
        """Retry never displaces a selected human revision or rehomes an existing item."""
        folder = jobs.directory(self.home, uid)
        jobs.source_media(folder, recheck=False)
        with self.edit() as db:
            ep = db["episodes"].setdefault(uid, {})
            series = series_of(db, series)
            require(not series or not ep.get("series") or ep["series"] == series,
                    "材料已属于其他系列，可在详情中调整")
            ep["series"] = series or ep.get("series", "")
            if learned:
                from . import learning
                learning.record_uses(db,folder,tid)
            current = ep.get("track")
            if tid and (not current or (replace is not None and current == replace)):
                self.activate(folder, ep, tid)
            else:
                ep.setdefault("updated", now())
        return {"id": uid, "selected": ep.get("track")}

    def edit_item(self, uid, rev, title, series):
        folder = jobs.directory(self.home, uid)
        jobs.source_media(folder, recheck=False)
        with self.edit(rev) as db:
            ep = db["episodes"].setdefault(uid, {})
            sid = series_of(db, series)
            if ep.get("series", "") != sid:
                require(not any(s["episode"] == uid for p in db["people"].values() for s in p["samples"]),
                        "本期已提供长期样本，请先在人物档案撤回本期的样本再改系列")
                ep["matches"] = {}
                tid, _ = choose(folder, ep)
                if tid:
                    _, track = tracks.load(folder, tid)
                    labels = track.get("labels", {})
                    manual = {k: {"name": v["name"], "basis": "保留原期手工称呼"}
                              for k, v in labels.items() if not v.get("automatic")}
                    if labels != manual:
                        with lock(folder):
                            updated = revise(folder, tid, track, manual, "series-move", ["更换系列，解除档案关联"])
                        self.activate(folder, ep, updated)
            ep.update(title=speakers.note(title) if title else "", series=sid, updated=now())
        return {"id": uid}

    def position(self, uid, at):
        folder = jobs.directory(self.home, uid)
        _, meta = jobs.source_media(folder, recheck=False)
        require(isinstance(at, (int, float)) and 0 <= at <= meta["duration"]+1, "播放位置超出范围")
        with self.mutex, lock(self.base):
            db = self.load()
            ep = db["episodes"].setdefault(uid, {})
            ep["position"] = round(at, 2)
            save(self.file, db)
        return {"saved": True}

    @contextmanager
    def current(self, uid, tid, rev):
        folder = jobs.directory(self.home, uid)
        with self.edit(rev) as db, lock(folder):
            ep = db["episodes"].setdefault(uid, {})
            active, _ = choose(folder, ep)
            require(active == tid and tid, "底稿已变，请重新打开本期")
            _, base = tracks.load(folder, tid)
            yield folder, db, ep, base

    def switch(self, uid, tid, rev):
        folder = jobs.directory(self.home, uid)
        with self.edit(rev) as db, lock(folder):
            self.activate(folder, db["episodes"].setdefault(uid, {}), tid)
        return {"track": tid}

    def correct(self, uid, tid, rev, line, before, after, sid, basis, confirm=False):
        return self._correct(uid,tid,rev,line,before,after,sid,basis,confirm,"speech",None)

    def _correct(self, uid, tid, rev, line, before, after, sid, basis, confirm, kind, record):
        from . import learning
        with self.current(uid, tid, rev) as (folder, db, ep, base):
            require(isinstance(line, int) and not isinstance(line, bool) and 1 <= line <= len(base["rows"]), "请核对行号")
            row = base["rows"][line-1]
            require(row["text"] == before, "原话和当前版本不一致")
            basis = speakers.note(basis)
            after = " ".join(text(after, 6000).split())
            sample = record(db,ep,folder,base) if record else None
            new = tid
            if sid and sid != row.get("speaker_id") and not sounds.event(row):
                change = {"line": line, "before": before, "speaker_id": sid, "basis": basis}
                new = speakers.review(folder, tid, {"decisions": [change]})["track"]
            if after != before or kind != row.get("sound_kind","speech"):
                learning.invalidate(db,uid,row)
                change = dict(line=line,before=before,after=after,basis=basis)
                if kind!="speech":
                    change["sound_kind"] = kind
                new = tracks.correct(folder,new,[change])["track"]
                if sid and sounds.event(row):
                    change = dict(line=line,before=after,speaker_id=sid,basis=basis)
                    new = speakers.review(folder,new,{"decisions":[change]})["track"]
            elif confirm is True:
                _, current = tracks.load(folder, new)
                meta = current.get("online", {})
                require(meta.get("sources") and line not in meta.get("reviewed", []), "本行无需确认")
                new = tracks.register(folder, current["rows"], "verified", parent=new,
                                      changes=[dict(line=line, before=before, after=after, basis=basis)],
                                      diarization=current.get("diarization"), labels=current.get("labels"),
                                      speaker_notes=current.get("speaker_notes"))["track"]
            require(new != tid or sample, "没有需要保存的修改")
            if new != tid:
                self.activate(folder, ep, new)
            if sample:
                learning.enroll(db,folder,sample,new)
        return {"track": new, **({"sample":sample["id"]} if sample else {})}

    def note(self, uid, tid, at, body, *, note_id="", previous=None):
        folder = jobs.directory(self.home, uid)
        _, meta = jobs.source_media(folder, recheck=False)
        require(isinstance(at, (float, int)) and 0 <= at <= meta["duration"]+.5, "时间点无效")
        if tid:
            tracks.load(folder, tid)
        with self.edit() as db:
            if note_id:
                old = db["notes"].get(note_id)
                require(old and old["episode"] == uid and old["updated"] == previous, "笔记有更新，请重新查看")
            nid = note_id or key()
            db["notes"][nid] = {"id": nid, "episode": uid, "track": tid, "at": round(at, 3),
                                "body": text(body, 20000), "updated": now()}
        return {"note": nid}

    def match(self, uid, tid, rev):
        # Compute outside the lock. An edit during extraction invalidates our snapshot.
        folder = jobs.directory(self.home, uid)
        db = self.load()
        series = db["episodes"].get(uid, {}).get("series")
        require(series in db["series"], "请先为这一期选择系列")
        _, base = tracks.load(folder, tid)
        manual = {k: v for k, v in base.get("labels", {}).items() if not v.get("automatic")}
        result = identity.match(folder, {**base, "labels": manual}, db, series, db["series"][series]["cross"])
        with self.current(uid, tid, rev) as (folder, db, ep, base):
            require(series == ep["series"], "所属系列已更改")
            labels = dict(manual)
            notes = []
            for sid, record in result.items():
                if record["status"] == "auto":
                    pid = record["person"]
                    who = db["people"][pid]["name"]
                    if any(item["name"] in (who, who+" · 自动") for item in labels.values()):
                        record["status"] = "review"
                        continue
                    labels[sid] = {"name": who+" · 自动", "basis": "同系列已确认片段的声音特征匹配，身份未经本期确认",
                                   "automatic": True, "person": pid, "series": series}
                    notes.append(f"{sid} 暂标为 {who}，同系列声音相近，身份待核")
            new = tid
            if labels != base.get("labels", {}):
                new = revise(folder, tid, base, labels, "series-match", notes or ["撤回未确认匹配"])
            self.activate(folder, ep, new, result)
        return {"track": new, "matches": result}

    def label(self, uid, tid, rev, sid, title="", role="", person="", remember=False,
              indices=None, basis="", clear=False):
        require(isinstance(remember, bool) and isinstance(clear, bool) and not (clear and remember),
                "请核对人物标定选项")
        basis = speakers.note(basis)
        folder = jobs.directory(self.home, uid)
        _, base = tracks.load(folder, tid)
        require(sid in speakers.roster(base), "当前稿件没有该说话人")
        sample = None
        if remember:
            clips = identity.select_clips(base, folder).get(sid, [])
            require(isinstance(indices, list) and indices and
                    all(isinstance(i, int) and not isinstance(i, bool) and 0 <= i < len(clips) for i in indices)
                    and len(indices) == len(set(indices)), "请试听并选择至少一个清晰片段")
            spans = [clips[i] for i in indices]
            engine, data = identity.extract(folder, {sid: spans})
            sample = {"episode": uid, "sid": sid, "track": tid, "spans": spans, "model": engine,
                      "value": identity.sealed(data[sid]), "date": now()}
        with self.current(uid, tid, rev) as (folder, db, ep, base):
            series = ep.get("series", "")
            require(not (remember or person) or series, "请先设置系列，再关联常驻人物")
            labels = dict(base.get("labels", {}))
            pid = ""
            if clear:
                labels.pop(sid, None)
                message = "解除标注"
            else:
                if person:
                    record = db["people"].get(person)
                    require(record and record["active"], "请核实人物状态")
                    require(series in record["series"] or db["series"][series]["cross"],
                            "跨系列关联须在当前系列开启并手动确认")
                    pid, title = person, record["name"]
                    if remember and series not in record["series"]:
                        record["series"].append(series)
                else:
                    title = name(title)
                    if remember:
                        require(not any(title.casefold() == p["name"].casefold() and series in p["series"]
                                        for p in db["people"].values()), "已有同名档案，请选已有成员或改用另一称呼")
                        pid = key()
                        db["people"][pid] = {"name": title, "series": [series], "active": True, "samples": []}
                label = {"name": title, "role": name(role) if role else "", "basis": basis,
                         "automatic": False}
                if pid:
                    label.update(person=pid, series=series)
                labels[sid] = label
                message = title + (" · "+role if role else "")
            for k, p in db["people"].items():
                if clear or k != pid or remember:
                    p["samples"] = [s for s in p["samples"] if (s["episode"], s["sid"]) != (uid, sid)]
            if remember:
                db["people"][pid]["samples"].append({**sample, "series": series})
            new = revise(folder, tid, base, labels, "series-review", [f"{sid}　{message}　{basis}"])
            matches = dict(ep.get("matches", {}))
            matches.pop(sid, None)
            self.activate(folder, ep, new, matches)
        return {"track": new, "person": pid, "remembered": bool(sample)}

    def manage(self, pid, action, rev, *, uid="", sid=""):
        with self.edit(rev) as db:
            p = db["people"].get(pid)
            require(p and action in ("pause", "resume", "withdraw", "forget"), "请核对人物与操作")
            if action == "withdraw":
                require(any((x["episode"], x["sid"]) == (uid, sid) for x in p["samples"]),
                        "未找到已确认的样本")
                p["samples"] = [s for s in p["samples"] if (s["episode"], s["sid"]) != (uid, sid)]
            elif action == "forget":
                del db["people"][pid]
            else:
                p["active"] = action == "resume"
            if action != "resume":
                for episode in db["episodes"].values():
                    episode["matches"] = {k: m for k, m in episode.get("matches", {}).items()
                                          if m.get("person") != pid}
        return {"saved": True}
