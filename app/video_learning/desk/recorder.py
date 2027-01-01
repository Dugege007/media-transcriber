"""Local UI only. Capture one process tree and hand the finished WAV to the normal worker."""
from contextlib import ExitStack
from datetime import datetime
from pathlib import Path
import re
import secrets
import shutil
import threading
import time
import wave

from ..core import Problem, child, require
from . import player, programme, record_delivery, record_edit, record_store, smart_recorder, wasapi
from .catalog import series_of
from .service import validate


# Stereo 48 kHz / 16 bit for five hours stays below the RIFF size limit.
MAX_SECONDS = 5 * 3600
FRAME = wasapi.CHANNELS * 2
RATE = wasapi.RATE
LIVE = ("starting", "recording", "paused", "stopping")


def _check_space(root):
    require(shutil.disk_usage(root).free > 64 * 1024**2, "资料库所在磁盘剩余空间不足，录音已停止")


def _options(app, values):
    require(isinstance(values, dict) and set(values) <= {"mode", "series", "lang", "model"},
            "请核对录后处理选项")
    mode = values.get("mode")
    require(mode in ("save", "only", "local", "notes"), "请选择录后处理方式")
    if mode == "save":
        return None
    group = values.get("series", "")
    require(isinstance(group, str), "请选择已有系列")
    opts = dict(series=series_of(app.catalog.load(), group), lang=values.get("lang", "auto"),
                mode="only" if mode == "only" else "local")
    validate(opts)
    settings = app.components.inspect()
    require(settings["ready"]["ffmpeg"], "请先安装 FFmpeg，或选择仅保存 WAV")
    if mode != "only":
        model = values.get("model") or settings["model"]
        require(settings["local"] and isinstance(model, str) and model in settings["models"],
                "请先配置本地转写模型，或选择仅保存 WAV")
        opts["model"] = model
    return opts


def _enqueue(app, path, opts, notes):
    return app.tasks.submit(path.name, record_delivery.worker(app, path, opts, notes))["task"]


