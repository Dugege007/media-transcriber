"""Connection profiles are local grants, independent of client-managed configuration."""
from copy import deepcopy
from base64 import b64encode
from io import BytesIO
import json
import os
from pathlib import Path
import re
import subprocess
from uuid import uuid4
import shutil
import tempfile
from zipfile import ZipFile

from ..core import child, digest, encoded, fingerprint, lock, read, require, save
from . import APP_ID, batch

ROOT = Path(__file__).resolve().parents[3]
SKILL = ROOT/"docs"/APP_ID/"SKILL.md"
FLAGS = ("analysis","allow_correction","allow_notes","allow_links")


def owner():
    return os.environ.get("MEDIA_TRANSCRIBER_OWNER") or digest(encoded(str(ROOT)))[:32]


def connection_file(state, profile):
    require(isinstance(profile,str) and re.fullmatch("[a-f0-9]{32}",profile), "连接编号无效")
    return child(state,"connections",profile+".json")


def load(state, home, profile):
    data = read(connection_file(state,profile))
    require(data.get("id")==profile and data.get("owner")==owner() and data.get("appRoot")==str(ROOT)
            and data.get("home")==str(home) and data.get("active") is True,
            "授权已失效或安装已变化，请从工作台重新创建")
    return data


def attach(args):
    current = load(args.state,args.home,args.profile)
    flags = current["flags"]
    args.incoming = flags.get("incoming",False)
    for key in FLAGS+("episode","allow_input"):
        require(not getattr(args,key), "受管连接不允许附加权限")
        setattr(args,key,flags[key])

    def validate():
        require(load(args.state,args.home,args.profile) == current, "授权已变更，请重连")
    return validate


class Connections:
    def __init__(self, state, home, platform):
        self.state, self.home, self.platform = state, home, platform

    def create(self, name, episode="", folder="", **options):
        require(isinstance(name,str) and name.strip() and len(name)<=48, "请填写简短的连接名称")
        require(options.keys() <= set(FLAGS) and all(type(v) is bool for v in options.values()), "请核对连接选项")
        require(isinstance(episode,str) and re.fullmatch(r"[0-9a-f]{24}|\*|incoming",episode), "请明确选择资料范围")
        incoming = folder or options.get("allow_links")
        require(episode in ("*","incoming") or not incoming, "只读指定节目时不能导入新来源")
        require(episode != "incoming" or incoming, "请填写素材目录或允许下载公开视频")
        flags = {k:options.get(k,False) for k in FLAGS}
        if folder:
            require(isinstance(folder,str) and Path(folder).is_absolute(), "请提供明确的本机绝对路径")
            path = batch.checked_path(folder,None)
            require(path != path.parent and path.is_dir() and
                    not any(path.is_relative_to(p) or p.is_relative_to(path) for p in (self.state,self.home,ROOT)),
                    "请选择独立的素材目录，不能与配置、程序或资料库重叠")
        flags.update(episode=[] if episode in ("*","incoming") else [episode],
                     incoming=episode=="incoming",allow_input=[str(path)] if folder else [])
        profile = uuid4().hex
        target = connection_file(self.state,profile)
        with lock(target.parent):
            save(target,dict(id=profile,appRoot=str(ROOT),owner=owner(),home=str(self.home),flags=flags,
                             active=True,name=name.strip()))
        return self.config(profile)

    def config(self,profile):
        item = load(self.state,self.home,profile)
        entry = deepcopy(self.platform["mcpServers"][APP_ID])
        entry["args"].extend(["--profile",profile])
        label = APP_ID+"-"+profile[:8]
        return dict(id=profile,name=item["name"],flags=item["flags"],label=label,
                    config={"mcpServers":{label:entry}},
                    toml=f"[mcp_servers.{label}]\ncommand = {json.dumps(entry['command'],ensure_ascii=False)}"
                         f"\nargs = {json.dumps(entry['args'],ensure_ascii=False)}")

    def listing(self):
        result = []
        for path in child(self.state,"connections").glob("*.json"):
            try:
                item = load(self.state,self.home,path.stem)
                result.append({"id":item["id"],"name":item["name"]})
            except (ValueError, OSError, KeyError, TypeError, AttributeError):
                continue
        return result

    def revoke(self,profile):
        target = connection_file(self.state,profile)
        with lock(target.parent):
            data = load(self.state,self.home,profile)
            save(target,dict(id=data["id"],owner=data["owner"],appRoot=data["appRoot"],active=False))
        return {"disabled":True}

    def check(self,profile=None):
        cfg = self.config(profile)["config"] if profile else self.platform
        server = next(iter(cfg["mcpServers"].values()))
        requests = [dict(id=1,method="initialize",params={"protocolVersion":"2025-06-18"}),
                    dict(method="notifications/initialized"),dict(id=2,method="tools/list")]
        wire = b"".join(json.dumps(dict(jsonrpc="2.0",**x)).encode()+b"\n" for x in requests)
        proc = subprocess.run([server["command"],*server["args"]],input=wire,capture_output=True,
                              timeout=20,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        require(proc.returncode == 0, "连接测试未通过，请核对运行目录和授权")
        hello, reply = [json.loads(line) for line in proc.stdout.splitlines()]
        require(hello["result"]["serverInfo"]["name"]==APP_ID,"连接到的不是音视频转写助手")
        return {"tools":[row["name"] for row in reply["result"]["tools"]]}

    def package(self):
        data = BytesIO()
        with ZipFile(data,"w") as archive:
            archive.writestr(APP_ID+"/SKILL.md",SKILL.read_bytes())
        return {"data":b64encode(data.getvalue()).decode("ascii")}

    def install_skill(self):
        parent = child(Path.home().resolve(),".agents","skills")
        target = child(parent,APP_ID)
        require(not target.exists(), "已有同名技能，已保留。请在客户端核对当前版本")
        parent.mkdir(parents=True,exist_ok=True)
        with tempfile.TemporaryDirectory(dir=parent) as scratch:
            folder = Path(scratch)/APP_ID
            folder.mkdir()
            dest = folder/"SKILL.md"
            shutil.copyfile(SKILL,dest)
            save(folder/".media-transcriber-skill.json",{"owner":owner(),"sha256":fingerprint(dest)})
            require(not target.exists(), "同名技能已存在")
            folder.rename(target)
        return {"path":str(target)}
