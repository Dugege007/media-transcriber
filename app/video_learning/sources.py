"""Canonical source identities and download adapters. No media processing or side effects on import."""
from __future__ import annotations

import json
import re
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import parse_qs, urlsplit, urlunsplit

from .core import digest, fingerprint, number, require, run, tool
from .media import LOCAL_SUFFIXES, SUFFIXES, duration_ok

YOUTUBE = {"www.youtube.com", "m.youtube.com", "youtube.com", "youtu.be", "music.youtube.com"}
BILI = {"bilibili.com", "www.bilibili.com", "m.bilibili.com"}
BV = r"BV[0-9a-zA-Z]{10}"


def public_link(url, extra=()):
    """Only accept public https links on approved hosts. Never preserve tracking or access grants."""
    require(not re.search(r"[\s\\\x00-\x1f]", url), "链接格式无效")
    u = urlsplit(url)
    host = u.hostname or ""
    require(u.scheme == "https" and not u.username and not u.password and u.port in (443, None)
            and re.fullmatch(r"[a-z0-9.-]+\.[a-z]{2,}", host) and
            not host.endswith((".local", ".internal", ".localhost")),
            "只接受指定站点的 HTTPS 公开链接")
    qs = parse_qs(u.query, keep_blank_values=True)
    path = u.path.rstrip("/")
    if host in YOUTUBE:
        if path == "/watch":
            ids = qs.get("v", [])
            require(len(ids) == 1, "请提供唯一的视频编号")
            key = ids[0]
        else:
            pat = r"/([^/]+)" if host == "youtu.be" else r"/(?:embed|shorts|live)/([^/]+)"
            m = re.fullmatch(pat, path)
            require(m, "请使用单条 YouTube 链接，播放列表请先展开")
            key = m[1]
        require(re.fullmatch("[a-zA-Z0-9_-]{11}", key), "YouTube 编号无效")
        return "Youtube", "https://www.youtube.com/watch?v=" + key
    if host in BILI:
        m = re.fullmatch(r"/video/(" + BV + r")", path)
        if m:
            pages = qs.get("p", ["1"])
            require(len(pages) == 1 and re.fullmatch(r"[1-9]\d{0,4}", pages[0]), "分 P 不明确")
            suffix = "?p=" + pages[0] if pages != ["1"] else ""
            return "Bilibili", "https://www.bilibili.com" + path + suffix
        require(re.fullmatch(r"/cheese/play/ep[1-9]\d*", path),
                "请提供明确的 B 站视频或单集链接，整课请按目录分集处理")
        return "Bilibili", "https://www.bilibili.com" + path
    require(host in extra, "尚未授权该站点。可指定 --site 完整域名，或导入已下载视频")
    require(path and not u.query and not u.fragment, "其他站点仅接受无签名、无查询参数的公开原始链接")
    return "Web", urlunsplit(("https", host, path, "", ""))


def identify(source, *, extra=(), audio_index=0):
    raw = str(source).strip()
    if re.fullmatch(BV, raw):
        raw = "https://www.bilibili.com/video/" + raw
    if "://" in raw:
        site, url = public_link(raw, extra)
        identity, file = url, None
    else:
        file = Path(raw).expanduser().resolve()
        require(file.is_file() and file.suffix.lower() in LOCAL_SUFFIXES, "请提供支持的音视频文件或来源链接")
        site, url, identity = "Local", "", fingerprint(file)
    require(isinstance(audio_index, int) and not isinstance(audio_index, bool) and audio_index >= 0,
            "音轨序号无效")
    uid = digest(f"{site}\n{identity}\n{audio_index}".encode())[:24]
    return {"id": uid, "site": site, "url": url, "identity": identity,
            "audio_index": audio_index}, file


def _yt(cookies=None):
    cmd = [tool("yt-dlp"), "--ignore-config", "--no-cache-dir", "--no-progress",
           "--no-color", "--socket-timeout", "25", "--retries", "2", "--extractor-retries", "1",
           "--encoding", "utf-8", "--no-js-runtimes"]
    if tool("node", False):
        cmd += ["--js-runtimes", "node:" + tool("node")]
    elif tool("deno", False):
        cmd += ["--js-runtimes", "deno:" + tool("deno")]
    if cookies:
        require(cookies in ("chrome", "edge", "firefox"), "浏览器不支持")
        cmd += ["--cookies-from-browser", cookies]
    return cmd


