"""One bounded producer, one writer. No file I/O or player calls in the audio callback."""
from collections import deque
import queue
import threading
import time

from ..core import Problem, require
from . import local_clock, programme, wasapi
from .record_store import FRAME, RATE, Pieces, stamp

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
        self.tracking = player is not None
        self.waiting = bool(player and player.rewind is not None)
        self.following = False
        self.observation = player.initial["clock"] if player else None
        self.last_observed = None
        self.reader = self.visual = self.visual_time = None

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
        if self.tracking and self.observation:
            clock = self.observation
            stale = self.last_observed is None or now - self.last_observed > 3 or clock["stale"]
            if self.paused or stale:
                clock = dict(clock, eta=None, finish=None, stale=stale)
        visual = self.visual
        if visual and visual["clock"] and now-self.visual_time > 3:
            visual = dict(state="reading", clock=None)
        return dict(elapsed=elapsed, saved=saved / RATE, clock=clock, point=point, visual=visual,
                    tracking=self.tracking, following=self.following, locating=self.waiting,
                    generation=self.generation, hardRemaining=max(0, HARD_LIMIT - (now - self.started))
                    if self.started is not None else HARD_LIMIT)

    def command(self, op, generation, request, position=None, rate=None, duration=None,
                layout=None, confirmed=False):
        require(op in ("pause", "resume", "calibrate", "detach", "readClock", "stopClock"), "录音操作无效")
        values = programme.anchor(position, rate, duration if duration is not None else self.doc["duration"])
        require(self.doc["duration"] in (None, values["duration"]), "节目总长变化，请先停止并确认是否换集")
        require(type(generation) is int, "请刷新录音状态")
        reply = queue.Queue(maxsize=1)
        require(not self.signal.is_set(), "录音已经停止，请刷新")
        if op == "readClock":
            require(confirmed is True and layout in ("total", "remaining"), "请确认识别范围和右侧时钟的含义")
            values["layout"] = layout
        if (self.reader and self.generation == generation and request not in self.recent and
                op in ("pause", "calibrate", "stopClock")):
            self.reader.cancel.set()
        if (self.started is not None and self.player and self.tracking and
                self.generation == generation and request not in self.recent):
            # Cancel in-flight transport permission before the disk worker sees
            # the user's command. A late seek reply must never start playback.
            if op == "detach" or (op in ("pause", "resume", "calibrate") and (op == "resume") == self.paused):
                self.player.cancel.set()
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
        self.pieces.begin(values["position"], values["rate"], reason=reason, uncertain=uncertain,
                          source="system" if self.tracking else "manual")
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
            if op in ("readClock", "stopClock"):
                require(not self.tracking and not self.paused, "请在手动录音期间单独开启识别")
                if op == "readClock":
                    require(self.reader is None, "本次识别已开启")
                    reader = local_clock.Reader(self.session["target"], values["layout"], self.doc["duration"])
                    reader.start(self.signal, self._put)
                    self.reader = reader
                    self.visual = dict(state="selecting", clock=None)
                else:
                    require(self.reader is not None, "识别已关闭")
                    self._end_visual()
                with self.owner.lock:
                    self.generation += 1
                    self.recent.append(request)
                return
            require(op == "detach" and self.tracking or
                    op != "detach" and (op == "resume") == self.paused, "暂停状态已变化，请刷新")
            total = values["duration"] if values["duration"] is not None else self.doc["duration"]
            programme.anchor(values["position"], values["rate"], total)
            require(self.doc["duration"] in (None, total), "节目总长变化，请先停止并确认是否换集")
            writing = True
            self._end_visual()
            if self.tracking:
                self.player.cancel.set()
                self.tracking = self.waiting = self.following = False
            self.pieces.seal()
            if op == "detach":
                reason = "已解除播放器联动"
                self.warning = "已切回手动模式，请核对节目位置"
                if not self.paused:
                    self._begin(dict(position=None, rate=None), reason, uncertain=True)
            elif op == "pause":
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
        except (Problem, OSError, RuntimeError) as exc:
            reply.put(str(exc) if isinstance(exc, Problem) else "无法保存，请核对磁盘空间")
            if writing:
                raise
            return
        finally:
            if request in self.recent:
                reply.put("")

    def _end_visual(self):
        if self.reader:
            self.reader.cancel.set()
            self.reader = None
        self.visual = None

    def _visual(self, payload, now):
        reader, state, clock = payload
        if reader is not self.reader or reader.cancel.is_set() or self.signal.is_set():
            return
        if state == "ready":
            run = self.pieces.run
            if run and not run["uncertain"] and self.has_sound:
                pos = programme.at_frame(run, self.packet_count)
                if pos is not None and abs(pos-clock["position"]) > 2000:
                    state = "conflict"
        with self.owner.lock:
            if state in ("reading", "ready"):
                self.visual_time = now
                self.visual = dict(state=state, clock=clock)
            else:
                self._end_visual()
                reason = {"window":"窗口切换、移动或遮挡", "digits":"未读到两个完整时间",
                          "cancelled":"未完成框选", "conflict":"进度回跳或读数不一致",
                          "timeout":"读取超时"}.get(state, "识别组件或窗口绘制不可用")
                self.generation += 1
                self.owner.info.update(message=reason + "，已关闭局部识别。录音继续，可手动校准")

    def _data(self, data, now):
        if self.paused or self.waiting or not data or self.started is None:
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
            if self.player and self.player.rewind is not None and now - self.started > 4:
                with self.owner.lock:
                    self.owner.info["message"] = "重播后仍未收到声音，请核对首词，必要时重新补录"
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

    def _observe(self, op, payload, now):
        if not self.tracking or self.signal.is_set() or self.player.cancel.is_set():
            return
        if op == "located":
            self._begin(payload, "已核对回退位置")
            self.waiting = False
            self.observation = payload
            return
        if op in ("lost", "link_failed"):
            self.waiting = self.tracking = False
            if op == "lost" and payload in ("changed", "expired", "missing", "ambiguous"):
                self._identity_lost()
                return
            self.following = False
            self._break("联动不可用，已停止自动操作，请检查实际位置并手动播放")
            return
        event, row = payload
        c = row["clock"]
        if event == "changed":
            self._identity_lost()
            return
        old = self.observation
        self.last_observed = now
        self.observation = c
        if event == "stale":
            self.observation = dict(c, stale=True, eta=None, finish=None)
            if not self.paused and not self.pieces.run["uncertain"]:
                self._break("系统进度不再可靠，已保留最后保存点")
            return
        if self.pieces.run and event not in ("jump", "rate", "resume", "stopped") and not self.paused:
            # The sampled value is evidence, never a replacement for the PCM frame count.
            self.pieces.run["observed"] = dict(position=c["position"], frame=self.packet_count,
                                              updated=c["updated"], state=c["state"],
                                              sampled=round(time.time() * 1000))
        if event == "ended" and self.player.finish and not self.paused:
            self.ending = "播放器报告节目结束，仍需核对覆盖"
            self.signal.set()
            return
        if event in ("pause", "stopped", "ended") and not self.paused:
            if self.player.follow and event == "pause":
                self.pieces.seal()
                self.accumulated = self.elapsed(now)
                self.active = None
                self.paused = self.following = True
                self._event("跟随播放器暂停")
                with self.owner.lock:
                    self.generation += 1
                    self.owner.info.update(state="paused", level=0, message="已跟随暂停，等待同一节目继续播放")
            elif not self.pieces.run["uncertain"]:
                self._break("播放器已停顿，实录仍在计时")
        elif event == "resume" and self.following:
            self.active = now
            self.paused = self.following = False
            self._begin(c, "跟随播放器恢复")
            self._event("跟随播放器恢复，请核对恢复处首音")
            with self.owner.lock:
                self.generation += 1
                self.owner.info.update(state="recording", message="已恢复，建议回听断点附近的首词")
        elif not self.paused and (event in ("jump", "rate", "resume") or
                                  event == "playing" and old and old["stale"]):
            reason = {"jump": "播放器位置跳变", "rate": "播放倍速已改变",
                      "resume": "播放器继续播放"}.get(event, "重新取得节目进度")
            if event in ("jump", "rate") and self.pieces.run["parts"]:
                self.pieces.run["uncertain"] = True
            self._begin(c, reason)
            self._event(reason)
            with self.owner.lock:
                self.owner.info.update(message=reason + "，请在录后核对接缝")

    def _identity_lost(self):
        if self.pieces.run:
            self.pieces.run["uncertain"] = True
        self.error = "节目变化或会话丢失，已保护封存，尾段需回听"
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
                if self.player and not self.signal.is_set():
                    self.player.start(self.signal, self._put)
            elif op in ("observe", "lost", "located", "link_failed"):
                self._observe(op, payload, now)
            elif op == "visual":
                self._visual(payload, now)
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
            if self.error and self.pieces.run and self.pieces.run["parts"] and self.tracking:
                self.pieces.run["uncertain"] = True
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
            self._end_visual()
            self.pieces.close()
            if self.player:
                self.player.close()
            self.finished = True
