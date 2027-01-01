"""Standalone application and standard input/output tools for AI clients."""
import argparse
import json
import os
import time
from pathlib import Path
import sys

SCRIPTS = Path(__file__).resolve().parent
# Isolated and embedded Python don't implicitly add the script's directory.
sys.path.insert(0, str(SCRIPTS))
from video_learning import jobs, speakers  # noqa: E402
from video_learning.core import Problem, lock, read, require  # noqa: E402
from video_learning.desk import APP_ID, assessment, batch, bridge, connections, library_gate, modules, server, storage_dir  # noqa: E402
from video_learning.desk.remote import Worker  # noqa: E402
from video_learning.desk.maintenance import apply_installation  # noqa: E402
from video_learning.desk.service import Workspace, export  # noqa: E402
from video_learning.desk.tasks import LIVE, Tasks  # noqa: E402

VERSION = read(SCRIPTS/"video_learning"/"desk"/"version.json")["version"]
RPC = ("componentPlan","verifyComponents","install","selectModel","local","preview","tasks","cancel","updates",
       "plan","send","reviewPlan","sendReview","applyReview","autoCorrect","testProfile","changeProfile",
       "link","links","position","attempts","recovery","resume","resumeOrdinary","recoveryDraft","retryPart")
CONFIRM = ("send","sendReview","changeProfile","install","applyReview","autoCorrect","recoveryDraft","resumeOrdinary","retryPart")


def connection_flags(p):
    p.add_argument("--profile",help="工作台生成的可撤销授权编号")
    p.add_argument("--allow-notes",action="store_true",help="开放追加笔记")
    p.add_argument("--episode",action="append",help="只开放此节目，可重复指定")
    p.add_argument("--analysis",action="store_true",help="开放评分、订正记录和文字导出")
    p.add_argument("--allow-correction",action="store_true",help="允许本机自动订正并另存稿件，包含分析权限")
    p.add_argument("--allow-input",action="append",type=Path,help="允许从指定文件或目录本地转写，可重复指定")
    p.add_argument("--allow-links",action="store_true",help="允许下载受支持的视频链接和 BV 号并在本机处理")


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
    connection_flags(sub.add_parser("config",help="输出当前安装的 MCP 配置"))
    m = sub.add_parser("mcp",help="用标准输入输出提供本机工具，默认只读")
    connection_flags(m)
    sub.add_parser("modules",help="列出模块、权限及操作")
    b = sub.add_parser("batch",help="混合处理文件、目录、单集链接或 BV 号")
    b.add_argument("sources",nargs="+")
    b.add_argument("--recursive",action="store_true",help="包含子目录，跳过链接和隐藏目录")
    b.add_argument("--preview",action="store_true",help="预检，不下载、不入库")
    b.add_argument("--only",action="store_true",help="仅导入")
    b.add_argument("--lang",default="auto")
    b.add_argument("--speakers",help="auto、固定人数或预计范围，例如 2-6")
    b.add_argument("--series",default="")
    b.add_argument("--request-id",help="同一批重试使用同一编号，复用最近任务")
    r = sub.add_parser("rpc",help="通过本机工作台调用独立模块，参数为标准输入 JSON 对象")
    r.add_argument("operation",choices=RPC)
    r.add_argument("--confirm",action="store_true",help="确认本次有副作用的操作")
    for command, help_text in (("scores","按维度评价多路结果"),("changes","导出全文订正和评分记录")):
        q = sub.add_parser(command,help=help_text)
        q.add_argument("uid")
        q.add_argument("--track")
        q.add_argument("--reference",help="同一时间轴的人工参考稿版本号")
        if command=="changes":
            q.add_argument("--format",choices=("md","json"),default="md")
    a = sub.add_parser("import",help="导入本地文件或单条公开视频")
    a.add_argument("source")
    a.add_argument("--lang",default="auto")
    a.add_argument("--series",default="")
    a.add_argument("--speakers",help="auto、固定人数或预计范围，例如 2-6")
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
    args.append("mcp")
    if a.action=="config":
        if a.profile:
            connections.load(a.state,a.home,a.profile)
            args.extend(["--profile",a.profile])
        for name in ("allow_notes","analysis","allow_correction","allow_links"):
            if getattr(a,name):
                args.append("--"+name.replace("_","-"))
        for uid in a.episode or []:
            args.extend(["--episode",uid])
        for path in a.allow_input or []:
            args.extend(["--allow-input",str(batch.checked_path(str(path), None))])
    return {"mcpServers":{APP_ID:{"command":str(exe),"args":args}}}