class Recorder:
    def __init__(self, app):
        self.app = app
        self.lock = threading.RLock()
        self.info = {"state": "idle"}
        self.offered = {}
        self.pending_player = None
        self.smart = None
        self.editing = {}
        self.delivery_lock = threading.Lock()

    @property
    def store(self):
        return record_store.Store(self.app.home)

    def history(self):
        return self.store.history()

    def originals(self):
        with self.lock:
            require(not self.busy(), "请先等待录音结束")
            return [dict(id=token, label=path.stem) for token, path, _ in self.store.originals()]

    def import_original(self, original, request, position=None, rate=None, duration=None):
        with self.lock:
            require(not self.busy() and not self.editing, "请先等待录音结束")
            store = self.store
        with store.writer():
            return store.import_original(original, request, position, rate, duration)

    def detail(self, record, margin=15000):
        with self.store.writer():
            doc = self.store.recover(record)
            result = record_store.describe(doc, margin)
            result["receipts"] = record_delivery.receipts(self.app, self.store, record)
            return result

    def deliver(self, record, revision, version, options, confirmed, retry=None):
        # Two tabs may confirm the same version while the first is hashing.
        # Serialize before the nonblocking library lock so both receive one ID.
        with self.delivery_lock:
            opts = _options(self.app, options)
            return record_delivery.submit(self.app, self.store, record, revision, version,
                                          options["mode"], opts, confirmed, retry)

    def review(self, record, revision, request, op, **data):
        record_store.checked(request)
        with self.lock:
            require(not self.busy() and not self.editing, "录音正在使用，请等当前操作结束")
            stop = threading.Event()
            self.editing[request] = (record, stop)
        try:
            result = record_edit.review(self.store, record, revision, request, op, stop, **data)
            if "receipts" in result:
                result["receipts"] = record_delivery.receipts(self.app, self.store, record)
            return result
        finally:
            with self.lock:
                self.editing.pop(request, None)

    def cancel_review(self, record, request):
        with self.lock:
            task = self.editing.get(request)
            if task and task[0] == record:
                task[1].set()
                return {"stopping": True}
            return {"stopping": False}

    def control(self, id, op, generation, request, **options):
        with self.lock:
            require(self.info.get("id") == id and self.busy() and self.smart, "智能录音已变更，请刷新")
            active = self.smart
        active.command(op, generation, record_store.checked(request), **options)
        return self.status()

    def probe(self, target):
        """Only query a process offered by the local picker. No transport commands."""
        with self.lock:
            require(not self.busy() and isinstance(target, str) and target in self.offered, "请重新选择播放应用")
            self._release_probe()
        source = player.Player(target)
        try:
            result = source.observe()
            if result.get("error"):
                return result
            with self.lock:
                require(not self.busy() and target in self.offered, "请重新选择播放应用")
                self._release_probe()
                token = secrets.token_hex(12)
                timer = threading.Timer(90, self._release_probe, (token,))
                timer.daemon = True
                self.pending_player = (token, target, source, timer)
                timer.start()
                source = None
                return dict(result, binding=token)
        finally:
            if source:
                source.close()

    def _release_probe(self, token=None):
        with self.lock:
            if self.pending_player and (token is None or self.pending_player[0] == token):
                _, _, source, timer = self.pending_player
                self.pending_player = None
                timer.cancel()
                source.close()

    def sources(self):
        targets = wasapi.targets()
        with self.lock:
            self.offered = {t["id"]: t["label"] for t in targets}
        return {"targets": targets}

    def busy(self):
        with self.lock:
            return self.info["state"] in LIVE

    def playback(self, session):
        """Only the latest closed WAV is available through the private player."""
        with self.lock:
            require(not self.busy() and self.info.get("id") == session and self.info.get("path"),
                    "录音不可用")
            path = child(self.app.home, "录音", Path(self.info["path"]).name)
            require(path.is_file() and path.stat().st_ino == self.file_id, "录音文件已变更")
            return path

    def status(self):
        with self.lock:
            view = self.info.copy()
            if view["state"] in LIVE and self.started is not None:
                now = time.monotonic()
                if self.smart:
                    view.update(self.smart.status(now))
                else:
                    view["elapsed"] = min(now - self.started, self.seconds)
                if now - self.last_peak > .35:
                    view["level"] = 0
            return view

    def start(self, target, options, limit=0, title="", smart=None):
        require(type(limit) is int and 0 <= limit <= MAX_SECONDS, "定时范围为 1 秒到 5 小时，0 表示手动停止")
        require(isinstance(title, str) and len(title) <= 50 and
                not re.search(r'[\\/:*?"<>|\x00-\x1f\ud800-\udfff]', title), "请使用不含文件保留字符的标题，最多 50 字")
        with self.lock:
            require(not self.busy() and not self.editing, "已有录音正在进行或正在核对版本")
            require(isinstance(target, str) and target in self.offered, "请刷新并选择播放应用")
            opts = _options(self.app, options)
            folder = child(self.app.home, "录音")
            folder.mkdir(parents=True, exist_ok=True)
            _check_space(folder)
            if smart is not None:
                return self._start_smart(target, options, limit, title.strip(), smart)
            self._release_probe()
            self.smart = None
            session = secrets.token_hex(12)
            name = f"{datetime.now():%Y%m%d-%H%M%S} {title.strip() or '系统内录'}-{session[:6]}.wav"
            path = child(folder, name)
            self.signal = threading.Event()
            self.seconds = limit or MAX_SECONDS
            self.started = None
            self.info = dict(state="starting", id=session, label=self.offered[target],
                             elapsed=0, limit=limit, level=0, heard=False, path="", message="", task="")
            worker = threading.Thread(target=self._record, name="application-audio", daemon=True,
                                      args=(target, path, opts, options["mode"] == "notes"))
            try:
                worker.start()
            except RuntimeError:
                self.info = {"state": "idle"}
                raise Problem("无法启动录音线程") from None
            return self.status()

    def _start_smart(self, target, options, limit, title, values):
        require(isinstance(values, dict) and set(values) <= {
            "position", "rate", "duration", "record", "revision", "confirmed", "request",
            "binding", "follow", "finish", "replay"},
            "请核对智能录音参数")
        point = programme.anchor(values.get("position"), values.get("rate"), values.get("duration"))
        request = record_store.checked(values.get("request"))
        store = self.store
        held = ExitStack()
        held.enter_context(store.writer())
        monitor = None
        try:
            require(all(type(values.get(k, False)) is bool for k in ("follow", "finish", "replay")),
                    "请核对联动选项")
            linked = any(values.get(k) for k in ("follow", "finish", "replay"))
            if values.get("binding"):
                pending = self.pending_player
                require(pending and pending[:2] == (values["binding"], target), "播放器授权已失效，请重新探测")
                _, _, source, timer = pending
                self.pending_player = None
                timer.cancel()
                monitor = player.Watch(source, None, follow=values.get("follow", False),
                                       finish=values.get("finish", False))
                row = source.observe()
                require(not row.get("error"), row.get("message") or "请重新核对播放器")
                clock = row["clock"]
                require(clock["position"] is not None and not clock["stale"], "进度已过期，请重新校准")
                monitor.initial = row
                if values.get("replay"):
                    require(values.get("record") and values.get("confirmed") is True and
                            point["position"] is not None, "仅支持已确认的补录定位")
                    monitor.rewind = point["position"]
                else:
                    point["position"] = clock["position"]
                point = programme.anchor(point["position"], clock["rate"], clock["duration"])
            else:
                require(not linked, "请先确认播放会话")
            record_store.space(self.app.home, (limit or MAX_SECONDS) * RATE * FRAME)
            if values.get("record") is not None:
                require(values.get("confirmed") is True and type(values.get("revision")) is int,
                        "请重新确认同一期节目和播放应用")
                doc = store.load(values["record"], values["revision"])
                require(doc["state"] != "recording", "请先恢复上次的录音")
                require(doc["duration"] is None or point["duration"] in (None, doc["duration"]),
                        "节目总长不同，请核对集次")
                doc["duration"] = doc["duration"] or point["duration"]
                programme.anchor(point["position"], point["rate"], doc["duration"])
            else:
                doc = store.new(title, point["duration"], options, request)
            require(not any(s["request"] == request for s in doc["sessions"]), "本次录音已受理，请刷新")
            session = dict(id=record_store.key(), request=request, target=target, limit=limit,
                           started=record_store.stamp(), frames=0, events=[], reason="")
            doc["sessions"].append(session)
            doc.update(state="recording", reason="")
            store.commit(doc)
            self._release_probe()
            self.signal = threading.Event()
            self.started = None
            self.smart = smart_recorder.Capture(self, store, doc, session, point, monitor)
            self.info = dict(state="starting", id=session["id"], label=self.offered[target], smart=True,
                             record=doc["id"], title=doc["title"], elapsed=0, limit=limit, level=0,
                             heard=False, path="", message="", task="", generation=0, saved=0)
            worker = threading.Thread(target=self._smart_worker, args=(self.smart, target, held),
                                      name="smart-recorder", daemon=True)
            worker.start()
        except Exception:
            if monitor:
                monitor.close()
            held.close()
            if self.info["state"] == "starting":
                self.info = {"state": "idle"}
            raise
        return self.status()

    def _smart_worker(self, capture, target, held):
        try:
            with held:
                capture.run(target)
        finally:
            with self.lock:
                self.info.update(capture.status(time.monotonic()))
                self.info.update(state="failed" if capture.error else "saved", level=0,
                                 message=capture.error or capture.ending + "，请回听并核对范围")

    def stop(self, id):
        with self.lock:
            require(self.info.get("id") == id and id, "录音已变更，请刷新")
            if self.busy():
                self.info["state"] = "stopping"
                self.signal.set()
            return self.status()

    def _record(self, target, path, opts, notes):
        stop = self.signal
        deadline = None

        def expire():
            # A timed wait can wake slightly early on Windows. Use the same
            # monotonic clock as the PCM timeline, and honor a manual stop.
            while not stop.is_set():
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    stop.set()
                    return
                stop.wait(remaining)

        timer = threading.Timer(self.seconds, expire)
        timer.daemon = True

        def started():
            nonlocal deadline
            with self.lock:
                if not self.signal.is_set():
                    self.started = self.last_peak = time.monotonic()
                    deadline = self.started + self.seconds
                    self.info["state"] = "recording"
                    timer.start()

        def gap():
            with self.lock:
                self.info["message"] = "检测到音频中断，正在继续录制，结束后请回听核对"

        result = dict(state="failed", message="录音未完成，请检查播放应用和本机音频设备")
        try:
            self._stream(target, path, started, gap)
            require(self.info["heard"], "未检测到声音，未保存录音。请先播放并重新选择发声的进程")
            require(not self.info["message"], "Windows 报告音频中断，可能缺音，未自动处理。请回听后手动导入")
            task = _enqueue(self.app, path, opts, notes) if opts else ""
            result = dict(state="saved", task=task, message="录音已保存" + ("，已提交处理任务" if task else ""))
        except Problem as exc:
            result["message"] = str(exc)
        except OSError:
            result["message"] = "录音或保存失败，请检查音频设备、资料库权限和磁盘空间"
        finally:
            timer.cancel()
            with self.lock:
                if result["state"] == "failed" and self.info["path"]:
                    result["message"] += "。请检查已保留的 WAV"
                self.info.update(**result, level=0)

    def _stream(self, target, path, started, gap):
        # Keep a valid on-disk header even for long recordings. Do not create
        # empty files for a refused activation or a completely silent target.
        frames = checkpoint = 0
        end = self.seconds * RATE
        writer = None
        silence = bytes(RATE * FRAME)

        def write(data):
            nonlocal frames, checkpoint
            frames += len(data) // FRAME
            if frames - checkpoint >= RATE:
                writer.writeframes(data)
                stream.flush()
                checkpoint = frames
                _check_space(path.parent)
            else:
                writer.writeframesraw(data)

        def pad(until):
            while frames < until:
                write(silence[:(until - frames) * FRAME])

        def receive(data):
            nonlocal writer, stream
            if self.signal.is_set() or not data:
                return
            require(len(data) % FRAME == 0, "录音数据不完整")
            now = time.monotonic()
            samples = memoryview(data).cast("h")
            peak = max(max(samples), -min(samples)) / 32768
            with self.lock:
                if peak >= self.info["level"] or now - self.last_peak >= .15:
                    self.info["level"] = peak
                    self.last_peak = now
            if writer is None:
                # Silent Windows streams can dither by one PCM unit.
                if peak <= 5 / 32768:
                    return
                stream = stack.enter_context(path.open("xb"))
                writer = stack.enter_context(wave.open(stream, "wb"))
                writer.setparams((wasapi.CHANNELS, 2, RATE, 0, "NONE", ""))
                with self.lock:
                    self.file_id = path.stat().st_ino
                    self.info.update(path=str(path), heard=True)
            # WASAPI can omit entire packets when the application pauses.
            before = min(end, int((now - self.started) * RATE)) - len(data) // FRAME
            if before - frames > RATE // 4:
                pad(before)
            write(data[:(end - frames) * FRAME])
            if frames >= end:
                self.signal.set()

        stream = None
        try:
            with ExitStack() as stack:
                wasapi.capture(target, self.signal, receive, on_start=started, on_gap=gap)
                require(self.signal.is_set(), "播放进程已结束，录音提前停止")
                if writer:
                    pad(min(end, round((time.monotonic() - self.started) * RATE)))
        finally:
            with self.lock:
                self.info.update(elapsed=frames / RATE, state="stopping")
