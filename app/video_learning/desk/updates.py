"""Opt-in stable release notifications. Never download assets or follow remote links."""
import http.client
import json
from pathlib import Path
import re
import time
from urllib.parse import urlsplit

from ..core import Problem, child, lock, read, require, save
from . import maintenance, providers

CURRENT = read(Path(__file__).with_name("version.json"))["version"]
ROOT = Path(__file__).resolve().parents[3]
API = urlsplit("https://api.github.com/repos/Dugege007/media-transcriber/releases/latest")
DAY = 24 * 60 * 60
LIMIT = 1_000_000
SUFFIX = {"source":"源码.zip", "portable":"Windows-x64.zip", "setup":"Windows-x64-Setup.exe"}
MESSAGES = {
    "unchecked":"尚未检查更新。",
    "available":"发现新版本。仅核对了发布附件名称和大小，未验证签名，请在正式发布页核实。",
    "current":"当前版本与最新正式发布一致。",
    "older":"正式发布版本低于当前版本，不建议降级。",
    "unstable":"此发布为草稿或预发布，已跳过。",
    "incomplete":"正式发布的三份附件缺失、未上传完成或版本不一致，请稍后再查。",
    "none":"未找到公开正式发布，请查看 GitHub 发布页。",
    "invalid":"发布信息格式或版本号异常，请稍后重试。",
    "limited":"GitHub 请求受限，请稍后再试。",
    "offline":"无法连接 GitHub，请检查网络、系统代理及证书后重试。",
    "error":"GitHub 暂时未返回可用的发布信息，请稍后重试。",
    "checking":"正在检查更新。"
}


def _version(value):
    require(isinstance(value, str) and re.fullmatch(r"(?:0|[1-9][0-9]{0,8})(?:\.(?:0|[1-9][0-9]{0,8})){2}",
                                                    value), "版本号无效")
    return tuple(map(int, value.split(".")))


def _package():
    if (ROOT / maintenance.RECEIPT).is_file():
        return "setup"
    return "portable" if (ROOT / "runtime" / "python.exe").is_file() else "source"


def _parse(data):
    if not isinstance(data, dict) or any(type(data.get(k)) is not bool for k in ("draft", "prerelease")):
        return {"code":"invalid"}
    if data["draft"] or data["prerelease"]:
        return {"code":"unstable"}
    tag, assets = data.get("tag_name"), data.get("assets")
    if not isinstance(tag, str) or not isinstance(assets, list):
        return {"code":"invalid"}
    version = tag.removeprefix("v")
    _version(version)
    wanted = {"media-transcriber-" + version + "-" + suffix: kind for kind, suffix in SUFFIX.items()}
    sizes = {}
    for asset in assets:
        if not isinstance(asset, dict) or not isinstance(asset.get("name"), str):
            return {"code":"invalid"}
        name = asset["name"]
        if name not in wanted:
            if name.startswith("media-transcriber-") and name.lower().endswith((".zip", ".exe")):
                return {"code":"incomplete"}
            continue
        kind, size = wanted[name], asset.get("size")
        if kind in sizes or asset.get("state") != "uploaded" or type(size) is not int or not 0 < size < 2**53:
            return {"code":"incomplete"}
        sizes[kind] = size
    if sizes.keys() != SUFFIX.keys():
        return {"code":"incomplete"}
    body = data.get("body") or ""
    if not isinstance(body, str):
        return {"code":"invalid"}
    return {"code":"release", "version":version, "sizes":sizes, "notes":" ".join(body.split())[:480]}


def _fetch():
    try:
        client = providers._connection(API, 10)
        try:
            client.request("GET", API.path, headers={"Accept":"application/vnd.github+json",
                                                   "User-Agent":"media-transcriber"})
            response = client.getresponse()
            if response.status == 404:
                return {"code":"none"}
            if response.status == 429 or (response.status == 403 and (
                    response.getheader("X-RateLimit-Remaining") == "0" or response.getheader("Retry-After"))):
                return {"code":"limited"}
            if response.status != 200:
                return {"code":"error"}
            raw = response.read(LIMIT + 1)
        finally:
            client.close()
    except (providers.Declined, OSError, http.client.HTTPException):
        return {"code":"offline"}
    if len(raw) > LIMIT:
        return {"code":"invalid"}
    try:
        return _parse(json.loads(raw.decode("utf-8")))
    except (ValueError, RecursionError):
        return {"code":"invalid"}