def download(source, folder, *, browser=None, expected=None):
    """Get one authorized item. Keep partial downloads for yt-dlp --continue."""
    folder.mkdir(parents=True, exist_ok=True)
    require(not any(p.is_symlink() or p.resolve().parent != folder.resolve()
                    for p in folder.iterdir()), "下载缓存含链接，请核实工作目录")
    if "/cheese/play/" in source["url"]:
        require(expected is not None and number(expected) > 0, "课程需独立核实正片时长，请指定 --expected")
    fields = "%(.{id,title,duration,uploader,upload_date,filepath,availability,live_status})j"
    cmd = _yt(browser) + [
        "--no-playlist", "--no-simulate", "--max-downloads", "1",
        "--no-overwrites", "--continue", "--abort-on-unavailable-fragments",
        "--no-keep-fragments", "--no-write-info-json", "--no-write-thumbnail",
        "--match-filter", "!is_live", "--ffmpeg-location", str(Path(tool("ffmpeg")).parent),
        "-f", "bv*[height<=1080]+ba/b[height<=1080]/bv+ba/b", "--merge-output-format", "mkv",
        "-o", "video.%(ext)s", "--print", "after_move:" + fields, "--", source["url"]]
    # --max-downloads 1 raises MaxDownloadsReached (101) even after a valid
    # after_move event. Require that event, expected metadata and a real file below.
    out = run(cmd, cwd=folder, timeout=7200, label="获取完整视频", success=(0, 101))
    lines = out.strip().splitlines()
    require(len(lines) == 1, "未取得唯一成片，可能为直播、合集或受限内容")
    meta = json.loads(lines[0])
    require(meta.get("live_status") not in ("is_live", "is_upcoming", "post_live")
            and meta.get("availability") not in ("premium_only", "subscriber_only", "needs_auth")
            and not re.search(r"试看|付费预览|仅预览|trailer only", meta.get("title") or "", re.I),
            "直播、试看或权限不足，停止正式整理")
    if source["site"] == "Youtube":
        require(meta.get("id") == source["url"].split("=")[-1], "下载编号与来源不符")
    if source["site"] == "Bilibili":
        link = urlsplit(source["url"])
        key = link.path.rsplit("/", 1)[-1]
        if key.startswith("BV"):
            part = parse_qs(link.query).get("p", ["1"])[0]
            ids = {key + "_p" + part}
            if part == "1":
                ids.add(key)
        else:
            ids = {key, key[2:]}
        require(str(meta.get("id")) in ids, "下载集次或分 P 与来源不符")
    path = (folder / meta["filepath"]).resolve(strict=True)
    require(path.parent == folder.resolve() and path.stem == "video" and path.suffix in SUFFIXES
            and not (folder / meta["filepath"]).is_symlink(), "下载成片位置无效")
    duration = number(meta.get("duration") or (expected if source["site"] == "Web" else None),
                      "缺少来源时长，需人工核实")
    require(duration > 0, "没有来源时长")
    day = meta.get("upload_date") or ""
    return path, {"title": meta.get("title") or "标题待核实", "author": meta.get("uploader") or "作者不详",
                  "date": f"{day[:4]}-{day[4:6]}-{day[6:]}" if re.fullmatch(r"\d{8}", day) else "日期不详",
                  "external_id": meta.get("id"), "expected": duration,
                  "anonymous": browser is None, "availability": meta.get("availability")}


def captions(source, media, *, lang=None, automatic=False, browser=None):
    """List language codes or retrieve one timed text without a second video download."""
    require(source["site"] in ("Bilibili", "Youtube") and "/cheese/" not in source["url"],
            "站点字幕仅适用于已核片的 B 站普通视频和 YouTube 单片")
    expected, _ = identify(source["url"], audio_index=source["audio_index"])
    require(source == expected and media.get("external_id"), "请先核实站点及原片编号")
    code = r"[a-zA-Z]{2,8}(?:[-_][a-zA-Z0-9]{1,12}){0,3}"
    require(not automatic or lang, "请选择需要的自动字幕语种")
    def usable(k):
        return len(k) <= 32 and re.fullmatch(code, k) and k.lower() not in ("all", "danmaku", "live_chat")
    require(lang is None or usable(lang),
            "请一次选择一个已列出的字幕语种")
    cmd = _yt(browser) + ["--no-playlist", "--skip-download", "--no-write-info-json"]
    if lang is None:
        cmd += ["--simulate", "--write-subs", "--write-auto-subs",
                "--print", "%(.{id,duration,subtitles,automatic_captions})j"]
    else:
        cmd += ["--no-simulate", "--write-auto-subs" if automatic else "--write-subs",
                "--sub-langs", lang, "--sub-format", "srt/vtt", "-o", "caption.%(ext)s",
                "--print", "%(.{id,duration})j"]
    # Only whitelisted language codes leave this function. Subtitle URLs may be signed.
    with TemporaryDirectory() as temp:
        data = json.loads(run(cmd + ["--", source["url"]], cwd=Path(temp), timeout=180,
                              label="读取站点字幕"))
        require(data.get("id") == media["external_id"] and
                duration_ok(number(data.get("duration")), media["duration"]),
                "站点字幕所属的原片或时长有变化，暂停导入")
        if lang is None:
            return {key: sorted(k for k, values in (data.get(key) or {}).items()
                                if usable(k) and any(x.get("ext") in ("srt", "vtt") for x in values))
                    for key in ("subtitles", "automatic_captions")}
        files = [p for p in Path(temp).iterdir() if p.is_file() and not p.is_symlink()
                 and p.name in {f"caption.{lang}.srt", f"caption.{lang}.vtt"}]
        require(len(files) == 1 and files[0].stat().st_size <= 32*1024*1024,
                "未取得唯一可用的 SRT 或 VTT，可改用本地转写")
        return files[0].read_text(encoding="utf-8-sig")


def playlist(url, limit=100, browser=None):
    """List only. Require the caller to review the entries before starting a batch."""
    u = urlsplit(url)
    require(u.scheme == "https" and u.netloc in YOUTUBE | BILI and 1 <= limit <= 500,
            "只支持明确的 YouTube 或 B 站目录，数量上限 500")
    require(not re.search(r"(?i)token|sign|key=|cookie|auth", u.query), "请使用公开目录链接")
    cmd = _yt(browser) + ["--flat-playlist", "--yes-playlist", "--skip-download",
                          "--playlist-end", str(limit + 1), "-J", "--", url]
    data = json.loads(run(cmd, timeout=180, label="读取目录"))
    items = data.get("entries", [])
    require(0 < len(items) <= limit and (data.get("playlist_count") or len(items)) == len(items),
            "未取得完整目录或数量超过本次上限，请按集确认")
    result = []
    for item in items:
        require(isinstance(item, dict), "存在不可访问集次，请先核实目录")
        raw = item.get("webpage_url") or item.get("url") or ""
        _, link = public_link(raw)
        require(link not in result, "目录中存在重复或未识别的分集")
        result.append(link)
    return result
