"""One local worker. Persist public progress only, never keys, source paths or tickets."""
from contextlib import contextmanager
from copy import deepcopy
import queue
import re
import threading
import time

from .. import core
from ..core import Problem, child, read, require, save
from . import APP_ID
from .catalog import key, now
from .timing import Meter, display, error_code
from .journal import Journal, diagnostic


class Cancelled(Problem):
    pass


LIVE = ("queued", "running", "stopping")


class Tasks:
    def __init__(self, base, *, background=True, clock=time.monotonic):
        self.file = child(base, "tasks.json")
        self.mutex = threading.RLock()
        self.queue = queue.Queue()
        self.clock = clock
        self.journal = Journal(base)
        self.history = read(self.file) if self.file.exists() else []
        self.queued = {}
        for task in self.history:
            if task["state"] in LIVE:
                for row in [task, *task.get("lanes", []), *task.get("stages", [])]:
                    if row["state"] in LIVE:
                        row.update(state="failed", interrupted=True, code="interrupted")
                        if "elapsed" in row:
                            row["lowerBound"] = True
                    elif row["state"] == "waiting":
                        row["state"] = "skipped"
                    row.pop("startTime",None)
                    row.pop("pieceTime",None)
                task.update(message="上次运行已中断。请核对已有材料，再从资料详情继续")
        self.journal.reconcile(self.history)
        if self.history:
            self.persist(self.history[0])
        if background:
            threading.Thread(target=self.work, name=f"{APP_ID}-jobs", daemon=True).start()

    def _snapshot(self, task):
        clock = self.clock()
        result = deepcopy(task)
        result["lanes"] = [display(row, clock) for row in result.get("lanes", [])]
        if task["state"]=="queued":
            result["wait"] = round(clock-self.queued[task["id"]],3)
        for row in [result,*result.get("stages",[])]:
            if row["state"] in LIVE and "startTime" in row:
                row["elapsed"] = round(max(0,clock-row["startTime"]),3)
        if self.journal.volumes >= 4:
            result["archiveDue"] = True
        if self.journal.issue:
            result["logIssue"] = True
        return result

    def list(self):
        with self.mutex:
            return [self._snapshot(t) for t in self.history]

    def attempts(self, uid):
        require(isinstance(uid,str) and re.fullmatch(r"[0-9a-f]{24}",uid), "节目编号无效")
        with self.mutex:
            current = [self._snapshot(t) for t in self.history if t.get("episode")==uid]
            known = {t["id"] for t in current}
            return current + [dict(t,id=t["task"]) for t in self.journal.history(uid) if t["task"] not in known]

    def diagnosis(self, task):
        with self.mutex:
            require(isinstance(task,str) and re.fullmatch("[a-f0-9]{18}",task),"任务编号无效")
            item = next((t for t in self.history if t["id"]==task), None)
            require(item, "任务已超出列表范围")
            return diagnostic(self._snapshot(item))

    def retry_logs(self):
        with self.mutex:
            result = self.journal.retry()
            if not result["remaining"]:
                self.journal.reconcile([t for t in self.history if t["state"] not in LIVE])
                for t in self.history:
                    if not t.get("logIncomplete") and not self.journal.issue:
                        t.pop("logIssue",None)
                self.save()
            return dict(remaining=len(self.journal.missing),damaged=self.journal.damaged)

    def busy(self):
        with self.mutex:
            return any(t["state"] in LIVE for t in self.history)

    def save(self):
        self.history = [r for i,r in enumerate(self.history) if i < 100 or r["state"] in LIVE]
        save(self.file, self.history)

    def persist(self, task):
        # A crash may precede the first heartbeat. Every durable checkpoint
        # must include the same monotonic lower bound for all active clocks.
        if task["state"] in LIVE:
            current = self.clock()
            for row in [task,*task.get("lanes",[]),*task.get("stages",[])]:
                if row["state"] in LIVE and "startTime" in row:
                    row["elapsed"] = round(max(0,current-row["startTime"]),3)
        try:
            self.save()
        except (OSError, ValueError):
            task["logIssue"] = True
            return False
        return True

    def submit(self, title, func, uid="", cleanup=None, request=None, origin=None, completed=None,
               *, live_only=False, parent=None, attempt_kind="resume", plan=None):
        with self.mutex:
            if request is not None:
                require(isinstance(request, str) and re.fullmatch("[a-f0-9]{64}",request), "请求编号格式不符")
                existing = next((r for r in self.history if r.get("request")==request
                                 and (not live_only or r["state"] in LIVE)), None)
                if existing:
                    if cleanup:
                        cleanup()
                    return {"task":existing["id"],"reused":True}
            task = {"id": key(), "title": title, "state": "queued", "message": "排队中",
                    "episode": uid, "created": now(), "timingVersion":2}
            if request is not None:
                task["request"] = request
            if origin is not None:
                require(isinstance(origin,str) and re.fullmatch("[a-f0-9]{64}",origin), "来源标识格式不符")
                task["origin"] = origin
            if parent:
                require(re.fullmatch("[a-f0-9]{18}",parent), "原任务编号无效")
                task["parentTask"] = parent
            if parent or attempt_kind=="part":
                # A derived draft or a new segmentation is not a successful retry.
                task["attemptKind"] = attempt_kind
            if plan:
                task["plan"] = plan
            previous = self.history
            self.history = [task, *previous]
            try:
                self.save()
            except Exception:
                self.history = previous
                raise
            self.queued[task["id"]] = self.clock()
            self.journal.write(task, "queued")
            self.queue.put((task, func, cleanup, completed))
            return {"task": task["id"]}

    def cancel(self, task):
        with self.mutex:
            job = next((j for j in self.history if j["id"] == task), None)
            require(job and job["state"] in ("queued", "running"), "任务已结束或正在停止")
            if job["state"]=="queued":
                job["wait"] = round(self.clock()-self.queued[job["id"]],3)
            job.update(state="stopping",message="在当前步骤结束后停止")
            self.persist(job)
            return {"stopping": True}

    def work(self):
        while True:
            self.run_next()

    def run_next(self):
        task, action, cleanup, completed = self.queue.get()
        try:
            self.perform(task, action, completed)
            return self._snapshot(task)
        finally:
            if cleanup:
                try:
                    cleanup()
                except OSError:
                    pass
            self.queue.task_done()

    def check(self, task):
        if task["state"] == "stopping":
            raise Cancelled("已停止，完成的材料和分片可继续使用")

    def heartbeat(self, task, stop):
        while not stop.wait(10):
            with self.mutex:
                if task["state"] not in LIVE or stop.is_set():
                    return
                self.persist(task)

    @contextmanager
    def stage(self, task, name):
        with self.mutex:
            self.check(task)
            row = dict(name=name, state="running", started=now(), startTime=self.clock())
            task.setdefault("stages",[]).append(row)
            self.journal.write(task,"stage_start",stage=name)
            self.persist(task)
        state = "done"
        try:
            yield
        except BaseException as exc:
            state = "cancelled" if isinstance(exc,Cancelled) else "failed"
            raise
        finally:
            with self.mutex:
                row.update(state=state, ended=now(), elapsed=round(self.clock()-row["startTime"],3))
                self.journal.write(task,"stage_end",stage=name,state=state,elapsed=row["elapsed"])
                self.persist(task)

    def perform(self, task, action, completed=None):
        def update(note, uid=None):
            with self.mutex:
                if uid:
                    task["episode"] = uid
                self.check(task)
                task.update(state="running", message=note)
                if uid:
                    self.persist(task)

        def remember(**kwargs):
            with self.mutex:
                task.update(kwargs)
                self.persist(task)
        update.meter = lambda *args: Meter(self,task,*args)
        update.stage = lambda name: self.stage(task,name)
        update.remember = remember
        stop = threading.Event()
        token = core.progress.set(update)
        try:
            with self.mutex:
                start = self.clock()
                task.setdefault("wait", round(start-self.queued.pop(task["id"]),3))
                update("正在准备")
                task.update(started=now(),startTime=start,elapsed=0)
                self.persist(task)
                self.journal.write(task,"task_start",wait=task["wait"])
            threading.Thread(target=self.heartbeat,args=(task,stop),daemon=True).start()
            result = action(update)
            final = ("done", result or "已完成")
        except Cancelled as exc:
            final = ("cancelled", str(exc))
        except Problem as exc:
            task["code"] = error_code(exc)
            final = ("failed", str(exc))
        except OSError as exc:
            task["code"] = error_code(exc)
            final = ("failed", f"无法读写本机文件，请检查权限和空间（{exc.errno}）")
        except Exception:
            task["code"] = "internal"
            final = ("failed", "未能完成，请检查组件、输入格式和设置。已保留完成的步骤")
        finally:
            stop.set()
            core.progress.reset(token)
        with self.mutex:
            if "startTime" in task:
                task["elapsed"] = round(self.clock()-task["startTime"],3)
            for lane in task.get("lanes",[]):
                if lane["state"]=="waiting":
                    lane.update(state="skipped")
            task.update(state=final[0], message=final[1], ended=now())
            if completed:
                try:
                    completed(task)
                except (OSError, ValueError):
                    task["message"] += " · 独立回执未保存，请核对资料库"
            self.journal.write(task,"task_end")
            if not self.persist(task):
                task["message"] += " · 任务记录保存失败，请核对磁盘与结果"
