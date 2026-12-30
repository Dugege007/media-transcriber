"""Trusted local CLI transport. Reuse the studio worker, including its in-memory tickets."""
import http.client
import json
import subprocess
from pathlib import Path
import time
from urllib.parse import quote

from ..core import Problem, child, digest, encoded, require
from . import APP_ID, server


class Worker:
    def __init__(self, home, state, version, command, arguments):
        self.entry = child(state, "sessions", digest(encoded(str(home)))[:20]+".json")
        self.command = [command, *arguments, "serve"]
        self.runtime = server.runtime_id({"mcpServers":{APP_ID:{"command":command,"args":[*arguments,"mcp"]}}})
        self.version = version

    def connect(self):
        active = server.active(self.entry)
        if not active:
            process = subprocess.Popen(self.command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                       stderr=subprocess.DEVNULL, close_fds=True,
                                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            for _ in range(120):
                time.sleep(.1)
                active = server.active(self.entry)
                if active or process.poll() is not None:
                    break
            require(active, "无法连接工作台，请确认同一资料库没有被另一套设置占用，或先手动打开工作台")
        require(active.get("version") == self.version, "工作台版本不一致，请先退出旧版本")
        require(active.get("runtime")==self.runtime,"已运行另一套程序或隔离设置，请先退出工作台")
        return active

    def request(self, endpoint, body, headers):
        target = self.connect()
        client = http.client.HTTPConnection("127.0.0.1", target["port"], timeout=120)
        try:
            client.request("POST", endpoint, body, {"Authorization":"Bearer "+target["token"], **headers})
            response = client.getresponse()
            data = json.loads(response.read())
            if response.status != 200 or "error" in data:
                raise Problem(data.get("error", "工作台拒绝了请求"))
            return data["result"]
        except (http.client.HTTPException, OSError, json.JSONDecodeError):
            raise Problem("未收到工作台回执，请先查任务，不要重复提交") from None
        finally:
            client.close()

    def call(self, action, data):
        return self.request("/api", encoded({"action":action, "data":data}), {"Content-Type":"application/json"})

    def submit(self, source, options):
        if not isinstance(source, Path):
            return self.call("link", {"url":source,"options":options})
        # Stream bytes like the browser. No ability to read arbitrary server-side paths.
        server.source_name(source.name)
        with source.open("rb") as stream:
            return self.request("/upload", stream, {
                "Content-Length": str(source.stat().st_size),
                "X-Name": quote(source.name, safe=""),
                "X-Options": quote(json.dumps(options))})
