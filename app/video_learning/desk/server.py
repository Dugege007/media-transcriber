"""Loopback only. Scoped media URLs, same-origin JSON calls, and a random per-launch secret."""
import hashlib
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import tempfile
import threading
import time
from contextlib import ExitStack
from urllib.parse import unquote, urlsplit

from .. import media
from ..core import Problem, child, digest, encoded, lock, read, require, save
from . import connections, storage_dir
from .recorder import Recorder

STATIC = Path(__file__).with_name("static")
FILES = {"": "index.html", "ui.css": "ui.css", "app.js": "app.js", "logo.svg": "logo.svg",
         "learning.js":"learning.js", "learn-terms.js":"learn-terms.js",
         "learn-control.js":"learn-control.js",
         "recorder.js": "recorder.js", "recorder.css": "recorder.css",
         "smart-recording.js": "smart-recording.js",
         "record-review.js": "record-review.js",
         "icons.js": "icons.js", "library.js": "library.js", "setup.js": "setup.js",
         "ingest.js": "ingest.js", "reading.js": "reading.js", "profiles.js": "profiles.js",
         "speech.js": "speech.js", "review.js": "review.js","connections.js":"connections.js",
         "updates.js":"updates.js"}
TYPES = {".mp3":"audio/mpeg",".wav":"audio/wav",".flac":"audio/flac",".m4b":"audio/mp4",
         ".aac":"audio/aac",".m4a":"audio/mp4",".ogg":"audio/ogg",".opus":"audio/ogg",
         ".mp4":"video/mp4",".m4v":"video/mp4",".webm":"video/webm",".md":"text/plain; charset=utf-8",
         ".png":"image/png",".html":"text/html; charset=utf-8",".js":"text/javascript; charset=utf-8",
         ".css":"text/css; charset=utf-8",".svg":"image/svg+xml"}


def region(header, size):
    if not header:
        return 0, size
    m = re.fullmatch(r"bytes=(\d*)-(\d*)", header)
    require(m and (m[1] or m[2]), "无效的媒体区间")
    a = int(m[1]) if m[1] else max(0, size-int(m[2]))
    b = min(size, int(m[2])+1) if m[2] and m[1] else size
    require(0 <= a < b, "区间越界")
    return a, b


def source_name(filename):
    require(isinstance(filename,str) and 0 < len(filename) <= 170 and
            not re.search(r'[\\/:*?"<>|\x00-\x1f]', filename) and filename.strip()==filename
            and not filename.startswith(".") and not re.fullmatch(
                r"(CON|PRN|AUX|NUL|COM[0-9]|LPT[0-9])(\..*)?",filename,re.I)
            and Path(filename).suffix.lower() in media.LOCAL_SUFFIXES, "不支持的文件名或音视频格式")
    return filename


