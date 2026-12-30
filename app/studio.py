"""Standalone application and standard input/output tools for AI clients."""
import argparse
import json
import os
from pathlib import Path
import sys

SCRIPTS = Path(__file__).resolve().parent
# Isolated and embedded Python don't implicitly add the script's directory.
sys.path.insert(0, str(SCRIPTS))
from video_learning import jobs  # noqa: E402
from video_learning.core import Problem, read, require  # noqa: E402
from video_learning.desk import APP_ID, bridge, server, storage_dir  # noqa: E402
from video_learning.desk.catalog import Catalog  # noqa: E402
from video_learning.desk.service import Workspace, export  # noqa: E402

VERSION = read(SCRIPTS/"video_learning"/"desk"/"version.json")["version"]


def parser():
    p = argparse.ArgumentParser(description="音视频转写助手 · Media Transcriber")
    p.add_argument("--home",type=Path,help="资料库位置")
    p.add_argument("--state",type=Path,help="本机组件与配置位置")
    p.add_argument("--isolated",action="store_true",help="只使用本应用安装的音视频程序和模型")
    sub = p.add_subparsers(dest="action")
    sub.add_parser("open",help="启动或重新打开本机工作台")
    sub.add_parser("serve",help="仅启动本机服务")
    sub.add_parser("doctor",help="检查运行环境")
    sub.add_parser("list",help="列出资料、系列和手记")
    sub.add_parser("config",help="输出当前安装的 MCP 配置")
    m = sub.add_parser("mcp",help="用标准输入输出提供本机工具，默认只读")
    m.add_argument("--allow-notes",action="store_true",help="同时开放添加笔记")
    a = sub.add_parser("import",help="导入本地文件或单条公开视频")
    a.add_argument("source")
    a.add_argument("--lang",default="auto")
    a.add_argument("--series",default="")
    a.add_argument("--speakers",help="auto 或数字")
    a.add_argument("--only", action="store_true",help="只保存原件和音轨")
    q = sub.add_parser("call",help="从标准输入接收单个 JSON 对象")
    q.add_argument("operation",choices=["newSeries","series","detail","editItem","label","match","manage",
                                        "switch","correct","note","importText","worksheet","receiveReview"])
    q = sub.add_parser("export")
    q.add_argument("uid")
    q.add_argument("--track")
    q.add_argument("--format",default="md",choices=("md","srt"))
    return p


def client(a):
    exe = Path(sys.executable)
    if exe.name.lower()=="pythonw.exe":
        exe = exe.with_name("python.exe")
    args = ["-B","-X","utf8",str(SCRIPTS/"studio.py"),"--home",str(a.home),"--state",str(a.state)]
    if a.isolated:
        args.append("--isolated")
    return {"mcpServers":{APP_ID:{"command":str(exe),"args":[*args,"mcp"]}}}


def execute(a):
    a.home = a.home.expanduser().resolve() if a.home else jobs.home()
    a.state = a.state.expanduser().resolve() if a.state else storage_dir(Path.home().resolve())
    if a.action == "mcp":
        return bridge.loop(Catalog(a.home),VERSION,a.allow_notes)
    if a.action == "config":
        return client(a)
    background = a.action in (None,"serve","open")

    def create():
        return Workspace(a.home,a.state,inherit=not a.isolated,background=background)

    if background:
        return server.serve(a.home,a.state,a.action!="serve",create,VERSION,client(a))
    app = create()
    if a.action=="doctor":
        return app.settings()
    if a.action=="list":
        return app.catalog.listing()
    if a.action=="call":
        payload = json.loads(sys.stdin.buffer.read(10_000_001))
        require(isinstance(payload,dict),"参数需要为 JSON 对象")
        target = {"newSeries":app.catalog.make_series,"series":app.catalog.update_series,
                  "editItem":app.catalog.edit_item,"importText":app.import_text,"detail":app.detail,
                  "worksheet":app.review.worksheet,"receiveReview":app.review.receive}
        handler = target.get(a.operation) or getattr(app.catalog,a.operation)
        return handler(**payload)
    if a.action=="export":
        return {"content":export(a.home,a.uid,a.track or app.detail(a.uid)["track"],a.format)}
    if a.action=="import":
        count = 0 if a.speakers=="auto" else int(a.speakers) if a.speakers else None
        source = a.source if "://" in a.source or a.source.startswith("BV") else Path(a.source)
        result = {}
        def update(note, uid=None):
            if uid:
                result["id"] = uid
        result["message"] = app.prepare(source,dict(series=a.series,speakers=count,lang=a.lang,
                                                    mode="only" if a.only else "local"),update)
        return result


def main():
    if sys.stdout is not None:
        sys.stdout.reconfigure(encoding="utf-8")
    try:
        value = execute(parser().parse_args())
        if value is not None:
            print(json.dumps(value, ensure_ascii=False, indent=2))
        return 0
    except Exception as exc:
        why = str(exc) if isinstance(exc, Problem) else "无法完成操作，请检查参数、组件和目录权限"
        if sys.stdout is None and os.name=="nt":
            import ctypes
            ctypes.windll.user32.MessageBoxW(None,why,"音视频转写助手",16)
        else:
            print(json.dumps({"error":why},ensure_ascii=False))
        return 2


if __name__ == "__main__":
    sys.exit(main())
