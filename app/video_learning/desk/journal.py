"""Append-only timing evidence. The library worker owns the files, Tasks.mutex serializes writers."""
import json
import os
from pathlib import Path
import re

from ..core import child, digest
from .catalog import key, now

EVENTS = "transcription-events.jsonl"
SUMMARY = "service-times.jsonl"
ROTATE = 10 * 1024 * 1024
VOLUME = re.compile(r"transcription-events\.\d{6}\.jsonl")
METRICS = ("elapsed", "wait", "count", "parts", "verified", "reused", "calls", "covered",
           "length", "density", "repairs", "problemPart", "problemAt", "overrun")
FLAGS = ("interrupted", "lowerBound", "billingUnknown", "logIssue", "logIncomplete")
STAGES = {"prepare","audio","speakers","fixed","align","combine","save","match","notes","validate"}
STATES = {"waiting","running","queued","done","stopping","cancelled","failed","skipped"}
CODES = {"timeout","storage","timestamp","billing_unknown","invalid_result","internal","cancelled","interrupted"}
PUBLIC_MODELS = re.compile(r"(?:tiny|base|small|medium|large(?:-v[1-3])?|volc\.bigasr\.auc_turbo|"
                           r"qwen3-asr-flash(?:-[0-9-]+)?|gpt-(?:transcribe|4o(?:-mini)?-transcribe)|whisper-1)")


def metrics(row):
    safe = {k: row[k] for k in METRICS if type(row.get(k)) in (float, int)}
    safe.update({k: True for k in FLAGS if row.get(k) is True})
    for field in ("started", "ended", "created"):
        if re.fullmatch(r"[\dT:.+-]{19,36}", str(row.get(field))):
            safe[field] = row[field]
    return safe


def lane_summary(row):
    # User-supplied names, model paths and URLs never enter diagnostic files.
    provider = row.get("provider")
    if provider not in ("openai", "doubao", "bailian", "compatible", "local", "review"):
        provider = "other"
    model = str(row.get("model", ""))
    if not PUBLIC_MODELS.fullmatch(model):
        model = "model-" + digest(model.encode())[:10]
    lane = row["lane"] if type(row.get("lane")) is int else 0
    return dict(metrics(row), lane=lane, name=f"{provider} #{lane}", provider=provider,
                model=model, state=row["state"] if row["state"] in STATES else "failed",
                unit="rows" if row.get("unit")=="rows" else "seconds",
                code=row["code"] if row.get("code") in CODES else "")


def diagnostic(task):
    """Reconstruct a shareable diagnostic without copying any free-text or secret fields."""
    return dict(metrics(task), schema=2, task=task["id"],
                state=task["state"] if task["state"] in STATES else "failed",
                code=task["code"] if task.get("code") in CODES else "",
                stages=[dict(metrics(s),name=s["name"]) for s in task.get("stages",[]) if s["name"] in STAGES],
                lanes=[lane_summary(dict(r,lane=i+1)) for i,r in enumerate(task.get("lanes",[]))])


def _records(path):
    if not path.is_file():
        return
    with path.open("rb") as stream:
        for line in stream:
            try:
                item = json.loads(line)
                if isinstance(item, dict):
                    yield item
            except (ValueError, UnicodeError):
                continue  # e.g. last append was interrupted


class Journal:
    def __init__(self, base):
        self.base = Path(base)
        self.issue = False
        self.volumes = 0
        self.missing = []
        try:
            self.volumes = max((int(p.name.split(".")[1]) for p in self.base.glob("transcription-events.*.jsonl")
                                if VOLUME.fullmatch(p.name)), default=0)
        except OSError:
            self.issue = True

    def _append(self, name, data):
        path = child(self.base, name)
        if name == EVENTS and path.exists() and path.stat().st_size >= ROTATE:
            volume = self.volumes + 1
            dest = child(self.base, f"transcription-events.{volume:06d}.jsonl")
            if dest.exists() or volume > 999999:
                raise OSError("history")
            path.rename(dest)
            self.volumes = volume
        payload = (json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":")) + "\n").encode()
        with path.open("ab+") as stream:
            if stream.tell():
                stream.seek(-1, os.SEEK_END)
                if stream.read(1) != b"\n":
                    payload = b"\n" + payload
            stream.write(payload)

    def write(self, task, event, *, row=None, **fields):
        data = dict(schema=2, event=event, id=key(), task=task["id"], at=now(), **fields)
        if re.fullmatch("[a-f0-9]{24}", task.get("episode") or ""):
            data["episode"] = task["episode"]
        if task.get("parentTask"):
            data["parentTask"] = task["parentTask"]
        if row:
            data["lane"] = row["lane"]
        if event == "lane_end":
            data.update(lane_summary(row))
            data["id"] = f"{task['id']}-{row['lane']}"
        if event == "task_end":
            data.update(diagnostic(task))
            data["id"] = task["id"]
        name = SUMMARY if event == "lane_end" else EVENTS
        try:
            self._append(name, data)
        except (ValueError, OSError):
            task["logIssue"] = self.issue = True
            if len(self.missing) < 1024:
                self.missing.append((name,data))
            else:
                task["logIncomplete"] = True

    def retry(self):
        pending = self.missing
        self.missing = []
        for name, data in pending:
            try:
                self._append(name, data)
            except (ValueError, OSError):
                self.missing.append((name,data))
        self.issue = bool(self.missing)
        return {"remaining":len(self.missing)}

    def events(self):
        for path in sorted(self.base.glob("transcription-events.*.jsonl")):
            if VOLUME.fullmatch(path.name):
                yield from _records(child(self.base, path.name))
        yield from _records(child(self.base, EVENTS))

    def reconcile(self, jobs):
        """Repair missing terminal evidence after a crash, never infer success from elapsed time."""
        pending = {job["id"]: job for job in jobs if job.get("timingVersion")==2}
        if not pending:
            return
        try:
            reports = {r["id"]:r for r in _records(child(self.base, SUMMARY))
                       if r.get("task") in pending and r.get("event")=="lane_end" and r.get("id")}
            done = {r["task"]:r for r in self.events() if r.get("event")=="task_end" and r.get("task") in pending}
        except (OSError, ValueError):
            self.issue = True
            return
        for job in pending.values():
            previous = done.get(job["id"])
            if previous and job.get("interrupted") and previous.get("state") in ("done","failed","cancelled"):
                job.pop("interrupted",None)
                job.pop("lowerBound",None)
                job.update(metrics(previous),state=previous["state"],code=previous.get("code",""),
                           message="已从后台记录恢复终态，请核对资料。")
            for row in job.get("lanes", []):
                if not row.get("started"):
                    continue
                report = reports.get(f"{job['id']}-{row['lane']}")
                if report and row.get("interrupted") and report.get("state") in ("done","failed","cancelled"):
                    row.pop("interrupted", None)
                    row.pop("lowerBound", None)
                    row.update(metrics(report),state=report["state"],code=report.get("code",""))
                elif not report:
                    self.write(job,"lane_end",row=row)
            if job["id"] not in done:
                self.write(job,"task_end")

    def history(self, episode):
        found = {}
        try:
            for entry in self.events():
                if entry.get("episode") == episode and entry.get("event")=="task_end":
                    found[entry["task"]] = entry
        except (OSError, ValueError, KeyError):
            self.issue = True
        return list(reversed(found.values()))