def _load(path):
    if not path.exists():
        return {"enabled":False}
    try:
        state = read(path)
        require(isinstance(state, dict) and type(state["enabled"]) is bool, "偏好损坏")
        for key in ("attempt", "success", "laterUntil", "serial"):
            require(type(state.get(key, 0)) is int and 0 <= state.get(key, 0) < 2**40, "时间无效")
        for key in ("ignored", "later"):
            if key in state:
                _version(state[key])
        if "result" in state:
            result = state["result"]
            if result["code"] == "release":
                _version(result["version"])
                require(isinstance(result["notes"], str) and len(result["notes"]) <= 480, "摘要无效")
                for kind in SUFFIX:
                    size = result["sizes"][kind]
                    require(type(size) is int and 0 < size < 2**53, "大小无效")
            else:
                require(result["code"] in MESSAGES and result["code"] not in ("available","current","older"),
                        "结果无效")
        return state
    except (KeyError, TypeError, ValueError, RecursionError):
        raise Problem("更新偏好文件损坏，已停止联网。请先备份并核对配置目录的 updates.json") from None


def _status(state, now, checked=False):
    kind = _package()
    release = state.get("result", {})
    code = release.get("code", "unchecked")
    data = dict(enabled=state["enabled"], current=CURRENT, package=kind,
                success=state.get("success"), attempt=state.get("attempt"), notify=False)
    if code == "release":
        version = release["version"]
        candidate, current = _version(version), _version(CURRENT)
        code = "available" if candidate > current else "older" if candidate < current else "current"
        ignored = state.get("ignored") == version
        later = state.get("later") == version and state.get("laterUntil", 0) > now
        data.update(version=version, ignored=ignored, later=later,
                    notify=checked and code == "available" and state["enabled"] and not ignored and not later,
                    notes=release["notes"], size=release["sizes"][kind],
                    asset="media-transcriber-" + version + "-" + SUFFIX[kind])
    if code == "checking" and now - state.get("attempt", 0) > 60:
        code = "error"
    return dict(data, code=code, message=MESSAGES[code])


def handle(state, action="status", enabled=None, version=None):
    """Persist the request time before networking, without holding the settings lock during I/O."""
    path = child(state, "updates.json")
    now = int(time.time())
    require(action in ("status", "check", "auto", "configure", "ignore", "later"), "更新操作无效")
    if action == "status":
        return _status(_load(path), now)
    if action == "auto":
        existing = _load(path)
        if not existing["enabled"]:
            return _status(existing, now)
    with lock(state):
        prefs = _load(path)
        if action in ("configure", "ignore", "later"):
            if action == "configure":
                require(type(enabled) is bool, "请核对更新开关")
                prefs["enabled"] = enabled
            else:
                status = _status(prefs, now)
                require(status["code"] == "available" and status["version"] == version,
                        "发布版本已变化，请重新检查")
                if action == "ignore":
                    prefs["ignored"] = version
                else:
                    if prefs.get("ignored") == version:
                        prefs.pop("ignored")
                    prefs.update(later=version, laterUntil=now + DAY)
            save(path, prefs)
            return _status(prefs, now)
        age = now - prefs.get("attempt", 0)
        if action == "auto" and (not prefs["enabled"] or ("attempt" in prefs and 0 <= age < DAY)):
            return _status(prefs, now)
        if prefs.get("result", {}).get("code") == "checking" and 0 <= age < 60:
            return _status(prefs, now)
        serial = prefs.get("serial", 0) + 1
        prefs.update(serial=serial, attempt=now, result={"code":"checking"})
        save(path, prefs)
    result = _fetch()
    now = int(time.time())
    with lock(state):
        prefs = _load(path)
        if prefs.get("serial") != serial:
            return _status(prefs, now)
        prefs["result"] = result
        if result["code"] == "release":
            prefs["success"] = now
        save(path, prefs)
        return _status(prefs, now, checked=action == "auto")
