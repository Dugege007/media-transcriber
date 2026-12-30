"""Pinned optional components. No pip, machine PATH edits or arbitrary installers."""
import base64
import errno
import http.client
import importlib.util
import json
import os
from pathlib import Path
import platform
import shutil
import ssl
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.request
from urllib.parse import urlsplit
from uuid import uuid4
import wave
from zipfile import BadZipFile, ZipFile

from .. import core, speakers, tracks
from ..core import Problem, child, fingerprint, lock, read, require, save
from .identity import protect

PACKAGES = read(Path(__file__).with_name("packages.json"))
MODELS = ("small", "base", "tiny")
WHISPER = ("whisper-cli.exe", "ggml-base.dll", "ggml-cpu.dll", "ggml.dll", "whisper.dll", "SDL2.dll")
LIMIT = 650_000_000


class SecureURL(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        require(newurl.startswith("https://"), "下载重定向无效")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


MANIFEST = ".video-learning-files.json"
RECEIPT = ".media-transcriber-component.json"
REQUIRED = {
    "ffmpeg": ("ffmpeg.exe", "ffprobe.exe"), "downloader": ("yt-dlp.exe",), "whisper": WHISPER,
    "speakers": ("segmentation.onnx", "embedding.onnx", "sherpa_onnx/__init__.py", "numpy/__init__.py"),
    **{k: (f"ggml-{k}.bin",) for k in MODELS},
}
MODES = ("auto", "offline", "online")
GOALS = ("local", "subtitle", "cloud", "ai", "skip")


def network_problem(exc, filename, host):
    reason = getattr(exc, "reason", exc)
    code = getattr(exc, "code", None)
    if isinstance(reason, ssl.SSLError):
        why = "TLS_CERT 无法验证证书，请检查系统时间和可信证书，不要关闭验证"
    elif code == 407 or "407" in str(reason) or "proxy" in str(reason).lower():
        why = "NET_PROXY 代理拒绝请求，请检查代理设置"
    elif code == 429:
        why = "NET_RATE 请求受限，请稍后重试"
    elif code in (404, 410):
        why = "NET_GONE 发行文件不存在，请检查应用更新"
    elif isinstance(reason, TimeoutError):
        why = "NET_TIMEOUT 下载超时，请稍后重试"
    else:
        why = "NET_FETCH 下载未完成，请检查网络或改用离线包"
    return Problem(f"{why} · {host} · {filename}")


def disk_problem(exc):
    if exc.errno == errno.ENOSPC or getattr(exc, "winerror", None) == 112:
        return Problem("DISK_FULL 空间不足，请清理组件所在磁盘后重试")
    if getattr(exc, "winerror", None) in (32, 33):
        return Problem("FILE_BUSY 文件被占用，请退出正在使用组件的程序后重试")
    if isinstance(exc, PermissionError):
        return Problem("DISK_DENIED 无法写入组件，请核对目录权限和安全软件")
    return Problem("DISK_IO 文件读写失败，请检查离线目录与组件磁盘")


def obtain(filename, url, sha, directory, offline, progress, mode="auto"):
    dest = directory / filename
    if mode != "online":
        src = child(offline, filename)
        if src.is_file():
            # Only expand the checked private copy. The user may still be syncing the source.
            require(src.stat().st_size <= LIMIT, "OFFLINE_SIZE 离线包过大，请核对文件 · "+filename)
            shutil.copyfile(src, dest)
            require(fingerprint(dest) == sha, "OFFLINE_HASH 离线包未通过校验，请替换文件或选择仅联网下载 · "+filename)
            return dest
        require(mode != "offline", "OFFLINE_MISSING 离线目录缺少 "+filename)
    host = urlsplit(url).hostname
    require(url.startswith("https://") and host, "下载来源无效")
    opener = urllib.request.build_opener(SecureURL())
    try:
        response = opener.open(url, timeout=90)
    except (OSError, http.client.HTTPException) as exc:
        if isinstance(exc, urllib.error.HTTPError):
            exc.close()
        raise network_problem(exc, filename, host) from None
    with response, dest.open("xb") as out:
        size = 0
        while True:
            try:
                data = response.read(1024*1024)
            except (OSError, http.client.HTTPException) as exc:
                raise network_problem(exc, filename, host) from None
            if not data:
                break
            size += len(data)
            require(size <= LIMIT, "NET_SIZE 下载文件大小异常 · "+filename)
            out.write(data)
            if size % (8*1024*1024) == 0:
                progress(f"已下载 {size//1048576} MB · {filename}")
    require(fingerprint(dest) == sha, "NET_HASH 下载校验失败，未使用，请核对版本或提供离线包 · "+filename)
    return dest


def copy_member(archive, name, target):
    with archive.open(name) as src, target.open("xb") as dest:
        shutil.copyfileobj(src, dest)


def expand(group, paths, out):
    first = paths[0]
    if group == "speakers":
        for path in paths:
            if path.name.endswith(".whl"):
                with ZipFile(path) as archive:
                    for item in archive.infolist():
                        if not item.is_dir() and ".data/" not in item.filename:
                            archive.extract(item, out)
            elif path.name.endswith(".tar.bz2"):
                with tarfile.open(path) as archive:
                    for f, dest in (("model.onnx", "segmentation.onnx"), ("LICENSE", "LICENSE-reverb")):
                        item = archive.getmember("sherpa-onnx-reverb-diarization-v1/"+f)
                        require(item.isfile(), "分人安装包无效")
                        (out / dest).write_bytes(archive.extractfile(item).read())
            elif path.suffix == ".onnx":
                shutil.copyfile(path, out / "embedding.onnx")
    elif group in ("whisper", "ffmpeg"):
        with ZipFile(first) as archive:
            if group == "whisper":
                for file in WHISPER:
                    copy_member(archive, "Release/"+file, out / file)
            else:
                for file in ("ffmpeg.exe", "ffprobe.exe"):
                    copy_member(archive, "ffmpeg-9.1-essentials_build/bin/"+file, out / file)
    else:
        shutil.copyfile(first, out / first.name)
    hashes = {p.relative_to(out).as_posix(): fingerprint(p) for p in out.rglob("*") if p.is_file()}
    save(out / MANIFEST, hashes)


def file_stats(root):
    """An inexpensive invalidation key. A full check still hashes every installed file."""
    require(root.is_dir() and not root.is_symlink() and not root.is_junction(), "组件目录无效")
    found = {}

    def visit(folder, prefix=""):
        with os.scandir(folder) as entries:
            for entry in entries:
                name = prefix + entry.name
                require(not entry.is_symlink() and not entry.is_junction(), "组件不能包含链接")
                if entry.is_dir(follow_symlinks=False):
                    require(entry.name.casefold() not in (".media-transcriber", ".tingyu", "items"),
                            "组件目录中发现资料库，保留原位")
                    visit(entry.path, name+"/")
                elif name not in (RECEIPT, MANIFEST):
                    info = entry.stat(follow_symlinks=False)
                    found[name] = [info.st_size, info.st_mtime_ns, info.st_ctime_ns]

    visit(root)
    return found


def package_id(group):
    return core.digest(core.encoded(PACKAGES[group][2]))


def attestation(group, root, stats, owner):
    return core.encoded([group, package_id(group), owner, fingerprint(root/MANIFEST),
                         core.digest(core.encoded(stats))])


def seal(group, root):
    owner = os.environ.get("MEDIA_TRANSCRIBER_OWNER", "")
    try:
        token = protect(attestation(group, root, file_stats(root), owner))
    except (ValueError, OSError):
        raise Problem("RECEIPT 无法保存受保护的校验记录，请检查 Windows 当前用户加密服务") from None
    save(root/RECEIPT, {"group": group, "owner": owner, "package": package_id(group),
                        "proof": base64.b64encode(token).decode("ascii")})


def check_files(group, root, deep=False):
    """A file inventory alone is not authority to launch binaries from an existing directory."""
    stats = file_stats(root)
    bad = [name for name in REQUIRED[group] if not stats.get(name, [0])[0]]
    if bad:
        return "damaged", "BAD_FILES", "文件缺失或为空，请修复 · " + "、".join(bad)
    if not (root/RECEIPT).is_file():
        return "unverified", "NO_RECEIPT", "旧版或手工组件缺少验证记录，请保留原件并修复"
    info = read(root/RECEIPT)
    if info.get("package") != package_id(group):
        return "incompatible", "VERSION", "与当前组件版本不符，请修复"
    token = protect(base64.b64decode(info["proof"], validate=True), True)
    if info.get("group") != group or token != attestation(group, root, stats, info["owner"]):
        return "damaged", "CHANGED", "文件或安装记录有变化，请核对并修复"
    if deep:
        hashes = read(root/MANIFEST)
        if stats.keys() != hashes.keys() or any(fingerprint(root/name) != sha for name, sha in hashes.items()):
            return "damaged", "FILE_HASH", "文件校验失败，请修复"
    return "ready", "OK", "已通过校验和运行检测"


def legacy_matches(group, root, stats):
    hashes = read(root/MANIFEST)
    if not isinstance(hashes, dict) or hashes.keys() != stats.keys():
        return False
    if group != "speakers" and set(hashes) != set(REQUIRED[group]):
        return False
    if group in MODELS+("downloader",):
        name = REQUIRED[group][0]
        if hashes[name] != PACKAGES[group][2][name][1]:
            return False
    if group == "speakers":
        if hashes["embedding.onnx"] != next(v[1] for k,v in PACKAGES[group][2].items() if k.endswith(".onnx")):
            return False
        if not any(k.endswith(".pyd") and k.startswith("sherpa_onnx/") for k in hashes):
            return False
    for name, sha in hashes.items():
        path = root/name
        if fingerprint(path) != sha:
            return False
        if path.suffix.lower() in (".dll", ".pyd", ".exe"):
            # The previous manifest alone cannot distinguish a placeholder from a Windows image.
            with path.open("rb") as stream:
                if stream.read(2) != b"MZ":
                    return False
                stream.seek(60)
                stream.seek(int.from_bytes(stream.read(4), "little"))
                if stream.read(4) != b"PE\0\0":
                    return False
    return True


def probe(group, root, scratch, engine=None):
    """Run only a verified, pinned build, with synthetic silence in a private directory."""
    def run(*args, timeout=20):
        return core.run(args, cwd=scratch, label="检测组件 · "+group, timeout=timeout)

    if group == "downloader":
        run(root/"yt-dlp.exe", "--ignore-config", "--version")
    elif group == "whisper":
        run(root/"whisper-cli.exe", "--help")
    else:
        sample = scratch/"sample.wav"
        with wave.open(str(sample), "wb") as wav:
            wav.setparams((1, 2, 16000, 0, "NONE", ""))
            wav.writeframes(bytes(32000 * 3))
        if group == "ffmpeg":
            run(root/"ffmpeg.exe", "-v", "error", "-nostdin", "-i", "sample.wav", "-f", "null", "-")
            run(root/"ffprobe.exe", "-v", "error", "-show_streams", "sample.wav")
        elif group == "speakers":
            worker = Path(speakers.__file__).with_name("diarizer.py")
            result = run(sys.executable, "-I", "-B", "-X", "utf8", worker, "sherpa", root,
                         sample, "0", "0.66", timeout=90)
            require(isinstance(json.loads(result), list), "分人返回异常")
        else:
            require(engine, "请先安装并验证 Whisper 引擎")
            model = root/REQUIRED[group][0]
            with tracks.model_argument(model, scratch, PACKAGES[group][2][model.name][1],
                                       windows=os.name == "nt") as alias:
                run(engine/"whisper-cli.exe", "-m", alias, "-f", "sample.wav", "-l", "zh", "-t", "2",
                    "-osrt", "-of", "result", "-np", timeout=90)
            require((scratch/"result.srt").is_file(), "未生成测试字幕")


def disk_free(path):
    while not path.exists() and path != path.parent:
        path = path.parent
    try:
        return shutil.disk_usage(path).free // 1_000_000
    except OSError:
        return None


def result(status, code, message):
    return {"status": status, "code": code, "message": message}


def promote(stage, dest, progress):
    """Switch a validated group. Retain the entire prior folder, including unknown files."""
    backup = None
    if dest.exists():
        require(dest.is_dir() and not dest.is_junction() and not dest.is_symlink()
                and not any((dest/name).exists() for name in ("items", ".media-transcriber", ".tingyu")),
                "REPAIR_PATH 目录可能含资料库或链接，请人工核对，原件已保留")
        file_stats(dest)  # reject nested links before moving any directory
        backup = child(dest.parent, "preserved", uuid4().hex, dest.name)
        backup.parent.mkdir(parents=True)
        dest.rename(backup)
    try:
        for delay in (0, .15, .35, .7, 1.4, 2.8):
            if delay:
                progress("正在等待文件可用 · "+dest.name)
                time.sleep(delay)
            try:
                stage.rename(dest)
                return
            except PermissionError:
                if dest.exists() or delay == 2.8:
                    raise
    except BaseException:
        if backup:
            try:
                backup.rename(dest)
            except OSError:
                raise Problem("ROLLBACK 请检查 components/preserved 下的原组件，未能自动复原") from None
        raise


class Components:
    def __init__(self, state, *, inherit=True):
        self.state = state.resolve()
        self.path = child(self.state, "components")
        self.offline = child(self.state, "offline")
        self.prefs = child(self.state, "preferences.json")
        self.inherit = inherit
        self.failures = {}
        self.legacy = {}
        self.model = None
        self.apply()

    def config(self):
        return read(self.prefs) if self.prefs.exists() else {}

    def available(self):
        return (os.name == "nt" and sys.maxsize > 2**32 and sys.version_info[:2] == (3, 14)
                and platform.machine().lower() in ("amd64", "x86_64"))

    def apply(self):
        # Only the standalone process opts in. Other programs keep their original paths.
        os.environ["MEDIA_TRANSCRIBER_COMPONENTS"] = str(self.path)
        os.environ["MEDIA_TRANSCRIBER_INHERIT"] = "1" if self.inherit else "0"
        self.model = self.config().get("model")
        choices = self.models()
        if self.model not in choices:
            self.model = next(iter(choices), None)

    def _status(self, group, *, deep=False):
        try:
            child(self.state, "components")
            root = child(self.path, group)
            if not root.exists():
                return result("missing", "MISSING", "尚未安装，可在下方选择")
            status, code, message = check_files(group, root, deep)
            if code == "NO_RECEIPT" and (root/MANIFEST).is_file():
                # Original 0.2.3 folders have an immutable per-file manifest but no run receipt.
                # Verify every file on first use. Never automatically launch an unsigned legacy probe.
                stats = file_stats(root)
                key = (fingerprint(root/MANIFEST), stats)
                if deep or self.legacy.get(group) != key:
                    if not legacy_matches(group, root, stats):
                        return result("damaged", "FILE_HASH", "旧组件清单校验失败，保留原件，请修复")
                    self.legacy[group] = key
                return result("legacy", "LEGACY", "旧版清单一致，保留兼容。修复后可做运行检测")
            if status == "ready" and not deep and group in self.failures:
                return self.failures[group]
            return result(status, code, message)
        except (OSError, ValueError, KeyError, AttributeError, TypeError, RecursionError):
            return result("damaged", "INVALID", "组件不可读或校验记录无效，请核对权限或修复")

    def ensure(self, *groups):
        for group in groups:
            require(isinstance(group, str) and group in PACKAGES, "组件名无效")
            check = self._status(group)
            if check["status"] == "missing" and self.inherit:
                continue
            require(check["status"] in ("ready", "legacy"),
                    f"{group} · {check['code']} · {check['message']}")

    def models(self):
        choices = {}
        for group in MODELS:
            filename = REQUIRED[group][0]
            check = self._status(group)
            if check["status"] in ("ready", "legacy"):
                choices[group] = str(self.path/group/filename)
            elif self.inherit and check["status"] == "missing":
                path = core.tools_dir()/filename
                if path.is_file() and path.stat().st_size:
                    choices[group] = str(path)
        return choices

    def tutorial(self, goal):
        require(goal in GOALS, "请选择使用目标")
        with lock(self.state):
            save(self.prefs, {**self.config(), "tutorial": goal})
        return {"tutorial": goal}

    def set_model(self, model):
        require(model in self.models(), "请先安装所选模型")
        with lock(self.state):
            save(self.prefs, {**self.config(), "model": model})
            self.apply()

    def inspect(self):
        diagnostics = {g:self._status(g) for g in PACKAGES}
        ready = {k:v["status"] in ("ready", "legacy") for k,v in diagnostics.items()}
        checks = {}
        for name in ("ffmpeg", "ffprobe", "yt-dlp", "whisper-cli", "node", "deno"):
            try:
                checks[name] = core.tool(name, False)
            except (ValueError, OSError):
                checks[name] = None
        for k in ("node", "deno"):
            found = checks[k]
            diagnostics[k] = (result("external", "EXTERNAL", "发现外部运行时，未执行") if found
                              else result("missing", "OPTIONAL", "部分链接需要，可改用文件导入"))
        for group, name in (("ffmpeg", "ffmpeg"), ("downloader","yt-dlp"), ("whisper","whisper-cli")):
            if checks[name] and diagnostics[group]["status"] == "missing":
                diagnostics[group] = result("external", "EXTERNAL", "发现外部工具，应用不会接管")
        models = self.models()
        if self.model not in models:
            self.model = next(iter(models), None)
        try:
            voice = speakers.available()
        except (OSError, ValueError):
            voice = {"directory":"", "pyannote_configured":False}
        voice["sherpa"] = ready["speakers"]
        local = bool(ready["ffmpeg"] and ready["whisper"] and ready.get(self.model))
        report = {"local": local, "supported": self.available(),
                  "components": {k:{"status":v["status"], "code":v["code"]} for k,v in diagnostics.items()}}
        packages = {k:{"label":v[0], "mb":v[1], "files":list(v[2]), "sources":v[2]} for k,v in PACKAGES.items()}
        return {"platform": platform.system()+" · "+platform.machine(), "python": platform.python_version(),
                "available": self.available(), "checks": checks, "models": models, "model": self.model,
                "voice": voice, "pillow": bool(importlib.util.find_spec("PIL")),
                "local": local, "ready": ready, "directory": str(self.path), "offline": str(self.offline),
                "report": report, "diagnostics": diagnostics, "packages": packages,
                "free_mb": disk_free(self.path), "tutorial": self.config().get("tutorial", "")}

    def verify(self):
        child(self.state, "components")
        if self.path.is_dir():
            with lock(self.path):
                self.failures.clear()
                for group in PACKAGES:
                    check = self._status(group, deep=True)
                    if check["status"] == "ready":
                        if group in MODELS and self._status("whisper")["status"] != "ready":
                            # Engine damage does not imply the user also needs to reinstall large models.
                            continue
                        try:
                            self._test(group, self.path/group)
                        except (ValueError, OSError):
                            check = result("damaged", "RUNTIME", "运行检测失败，请先修复引擎或组件后重新深检")
                    if check["status"] == "damaged":
                        self.failures[group] = check
        return self.inspect()["report"]

    def _test(self, group, folder):
        engine = None
        if group in MODELS:
            require(self._status("whisper")["status"] == "ready", "DEPENDENCY 先安装或修复受管 Whisper 引擎")
            engine = child(self.path, "whisper")
        with tempfile.TemporaryDirectory(dir=self.path, prefix="probe-") as work:
            probe(group, folder, Path(work), engine)

    def plan(self, groups, mode="auto"):
        require(isinstance(groups, list) and groups and all(isinstance(g, str) and g in PACKAGES for g in groups)
                and len(groups) == len(set(groups)) and mode in MODES, "请核对组件选项及来源")
        child(self.state, "components")
        child(self.state, "offline")
        work = list(groups)
        if any(g in MODELS for g in work) and self._status("whisper")["status"] != "ready":
            if "whisper" not in work:
                work.append("whisper")
        work = [g for g in PACKAGES if g in work]
        action, missing, files, mb, download = [], [], [], 0, 0
        repairs = []
        for g in work:
            row = self._status(g)
            if row["status"] == "ready":
                continue
            if row["status"] != "missing":
                repairs.append(g)
            action.append(g)
            _, size, sources = PACKAGES[g]
            mb += size
            fetch = False
            for name,(url,sha) in sources.items():
                local = mode != "online" and child(self.offline, name).is_file()
                if not local:
                    if mode == "offline":
                        missing.append(name)
                    else:
                        fetch = True
                files.append({"group":g, "file":name, "url":url, "sha256":sha,
                              "source":"offline" if local else "missing" if mode == "offline" else "network"})
            if fetch:
                download += size
        return {"groups":action, "repairs":repairs, "files":files, "missing":missing,
                "download_mb":download, "required_mb":mb*3+250 if mb else 0,
                "free_mb":disk_free(self.path), "volume": self.path.anchor, "mode":mode}

    def _install(self, group, progress, mode):
        title, mb, files = PACKAGES[group]
        dest = child(self.path, group)
        free = disk_free(self.path)
        require(free is not None and free > mb*3+250, "DISK_FULL 组件安装空间不足，请清理目标盘")
        progress("准备安装 · "+title)
        with tempfile.TemporaryDirectory(dir=self.path, prefix="tmp-") as tmp:
            root = Path(tmp)
            sources = [obtain(k, url, sha, root, self.offline, progress, mode)
                       for k, (url, sha) in files.items()]
            stage = root/"ready"
            stage.mkdir()
            progress("正在核对 · "+title)
            expand(group, sources, stage)
            require(all((stage/name).is_file() and (stage/name).stat().st_size for name in REQUIRED[group]),
                    "BAD_FILES 解包缺少必要文件，请核对版本")
            if group in MODELS and self._status("whisper")["status"] != "ready":
                raise Problem("DEPENDENCY 引擎尚未就绪，请修复 Whisper 后重试模型")
            progress("正在运行本机样例 · "+title)
            try:
                self._test(group, stage)
            except Problem as exc:
                if type(exc) is not Problem:
                    raise
                raise Problem(f"RUNTIME {exc}。请核对系统环境和组件权限，旧组件仍保留") from None
            seal(group, stage)
            require(check_files(group, stage, True)[0] == "ready", "FILE_HASH 暂存校验失败，未切换")
            promote(stage, dest, progress)
            self.failures.pop(group, None)

    def install(self, groups, progress, *, mode="auto", repair=False):
        require(self.available(), "自动安装目前支持 Windows x64 与 Python 3.14")
        require(type(repair) is bool, "请核对修复选项")
        self.plan(groups, mode)
        # A bad explicitly selected offline file must not trigger a network request for a newly
        # implied dependency before the user has a chance to correct it.
        done, failed = [], {}
        try:
            with lock(self.path):
                self.offline.mkdir(parents=True, exist_ok=True)
                plan = self.plan(groups, mode)
                require(repair or not plan["repairs"], "NEED_REPAIR 已有组件，请确认修复 · "+"、".join(plan["repairs"]))
                if "whisper" in plan["groups"] and "whisper" not in groups and mode != "online":
                    for key in groups:
                        if key in MODELS:
                            for name, (_, sha) in PACKAGES[key][2].items():
                                path = child(self.offline, name)
                                if path.is_file() and fingerprint(path) != sha:
                                    failed[key] = "OFFLINE_HASH 离线包未通过校验，请替换文件或选择仅联网下载 · "+name
                for g in plan["groups"]:
                    if g in failed or (g == "whisper" and g not in groups
                                       and all(k in failed for k in groups if k in MODELS)):
                        continue
                    try:
                        if g in MODELS and "whisper" in failed:
                            raise Problem("DEPENDENCY 先修复 Whisper，再重试模型")
                        self._install(g, progress, mode)
                    except Problem as exc:
                        if type(exc) is not Problem:  # cancellation is never a recoverable group failure
                            raise
                        failed[g] = str(exc)
                    except OSError as exc:
                        failed[g] = str(disk_problem(exc))
                    except (ValueError, KeyError, BadZipFile, tarfile.TarError):
                        failed[g] = "ARCHIVE 解包或验证失败，请核对版本和安装包"
                    else:
                        done.append(g)
                    self.apply()
        except OSError as exc:
            raise disk_problem(exc) from None
        chosen = [x for x in groups if x in MODELS and x not in failed]
        if chosen:
            self.set_model(chosen[-1])
        if failed:
            prefix = ("已完成 "+"、".join(done)+"。") if done else ""
            raise Problem(prefix+"请单独重试 "+"。".join(f"{g} · {why}" for g,why in failed.items()))
        return self.inspect()
