"""Durable recording manifests and bounded, verifiable PCM pieces, local library only."""
from contextlib import contextmanager
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import struct
import time
import wave

from ..core import Problem, child, digest, encoded, lock, require, save
from . import programme, storage_dir
from .wasapi import CHANNELS, RATE

SCHEMA = 1
FRAME = CHANNELS * 2
CHUNK = 60 * RATE
FLUSH = 5 * RATE
MAX_FRAMES = (2**32 - 37) // FRAME
RESERVE = 64 * 1024**2
MODIFIED = "录音文件缺失、被替换或内容已变更，已保留原件，请核对"
INVALID = "录音清单损坏或版本不支持，已只读保留"
STALE = "录音已更新，请重新打开后核对"


def key():
    return secrets.token_hex(12)


def checked(value):
    require(isinstance(value, str) and re.fullmatch("[0-9a-f]{24}", value), "录音编号无效")
    return value


def stamp():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def space(folder, size=0):
    require(shutil.disk_usage(folder).free >= size + RESERVE,
            f"资料库磁盘空间不足，需约 {(size + RESERVE) // 1024**2 + 1} MB（含封存余量）")


def header(frames):
    require(type(frames) is int and 0 <= frames <= MAX_FRAMES, "录音超出 WAV 上限，请保留分段")
    size = frames * FRAME
    return struct.pack("<4sI4s4sIHHIIHH4sI", b"RIFF", size + 36, b"WAVE", b"fmt ", 16, 1,
                       CHANNELS, RATE, RATE * FRAME, FRAME, 16, b"data", size)


def identify(file):
    stat = os.fstat(file.fileno())
    require(stat.st_nlink == 1, MODIFIED)
    return [stat.st_dev, stat.st_ino]


def audio_path(folder, entry):
    prefix = entry.get("label", "")
    return child(folder, (prefix+"-" if prefix else "") + checked(entry["id"]) + ".wav")


def reserve(folder, label=""):
    entry = dict(id=key(), frames=0, sealed=False)
    if label:
        entry["label"] = label
    stream = audio_path(folder, entry).open("xb")
    try:
        entry["file"] = identify(stream)
        stream.write(header(0))
        return entry, stream
    except Exception:
        stream.close()
        raise


def flush(stream, entry, frames, sha, *, final):
    stream.seek(0)
    stream.write(header(frames))
    stream.seek(0, os.SEEK_END)
    require(stream.tell() == 44 + frames * FRAME and identify(stream) == entry["file"], MODIFIED)
    stream.flush()
    os.fsync(stream.fileno())
    entry.update(frames=frames, sha256=sha.hexdigest(), sealed=final)


@contextmanager
def audio(folder, entry, *, recovery=False):
    """Validate and subsequently serve the same handle. Never follow client-supplied paths."""
    require(entry["sealed"] or recovery, "片段尚未封存")
    with audio_path(folder, entry).open("rb") as src:
        require(entry["file"] == identify(src), MODIFIED)
        frames = entry["frames"]
        size = os.fstat(src.fileno()).st_size
        expected = header(frames)
        actual = src.read(44)
        if not entry["sealed"] and recovery:
            # The header can be one checkpoint ahead of the committed prefix.
            require(size >= 44 + frames * FRAME and len(actual) == 44 and
                    actual[:4] == expected[:4] and actual[8:40] == expected[8:40], MODIFIED)
        else:
            require(size == 44 + frames * FRAME and actual == expected, MODIFIED)
        remaining, sha = frames * FRAME, hashlib.sha256()
        while remaining:
            block = src.read(min(remaining, 1024 * 1024))
            require(block, MODIFIED)
            sha.update(block)
            remaining -= len(block)
        require(sha.hexdigest() == entry["sha256"], MODIFIED)
        src.seek(0)
        yield src


def find(rows, value):
    checked(value)
    item = next((v for v in rows if v["id"] == value), None)
    require(item is not None, "找不到对应的录音或版本")
    return item


def parts(doc):
    for run in doc["runs"]:
        yield from run["parts"]


def summary(doc):
    return dict(id=doc["id"], title=doc["title"], revision=doc["revision"],
                state=doc["state"], updated=doc["updated"], reason=doc["reason"],
                seconds=sum(r["frames"] for r in doc["runs"]) / RATE,
                count=len(doc["runs"]), current=doc["current"])


def describe(doc, margin=15000):
    view = summary(doc)
    view.update(duration=doc["duration"], sessions=doc["sessions"], runs=doc["runs"],
                plan=programme.gaps(doc["runs"], doc["duration"], margin=margin),
                versions=doc["versions"], receipts=doc["receipts"], options=doc["options"])
    return view