class Handler(BaseHTTPRequestHandler):
    server_version = "MediaTranscriber"
    sys_version = ""
    protocol_version = "HTTP/1.0"

    def log_message(self, format, *args):
        pass

    def setup(self):
        super().setup()
        self.connection.settimeout(75)

    def guard(self):
        origin = self.headers.get("Origin")
        if (self.headers.get("Host") != self.server.host or
                origin not in (None, "http://"+self.server.host) or
                self.headers.get("Sec-Fetch-Site") not in (None,"same-origin","none")):
            self.respond({"error": "只允许本机工作台请求"}, 403)
            return False
        return True

    def headers_for(self, status, mime, size):
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(size))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy","no-referrer")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy",
                         "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                         "connect-src 'self'; img-src 'self' blob:; media-src 'self' blob:; "
                         "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")

    def respond(self, value, code=200):
        wire = json.dumps(value,ensure_ascii=False,allow_nan=False).encode()
        self.headers_for(code,"application/json; charset=utf-8",len(wire))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(wire)

    def stream(self, target, opened=None):
        size = os.fstat(opened.fileno()).st_size if opened else target.stat().st_size
        header = self.headers.get("Range")
        try:
            left, right = region(header,size)
        except (ValueError, OverflowError):
            self.headers_for(416,"text/plain",0)
            self.send_header("Content-Range", f"bytes */{size}")
            self.end_headers()
            return
        suffix = target.suffix.lower()
        mime = TYPES.get(suffix) or mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        self.headers_for(206 if header else 200,mime,right-left)
        self.send_header("Accept-Ranges","bytes")
        if header:
            self.send_header("Content-Range", f"bytes {left}-{right-1}/{size}")
        self.end_headers()
        if self.command == "HEAD":
            return
        with ExitStack() as stack:
            f = opened or stack.enter_context(target.open("rb"))
            f.seek(left)
            while left < right:
                data = f.read(min(right-left,256*1024))
                if not data:
                    return
                self.wfile.write(data)
                left += len(data)

    def do_GET(self):
        if not self.guard():
            return
        path = urlsplit(self.path).path
        try:
            if path == "/ping":
                return self.respond({"instance": self.server.signature, "version": self.server.release,
                                     "runtime": runtime_id(self.server.platform)})
            if path.startswith("/") and path[1:] in FILES:
                return self.stream(child(STATIC,FILES[path[1:]]))
            m = re.fullmatch(r"/files/([a-f0-9]{48})/([a-f0-9]{24})/([a-z0-9-]+)",path)
            if m and secrets.compare_digest(m[1],self.server.media_key):
                self.server.touch()
                if m[3] == "recording":
                    return self.stream(self.server.recorder.playback(m[2]))
                if m[3].startswith("piece-"):
                    with self.server.recorder.store.playback(m[2], m[3][6:]) as stream:
                        return self.stream(Path(stream.name), stream)
                return self.stream(self.server.app.file(m[2],m[3]))
        except (BrokenPipeError, ConnectionError):
            return
        except (KeyError, OSError, ValueError):
            pass
        self.respond({"error":"资料不可用"},404)

    do_HEAD = do_GET

    def upload(self, size):
        opts = json.loads(unquote(self.headers["X-Options"]))
        filename = source_name(unquote(self.headers["X-Name"]))
        require(isinstance(opts,dict), "请核对选项")
        tab = opts.pop("tabRecording", False)
        require(type(tab) is bool, "请明确选择录音来源")
        if tab:
            require(filename.lower().endswith(".webm") and 0 < size <= media.TAB_LIMIT,
                    "标签录音只接受不超过 256 MiB 的 WebM")
        root = self.server.app.catalog.base
        root.mkdir(parents=True, exist_ok=True)
        require(0 < size <= 20*1024**3 and shutil.disk_usage(root).free > size*2+20_000_000,
                "空文件、单文件超过 20 GB 或剩余空间不足")
        temp = tempfile.TemporaryDirectory(dir=root,prefix="intake-")
        try:
            src = child(Path(temp.name),filename)
            with src.open("xb") as f:
                while size:
                    block = self.rfile.read(min(size,1024*1024))
                    require(block,"传输中断，原文件不受影响")
                    size -= len(block)
                    f.write(block)
            submit = self.server.app.submit_tab if tab else self.server.app.submit_source
            return submit(src,opts,temp.cleanup)
        except Exception:
            temp.cleanup()
            raise

    def do_POST(self):
        if not self.guard():
            return
        expected = ("Bearer "+self.server.token).encode()
        if not secrets.compare_digest(self.headers.get("Authorization","").encode(),expected):
            return self.respond({"error":"会话已失效，请从桌面重新打开"},403)
        try:
            with self.server.lifecycle:
                require(not self.server.stopping, "正在退出工作台")
                self.server.inflight += 1
                self.server.touch()
            try:
                self.receive()
            finally:
                with self.server.lifecycle:
                    self.server.inflight -= 1
        except Problem as e:
            self.respond({"error":str(e)},400)
        except (ConnectionError, BrokenPipeError):
            return
        except Exception:
            self.respond({"error":"操作未完成，请核对输入、文件及版本后再试"},400)

    def receive(self):
        try:
            require("Transfer-Encoding" not in self.headers and len(self.headers.get_all("Content-Length",[])) == 1,
                    "请核对请求长度")
            length = int(self.headers["Content-Length"])
            if self.path == "/upload":
                result = self.upload(length)
            else:
                require(self.path=="/api" and self.headers.get_content_type()=="application/json" and
                        0 < length <= 10_000_000, "请求格式有误或文本超过 10 MB")
                request = json.loads(self.rfile.read(length))
                op = request["action"]
                if op in ("recordSources", "recordStart", "recordStatus", "recordStop", "recordProbe",
                          "recordHistory", "recordDetail", "recordControl", "recordReview", "cancelRecordingReview",
                          "recordDeliver", "recordOriginals", "recordCopy"):
                    recorder = self.server.recorder
                    actions = {"recordSources": recorder.sources, "recordStart": recorder.start,
                               "recordStatus": recorder.status, "recordStop": recorder.stop,
                               "recordProbe": recorder.probe, "recordControl": recorder.control,
                               "recordHistory": recorder.history, "recordDetail": recorder.detail,
                               "recordReview": recorder.review, "cancelRecordingReview": recorder.cancel_review,
                               "recordDeliver": recorder.deliver, "recordOriginals": recorder.originals,
                               "recordCopy": recorder.import_original}
                    result = actions[op](**request.get("data", {}))
                elif op == "boot":
                    result = {"media":self.server.media_key, "version":self.server.release,
                              "platform":self.server.platform}
                elif op in ("connections","newConnection","getConnection","testConnection",
                            "revokeConnection","installSkill","skillPackage"):
                    app = self.server.app
                    manager = connections.Connections(app.components.state,app.home,self.server.platform)
                    actions = {"connections":manager.listing,"newConnection":manager.create,
                               "getConnection":manager.config,"testConnection":manager.check,
                               "revokeConnection":manager.revoke,"installSkill":manager.install_skill,
                               "skillPackage":manager.package}
                    result = actions[op](**request.get("data",{}))
                elif op == "exit":
                    with self.server.lifecycle:
                        require(not self.server.recorder.busy(), "请先停止内录并等待保存")
                        require(self.server.inflight == 1 and not self.server.app.tasks.busy(),
                                "请先等待当前操作完成或停止任务")
                        self.server.stopping = True
                    # A daemon request thread can otherwise die before sending its reply.
                    try:
                        self.respond({"result":{"closed":True}})
                        self.wfile.flush()
                        self.connection.shutdown(socket.SHUT_WR)
                    finally:
                        self.server.stop.set()
                    return
                else:
                    result = self.server.app.rpc(op,request.get("data",{}))
            self.respond({"result":result})
        except (KeyError, TypeError, json.JSONDecodeError):
            raise Problem("请核对请求格式及参数") from None


