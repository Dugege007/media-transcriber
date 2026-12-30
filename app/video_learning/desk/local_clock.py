"""Ephemeral clock observations. Never drive recording, edits or transport from OCR."""
import threading
import time

from ..core import Problem, require
from . import player, programme


class Readings:
    def __init__(self, layout, duration):
        require(layout in ("total", "remaining"), "请选择右侧时钟的含义")
        self.layout = layout
        self.duration = duration
        self.previous = self.at = self.negative = None
        self.count = 0

    def sample(self, left, right, now):
        pos, negative = programme.clock_digits(left)
        value, countdown = programme.clock_digits(right)
        require(not negative and (self.layout == "remaining" or not countdown), "时钟方向不符")
        duration = value + pos if self.layout == "remaining" else value
        programme.anchor(pos, None, duration)
        if self.duration is None:
            self.duration = duration
        tolerance = 1000 if self.layout == "remaining" else 0
        require(abs(duration - self.duration) <= tolerance and pos <= self.duration, "节目总长不一致")
        if self.at is not None:
            interval = now - self.at
            require(self.negative == countdown and 0 < interval <= 3 and
                    0 <= pos-self.previous <= 8000*interval + 1000, "进度中断或回跳")
        self.negative, self.previous, self.at = countdown, pos, now
        self.count += 1
        if self.count < 3:
            return None
        return programme.reading(pos, self.duration, source="ocr", state="unknown",
                                 updated=round(time.time()*1000))


class Reader:
    """One dedicated helper per consent. Its GUI holds the only copy of the selection."""

    def __init__(self, target, layout, duration):
        self.source = player.Player(target)
        self.readings = Readings(layout, duration)
        self.cancel = threading.Event()

    def start(self, signal, notify):
        self.thread = threading.Thread(target=self._work, args=(signal, notify),
                                       daemon=True, name="local-clock")
        self.thread.start()

    def _work(self, signal, notify):
        def cancelled():
            return signal.is_set() or self.cancel.is_set()

        def publish(state, clock=None):
            if not cancelled():
                notify("visual", (self, state, clock))

        try:
            if cancelled():
                return
            selected = self.source.exchange("select", cancelled=cancelled)
            if selected.get("selected") is not True:
                publish(selected.get("error", "unavailable"))
                return
            publish("reading")
            while not cancelled():
                started = time.monotonic()
                row = self.source.exchange("clock", cancelled=cancelled)
                if row.get("error"):
                    publish(row["error"])
                    return
                clock = self.readings.sample(row["left"], row["right"], time.monotonic())
                if clock:
                    publish("ready", clock)
                self.cancel.wait(max(.1, started + 1 - time.monotonic()))
        except Problem:
            publish("conflict")
        except Exception:
            publish("unavailable")
        finally:
            self.source.close()
