"""Per-service elapsed time and measured coverage. No transcript, account ID or URL in logs."""
from contextlib import contextmanager
import statistics

from ..core import Problem
from ..fragments import InvalidOutput
from .catalog import now


def _weight(seconds, parts, density):
    # Model both per-request overhead and the proportion containing speech.
    return seconds * (.65 + .35*density) + parts * 3


def display(row, clock):
    out = dict(row)
    if row["state"] == "running":
        out["elapsed"] = round(max(0, clock-row["startTime"]), 3)
    measured = row["covered"]
    estimate = row.get("estimate")
    if estimate and row["state"] == "running" and measured < row["length"]:
        # Extrapolate only inside the *current* piece, never over a missing receipt.
        elapsed = max(0, clock-row["pieceTime"])
        measured += min((row["next"]-measured)*.92, elapsed*row["length"]/estimate)
    out["percent"] = (100 if row["state"] == "done" else
                      min(99, int(100*measured / max(row["length"], .001))))
    out["predicted"] = row["state"]=="running" and out["percent"] > int(100*row["covered"]/max(row["length"], .001))
    return out


def error_code(exc):
    if isinstance(exc,InvalidOutput):
        return "invalid_result"
    if isinstance(exc, TimeoutError):
        return "timeout"
    if isinstance(exc, OSError):
        return "storage"
    if isinstance(exc, Problem):
        if "超出语音" in str(exc):
            return "timestamp"
        if "超时" in str(exc):
            return "timeout"
        if "计费" in str(exc):
            return "billing_unknown"
        return "invalid_result"
    return "internal"


class Meter:
    """Reserve stable lane numbers in plan order, before concurrent execution."""
    def __init__(self, owner, task, config, length, parts, density=1):
        self.owner, self.task = owner, task
        self.weight = _weight(length, parts, density)
        with owner.mutex:
            lanes = task.setdefault("lanes", [])
            self.row = dict(provider=config["provider"], model=config["model"], name=config["name"],
                            unit="rows" if config["provider"]=="review" else "seconds",
                            length=length, parts=parts, density=round(density,3), lane=len(lanes)+1,
                            covered=0, next=length/parts, count=0, verified=0, calls=0, reused=0,
                            state="waiting")
            lanes.append(self.row)
        self.rates = []
        self.unresolved = {}

    def event(self, name, **fields):
        self.owner.journal.write(self.task, name, row=self.row, **fields)

    def __enter__(self):
        with self.owner.mutex:
            self.owner.check(self.task)
            rows = [r for t in self.owner.history for r in t.get("lanes", [])
                    if r["state"] == "done" and r["provider"] == self.row["provider"] and
                    r["model"] == self.row["model"] and not r.get("reused") and (r.get("elapsed") or 0) > 0]
            self.rates = [r["elapsed"]/_weight(r["length"],r["parts"],r.get("density",1)) for r in rows[:12]]
            if self.rates:
                self.row["estimate"] = round(statistics.median(self.rates)*self.weight, 2)
            self.last = self.start = self.owner.clock()
            self.row.update(state="running", started=now(), startTime=self.start,
                            pieceTime=self.start, elapsed=0)
            self.event("lane_start")
            self.owner.persist(self.task)
        return self

    def begin(self, count, first_end):
        with self.owner.mutex:
            self.row.update(parts=count, next=first_end)
            self.weight = _weight(self.row["length"], count, self.row["density"])
            if self.rates:
                self.row["estimate"] = round(statistics.median(self.rates)*self.weight, 2)

    def bind(self, key, language, version):
        with self.owner.mutex:
            self.row["input"] = dict(key=key, language=language, version=version)
            self.owner.persist(self.task)

    def __call__(self, count, covered, following, reused=False):
        with self.owner.mutex:
            current = self.owner.clock()
            row = self.row
            if not reused and covered > row["covered"]:
                self.rates.append((current-self.last)/_weight(covered-row["covered"], 1, row["density"]))
                row["estimate"] = round(statistics.median(self.rates[-12:])*self.weight, 2)
            self.last = current
            row.update(count=count, verified=count, covered=covered, next=following, pieceTime=current,
                       reused=row["reused"]+int(reused), elapsed=round(current-self.start, 3))
            self.event("progress", verified=count, covered=covered, reused=row["reused"])
            if not reused:
                self.owner.persist(self.task)
            self.owner.check(self.task)

    @contextmanager
    def call(self, part, begin, end, attempt=0):
        with self.owner.mutex:
            self.owner.check(self.task)
            row = self.row
            row["calls"] += 1
            if attempt:
                row["repairs"] = row.get("repairs",0)+1
            start = self.owner.clock()
            details = dict(part=part, begin=begin, end=end, attempt=attempt, number=row["calls"])
            self.event("call_start", **details)
            self.owner.persist(self.task)
        code = ""
        try:
            yield
        except Exception as exc:
            code = error_code(exc)
            raise
        finally:
            with self.owner.mutex:
                if code and not self.unresolved:
                    row.update(problemPart=part, problemAt=begin, code=code)
                self.event("call_end", **details, code=code, elapsed=round(self.owner.clock()-start,3))

    def issue(self, part, at, overrun, resolved=False):
        with self.owner.mutex:
            self.event("repaired" if resolved else "invalid_part", part=part, begin=at, overrun=overrun)
            if resolved:
                self.unresolved.pop(part,None)
            else:
                self.unresolved[part] = (at,overrun)
            for field in ("problemPart","problemAt","overrun","code"):
                self.row.pop(field, None)
            if self.unresolved:
                first = min(self.unresolved)
                begin,extra = self.unresolved[first]
                self.row.update(problemPart=first,problemAt=begin,overrun=extra,
                                code="timestamp" if extra else "invalid_result")

    def invalidate(self, part, at, verified, covered, cached):
        with self.owner.mutex:
            self.row["reused"] -= int(cached)
            self.issue(part,at,0)
            self(verified,covered,covered)

    def __exit__(self, kind, exc, trace):
        with self.owner.mutex:
            state = "done" if kind is None else "cancelled" if self.task["state"] == "stopping" else "failed"
            row = self.row
            row.update(ended=now(), elapsed=round(self.owner.clock()-self.start, 3), state=state)
            if kind:
                row["message"] = str(exc) if isinstance(exc, Problem) else "未完成，请检查该服务"
                row.setdefault("code", "cancelled" if state=="cancelled" else error_code(exc))
                if "计费" in row["message"]:
                    row["billingUnknown"] = True
            self.owner.persist(self.task)
            self.event("lane_end")


def measure(progress, config, length, parts, density=1):
    from contextlib import nullcontext
    if hasattr(progress, "meter"):
        return progress.meter(config, length, parts, density)
    return nullcontext(lambda *_: None)


def call(meter, part, begin, end):
    from contextlib import nullcontext
    return meter.call(part,begin,end) if hasattr(meter,"call") else nullcontext()


@contextmanager
def stage(progress, name):
    if not hasattr(progress, "stage"):
        yield
        return
    with progress.stage(name):
        yield