class LocalServer(ThreadingHTTPServer):
    allow_reuse_address = False
    daemon_threads = True

    def server_close(self):
        self.recorder._release_probe()
        super().server_close()

    def __init__(self, app, release, platform):
        self.app, self.release, self.platform = app, release, platform
        self.recorder = Recorder(app)
        self.token = secrets.token_hex(32)
        self.media_key = secrets.token_hex(24)
        self.signature = hashlib.sha256(self.token.encode()).hexdigest()
        self.lifecycle = threading.Lock()
        self.inflight = 0
        self.stopping = False
        self.stop = threading.Event()
        self.touch()
        super().__init__(("127.0.0.1",0),Handler)
        self.host = "127.0.0.1:"+str(self.server_port)
        self.timeout = 1

    def touch(self):
        self.touched = time.monotonic()

    def handle_error(self, request, client_address):
        pass

    def loop(self):
        while not self.stop.is_set():
            self.handle_request()
            with self.lifecycle:
                if (not self.inflight and time.monotonic()-self.touched > 1800
                        and not self.recorder.busy() and not self.app.tasks.busy()):
                    self.stopping = True
                    break


def runtime_id(platform):
    """Do not allow an isolated launch to reuse another install or an inherited runtime."""
    return digest(encoded(platform))


def active(entry):
    try:
        d = read(entry)
        if not (isinstance(d["port"],int) and 1024 <= d["port"] <= 65535 and
                re.fullmatch("[a-f0-9]{64}",d["token"])):
            return None
        client = http.client.HTTPConnection("127.0.0.1",d["port"],timeout=1.5)
        try:
            client.request("GET","/ping")
            r = client.getresponse()
            ping = json.loads(r.read(512))
            if r.status == 200 and ping["instance"] == digest(d["token"].encode()):
                return {**d, "version":ping.get("version"), "runtime":ping.get("runtime")}
        finally:
            client.close()
    except (OSError, KeyError, TypeError, ValueError, http.client.HTTPException):
        pass
    return None


def serve(home, state, launch, factory, release, platform):
    with ExitStack() as lifetime:
        return _serve(home, state, launch, factory, release, platform, lifetime)


def _serve(home, state, launch, factory, release, platform, lifetime):
    entry = child(state,"sessions",digest(encoded(str(home)))[:20]+".json")
    from . import library_gate
    with library_gate(home), lock(entry.parent):
        current = active(entry)
        if current is None:
            # The tasks file belongs to the library, not to the settings root.
            # Never construct a second Tasks object and mark a live queue interrupted.
            lifetime.enter_context(lock(child(storage_dir(home), "worker")))
            server = LocalServer(factory(),release,platform)
            lifetime.callback(server.server_close)
            current = {"port": server.server_port, "token":server.token}
            save(entry,current)
        else:
            require(current.get("version") == release, "另一版本的工作台仍在运行。请在旧版中退出后重开")
            require(current.get("runtime") == runtime_id(platform), "程序位置或隔离设置不同，请先退出已运行的工作台")
            server = None
    if launch:
        url = f"http://127.0.0.1:{current['port']}/#{current['token']}"
        if os.name == "nt":
            os.startfile(url)
        else:
            import webbrowser
            webbrowser.open(url)
    if server:
        server.loop()
