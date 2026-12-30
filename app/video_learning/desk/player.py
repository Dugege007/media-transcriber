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

from ..core import require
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

    def exchange(self, action="read", *, cancelled=None, **fields):
        if self.closed:
            return {"error": "expired"}
        try:
            if cancelled and cancelled():
                return {"error": "cancelled"}
            if self.proc is None:
                self._start()
            msg = dict(action=action, pid=self.pid, birth=self.birth, **fields)
            self.proc.stdin.write(json.dumps(msg, allow_nan=False).encode("ascii") + b"\n")
            self.proc.stdin.flush()
            end = time.monotonic() + (55 if action == "select" else 4)
            while True:
                if cancelled and cancelled():
                    self.close()
                    return {"error": "cancelled"}
                try:
                    line = self.replies.get(timeout=.1 if cancelled else 4)
                    break
                except queue.Empty:
                    if time.monotonic() >= end:
                        raise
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


class Timeline:
    """Detect actual observations, not interpolation ticks, before permitting transitions."""

    def __init__(self):
        self.last = None
        self.end_count = 0
        self.moved = None

    def observe(self, clock, now):
        old = self.last
        state, pos, total = clock["state"], clock["position"], clock["duration"]
        if old and old["duration"] != total:
            return "changed"
        if not old or pos != old["position"] or state != old["state"]:
            self.moved = now
        stalled = state == "playing" and now - self.moved > 3
        if (clock["stale"] or stalled or pos is None or clock["updated"] is None
                or state not in ("playing", "paused", "stopped")
                or (old and clock["updated"] < old["updated"])):
            self.end_count = 0
            return "stale"
        self.last = clock
        if state == "stopped":
            if total and 0 <= total - pos <= 2000 and self.end_count >= 2 and old and (
                    old["state"] == "playing" and pos >= old["position"] and
                    clock["updated"] >= old["updated"]):
                return "ended"
            self.end_count = 0
            return "stopped"
        if state == "paused":
            self.end_count = 0
            return "pause" if not old or old["state"] != state else "hold"
        if not old or old["state"] != state:
            self.end_count = 0
            return "initial" if not old else "resume"
        if old["rate"] != clock["rate"]:
            self.end_count = 0
            return "rate"
        if pos != old["position"]:
            expected = (clock["updated"] - old["updated"]) * (clock["rate"] or 0)
            if (pos < old["position"] or clock["updated"] <= old["updated"]
                    or abs(pos - old["position"] - expected) > 2000):
                self.end_count = 0
                return "jump"
            near = total and 0 <= total - pos <= 2000 and clock["rate"]
            self.end_count = self.end_count + 1 if near else 0
        return "playing"


class Watch:
    """A single confirmed binding. Device readiness precedes the first transport action."""

    def __init__(self, source, initial, *, follow=False, finish=False, rewind=None):
        self.source = source
        self.initial = initial
        self.follow, self.finish, self.rewind = follow, finish, rewind
        self.cancel = threading.Event()
        self.thread = None
        self.timeline = Timeline()
        self.used = False

    def _locate(self, signal, notify):
        if self.used or signal.is_set() or self.cancel.is_set():
            return False
        self.used = True
        row = self.source.observe()
        c = row["clock"]
        if (signal.is_set() or self.cancel.is_set() or row.get("error") or c["stale"] or
                c["state"] != "paused" or not row["controls"]["seek"] or not row["controls"]["play"]
                or not row["minimum"] <= self.rewind <= row["maximum"] or not c["duration"]
                or self.rewind >= c["duration"]):
            return False
        if self.source.exchange("seek", position=self.rewind).get("accepted") is not True:
            return False
        # A successful request does not prove that the player moved.
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline and not self.cancel.wait(.12) and not signal.is_set():
            row = self.source.observe()
            c = row["clock"]
            if row.get("error") or c["state"] != "paused":
                return False
            if (not c["stale"] and c["position"] is not None and
                    abs(c["position"] - self.rewind) <= 500 and row["controls"]["play"]):
                # Enqueue the boundary before the first word can be emitted.
                notify("located", c)
                if signal.is_set() or self.cancel.is_set():
                    return False
                if self.source.exchange("play").get("accepted") is not True:
                    return False
                # Do not retry a button press that may have succeeded.
                for _ in range(8):
                    if self.cancel.wait(.12) or signal.is_set():
                        return False
                    after = self.source.observe()
                    if after.get("error"):
                        return False
                    current = after["clock"]
                    if current["state"] == "playing":
                        return (not current["stale"] and current["position"] is not None and
                                abs(current["position"] - self.rewind) <= 2000)
                return False
        return False

    def _watch(self, signal, notify):
        try:
            if self.rewind is not None and not self._locate(signal, notify):
                if not signal.is_set() and not self.cancel.is_set():
                    notify("link_failed")
                return
            while not self.cancel.is_set() and not signal.is_set():
                row = self.source.observe()
                if self.cancel.is_set() or signal.is_set():
                    return
                if row.get("error"):
                    notify("lost", row["error"])
                    return
                event = self.timeline.observe(row["clock"], time.monotonic())
                notify("observe", (event, row))
                if event == "changed" or self.cancel.wait(.65):
                    return
        except Exception:
            notify("lost", "unavailable")
        finally:
            self.source.close()

    def start(self, signal, notify):
        self.thread = threading.Thread(target=self._watch, args=(signal, notify),
                                       daemon=True, name="programme-monitor")
        self.thread.start()

    def close(self):
        self.cancel.set()
        if self.thread:
            self.thread.join(timeout=5)
        else:
            self.source.close()
