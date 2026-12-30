"""Per-service elapsed time and measured coverage. No transcript, account ID or URL in logs."""
from contextlib import contextmanager
import json
import statistics
import time

from ..core import Problem, child
from .catalog import now


def _weight(seconds, parts, density):
    # Model both per-request overhead and the proportion containing speech.
    return seconds * (.65 + .35*density) + parts * 3


def display(row, clock):
    out = dict(row)
    if row["state"] == "running":
        out["elapsed"] = round(max(0, clock-row["startTime"]), 1)
    measured = row["covered"]
    estimate = row.get("estimate")
    if estimate and row["state"] == "running" and measured < row["length"]:
        # Extrapolate only inside the *current* piece, never over a missing receipt.
        elapsed = max(0, clock-row["pieceTime"])
        measured += min((row["next"]-measured)*.92, elapsed*row["length"]/estimate)
    out["percent"] = (100 if row["state"] == "done" else
                      min(99, int(100*measured / max(row["length"], .001))))
    out["predicted"] = out["percent"] > int(100*row["covered"]/max(row["length"], .001))
    return out


class Meter:
    def __init__(self, owner, task, config, length, parts, density):
        self.owner, self.task = owner, task
        self.sample = dict(provider=config["provider"], model=config["model"],
                           length=length, parts=parts, density=round(density, 3))
        self.weight = _weight(length, parts, density)
        self.row = dict(**self.sample, name=config["name"], covered=0, next=length/parts,
                        count=0, reused=0, elapsed=0, state="running", started=now(),
                        startTime=time.time(), pieceTime=time.time())
        self.rates = []
        self.last = time.monotonic()
        self.start = self.last

    def __enter__(self):
        with self.owner.mutex:
            rows = [r for t in self.owner.history for r in t.get("lanes", [])
                    if r["state"] == "done" and r["provider"] == self.row["provider"] and
                    r["model"] == self.row["model"] and not r["reused"] and r["elapsed"] > 0]
            self.rates = [r["elapsed"]/_weight(r["length"], r["parts"], r["density"]) for r in rows[:12]]
            if self.rates:
                self.row["estimate"] = round(statistics.median(self.rates)*self.weight, 2)
            self.task.setdefault("lanes", []).append(self.row)
            self.owner.save()
        return self

    def begin(self, count, first_end):
        with self.owner.mutex:
            self.sample["parts"] = count
            self.row.update(parts=count, next=first_end)
            self.weight = _weight(self.row["length"], count, self.row["density"])
            if self.rates:
                self.row["estimate"] = round(statistics.median(self.rates)*self.weight, 2)

    def __call__(self, count, covered, following, reused=False):
        with self.owner.mutex:
            current = time.monotonic()
            row = self.row
            if not reused and covered > row["covered"]:
                self.rates.append((current-self.last)/_weight(covered-row["covered"], 1, row["density"]))
                row["estimate"] = round(statistics.median(self.rates[-12:])*self.weight, 2)
            self.last = current
            row.update(count=count, covered=covered, next=following, pieceTime=time.time(),
                       reused=row["reused"]+int(reused), elapsed=round(current-self.start, 2))
            if self.task["state"] == "stopping":
                from .tasks import Cancelled
                raise Cancelled("已停止，已完成的分段会保留")

    def __exit__(self, kind, exc, trace):
        with self.owner.mutex:
            state = "done" if kind is None else "cancelled" if self.task["state"] == "stopping" else "failed"
            self.row.update(ended=now(), elapsed=round(time.monotonic()-self.start, 3), state=state)
            if kind:
                self.row["message"] = str(exc) if isinstance(exc, Problem) else "未完成，请检查该服务"
            self.owner.save()
            report = dict(self.sample, task=self.task["id"])
            for field in ("name", "started", "ended", "state", "elapsed", "count", "covered", "reused"):
                report[field] = self.row[field]
            try:
                path = child(self.owner.file.parent, "service-times.jsonl")
                with path.open("a", encoding="utf-8") as stream:
                    stream.write(json.dumps(report, ensure_ascii=False)+"\n")
            except (OSError, Problem):
                self.row["logIssue"] = True  # timing is also persisted on the task


@contextmanager
def measure(progress, config, length, parts, density=1):
    if hasattr(progress, "meter"):
        with progress.meter(config, length, parts, density) as advance:
            yield advance
    else:
        yield lambda *_: None
