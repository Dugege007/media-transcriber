"""Build portable Windows and clean source archives from an explicit file list.

The Windows runtime must be supplied as the official unmodified embed package.
Build locally with Python 3.14 and Pillow. End users need neither installed.
"""
from argparse import ArgumentParser
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app"
RUNTIME_URL = "https://www.python.org/ftp/python/3.14.11/python-3.14.11-embed-amd64.zip"
RUNTIME_SHA = "52b9775fe08eb7344068fb2ea161482cd78fdccbbe921603271cd60aaaec5964"
CORE = "__init__ core diarizer editions fragments jobs media sources sounds speakers tracks windows".split()
DESK = ("__init__ assessment batch bridge catalog components connections credentials identity maintenance modules "
        "online providers reconcile remote review server service tasks timing updates vectors").split()
STATIC = ("index.html ui.css logo.svg icons.js app.js library.js setup.js ingest.js reading.js "
          "profiles.js speech.js review.js connections.js updates.js").split()
DOCS = ("README.md", "CHANGELOG.md", "docs/guide.md", "docs/development.md",
        "docs/media-transcriber/SKILL.md")
TESTS = ("support.py", "test_assessment.py", "test_batch.py", "test_components.py","test_connections.py",
         "test_maintenance.py", "test_updates.py", "test_media.py", "test_studio_desk.py", "test_studio_profiles.py",
         "test_studio_release.py", "test_studio_speech.py", "test_video_learning_windows.py")
DESK += ["recorder", "recording_notes", "wasapi", "programme", "player", "local_clock"]
DESK += ["grouping","journal","resume","partial"]
DESK += ["learning", "learn_audio", "learn_hints", "learn_terms", "learn_backup"]
DESK += ["record_store", "smart_recorder", "wave_match", "record_edit", "record_delivery"]
STATIC += ["recorder.js", "recorder.css", "smart-recording.js", "record-review.js"]
STATIC += ["learning.js","learn-terms.js","learn-control.js"]
CHROME = ("manifest.json sources.json open.js panel.html panel.css panel.mjs candidates.mjs audio.mjs "
          "guard.mjs capture.html capture.mjs take.mjs take-ui.mjs podcast.mjs podcast-ui.mjs").split()
TESTS += ("test_recorder.py", "test_recording_notes.py", "test_wasapi.py", "test_programme.py")
TESTS += ("test_smart_recorder.py", "test_record_edit.py", "test_record_delivery.py", "test_player.py")
TESTS += ("test_transcription_timing.py", "test_transcription_recovery.py", "test_speaker_groups.py")
TESTS += ("test_partial.py",)
TESTS += ("test_learning.py",)
TESTS += ("test_local_clock.py", "test_tab_audio.py", "test_web_audio.mjs", "test_podcast.mjs")
VERSION = json.loads((APP / "video_learning/desk/version.json").read_text(encoding="utf-8"))["version"]
PREFIX = "media-transcriber-" + VERSION


def source_file(path, parent):
    if path.is_symlink() or not path.resolve(strict=True).is_relative_to(parent.resolve()):
        raise ValueError("源码路径异常")
    text = path.read_text(encoding="utf-8")
    if re.search(r"(?i)([a-z]:[\\/]+users[\\/]|/[h]ome/[^/]+/|sk-[a-z0-9_-]{18,}|BEGIN \w+ PRIVATE KEY)", text):
        raise ValueError("请核对个人配置 " + path.name)
    return text.replace("\r\n","\n").encode()


def sources():
    if not re.fullmatch(r"\d+\.\d+\.\d+", VERSION):
        raise ValueError("版本号无效")
    paths = ["studio.py", "shortcut.py", "maintenance.py"] + [f"video_learning/{m}.py" for m in CORE]
    paths += [f"video_learning/desk/{m}.py" for m in DESK]
    paths += [f"video_learning/desk/{m}.json" for m in ("version","packages")]
    paths += [f"video_learning/desk/static/{p}" for p in STATIC]
    out = {"app/"+p:source_file(APP/p,APP) for p in paths}
    out.update({p:source_file(ROOT/p,ROOT) for p in DOCS})
    out.update({"chrome/"+p:source_file(ROOT/"chrome"/p,ROOT/"chrome") for p in CHROME})
    if json.loads(out["chrome/manifest.json"])["version"] != VERSION:
        raise ValueError("扩展版本与工作台不一致")
    return out