def params():
    try:
        raw = b"" if sys.stdin.isatty() else sys.stdin.buffer.read(10_000_001)
        require(len(raw)<=10_000_000,"请求超过 10 MB")
        data = json.loads(raw or b"{}")
    except (ValueError,UnicodeError) as exc:
        raise Problem("请从标准输入提供 UTF-8 JSON 对象") from exc
    require(isinstance(data,dict),"参数需要为 JSON 对象")
    return data


def execute(a):
    apply_installation(a,SCRIPTS.parent)
    a.home = a.home.expanduser().resolve() if a.home else jobs.home()
    a.state = a.state.expanduser().resolve() if a.state else storage_dir(Path.home().resolve())
    if a.action == "modules":
        return {"version":VERSION, "commands":list(parser()._subparsers._group_actions[0].choices),
                "rpc":RPC, "confirm":CONFIRM, "mcpDefault":[x["name"] for x in bridge.methods()],
                "mcpOptions":["--profile","--episode","--analysis","--allow-correction","--allow-notes","--allow-input","--allow-links"]}
    if a.action == "config":
        result = client(a)
        if a.profile:
            connections.attach(a)
        modules.Modules(None,None,a)
        return result
    background = a.action in (None,"serve","open")

    def create():
        return Workspace(a.home,a.state,inherit=not a.isolated,background=background)

    if background:
        return server.serve(a.home,a.state,a.action!="serve",create,VERSION,client(a))
    spec = client(a)["mcpServers"][APP_ID]
    worker = Worker(a.home,a.state,VERSION,spec["command"],spec["args"][:-1])
    if a.action=="rpc":
        require(a.operation not in CONFIRM or a.confirm, "请核对操作和参数，确认后加 --confirm")
        return worker.call(a.operation,params())
    if a.action=="scores":
        return assessment.report(a.home,a.uid,a.track,a.reference)
    if a.action=="changes":
        return assessment.export(a.home,a.uid,a.track,a.reference,fmt=a.format)
    if a.action=="batch":
        options = dict(mode="only" if a.only else "local",lang=a.lang,series=a.series,
                       **speakers.cli_options(a.speakers))
        return batch.execute(a.sources,options,None if a.preview else worker.submit,a.request_id,
                             recursive=a.recursive,exclude=(a.home,a.state))
    app = create()
    if a.action == "mcp":
        check = connections.attach(a) if a.profile else None
        return bridge.loop(app.catalog,VERSION,a.allow_notes,modules.Modules(app,worker,a),check)
    if a.action=="doctor":
        return app.settings()
    if a.action=="list":
        return app.catalog.listing()
    if a.action=="call":
        payload = params()
        target = {"newSeries":app.catalog.make_series,"series":app.catalog.update_series,
                  "editItem":app.catalog.edit_item,"importText":app.import_text,"detail":app.detail,
                  "worksheet":app.review.worksheet,"receiveReview":app.review.receive}
        handler = target.get(a.operation) or getattr(app.catalog,a.operation)
        if a.operation in ("detail","worksheet"):
            return handler(**payload)
        with library_gate(a.home), lock(a.state):
            return handler(**payload)
    if a.action=="export":
        return {"content":export(a.home,a.uid,a.track or app.detail(a.uid)["track"],a.format)}
    if a.action=="import":
        source = a.source if "://" in a.source or a.source.startswith("BV") else Path(a.source)
        options = dict(series=a.series,lang=a.lang,mode="only" if a.only else "local",
                       **speakers.cli_options(a.speakers))
        # Only one writer may reconcile or update tasks.json. Do not start a
        # persistent background server just to handle a synchronous import.
        if server.active(worker.entry):
            task_id = worker.submit(source, options)["task"]
            while True:
                job = next((j for j in worker.call("tasks", {}) if j["id"]==task_id),None)
                require(job, "未找到任务回执，请核对工作台记录")
                if job["state"] not in LIVE:
                    break
                time.sleep(.5)
        else:
            with library_gate(a.home), lock(app.catalog.base/"worker"), lock(a.state):
                tasks = Tasks(app.catalog.base,background=False)
                tasks.submit(source.name if isinstance(source,Path) else "链接导入",
                             lambda progress: app.prepare(source,options,progress))
                job = tasks.run_next()
        result = dict(id=job["episode"],task=job["id"],message=job["message"],
                      elapsed=job.get("elapsed"),lanes=job.get("lanes",[]))
        if job["state"]!="done":
            result.update(ok=False,error=job["message"])
        return result


def main():
    if sys.stdout is not None:
        sys.stdout.reconfigure(encoding="utf-8")
    try:
        value = execute(parser().parse_args())
        if value is not None:
            print(json.dumps(value, ensure_ascii=False, indent=2))
            if isinstance(value,dict) and value.get("ok") is False:
                return 2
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