class Store:
    def __init__(self, home):
        self.home = Path(home)

    @property
    def root(self):
        return child(self.home, "录音", "智能录音")

    def folder(self, uid):
        folder = child(self.root, checked(uid))
        require(all(not p.is_junction() for p in (folder, folder.parent, folder.parent.parent)), INVALID)
        return folder

    def writer(self):
        return lock(child(storage_dir(self.home), "recording"))

    def originals(self):
        base = child(self.home, "录音")
        if not base.is_dir() or base.is_junction():
            return
        for path in base.glob("*.wav"):
            if not re.fullmatch(r"[0-9]{8}-[0-9]{6} .+-[0-9a-f]{6}\.wav", path.name):
                continue
            if path.is_symlink() or not path.is_file():
                continue
            meta = path.stat()
            if meta.st_nlink == 1:
                token = digest(encoded([path.name, meta.st_dev, meta.st_ino, meta.st_size, meta.st_mtime_ns]))
                yield token, path, meta

    def import_original(self, original, request, position, rate, duration):
        programme.anchor(position, rate, duration)
        source = next(((p, s) for token, p, s in self.originals() if token == original), None)
        require(source, "原录音已变更，请重新选择")
        path, stat = source
        with path.open("rb") as file:
            require(identify(file) == [stat.st_dev, stat.st_ino], MODIFIED)
            with wave.open(file, "rb") as wav:
                frames = wav.getnframes()
                require(wav.getparams()[:3] == (CHANNELS, 2, RATE) and 0 < frames <= RATE*18000,
                        "只支持原版的 48 kHz 双声道 16 位 WAV")
                space(self.home, frames * FRAME + 1024 * 1024)
                doc = self.new(path.stem[16:-7], duration, {"mode":"save"}, request)
                session = dict(id=key(), request=request, original=original, started=stamp(), frames=0, events=[])
                doc["sessions"].append(session)
                doc.update(state="recording")
                self.commit(doc)
                writer = Pieces(self, doc, session)
                writer.begin(position, rate, reason="从普通录音复制")
                try:
                    while data := wav.readframes(FLUSH):
                        writer.write(data)
                    writer.seal()
                finally:
                    writer.close()
                require(session["frames"] == frames and os.fstat(file.fileno()).st_mtime_ns == stat.st_mtime_ns,
                        MODIFIED)
        session.update(ended=stamp(), reason="已复制普通录音")
        doc.update(state="saved", reason="普通录音已保留在原位")
        self.commit(doc)
        return describe(doc)

    def new(self, title, duration, options, request=None):
        # Replaying the initial start after a lost response (even after restart)
        # must not silently open the device a second time.
        uid = digest(encoded(["record", checked(request)]))[:24] if request else key()
        record = dict(schema=SCHEMA, id=uid, title=title or "智能录音", duration=duration,
                      revision=0, state="ready", updated=stamp(), reason="", options=options,
                      sessions=[], runs=[], versions=[], current=None, receipts={}, actions={})
        require(not self.folder(uid).exists(), "本次录音已受理，请查看录音历史")
        self.folder(uid).mkdir(parents=True)
        return record

    def _read(self, uid, name):
        path = child(self.folder(uid), name)
        require(path.is_file() and path.stat().st_size <= 32 * 1024**2 and path.stat().st_nlink == 1, INVALID)
        try:
            wrapper = json.loads(path.read_bytes())
            doc = wrapper["record"]
            require(doc["schema"] == SCHEMA and doc["id"] == uid and type(doc["revision"]) is int
                    and wrapper["digest"] == digest(encoded(doc)), INVALID)
            ids = set()
            for row in [*doc["runs"], *parts(doc), *doc["versions"]]:
                require(checked(row["id"]) not in ids and type(row["frames"]) is int
                        and row["frames"] >= 0, INVALID)
                ids.add(row["id"])
            for run in doc["runs"]:
                require(sum(p["frames"] for p in run["parts"]) == run["frames"], INVALID)
                programme.anchor(run["position"], run["rate"])
            if doc["current"]:
                find(doc["versions"], doc["current"])
            return doc
        except (KeyError, TypeError, ValueError, OverflowError, RecursionError, AttributeError):
            raise Problem(INVALID) from None

    def load(self, uid, revision=None):
        doc = self._read(uid, "record.json")
        if revision is not None:
            require(type(revision) is int and revision == doc["revision"], STALE)
        return doc

    def commit(self, doc):
        folder = self.folder(doc["id"])
        path = child(folder, "record.json")
        if doc["revision"]:
            self.load(doc["id"], doc["revision"])
            save(child(folder, "previous.json"), path.read_bytes())
        else:
            require(not path.exists(), STALE)
        updated = dict(doc, revision=doc["revision"] + 1, updated=stamp())
        data = encoded(dict(record=updated, digest=digest(encoded(updated))))
        require(len(data) <= 32 * 1024**2, "录音记录已达到上限，请另开录音")
        save(path, data)
        doc.update(updated)

    def history(self):
        if not self.root.is_dir():
            return []
        rows = []
        for folder in self.root.iterdir():
            if not re.fullmatch("[0-9a-f]{24}", folder.name):
                continue
            try:
                doc = self.load(folder.name)
                row = summary(doc)
                if doc["state"] == "recording":
                    row.update(state="interrupted", reason="上次录音意外中断，打开可恢复已保存片段")
                rows.append(row)
            except (ValueError, OSError, KeyError, TypeError):
                rows.append(dict(id=folder.name, state="readonly", title="无法读取的录音", updated="",
                                 reason=INVALID))
        return sorted(rows, key=lambda r: r["updated"], reverse=True)

    @contextmanager
    def playback(self, uid, piece):
        doc = self.load(uid)
        entry = find([*parts(doc), *doc["versions"]], piece)
        with audio(self.folder(uid), entry) as stream:
            yield stream

    def recover(self, uid):
        """Only copy a hash-verified, committed prefix. Never update the original WAV."""
        doc = self.load(uid)
        if doc["state"] != "recording":
            return doc
        folder = self.folder(uid)
        for entry in parts(doc):
            if entry["sealed"]:
                continue
            with audio(folder, entry, recovery=True) as src:
                length = entry["frames"] * FRAME
                space(folder, length + 44)
                restored, out = reserve(folder)
                with out:
                    src.seek(44)
                    pcm = src.read(length)
                    require(len(pcm) == length, MODIFIED)
                    out.write(pcm)
                    flush(out, restored, entry["frames"], hashlib.sha256(pcm), final=True)
                restored.update(original=entry["id"], extraBytes=os.fstat(src.fileno()).st_size - 44 - length)
                entry.update(restored)
        doc.update(state="interrupted", reason="上次录音意外中断，仅恢复已核验的保存点，请回听确认")
        doc["sessions"][-1].update(reason=doc["reason"], ended=stamp())
        self.commit(doc)
        return doc