def icon():
    # Programmatic vector strokes matching the UI mark. Only used while building the ZIP.
    from PIL import Image, ImageDraw
    im=Image.new("RGBA",(560,560))
    draw=ImageDraw.Draw(im)
    draw.rounded_rectangle((0,0,559,559),radius=160,fill="#136C62")
    draw.polygon([(90,320),(165,334),(233,369),(296,381),(380,366),(470,320),
                  (401,394),(339,432),(282,445),(225,440),(160,399)],fill="#9be4be")
    for x,y,stop in [(130,230,270),(210,160,300),(290,110,340),(370,190,310),(450,230,260)]:
        draw.rounded_rectangle((x-22,y-22,x+22,stop+22),radius=22,fill="white")
    data=BytesIO()
    im.save(data,format="ICO",sizes=[(n,n) for n in (16,24,32,48,64,128,256)])
    return data.getvalue()


def runtime(path):
    raw=path.read_bytes()
    if sha256(raw).hexdigest()!=RUNTIME_SHA:
        raise ValueError("嵌入式 Python 包不匹配，请核对 " + RUNTIME_URL)
    with ZipFile(BytesIO(raw)) as pack:
        if not {"pythonw.exe","python.exe","python314._pth","python314.zip","LICENSE.txt"} <= set(pack.namelist()):
            raise ValueError("运行时不完整")
        return {"runtime/"+k:pack.read(k) for k in pack.namelist() if not k.endswith("/")}


def launcher(script, flags=""):
    # The desktop shortcut targets pythonw directly. These wrappers only serve first launch.
    return ('@echo off\r\nsetlocal DisableDelayedExpansion\r\n'
            'if not exist "%~dp0runtime\\pythonw.exe" goto missing\r\n'
            'if not exist "%~dp0app\\'+script+'" goto missing\r\n'
            'start "" "%~dp0runtime\\pythonw.exe" -B -X utf8 "%~dp0app\\'+script+'"'+flags+'\r\n'
            'exit /b 0\r\n:missing\r\necho Extract all files from the ZIP before launching.\r\n'
            'pause\r\nexit /b 1\r\n').encode("ascii")


def archive(out, name, files):
    dest=out/(name+".zip")
    entries={**files,"SHA256.json":(json.dumps({k:sha256(v).hexdigest() for k,v in files.items()},
             sort_keys=True,ensure_ascii=False,indent=2)+"\n").encode()}
    data=BytesIO()
    with ZipFile(data,"w") as z:
        for k,v in sorted(entries.items()):
            if any(p in ("", ".", "..") for p in k.split("/")) or "\\" in k or ":" in k:
                raise ValueError("打包路径无效")
            z.writestr(ZipInfo(name+"/"+k,(2026,1,1,0,0,0)),v,compress_type=ZIP_DEFLATED,compresslevel=7)
    payload=data.getvalue()
    with ZipFile(BytesIO(payload)) as z:
        if z.testzip() or len(z.infolist())!=len(entries):
            raise ValueError("回读失败")
    if dest.exists():
        if dest.read_bytes()!=payload:
            raise FileExistsError("已有其他构建，请更换输出目录 " + str(dest))
    else:
        with dest.open("xb") as target:
            target.write(payload)
    return {"file":str(dest),"sha256":sha256(payload).hexdigest(),"files":len(entries),"bytes":len(payload)}


ASSETS = {"source":"-源码.zip", "portable":"-Windows-x64.zip", "setup":"-Windows-x64-Setup.exe"}


