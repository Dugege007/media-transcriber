"""Managed stdio authorizations against isolated CLI and independent state."""
from base64 import b64decode
from io import BytesIO
import json
import os
from pathlib import Path
import subprocess
import tomllib
from unittest.mock import patch
from zipfile import ZipFile

from support import Sandbox, core
import studio
from video_learning.desk import connections


class Grants(Sandbox):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ))
        self.state = self.root/"临时设置"
        args = studio.parser().parse_args(["--isolated","--state",str(self.state),
                                          "--home",str(self.library),"config"])
        self.manager = connections.Connections(self.state,self.library,studio.execute(args))

    def test_config_and_revocation_even_after_start(self):
        response = self.manager.create("模拟客户端",episode="*",analysis=True,allow_notes=True)
        self.assertEqual(tomllib.loads(response["toml"])["mcp_servers"],response["config"]["mcpServers"])
        profile = response["id"]
        self.assertEqual(len(self.manager.check(profile)["tools"]),8)
        spec = response["config"]["mcpServers"][response["label"]]
        with subprocess.Popen([spec["command"],*spec["args"]],stdin=subprocess.PIPE,stdout=subprocess.PIPE) as server:
            request = json.dumps(dict(jsonrpc="2.0",id=1,method="tools/list")).encode()+b"\n"
            server.stdin.write(request)
            server.stdin.flush()
            self.assertEqual(len(json.loads(server.stdout.readline())["result"]["tools"]),8)
            self.assertTrue(self.manager.revoke(profile)["disabled"])
            out,_ = server.communicate(request,timeout=15)
            self.assertEqual(out,b"")
        self.assertFalse(self.manager.listing())
        self.assertFalse(self.library.exists())
        with self.assertRaises(core.Problem):
            self.manager.config(profile)

    def test_deny_grant_amplification_and_wrong_scope(self):
        with self.assertRaisesRegex(core.Problem,"明确选择"):
            self.manager.create("未选范围")
        folder = self.root/"可读"
        folder.mkdir()
        with self.assertRaises(core.Problem):
            self.manager.create("冲突",episode="f"*24,folder=str(folder))
        with self.assertRaises(core.Problem):
            self.manager.create("过宽",episode="*",folder=str(self.root))
        res = self.manager.create("有范围",episode="incoming",folder=str(folder))
        profile = res["id"]
        self.assertEqual(self.manager.listing(),[{"name":"有范围","id":profile}])
        spec = res["config"]["mcpServers"][res["label"]]
        proc = subprocess.run([spec["command"],*spec["args"],"--allow-links"],capture_output=True,input=b"",timeout=15)
        self.assertNotEqual(proc.returncode,0)
        with self.assertRaises(core.Problem):
            connections.load(self.state,self.root,profile)
        self.assertEqual(len(self.manager.check()["tools"]),3)

    def test_skill_has_no_external_content_and_cannot_overwrite(self):
        with patch.object(Path,"home",return_value=self.root):
            dest=Path(self.manager.install_skill()["path"])
            with ZipFile(BytesIO(b64decode(self.manager.package()["data"]))) as package:
                self.assertEqual(package.namelist(),["media-transcriber/SKILL.md"])
                self.assertEqual(package.read(package.namelist()[0]),(dest/"SKILL.md").read_bytes())
            (dest/"SKILL.md").write_bytes(b"local")
            with self.assertRaises(core.Problem):
                self.manager.install_skill()
            self.assertEqual((dest/"SKILL.md").read_bytes(),b"local")
