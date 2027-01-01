"""Local-only transcript gaps. Keep executed attempts distinct from the selected revision."""
from functools import lru_cache
from pathlib import Path
import re

from .. import fragments, jobs, tracks
from ..core import digest, encoded, lock, require
from . import learning, timing
from .catalog import choose


def lineage(folder, tid, base):
    """Only accept slots that existed in the original draft, with their original times."""
    seen = {tid}
    original = base
    while original["engine"] != "本机待核草稿":
        parent = original.get("parent")
        if not parent or parent in seen:
            return set(), []
        seen.add(parent)
        _, original = tracks.load(folder, parent)
    gaps = []
    for i, row in enumerate(original["rows"]):
        match = re.fullmatch(r"【第 (\d+) 段待核，请回听原音】", row["text"])
        if match and i < len(base["rows"]) and all(
                row[k] == base["rows"][i][k] for k in ("text", "start", "end")):
            gaps.append(dict(part=int(match[1]), line=i+1, start=row["start"], end=row["end"]))
    return seen, gaps


def pending(folder, tid, base):
    if not any("段待核，请回听原音" in r["text"] for r in base["rows"]):
        return []
    return lineage(folder, tid, base)[1]


def delivered(update, tid, count, selected):
    if hasattr(update, "remember"):
        update.remember(draftTrack=tid, pendingCount=count)
    hint = "可回听、补转或手动校对" if selected == tid else "原稿仍在使用，可从版本列表切换到待核稿"
    return f"已保存待核稿，{count} 段待核。{hint}"


@lru_cache(maxsize=64)
def _summary(folder, tid):
    # Polling needs only the IDs and count of an immutable version, never its text.
    parents, gaps = lineage(folder, tid, tracks.load(folder, tid)[1])
    return parents, len(gaps)


def task_list(app):
    rows = app.tasks.list()
    drafts = [t for t in rows if t.get("draftTrack") and t.get("episode")]
    if drafts:
        episodes = app.catalog.load()["episodes"]
        for t in drafts:
            uid = t["episode"]
            ep = episodes.get(uid, {})
            try:
                folder = jobs.directory(app.home, uid)
                tid = ep.get("track") or choose(folder, ep)[0]
                if not tid:
                    continue
                parents, count = _summary(folder, tid)
            except (OSError, ValueError, KeyError, TypeError):
                continue  # Missing source material must not hide the rest of the queue.
            if t["draftTrack"] in parents or t.get("sourceTrack") in parents:
                t.update(currentPending=count, pendingTrack=tid)
    return rows


def _candidate(rows, slot, previous, following):
    start, end = slot["start"], slot["end"]
    relative = [dict(r, start=r["start"]-start, end=r["end"]-start) for r in rows]
    if (not rows or not fragments._covers(relative, [], end-start)
            or fragments._same_edge(previous, rows) or fragments._same_edge(rows, following)):
        return None
    text = " ".join(" ".join(r["text"].split()) for r in rows).strip()
    compact = re.sub(r"[\W_]+","",text)
    if (not compact or len(text)>6000 or "\ufffd" in text or "段待核，请回听原音" in text
            or re.search(r"(.{1,16})\1{5,}",compact)):
        return None
    return text


def retry(app, uid, tid, rev, line, model, language="auto", prefer=True):
    require(type(prefer) is bool, "请重新选择学习库复用方式")
    require(type(line) is int and type(rev) is int and isinstance(tid, str) and tid,
            "请刷新并核对待核行")
    require(isinstance(model, str) and model in app.components.models(), "请选择已安装的本机模型")
    require(language in fragments.LANGUAGES, "请选择本机转写语言")
    folder = jobs.directory(app.home, uid)

    def current():
        db = app.catalog.load()
        ep = db["episodes"].get(uid, {})
        require(db["rev"] == rev and (ep.get("track") or choose(folder,ep)[0]) == tid,
                "稿件已变化，请刷新后再补转")

    current()
    _, base = tracks.load(folder, tid)
    ancestors, gaps = lineage(folder, tid, base)
    slot = next((g for g in gaps if g["line"] == line), None)
    require(slot, "该行不是待核段，请刷新稿件")
    rows = base["rows"]
    part = slot["part"]
    window = (slot["start"], slot["end"])
    request = digest(encoded(["retry-part", uid, tid, line, model, language, prefer]))

    def work(update):
        update.remember(draftTrack=tid, sourceTrack=tid, pendingCount=len(gaps))
        config = dict(provider="local", name="本机 Whisper "+model, model=model)
        if prefer:
            current()
            new = learning.fill_slot(app.catalog,uid,tid,rev,slot)
            if new:
                update.remember(draftTrack=new,pendingCount=len(gaps)-1,learnedCount=1,learnedTrack=new)
                return f"第 {part} 段与已核原音相同，已另存新版，原稿可从版本列表切回"
        with lock(app.components.path), lock(folder):
            current()
            app.components.ensure("whisper", model)
            path = Path(app.components.models()[model])
            with timing.measure(update, config, window[1]-window[0], 1) as meter:
                for strategy in ("conservative", "beam"):
                    update(f"仅补转第 {part} 段 · "+("保守识别" if strategy=="conservative" else "切换为多候选识别"))
                    try:
                        result = tracks.transcribe(folder, language, path, window=window,
                                                   strategy=strategy, meter=meter)
                    except fragments.Unresolved:
                        continue
                    text = _candidate(result["rows"], slot, rows[max(0,line-3):line-1], rows[line:line+2])
                    if text:
                        break
                    meter.invalidate(1,window[0],0,0,bool(result.get("reused_chunks")))
                else:
                    if not meter.unresolved:
                        meter.issue(1,window[0],0)
                    return f"第 {part} 段仍无法可靠识别，已保留原稿。请换模型、语言或回听后手动校对"
        # Never hold the catalog write lock during inference. correct() verifies
        # revision, selected version and original text again before appending.
        with timing.stage(update, "save"):
            current()
            basis = f"本机 Whisper {model} 补转第 {part} 段（{language}）"
            saved = app.catalog.correct(uid, tid, rev, line, rows[line-1]["text"], text, "", basis)
            update.remember(draftTrack=saved["track"], pendingCount=len(gaps)-1)
        return f"已补转第 {part} 段并另存新版，请回听核对。原稿可从版本列表切回"

    parent = next((t["id"] for t in app.tasks.list() if t.get("episode")==uid
                   and (t.get("draftTrack") in ancestors or t.get("sourceTrack") in ancestors)), None)
    return app.tasks.submit(f"补转第 {part} 段 · "+app.catalog.detail(uid)["title"], work, uid,
                            request=request, live_only=True, parent=parent, attempt_kind="part")
