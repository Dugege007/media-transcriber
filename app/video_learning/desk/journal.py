"""Append-only timing evidence. The library worker owns the files, Tasks.mutex serializes writers."""
import json
import math
import os
from pathlib import Path
import re

from ..core import child, digest, require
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
PUBLIC_MODELS = re.compile(r"(?:model-[0-9a-f]{10}|tiny|base|small|medium|large(?:-v[1-3])?|volc\.bigasr\.auc_turbo|"
                           r"qwen3-asr-flash(?:-[0-9-]+)?|gpt-(?:transcribe|4o(?:-mini)?-transcribe)|whisper-1)")


def metrics(row):
    safe = {k: row[k] for k in METRICS if _metric(row.get(k))}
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


def _metric(value):
    return type(value) in (int,float) and 0<=value<=1e16 and math.isfinite(value)


def valid_record(item, summary=False):
    """Recognize only our own records, even if a different file uses a known name."""
    if not isinstance(item,dict) or not re.fullmatch("[a-f0-9]{18}",str(item.get("task",""))):
        return False
    if summary and "schema" not in item:
        legacy = {"provider","model","name","task","started","ended","state","elapsed","count",
                  "covered","reused","parts","length","density"}
        return (set(item)<=legacy and {"provider","model","state","elapsed"}<=item.keys()
                and all(isinstance(item[k],str) for k in ("provider","model","state"))
                and _metric(item["elapsed"]) and item["state"] in STATES)
    if (item.get("schema")!=2 or not re.fullmatch(r"[\dT:.+-]{19,36}",str(item.get("at",""))) or
            "episode" in item and not re.fullmatch("[0-9a-f]{24}",str(item["episode"])) or
            "parentTask" in item and not re.fullmatch("[0-9a-f]{18}",str(item["parentTask"]))):
        return False
    event = item.get("event")
    core = {"schema","event","id","task","at","episode","parentTask"}
    data = {k:v for k,v in item.items() if k not in core}
    try:
        if summary:
            return (event=="lane_end" and type(item["lane"]) is int and item["lane"]>0 and
                    item["id"]==f"{item['task']}-{item['lane']}" and data==lane_summary(item))
        if event=="task_end":
            clean = diagnostic(item)
            return (item["id"]==item["task"] and set(item)<=core|clean.keys() and
                    all(item[k]==v for k,v in clean.items()))
        fields = {
            "queued":(), "task_start":("wait",), "stage_start":("stage",),
            "stage_end":("stage","state","elapsed"), "lane_start":("lane",),
            "progress":("lane","verified","covered","reused"),
            "call_start":("lane","part","begin","end","attempt","number"),
            "call_end":("lane","part","begin","end","attempt","number","code","elapsed"),
            "repaired":("lane","part","begin","overrun"), "invalid_part":("lane","part","begin","overrun")}
        return bool(re.fullmatch("[a-f0-9]{18}",item["id"]) and set(data)==set(fields[event]) and
                    all(v in STAGES if k=="stage" else v in STATES if k=="state" else
                        v in CODES or v=="" if k=="code" else _metric(v) for k,v in data.items()))
    except (ValueError,KeyError,TypeError,AttributeError):
        return False


def verify_log(path):
    """Unknown, empty or damaged files must be left in place by maintenance."""
    with path.open("rb") as stream:
        require(path.stat().st_size, "日志文件为空，请先核对资料库")
        for line in stream:
            try:
                valid = valid_record(json.loads(line),path.name==SUMMARY)
            except (ValueError,UnicodeError,RecursionError):
                valid = False
            require(valid,"资料库日志格式异常，请保留原文件")


def _records(path, journal):
    if not path.is_file():
        return
    with path.open("rb") as stream:
        for line in stream:
            try:
                item = json.loads(line)
                if valid_record(item,path.name==SUMMARY):
                    yield item
                    continue
            except (ValueError, UnicodeError, RecursionError):
                pass
            journal.damaged = journal.issue = True


class Journal:
    def __init__(self, base):
        self.base = Path(base)
        self.issue = False
        self.damaged = False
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
                    self.damaged = self.issue = True
            stream.write(payload)
            if data["event"] in ("task_end","lane_end"):
                stream.flush()
                os.fsync(stream.fileno())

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
        # A flush may fail after the complete line has already reached the file.
        # Recheck stable event IDs before appending buffered records again.
        present = set()
        if pending:
            wanted = {data["id"] for _,data in pending}
            try:
                for stream in (self.events(),_records(child(self.base,SUMMARY),self)):
                    present.update(r["id"] for r in stream if r.get("id") in wanted)
            except (OSError,ValueError):
                return {"remaining":len(pending),"damaged":self.damaged}
        self.missing = []
        for name, data in pending:
            if data["id"] in present:
                continue
            try:
                self._append(name, data)
                present.add(data["id"])
            except (ValueError, OSError):
                self.missing.append((name,data))
        self.issue = self.damaged or bool(self.missing)
        return {"remaining":len(self.missing),"damaged":self.damaged}

    def events(self):
        for path in sorted(self.base.glob("transcription-events.*.jsonl")):
            if VOLUME.fullmatch(path.name):
                yield from _records(child(self.base, path.name),self)
        yield from _records(child(self.base, EVENTS),self)

    def reconcile(self, jobs):
        """Repair missing terminal evidence after a crash, never infer success from elapsed time."""
        pending = {job["id"]: job for job in jobs if job.get("timingVersion")==2}
        if not pending:
            return
        try:
            reports = {r["id"]:r for r in _records(child(self.base, SUMMARY),self)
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
