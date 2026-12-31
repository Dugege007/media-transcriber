"""One local worker. Persist public progress only, never keys, source paths or tickets."""
import queue
import re
import threading
import time

from .. import core
from ..core import Problem, child, read, require, save
from . import APP_ID
from .catalog import key, now
from .timing import Meter, display


class Cancelled(Problem):
    pass


LIVE = ("queued", "running", "stopping")


class Tasks:
    def __init__(self, base):
        self.file = child(base, "tasks.json")
        self.mutex = threading.RLock()
        self.queue = queue.Queue()
        self.history = read(self.file) if self.file.exists() else []
        for task in self.history:
            if task["state"] in LIVE:
                for row in task.get("lanes", []):
                    if row["state"] == "running":
                        row["state"] = "failed"
                task.update(state="failed", message="上次运行已中断。请核对已有材料，再从资料详情继续")
        if self.history:
            self.save()
        threading.Thread(target=self.work, name=f"{APP_ID}-jobs", daemon=True).start()

    def list(self):
        with self.mutex:
            clock = time.time()
            return [dict(r, lanes=[display(row, clock) for row in r.get("lanes", [])])
                    for r in self.history]

    def busy(self):
        return any(x["state"] in LIVE for x in self.list())

    def save(self):
        self.history = [r for i,r in enumerate(self.history) if i < 100 or r["state"] in LIVE]
        save(self.file, self.history)

    def submit(self, title, func, uid="", cleanup=None, request=None, origin=None, completed=None,
               *, live_only=False):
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
                    "episode": uid, "created": now()}
            if request is not None:
                task["request"] = request
            if origin is not None:
                require(isinstance(origin,str) and re.fullmatch("[a-f0-9]{64}",origin), "来源标识格式不符")
                task["origin"] = origin
            previous = self.history
            self.history = [task, *previous]
            try:
                self.save()
            except Exception:
                # A failed enqueue (e.g. full disk after a long recording)
                # must not leave an unserviceable job blocking shutdown.
                self.history = previous
                raise
            self.queue.put((task, func, cleanup, completed))
            return {"task": task["id"]}

    def cancel(self, task):
        with self.mutex:
            job = next((j for j in self.history if j["id"] == task), None)
            require(job and job["state"] in ("queued", "running"), "任务已结束或正在停止")
            job.update(state="stopping",message="在当前步骤结束后停止")
            self.save()
            return {"stopping": True}

    def work(self):
        while True:
            task, action, cleanup, completed = self.queue.get()
            try:
                self.perform(task, action, completed)
            finally:
                if cleanup:
                    try:
                        cleanup()
                    except OSError:
                        pass
                self.queue.task_done()
                del task, action, cleanup, completed

    def perform(self, task, action, completed=None):
        def update(note, uid=None):
            with self.mutex:
                if uid:
                    task["episode"] = uid
                if task["state"] == "stopping":
                    raise Cancelled("已停止，完成的材料和分片可继续使用")
                task.update(state="running", message=note)
                if uid:
                    self.save()
        update.meter = lambda *args: Meter(self, task, *args)
        token = core.progress.set(update)
        try:
            update("正在准备")
            result = action(update)
            final = ("done", result or "已完成")
        except Cancelled as exc:
            final = ("cancelled", str(exc))
        except Problem as exc:
            final = ("failed", str(exc))
        except OSError as exc:
            final = ("failed", f"无法读写本机文件，请检查权限和空间（{exc.errno}）")
        except Exception:
            final = ("failed", "未能完成，请检查组件、输入格式和设置。已保留完成的步骤")
        finally:
            core.progress.reset(token)
        with self.mutex:
            task.update(state=final[0], message=final[1], ended=now())
            # A full disk must not strand the rest of the queue. Persist the
            # recording receipt independently of the bounded task history.
            if completed:
                try:
                    completed(task)
                except (OSError, ValueError):
                    task["message"] += " · 独立回执未保存，请核对资料库"
            try:
                self.save()
            except (OSError, ValueError):
                task["message"] += " · 任务记录保存失败，请核对磁盘与结果"
