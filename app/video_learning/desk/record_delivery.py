"""Version-bound local processing. A missing answer is never permission to resubmit."""
import re

from ..core import Problem, child, digest, encoded, read, require, save
from . import recording_notes
from .record_store import FRAME, RATE, STALE, audio, audio_path, find, space, stamp

TERMINAL = ("done", "cancelled", "failed", "saved")


def worker(app, path, opts, notes, *, expected_hash=None, evidence=None):
    def run(update):
        episode = None

        def progress(message, uid=None):
            nonlocal episode
            if uid:
                episode = uid
            update(message, uid)

        for hook in ("meter","stage","remember"):
            if hasattr(update,hook):
                setattr(progress,hook,getattr(update,hook))
        opts_extra = {"expected_hash": expected_hash} if expected_hash else {}
        result = app.prepare(path, opts, progress, **opts_extra)
        if expected_hash:
            require(episode, "无法确认入库结果，请核对录音版本")
        if notes or evidence is not None and opts["mode"] != "only":
            require(episode, "无法确认录音对应的资料，已保留 WAV")
            tid = app.catalog.detail(episode)["track"]
            require(tid, "未能选定逐字稿，已保留录音，请打开资料检查")
            if evidence is not None:
                evidence["track"] = tid
            if notes:
                from . import timing
                with timing.stage(progress,"notes"):
                    result += " · " + recording_notes.generate(app, episode, tid, progress)
                if evidence is not None:
                    evidence["notes"] = True
        return result
    return run


def _write(path, row):
    save(path, dict(receipt=row, digest=digest(encoded(row))))


def _read(path):
    wrapper = read(path)
    row = wrapper["receipt"]
    require(row["key"] == path.stem and digest(encoded(row)) == wrapper["digest"], "处理回执已变化，请核对")
    return row


def _task(row, job):
    times = {k:job[k] for k in ("elapsed","wait","lowerBound","interrupted") if k in job}
    return dict(row, **times, **job.get("recording", {}), task=job["id"], state=job["state"], episode=job.get("episode", ""),
                message=job["message"], updated=job.get("ended", job["created"]))


def _resolve(app, row):
    if row["state"] in TERMINAL:
        return row
    job = next((j for j in app.tasks.list() if j.get("request") == row["request"]), None)
    if job:
        return _task(row, job)
    return dict(row, state="unknown", message="任务回执不明，请先核对资料库与队列，不会自动重发")


def receipts(app, store, uid):
    result = {}
    root = child(store.folder(uid), "receipts")
    with app.tasks.mutex:
        for path in root.glob("*.json"):
            if re.fullmatch("[a-f0-9]{64}", path.stem):
                try:
                    result[path.stem] = _resolve(app, _read(path))
                except (KeyError, ValueError, TypeError, OSError):
                    result[path.stem] = dict(state="unknown", message="回执无法读取，已保留录音，请核对")
    return result


def submit(app, store, record, revision, version, mode, opts, confirmed, retry=None):
    require(confirmed is True and type(revision) is int, "请确认当前版本和录后处理方式")
    with store.writer():
        doc = store.load(record)
        require(doc["state"] != "recording" and doc["current"] == version and doc["revision"] == revision, STALE)
        entry = find(doc["versions"], version)
        require(entry.get("confirmed") and entry.get("fileHash"), "请先核对并生成录音版本")
        folder = store.folder(record)
        path = audio_path(folder, entry)
        stable = digest(encoded([record, version, entry["fileHash"], mode, opts]))
        dest = child(folder, "receipts", stable + ".json")
        with app.tasks.mutex:
            previous = _resolve(app, _read(dest)) if dest.exists() else None
            if previous and (not retry or previous["request"] != retry or
                             previous["state"] not in ("failed", "cancelled")):
                return dict(previous, reused=True)
            require(not retry or previous, "未找到对应的旧任务")
        with audio(folder, entry):
            pass
        if opts:
            space(folder, entry["frames"] * FRAME + round(entry["frames"] * 32000 / RATE) + 1024)
        attempts = [] if not previous else [*previous["attempts"], previous["request"]]
        request = digest(encoded([stable, len(attempts)]))
        row = dict(key=stable, request=request, version=version, mode=mode, scope=entry["scope"],
                   attempts=attempts, state="pending", updated=stamp(), task="", episode="", message="正在确认入队")
        if not opts:
            row.update(state="saved", message="已核验并保存 WAV，未提交任务")
            _write(dest, row)
            return row

        evidence = {}
        action = worker(app, path, opts, mode == "notes", expected_hash=entry["fileHash"], evidence=evidence)

        def complete(task):
            # Keep the exact track and note result with the task too, so a
            # failed final receipt write does not lose them during recovery.
            task["recording"] = dict(evidence)
            _write(dest, _task(row, task))

        # Hold the queue lock through intent -> enqueue -> receipt. The worker
        # cannot finish and have its terminal result overwritten by 'queued'.
        with app.tasks.mutex:
            parent = previous.get("task") if previous else None
            if attempts and not parent:
                # A failed enqueue wrote a receipt but never got a task ID.
                prior = set(attempts)
                parent = next((j["id"] for j in app.tasks.history if j.get("request") in prior), None)
            _write(dest, row)
            try:
                app.tasks.submit(path.name, action, request=request, completed=complete,
                                 parent=parent, attempt_kind="retry")
            except (OSError, Problem):
                # Tasks.submit rolls back the in-memory job before raising.
                # If the outcome is ambiguous, preserve the intent for reconciliation.
                if not any(j.get("request") == request for j in app.tasks.history):
                    _write(dest, dict(row, state="failed", message="入队失败，检查空间后可重试"))
                raise
            issued = _resolve(app, row)
            _write(dest, issued)
            return issued