def release_files(out, commit):
    if commit is not None and not re.fullmatch(r"[0-9a-f]{40}",commit):
        raise ValueError("请提供完整提交哈希")
    assets = []
    for kind, suffix in ASSETS.items():
        path = out/(PREFIX+suffix)
        if not path.is_file() or path.is_symlink() or not path.stat().st_size:
            raise ValueError("缺少有效附件 " + path.name)
        data = path.read_bytes()
        assets.append(dict(name=path.name, kind=kind, bytes=len(data), sha256=sha256(data).hexdigest()))
    manifest = dict(schema=1, repository="Dugege007/media-transcriber", version=VERSION, commit=commit,
                    platform="Windows-x64", channel="candidate", signed=False, assets=assets)
    return {"SHA256SUMS.txt":"".join(a["sha256"]+"  "+a["name"]+"\n" for a in assets).encode(),
            "release.json":(json.dumps(manifest, ensure_ascii=False, indent=2)+"\n").encode()}


def verify_release(out, commit=None):
    record = json.loads((out/"release.json").read_bytes())
    for name, data in release_files(out,commit if commit is not None else record["commit"]).items():
        path = out/name
        if path.is_symlink() or path.read_bytes() != data:
            raise ValueError("候选包、摘要或版本信息不匹配 " + name)
    return record


def build(out, runtime_file=None, commit=None):
    out.mkdir(parents=True,exist_ok=True)
    base=sources()
    source=base.copy()
    source.update({p:source_file(ROOT/p,ROOT) for p in
                   ("tools/build.py","tools/smoke.py","tools/browser_checks.py","tools/podcast_checks.py",
                    "tools/transcription_checks.py","tools/learning_checks.py",
                    "tools/installer.py","tools/installer.cs",
                    "tools/player.py","tools/player.cs","tools/clocks.cs","tools/clock_samples.cs")})
    source.update({"tests/"+f: source_file(ROOT/"tests"/f, ROOT) for f in TESTS})
    results=[archive(out,PREFIX+"-源码",source)]
    if runtime_file:
        embedded=runtime(runtime_file)
        if __package__:
            from .installer import build_manager, build_installer
            from .player import build_player
        else:
            from installer import build_manager, build_installer
            from player import build_player
        ico=icon()
        portable={**base,**embedded,"media-transcriber.ico":ico,
                  "app/video_learning/desk/player.exe":build_player(),
                  "维护音视频转写助手.exe":build_manager(ico),
                  "打开音视频转写助手.cmd":launcher("studio.py"," --isolated open"),
                  "创建桌面快捷方式.cmd":launcher("shortcut.py")}
        results.append(archive(out,PREFIX+"-Windows-x64",portable))
        results.append(build_installer(Path(results[-1]["file"])))
        metadata = release_files(out,commit)
        for name, data in metadata.items():
            path = out/name
            if path.is_symlink() or path.exists() and path.read_bytes()!=data:
                raise FileExistsError("请更换输出目录，已有其他校验清单")
        for name, data in metadata.items():
            path = out/name
            if not path.exists():
                with path.open("xb") as stream:
                    stream.write(data)
        record = verify_release(out,commit)
        if [a["sha256"] for a in record["assets"]] != [r["sha256"] for r in results]:
            raise ValueError("候选包在构建期间发生变化")
    return results


if __name__=="__main__":
    p=ArgumentParser(description="构建音视频转写助手")
    p.add_argument("--out",type=Path,required=True,help="构建目录")
    p.add_argument("--runtime",type=Path,help=RUNTIME_URL)
    p.add_argument("--commit",help="已核实的 40 位提交哈希，写入三包候选清单")
    p.add_argument("--verify",action="store_true",help="只复核同版本三包的文件名、尺寸、摘要和候选清单")
    a=p.parse_args()
    if a.verify and a.runtime or a.commit and not (a.runtime or a.verify):
        p.error("三包构建请提供 --runtime，复核请只用 --verify")
    result = verify_release(a.out,a.commit) if a.verify else build(a.out,a.runtime,a.commit)
    print(json.dumps(result,ensure_ascii=False,indent=2))
