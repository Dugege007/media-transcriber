"""Opt-in local Windows media observation. A binding never follows the active player."""
from contextlib import suppress
import json
import os
from pathlib import Path
import queue
import re
import subprocess
import sys
import threading
import time

from ..core import Problem, require
from . import programme

ISSUES = {
    "expired": "播放进程已变化，请刷新并重新选择",
    "ambiguous": "同一应用有多个节目会话，请手动校准",
    "missing": "没有匹配的系统媒体会话，可手动校准",
    "unavailable": "系统媒体接口不可用，可手动校准",
    "changed": "节目身份已变化或无法确认，请重新核对",
    "denied": "播放器未允许此操作，请手动定位",
    "timeout": "等待播放器超时，请检查实际位置并手动校准",
}


def helper():
    here = Path(__file__).resolve()
    packaged = here.with_suffix(".exe")
    if packaged.is_file():
        return packaged
    # Source checkouts build the optional helper explicitly. Never search PATH or the library.
    base = here.parents[3]
    if (base / "tools/player.cs").is_file():
        return base / "build/player.exe"
    return packaged


def probe_error(code):
    return dict(error=code, message=ISSUES.get(code, ISSUES["unavailable"]),
                clock=programme.reading(source="system", state="unknown", stale=True),
                controls=dict(read=False, seek=False, play=False, pause=False))


class Player:
    """One pipe, one target, one RCW in the helper. Close on any uncertainty."""

    def __init__(self, target):
        require(isinstance(target, str) and re.fullmatch(r"[1-9][0-9]{0,9}:[0-9]{1,20}", target),
                "请刷新播放应用")
        self.pid, self.birth = map(int, target.split(":"))
        require(self.pid != os.getpid() and self.pid < 2**31, "请选择外部播放应用")
        self.proc = None
        self.replies = queue.Queue()
        self.closed = False

    def _start(self):
        exe = helper()
        if sys.platform != "win32" or not exe.is_file() or exe.is_symlink():
            raise OSError()
        proc = self.proc = subprocess.Popen(
            [str(exe)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW, cwd=exe.parent)

        def reader():
            try:
                for line in proc.stdout:
                    self.replies.put(line)
            except (ValueError, OSError):
                pass
            finally:
                self.replies.put(None)
                proc.stdout.close()

        threading.Thread(target=reader, name="player-reader", daemon=True).start()

    def exchange(self, action="read", **fields):
        if self.closed:
            return {"error": "expired"}
        try:
            if self.proc is None:
                self._start()
            msg = dict(action=action, pid=self.pid, birth=self.birth, **fields)
            self.proc.stdin.write(json.dumps(msg, allow_nan=False).encode("ascii") + b"\n")
            self.proc.stdin.flush()
            line = self.replies.get(timeout=4)
            result = json.loads(line or b"{}")
            if result and not result.get("error"):
                return result
            issue = result.get("error", "unavailable")
        except queue.Empty:
            issue = "timeout"
        except (OSError, ValueError, TypeError, AttributeError, RuntimeError):
            issue = "unavailable"
        self.close()
        return {"error": issue}

    def observe(self):
        row = self.exchange()
        if row.get("error"):
            return probe_error(row["error"])
        clock = programme.timeline(row, round(time.time() * 1000))
        controls = {k: row[k] is True for k in ("seek", "play", "pause")}
        controls["read"] = clock["position"] is not None
        return dict(title=row["title"], clock=clock, controls=controls,
                    minimum=max(0, row["min"] - row["start"]), maximum=row["max"] - row["start"])

    def close(self):
        self.closed = True
        if self.proc:
            with suppress(OSError, ValueError):
                self.proc.stdin.close()
            try:
                self.proc.wait(timeout=.5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=2)