class Pieces:
    """Single disk writer. No synthetic silence across pause, packet loss or restarts."""

    def __init__(self, store, doc, session):
        self.store, self.doc, self.session = store, doc, session
        self.folder = store.folder(doc["id"])
        self.run = self.file = None
        self.count = 0

    def begin(self, position, rate, *, source="manual", reason="", uncertain=False):
        self.seal()
        self.run = dict(id=key(), session=self.session["id"], position=position,
                        rate=rate, source=source, reason=reason, uncertain=uncertain,
                        frames=0, parts=[], updated=round(time.time() * 1000))

    def write(self, data):
        require(self.run and len(data) % FRAME == 0, "音频包不完整")
        data = memoryview(data)
        while data:
            if not self.file:
                self.folder = self.store.folder(self.doc["id"])
                space(self.folder, CHUNK * FRAME + 44)
                self.entry, self.file = reserve(self.folder)
                if not self.run["parts"]:
                    self.doc["runs"].append(self.run)
                self.run["parts"].append(self.entry)
                self.count, self.sha = 0, hashlib.sha256()
            remaining = min(CHUNK - self.count, FLUSH - self.count % FLUSH)
            block, data = data[:remaining * FRAME], data[remaining * FRAME:]
            self.file.write(block)
            self.sha.update(block)
            self.count += len(block) // FRAME
            if self.count % FLUSH == 0:
                self.checkpoint(self.count == CHUNK)

    def checkpoint(self, final=False):
        if not self.file:
            return
        before = self.entry["frames"]
        flush(self.file, self.entry, self.count, self.sha, final=final)
        added = self.count - before
        self.run["frames"] += added
        self.session["frames"] += added
        if final:
            self.close()
        self.store.commit(self.doc)
        space(self.folder)

    def close(self):
        if self.file:
            self.file.close()
            self.file = None

    def seal(self):
        try:
            self.checkpoint(final=True)
        finally:
            self.close()
