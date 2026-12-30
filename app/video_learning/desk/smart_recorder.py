"""One bounded producer, one writer. No file I/O or player calls in the audio callback."""
from collections import deque
import queue
import threading
import time

from ..core import Problem, require
from . import programme, wasapi
from .record_store import FRAME, RATE, Pieces, key, stamp

HARD_LIMIT = 18000
STALL = .35


class Capture:
    def __init__(self, owner, store, doc, session, start, player=None):
        self.owner, self.store, self.doc = owner, store, doc
        self.session, self.start_point, self.player = session, start, player
        self.pieces = Pieces(store, doc, session)
        self.signal = owner.signal
        self.inbox = queue.Queue(maxsize=400)
        self.started = self.active = self.last_packet = None
        self.accumulated = 0.
        self.limit = session["limit"] or HARD_LIMIT
        self.recent = deque(maxlen=100)
        self.paused = self.overflow = self.finished = False
        self.error = self.warning = ""
        self.ending = "手动停止"
        self.generation = 0
        self.packet_count = 0
        self.has_sound = False

    def elapsed(self, now):
        return self.accumulated + (max(0, now - self.active) if self.active is not None else 0)

    def status(self, now):
        run = self.pieces.run
        elapsed = min(self.elapsed(now), self.limit)
        saved = self.session["frames"]
        point = programme.at_frame(run, run["frames"]) if run and run["frames"] else None
        # File samples, not wall time, advance an estimated programme position.
        pos = programme.at_frame(run, self.packet_count) if run else self.start_point["position"]
        clock = programme.reading(pos, self.doc["duration"], run["rate"] if run else None,
                                  updated=run["updated"] if run else None,
                                  state="paused" if self.paused else "playing" if self.has_sound else "waiting",
                                  stale=self.last_packet is None or now - self.last_packet > 2)
        return dict(elapsed=elapsed, saved=saved / RATE, clock=clock, point=point,
                    generation=self.generation, hardRemaining=max(0, HARD_LIMIT - (now - self.started))
                    if self.started is not None else HARD_LIMIT)

    def command(self, op, generation, request, position=None, rate=None, duration=None):
        require(op in ("pause", "resume", "calibrate"), "录音操作无效")
        values = programme.anchor(position, rate, duration)
        require(type(generation) is int, "请刷新录音状态")
        reply = queue.Queue(maxsize=1)
        require(not self.signal.is_set(), "录音已经停止，请刷新")
        self._put("command", (op, generation, request, values, reply))
        try:
            error = reply.get(timeout=6)
        except queue.Empty:
            raise Problem("请等待保存并刷新录音状态，勿重复提交") from None
        require(not error, error)

    def _put(self, op, payload=None):
        if self.signal.is_set() and op not in ("end", "error"):
            return
        try:
            self.inbox.put_nowait((op, time.monotonic(), payload))
        except queue.Full:
            self.overflow = True
            self.signal.set()

    def _capture(self, target):
        try:
            wasapi.capture(target, self.signal, lambda pcm: self._put("data", pcm),
                           on_start=lambda: self._put("start"), on_gap=lambda: self._put("gap"))
            if not self.signal.is_set():
                self._put("error", "播放进程已结束，录音提前停止")
        except Problem as exc:
            self._put("error", str(exc))
        except Exception:
            self._put("error", "采集设备不可用，已中断录音")
        finally:
            self._put("end")

    def _event(self, reason):
        self.session["events"].append(dict(reason=reason, frame=self.session["frames"], time=stamp()))
        self.store.commit(self.doc)

    def _begin(self, values, reason="", uncertain=False):
        self.pieces.begin(values["position"], values["rate"], reason=reason, uncertain=uncertain)
        self.packet_count = 0
        self.last_packet = None
        self.has_sound = False

    def _break(self, reason):
        self.pieces.seal()
        self._event(reason)
        self.warning = reason + "，请回听断点并校准新片段"
        self._begin(dict(position=None, rate=None), reason, uncertain=True)
        with self.owner.lock:
            self.owner.info.update(message=self.warning)

    def _control(self, now, params):
        op, generation, request, values, reply = params
        writing = False
        try:
            if request in self.recent:
                return
            require(self.started is not None and generation == self.generation and not self.signal.is_set(),
                    "录音状态已变化，请刷新")
            require((op == "resume") == self.paused, "暂停状态已变化，请刷新")
            total = values["duration"] if values["duration"] is not None else self.doc["duration"]
            programme.anchor(values["position"], values["rate"], total)
            require(self.doc["duration"] in (None, total), "节目总长变化，请先停止并确认是否换集")
            writing = True
            self.pieces.seal()
            if op == "pause":
                self.accumulated = self.elapsed(now)
                self.active = None
                self.paused = True
                self.warning = "已暂停写入。如播放器仍在前进，请从保存点回退或填写恢复位置"
                reason = "手动暂停"
            else:
                self.doc["duration"] = total
                reason = "恢复录音" if self.paused else "重新校准"
                if self.paused:
                    self.active = now
                self.paused = False
                self._begin(values, reason)
                self.warning = "" if values["position"] is not None else "节目位置待核，录音将保留"
            self._event(reason)
            with self.owner.lock:
                self.generation += 1
                self.recent.append(request)
                if not self.signal.is_set():
                    self.owner.info.update(state="paused" if self.paused else "recording",
                                           level=0, message=self.warning)
        except (Problem, OSError) as exc:
            reply.put(str(exc) if isinstance(exc, Problem) else "无法保存，请核对磁盘空间")
            if writing:
                raise
            return
        finally:
            if request in self.recent:
                reply.put("")

    def _data(self, data, now):
        if self.paused or not data or self.started is None:
            return
        require(len(data) % FRAME == 0, "音频包不完整")
        if self.last_packet is not None and now - self.last_packet - len(data) / (FRAME * RATE) > STALL:
            self._break("设备长时间未返回声音包")
        samples = memoryview(data).cast("h")
        peak = max(max(samples), -min(samples)) / 32768
        with self.owner.lock:
            if peak >= self.owner.info["level"] or now - self.owner.last_peak >= .15:
                self.owner.last_peak = now
                self.owner.info["level"] = peak
            if peak > 5 / 32768:
                self.owner.info["heard"] = self.has_sound = True
        if not self.has_sound and not self.pieces.run["uncertain"]:
            return
        self.last_packet = now
        available = self.limit * RATE - self.session["frames"] - (
            self.pieces.count - self.pieces.entry["frames"] if self.pieces.file else 0)
        block = data[:max(0, available) * FRAME]
        self.pieces.write(block)
        self.packet_count += len(block) // FRAME
        if available <= len(data) // FRAME:
            self.ending = "定时停止"
            self.signal.set()

    def _expired(self, now):
        if self.started is None:
            return False
        if now - self.started >= HARD_LIMIT:
            self.ending = "已到 5 小时硬截止"
            return True
        if self.elapsed(now) >= self.limit:
            self.ending = "定时停止"
            return True
        return False

    def consume(self):
        while True:
            try:
                op, now, payload = self.inbox.get(timeout=.1)
            except queue.Empty:
                if self.signal.is_set() or self._expired(time.monotonic()):
                    break
                continue
            if op == "error":
                self.error = payload
                break
            if op == "end":
                break
            if self._expired(now) and op != "data":
                break
            if op == "start":
                self.started = self.active = now
                self._begin(self.start_point)
                with self.owner.lock:
                    if not self.signal.is_set():
                        self.owner.started = self.owner.last_peak = now
                        self.owner.info["state"] = "recording"
            elif op == "gap" and not self.paused:
                self._break("Windows 报告音频中断")
            elif op == "command":
                self._control(now, payload)
            elif op == "data":
                self._data(payload, now)
            if self._expired(now):
                break

    def run(self, target):
        thread = threading.Thread(target=self._capture, args=(target,), daemon=True, name="smart-loopback")
        try:
            thread.start()
            try:
                self.consume()
            finally:
                self.signal.set()
                self.accumulated = self.elapsed(time.monotonic())
                self.active = None
                thread.join(timeout=2)
                with self.owner.lock:
                    self.owner.info["state"] = "stopping"
            if self.overflow:
                self.error = "写盘积压，停止录音并保留已写入部分"
            self.pieces.seal()
            if not self.owner.info["heard"]:
                self.error = self.error or "未检测到声音，请核对播放应用"
            reason = self.error or self.ending
            self.session.update(reason=reason, ended=stamp(), elapsed=min(self.elapsed(time.monotonic()), self.limit))
            self.doc.update(state="interrupted" if self.error else "saved", reason=reason)
            self.store.commit(self.doc)
        except (Problem, OSError) as exc:
            self.error = str(exc) if isinstance(exc, Problem) else "录音写入失败，请检查空间与权限"
        except Exception:
            self.error = "录音意外中断，请核对最后保存点"
        finally:
            self.signal.set()
            self.pieces.close()
            if self.player:
                self.player.close()
            self.finished = True
