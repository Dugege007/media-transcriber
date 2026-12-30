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

HERE = Path(__file__).resolve().parent
APP = HERE / "app"
RUNTIME_URL = "https://www.python.org/ftp/python/3.14.11/python-3.14.11-embed-amd64.zip"
RUNTIME_SHA = "52b9775fe08eb7344068fb2ea161482cd78fdccbbe921603271cd60aaaec5964"
CORE = "__init__ core diarizer editions jobs media sources speakers tracks windows".split()
DESK = "__init__ bridge catalog components credentials identity online providers reconcile review server service tasks timing vectors".split()
STATIC = "index.html ui.css logo.svg icons.js app.js library.js setup.js ingest.js reading.js profiles.js speech.js review.js".split()
DOCS = ["README.md", "CHANGELOG.md", "media-transcriber/SKILL.md"]
TESTS = ("support.py", "test_media.py", "test_studio_desk.py", "test_studio_profiles.py",
         "test_studio_release.py", "test_studio_speech.py", "test_video_learning_windows.py")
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
    paths = ["studio.py"] + [f"video_learning/{m}.py" for m in CORE]
    paths += [f"video_learning/desk/{m}.py" for m in DESK]
    paths += [f"video_learning/desk/{m}.json" for m in ("version","packages")]
    paths += [f"video_learning/desk/static/{p}" for p in STATIC]
    out = {"app/"+p:source_file(APP/p,APP) for p in paths}
    out.update({p:source_file(HERE/p,HERE) for p in DOCS})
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


def build(out, runtime_file=None):
    out.mkdir(parents=True,exist_ok=True)
    base=sources()
    shortcut=source_file(HERE/"shortcut.py",HERE)
    source={**base, "shortcut.py":shortcut, "build.py":source_file(HERE/"build.py",HERE),
            "smoke.py":source_file(HERE/"smoke.py",HERE)}
    source.update({"tests/"+f: source_file(HERE/"tests"/f, HERE) for f in TESTS})
    results=[archive(out,PREFIX+"-源码",source)]
    if runtime_file:
        portable={**base,**runtime(runtime_file),"app/shortcut.py":shortcut,"media-transcriber.ico":icon(),
                  "打开音视频转写助手.cmd":launcher("studio.py"," --isolated open"),
                  "创建桌面快捷方式.cmd":launcher("shortcut.py")}
        results.append(archive(out,PREFIX+"-Windows-x64",portable))
    return results


if __name__=="__main__":
    p=ArgumentParser(description="构建音视频转写助手")
    p.add_argument("--out",type=Path,required=True,help="构建目录")
    p.add_argument("--runtime",type=Path,help=RUNTIME_URL)
    a=p.parse_args()
    print(json.dumps(build(a.out,a.runtime),ensure_ascii=False,indent=2))
