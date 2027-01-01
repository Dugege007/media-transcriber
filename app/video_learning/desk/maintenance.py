"""Per-user install receipts and conservative, read-only ownership plans."""
from contextlib import ExitStack, contextmanager
import os
from pathlib import Path
import re
import shutil
import stat
from time import sleep
from uuid import uuid4

from .. import jobs
from ..core import Problem, child, digest, encoded, fingerprint, lock, read, require, save
from . import components, journal, library_gate, storage_dir

RECEIPT = ".media-transcriber-install.json"
MANAGER = "维护音视频转写助手.exe"
REGISTRY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\MediaTranscriber"
GROUPS = ("ffmpeg", "downloader", "whisper", "speakers", "tiny", "base", "small")
DEFAULTS = ("app", "tools", "models", "cache", "settings", "integrations")
VERSION = read(Path(__file__).with_name("version.json"))["version"]
CHROME_060 = {"chrome/"+name for name in (
    "manifest.json sources.json open.js panel.html panel.css panel.mjs candidates.mjs audio.mjs "
    "guard.mjs capture.html capture.mjs take.mjs take-ui.mjs").split()}
CHROME = CHROME_060 | {"chrome/podcast.mjs", "chrome/podcast-ui.mjs"}


def actual(path):
    """Resolve no aliases. A junction to a sibling is unsafe too."""
    p = Path(path)
    require(p.is_absolute() and ".." not in p.parts and p != p.parent,
            "请指定非根目录的绝对路径")
    if os.name == "nt":
        import ctypes
        require(re.fullmatch(r"[a-zA-Z]:", p.drive) and
                ctypes.windll.kernel32.GetDriveTypeW(p.anchor) == 3 and
                all(not part.endswith((" ", ".")) and not re.search(r'[<>:"|?*\x00-\x1f]', part)
                    for part in p.parts[1:]), "请使用有效的本机固定磁盘路径")
    for parent in (p, *p.parents):
        require(not parent.is_symlink() and not parent.is_junction(), "路径含链接或目录联接，已保留原位")
    require(p.resolve() == p, "实际路径与选择不一致，已停止")
    return p


def overlap(a, b):
    return a.is_relative_to(b) or b.is_relative_to(a)


def identity(folder):
    info = actual(folder).stat()
    return [info.st_dev, info.st_ino]


def registry():
    if os.name != "nt":
        return {}
    import winreg
    try:
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, REGISTRY)
    except FileNotFoundError:
        return {}
    with key:
        if winreg.QueryInfoKey(key)[:2] == (0, 0):
            return {}
        return {name: winreg.QueryValueEx(key, name)[0]
                for name in ("InstallLocation", "ReceiptDigest", "DisplayVersion")}


def receipt(root, registered=None):
    path = root / RECEIPT
    if not path.exists():
        return None
    reg = registry() if registered is None else registered
    require(str(root) == reg.get("InstallLocation") and fingerprint(path) == reg.get("ReceiptDigest"),
            "安装收据与当前用户登记不符，请核对原安装路径")
    row = read(path)
    require(row.get("root") == str(actual(root)) and re.fullmatch("[a-f0-9]{32}", row["id"]),
            "安装身份不匹配，已保留文件")
    return row


def apply_installation(args, root):
    """Explicit CLI paths override saved choices. No directories created for queries."""
    os.environ.pop("MEDIA_TRANSCRIBER_OWNER", None)
    row = receipt(root)
    if row:
        if not args.home and not os.getenv("VIDEO_LEARNING_HOME"):
            args.home = Path(row["home"])
        if not args.state:
            args.state = Path(row["state"])
        if args.state.expanduser().resolve() == Path(row["state"]):
            os.environ["MEDIA_TRANSCRIBER_OWNER"] = row["id"]
    elif (root / MANAGER).is_file():
        os.environ["MEDIA_TRANSCRIBER_OWNER"] = digest(encoded(str(root)))[:32]
    owner = os.getenv("MEDIA_TRANSCRIBER_OWNER")
    if owner and args.action in (None, "open", "serve"):
        state = args.state.expanduser().resolve() if args.state else storage_dir(Path.home().resolve())
        marker = child(state, "installations", owner + ".json")
        save(marker, {"id": owner, "root": str(root)})


def defaults():
    reg = registry()
    root = Path(reg.get("InstallLocation") or (Path(os.environ["LOCALAPPDATA"]) / "Programs" / "MediaTranscriber"))
    row = receipt(root) or {}
    return dict(root=str(root), state=row.get("state") or str(storage_dir(Path.home().resolve())),
                home=row.get("home") or str(jobs.home()), version=VERSION, previous=row.get("version", ""))


def files(root, repair_entries=None):
    """Inventory without following reparse points, including unexpected empty subfolders."""
    actual(root)
    result = {}
    for directory, dirs, names in os.walk(root, onerror=lambda e: (_ for _ in ()).throw(e)):
        base = Path(directory)
        for name in dirs + names:
            p = base / name
            s = p.lstat()
            require(not p.is_symlink() and not p.is_junction() and
                    not getattr(s, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT,
                    "目录包含链接或重解析点，已保留")
            if stat.S_ISDIR(s.st_mode):
                rel = p.relative_to(root).as_posix() + "/"
                require(any(p.iterdir()) or (repair_entries and any(k.startswith(rel) for k in repair_entries)),
                        "目录包含清单外的空目录，已保留")
            else:
                require(stat.S_ISREG(s.st_mode) and s.st_nlink == 1, "含共享链接或异常文件，已保留")
                result[p.relative_to(root).as_posix()] = p
    return result


def verified(root, manifest, extras=(), repair=False):
    require(isinstance(manifest, dict) and manifest, "缺少可核对的文件清单")
    observed = files(root, manifest if repair else None)
    require(not set(observed).difference(manifest, extras), "目录混有其他文件，请选择空目录或先核对原文件")
    for rel, sha in manifest.items():
        require(all(x not in ("", ".", "..") for x in rel.split("/")) and not re.search(r"[:\\]", rel),
                "清单路径无效")
        if repair:
            # The old tree is retained intact. Only the incoming, verified
            # package supplies code or runtime files for the replacement.
            continue
        require(rel in observed and fingerprint(observed[rel]) == sha, "文件缺失或已修改，请先核对原文件")
    return observed


def verify_app(root, row=None, repair=False):
    require(not repair or row is not None, "修复前需要有效的安装收据")
    manifest = child(root, "SHA256.json")
    if row:
        require(fingerprint(manifest) == row["manifest"], "原安装文件清单已变化")
    entries = read(manifest)
    extension = {k for k in entries if k.startswith("chrome/")}
    legacy = row and row.get("version") == "0.6.0" and extension == CHROME_060
    require(not extension or extension == CHROME or legacy, "浏览器扩展文件与清单不符")
    require({"app/studio.py", MANAGER, "runtime/pythonw.exe", "app/maintenance.py"} <= entries.keys()
            and all(k in CHROME or k.startswith(("app/", "docs/", "runtime/")) or
                    k in (MANAGER, "README.md", "CHANGELOG.md", "media-transcriber.ico",
                          "打开音视频转写助手.cmd", "创建桌面快捷方式.cmd") for k in entries), "非本应用运行包")
    return verified(root, entries, ("SHA256.json", RECEIPT) if row else ("SHA256.json",), repair)


@contextmanager
def idle(home, state):
    """Lock only existing resources. Merely inspecting never creates a library."""
    with library_gate(home), ExitStack() as held, ExitStack() as library_lock:
        for base in (state, child(state, "sessions"), child(state, "components"),
                     child(state, "accounts"), child(state, "connections")):
            if base.is_dir():
                held.enter_context(lock(base))
        from .server import active
        for entry in child(state, "sessions").glob("*.json"):
            if re.fullmatch("[0-9a-f]{20}", entry.stem):
                require(not active(entry), "工作台仍在运行，请从右上角退出后重试。关闭标签页不会退出服务")
        worker = child(storage_dir(home), "worker")
        if worker.is_dir():
            library_lock.enter_context(lock(worker))
        yield library_lock


def activate_stage(stage, root, row, expected):
    """Retry only the final non-overwriting rename, never registration."""
    pauses = iter((.05, .1, .2, .4))
    while True:
        try:
            stage.rename(root)
            return
        except OSError as exc:
            pause = next(pauses, None)
            if getattr(exc, "winerror", None) not in (5, 32) or pause is None:
                raise
        sleep(pause)
        require(identity(stage) == expected and not os.path.lexists(root),
                "安装目录已变化，已停止重试")
        verify_app(stage, row)
        require(fingerprint(stage/RECEIPT) == digest(encoded(row)), "安装收据已变化，已停止重试")


def install(source, root, state, home, register):
    source, root, state, home = map(actual, (source, root, state, home))
    require(not any(overlap(x, y) for x, y in ((root, state), (root, home), (state, home), (root, source))),
            "程序、设置与资料库不能重叠")
    require(len(str(root)) < 144 and max(len(str(state)), len(str(home))) < 120, "请选择较短路径，预留模型与稿件文件名空间")
    if os.name == "nt":
        blocked = ["SystemRoot", "ProgramFiles", "ProgramFiles(x86)", "ProgramData"]
        for value in (os.getenv(var) for var in blocked):
            require(not value or not any(p.is_relative_to(Path(value)) for p in (root, state, home)),
                    "请选择当前用户可写的非系统目录")
    reg = registry()
    require(not reg or reg["InstallLocation"] == str(root), "已安装在其他位置，请先在原位置修复或卸载")
    previous = receipt(root, reg)
    require(not reg or previous, "已有安装登记，但收据缺失。请先核对原目录")
    if previous:
        require((previous["home"], previous["state"]) == (str(home), str(state)), "修复不搬移既有资料与设置")
        require(tuple(map(int, VERSION.split("."))) >= tuple(map(int, previous["version"].split("."))),
                "不支持直接降级，请使用同版或新版安装包")
    elif root.exists():
        require(root.is_dir() and not any(root.iterdir()), "新安装仅使用空目录，已有内容已保留")
    for folder in (state, home):
        require(not folder.exists() or folder.is_dir(), "资料库或设置位置不是目录")
    listing = verify_app(source)
    needed = sum(f.stat().st_size for f in listing.values()) + 20_000_000
    parent = next(p for p in root.parents if p.exists())
    require(shutil.disk_usage(parent).free >= needed, f"安装卷空间不足，至少需要 {needed//1_000_000+1} MB")
    with idle(home, state):
        if previous:
            verify_app(root, previous, repair=True)
        serial = uuid4().hex
        stage = root.with_name(".mt-stage-" + serial)
        backup = root.with_name(".mt-before-" + serial)
        old = root.exists()
        stage.mkdir(parents=True)
        for rel, path in listing.items():
            target = stage / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            with path.open("rb") as src, target.open("xb") as dst:
                shutil.copyfileobj(src, dst)
        verify_app(stage)
        row = dict(id=previous["id"] if previous else serial, root=str(root), home=str(home), state=str(state),
                   links=previous.get("links", {}) if previous else {},
                   version=VERSION, manifest=fingerprint(stage/"SHA256.json"))
        created = []
        backed_up = activated = False
        try:
            for key, folder in (("privateState", state), ("privateHome", home)):
                if folder.exists():
                    row[key] = (previous or {}).get(key)
                else:
                    folder.mkdir(parents=True)
                    row[key] = identity(folder)
                    created.append((folder, row[key]))
            save(stage/RECEIPT, row)
            stage_id = identity(stage)
            if old:
                old_id = identity(root)
                root.rename(backup)
                backed_up = True
            activate_stage(stage, root, row, stage_id)
            activated = True
            register(root, row)
        except Exception:
            # A missing stage can also be an external change. Only move a
            # directory back when this installation actually put it there.
            if activated:
                require(identity(root) == stage_id and not os.path.lexists(stage),
                        "程序目录已变化，未移动现有内容，请核对备份")
                root.rename(stage)
            if backed_up:
                require(not os.path.lexists(root), "安装目录已被占用，原程序仍在备份目录")
                require(identity(backup) == old_id, "备份目录已变化，未移动现有内容")
                backup.rename(root)
            for folder, same in created:
                if identity(folder) == same and not any(folder.iterdir()):
                    folder.rmdir()
            raise
        if old and not previous:
            backup.rmdir()
        return {"root": str(root), "backup": str(backup) if previous else "", "version": VERSION}


def library_details(home):
    metadata = storage_dir(home)
    data = read(child(metadata, "catalog.json"))
    require(data.get("format") == 1, "不能确认资料库格式")
    expected = {"catalog.json", "tasks.json", ".lock", "worker/.lock"}
    counts = {"节目": len(data["episodes"]), "笔记": len(data["notes"]), "人物": len(data["people"]),
              "稿件": 0, "原件副本": 0, "在线记录": 0}
    inventory = files(home)
    for rel, path in inventory.items():
        if rel.startswith(metadata.name + "/"):
            name = rel.split("/",1)[1]
            if name in (journal.SUMMARY,journal.EVENTS) or journal.VOLUME.fullmatch(name):
                journal.verify_log(path)
                continue
            if name in expected:
                continue
        parts = rel.split("/")
        require(len(parts) >= 3 and parts[0] == "items" and parts[1] in data["episodes"] and
                re.fullmatch("[0-9a-f]{24}", parts[1]), "资料库含未登记的内容")
        group = parts[2]
        if group == "source":
            require(len(parts) == 4 and read(path.parent.parent/"media.json")["file"] == path.name,
                    "原件目录含其他材料")
            counts["原件副本"] += 1
        elif len(parts) == 3 and (match := re.fullmatch(r"tab-([0-9a-f]{64})\.json", group)):
            original, info = jobs.source_media(path.parent)
            require(original.suffix == ".ogg" and read(path) == {
                "webm":match[1], "ogg":info["sha256"], "scope":"fragment", "codec":"opus"},
                "标签录音核对记录异常，请保留资料库")
        elif group in ("tracks", "diarizations", "asr", "speaker-cache", "remote-asr"):
            require(re.fullmatch(
                    r"(?:tracks|diarizations)/[0-9a-f]{16}\.json|asr/[0-9a-f]{20}/\d+\.json|"
                    r"speaker-cache/[0-9a-f]{64}\.json|remote-asr/reviews/[0-9a-f]{16}\.json|"
                    r"remote-asr/(?:audit-)?[0-9a-f]{64}/(?:readings\.json|\d+\.(?:json|pending))",
                    "/".join(parts[2:])),
                    "资料目录含未知文件，请手工核对")
            counts["稿件"] += int(group == "tracks")
            counts["在线记录"] += int(group == "remote-asr")
        else:
            require(len(parts) == 3 and group in (".lock", "source.json", "intake.json", "media.json",
                    "audio.wav", "audio.json", "preview.m4a", "preview.mp4", "preview.json"), "资料目录含其他文件")
    return "，".join(f"{key} {value}" for key, value in counts.items()), inventory


def signature(path, listing):
    s = path.stat()
    return digest(encoded([str(path), s.st_dev, s.st_ino,
        sorted((name, meta.st_ino, meta.st_size, meta.st_mtime_ns)
               for name, p in listing.items() for meta in (p.stat(),))]))


def preview(root):
    root = actual(root)
    row = receipt(root)
    owner = row["id"] if row else digest(encoded(str(root)))[:32]
    state = actual(row["state"] if row else storage_dir(Path.home().resolve()))
    home = actual(row["home"] if row else jobs.home())
    require(not any(overlap(x, y) for x, y in ((root, state), (root, home), (state, home))),
            "程序、配置或库重叠，无法安全清理")
    actions, keep, active_grants = [], [], []
    def metadata(path, check):
        try:
            value = read(path)
            if isinstance(value, dict) and check(value):
                return True
        except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
            pass
        keep.append("无法核验，保留 " + str(path))
        return False
    def add(group, name, path, listing=None):
        if listing is None:
            listing = {path.name:path}
        actions.append(dict(group=group, name=name, path=str(path), key=signature(path, listing),
                            count=len(listing), size=sum(p.stat().st_size for p in listing.values())))
    try:
        add("app", "程序、私有 Python 和维护入口", root, verify_app(root, row))
        for link, expected in (row or {}).get("links", {}).items():
            shortcut = actual(link)
            if shortcut.is_file() and shortcut.name == "音视频转写助手.lnk" and fingerprint(shortcut) == expected:
                add("app", "本实例的快捷方式", shortcut)
            elif shortcut.exists():
                keep.append("已修改的快捷方式保留 " + link)
    except (Problem, OSError, KeyError, TypeError) as exc:
        keep.append("程序内容无法完整核对，保留程序和登记。" + str(exc))
    users = child(state, "installations")
    marker = child(users, owner + ".json")
    shared = users.exists() and any(p != marker for p in users.iterdir())
    if shared:
        keep.append("其他实例也登记了这个配置目录，保留所有共享项。")
    if any(a["path"] == str(root) for a in actions) and marker.is_file() and metadata(
            marker, lambda d: d == {"id": owner, "root": str(root)}):
        add("app", "当前实例的组件引用登记", marker)
    for group in GROUPS:
        folder = child(state, "components", group)
        if not folder.exists():
            continue
        try:
            require(not shared and read(child(folder, components.RECEIPT)).get("owner") == owner, "归属不明或仍被共享")
            require(components.check_files(group, folder, deep=True)[0] == "ready", "组件无法验证")
            listing = files(folder)
            add("models" if group in ("tiny", "base", "small", "speakers") else "tools", group, folder, listing)
        except (ValueError, OSError, AttributeError, KeyError, TypeError):
            keep.append(group + " 已修改、来自外部或仍被共享，保留原位。")
    if row and state.is_dir() and row["privateState"] == identity(state) and not shared:
        prefs, vault = child(state, "preferences.json"), child(state, "accounts", "speech.dat")
        if prefs.is_file() and metadata(prefs, lambda d: bool(d) and set(d) <= {"model", "tutorial"}
                and ("model" not in d or d["model"] in components.MODELS)
                and ("tutorial" not in d or d["tutorial"] in components.GOALS)):
            add("settings", "模型偏好", prefs)
        updates = child(state, "updates.json")
        def valid_updates(data):
            from .updates import _load
            return set(data) <= {"enabled", "ignored", "later", "laterUntil", "serial",
                                 "result", "attempt", "success"} and _load(updates) == data
        if updates.is_file() and metadata(updates, valid_updates):
            add("settings", "更新设置与检查缓存", updates)
        if vault.is_file():
            from .credentials import Vault
            if Vault(state).settings()["error"]:
                keep.append("当前用户无法核验服务凭据，原位保留。")
            else:
                add("settings", "本机服务与 API Key（移除后需重新配置）", vault)
        sessions = child(state, "sessions")
        if sessions.exists():
            for item in sessions.glob("*.json"):
                if re.fullmatch(r"[0-9a-f]{20}\.json", item.name) and metadata(
                        item, lambda d: set(d) == {"port", "token"} and type(d["port"]) is int
                        and 1024 <= d["port"] <= 65535 and re.fullmatch("[0-9a-f]{64}", d["token"])):
                    add("cache", "失效会话", item)
    else:
        keep.append("保留旧配置、凭据和会话，未确认本实例独占。")
    for item in child(state, "connections").glob("*.json"):
        try:
            data = read(item)
            if re.fullmatch("[0-9a-f]{32}", item.stem) and data.get("id") == item.stem and \
                    data.get("owner") == owner and data.get("appRoot") == str(root):
                if data.get("active") is True:
                    active_grants.append(str(item))
                if set(data) <= {"id", "owner", "appRoot", "home", "active", "name", "flags"}:
                    add("integrations", "本实例的 MCP 授权", item)
        except (ValueError, OSError, AttributeError):
            keep.append("无法核实的 MCP 授权保留。")
    try:
        skill = child(Path.home().resolve(), ".agents", "skills", "media-transcriber")
        if skill.is_dir() and not any(overlap(skill, p) for p in (home, root, state)):
            marker = ".media-transcriber-skill.json"
            proof = read(child(skill, marker))
            require(proof.get("owner") == owner and set(proof) == {"owner", "sha256"}, "非本工具安装的技能")
            listing = verified(skill, {"SKILL.md": proof["sha256"]}, (marker,))
            add("integrations", "本实例安装的 Skill", skill, listing)
    except (ValueError, OSError, KeyError, TypeError, AttributeError):
        keep.append("手工配置或已修改的技能原位保留。")
    if row and home.is_dir() and row["privateHome"] == identity(home) and not shared:
        try:
            detail, inventory = library_details(home)
            add("library", "音视频转写库及全部资料 · " + detail, home, inventory)
        except (ValueError, OSError, TypeError, KeyError):
            keep.append("资料库归属或内容无法完全核对，原位保留。")
    else:
        keep.append("资料库未创建、沿用旧库或仍被共享，原位保留。")
    keep.append("离线包、外部工具、导出和用户自行配置的 Skill 与 MCP 不清理。")
    return dict(root=str(root), home=str(home), state=str(state), actions=actions, keep=keep,
                installed=bool(row), defaults=list(DEFAULTS), owner=owner, activeGrants=sorted(active_grants))
