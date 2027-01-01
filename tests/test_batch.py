"""CLI, real local task transport and opt-in MCP on synthetic inputs."""
import json
import threading
from unittest.mock import patch
import wave

from support import Sandbox, core
import studio
from video_learning.desk import batch, bridge, maintenance, modules, server, service
from video_learning.desk.remote import Worker


class Batch(Sandbox):
    def setUp(self):
        super().setUp()
        self.src = self.root/"一组 素材"
        self.src.mkdir()
        self.wav = self.src/"访谈.wav"
        with wave.open(str(self.wav),"wb") as f:
            f.setparams((1,2,16000,0,"NONE",""))
            f.writeframes(bytes(32000*2))
        self.more = self.src/"二"
        self.more.mkdir()
        (self.more/"影片.MP4").write_bytes(b"preview only")
        (self.src/"其他.md").write_text("ignored")
        self.state = self.root/"设置"

    def test_mixed_preflight(self):
        bv = "BV17x411w7KC"
        result = batch.execute([str(self.wav),str(self.src),bv,
                                "https://www.bilibili.com/video/"+bv+"?p=1&from=test",
                                "https://youtu.be/abcdefghijk"],{},recursive=True)
        self.assertEqual((result["count"],result["duplicates"],result["skipped"]),(4,2,1))
        self.assertTrue(result["preview"])
        self.assertNotIn("from=test",str(result))
        self.assertNotIn(str(self.root),str(result))
        self.assertFalse(self.library.exists())
        self.assertEqual(batch.discover([str(self.src)])[1]["count"],1)

    def test_permissions_errors_and_file_changes(self):
        def deny(*args):
            self.fail("preflight failure must suppress all submissions")
        for value in ("https://localhost/a","https://example.com/movie","BV123",
                      str(self.root),str(self.src/"其他.md"),str(self.src/"none.wav")):
            result = batch.execute([str(self.wav),value],{},deny,roots=(self.src,),links=False)
            self.assertFalse(result["ok"])
        self.assertFalse(batch.execute([str(self.wav)],{},deny,roots=())["ok"])
        items,_ = batch.discover([str(self.wav)])
        self.wav.write_bytes(b"changed")
        with self.assertRaises(core.Problem):
            items[0].verify()
        with self.assertRaises(core.Problem):
            batch.discover(["BV17x411w7KC"]*101)
        with patch.object(batch,"linked",side_effect=lambda p:p==self.more):
            self.assertEqual(batch.discover([str(self.src)],recursive=True)[1]["count"],1)
            self.assertFalse(batch.execute([str(self.more/"影片.MP4")],{},deny,roots=(self.src,))["ok"])

    def test_failure_does_not_hide_success(self):
        def submit(path,options):
            if path==self.wav:
                raise core.Problem("模拟失败")
            return {"task":"ok"}
        result = batch.execute([str(self.wav),"BV17x411w7KC"],{},submit)
        self.assertFalse(result["ok"])
        self.assertEqual(result["items"][1]["task"],"ok")

    def workspace(self):
        self.enterContext(patch.dict(core.os.environ))
        return service.Workspace(self.library,self.state,inherit=False)

    def test_config_permissions_and_filtered_listing(self):
        app = self.workspace()
        uid, other = "a"*24, "b"*24
        a = studio.parser().parse_args(["--home",str(self.library),"--state",str(self.state),
                                        "config","--analysis","--episode",uid])
        cfg = studio.execute(a)["mcpServers"]["media-transcriber"]
        self.assertEqual(cfg["args"][-4:],["mcp","--analysis","--episode",uid])
        ext = modules.Modules(app,None,a)
        self.assertNotIn("media_transcriber_correct",[t["name"] for t in ext.tools])
        listing = {"series":{}, "items":[dict(id=s,series="",voices=[],title="T",track="",medium="audio",duration=2)
                                         for s in (uid,other)]}
        with patch.object(app.catalog,"listing",return_value=listing):
            rows = bridge.call(app.catalog,"tingyu_find",{},False,ext)
            self.assertEqual([i["uid"] for i in rows["items"]],[uid])
        for name in ("tingyu_lines","media_transcriber_notes","media_transcriber_export","media_transcriber_scores"):
            with self.assertRaisesRegex(core.Problem, "授权范围"):
                bridge.call(app.catalog,name,{"uid":other},False,ext)
        with self.assertRaises(core.Problem):
            ext.call("media_transcriber_batch",{})
        with self.assertRaises(core.Problem):
            bridge.call(app.catalog,"media_transcriber_correct",{"uid":uid},False,ext)

    def test_maintenance_excludes_writes_from_other_settings(self):
        app = self.workspace()
        a = studio.parser().parse_args(["--home",str(self.library),"--state",str(self.state),
                                        "--isolated","call","newSeries"])
        grant = modules.Modules(app,None,studio.parser().parse_args(["mcp","--allow-notes"]))
        with maintenance.idle(self.library,self.root/"另一套设置") as active:
            active.close()  # Windows must release file handles before recycling.
            with patch.object(studio,"params",return_value={"title":"禁止写入"}):
                with self.assertRaisesRegex(core.Problem,"独占"):
                    studio.execute(a)
            with patch.object(app.catalog,"detail",return_value={"track":"test"}):
                with self.assertRaisesRegex(core.Problem,"独占"):
                    bridge.call(app.catalog,"media_transcriber_add_note",
                                {"uid":"a"*24,"at":0,"body":"禁止写入"},True,grant)
            with self.assertRaisesRegex(core.Problem,"独占"):
                server.serve(self.library,self.state,False,lambda:self.fail("busy"),studio.VERSION,{})
        self.assertFalse(self.library.exists())

    def test_other_settings_cannot_steal_library(self):
        with core.lock(self.library/".media-transcriber"/"worker"):
            with self.assertRaises(core.Problem):
                server.serve(self.library,self.state,False,lambda:self.fail("second queue"),studio.VERSION,{})
        with patch.object(server,"active",return_value={"version":"old"}):
            with self.assertRaisesRegex(core.Problem,"另一版本"):
                server.serve(self.library,self.state,False,lambda:self.fail("wrong version"),studio.VERSION,{})

    def test_mcp_batch_to_web_queue(self):
        app = self.workspace()
        listener = server.LocalServer(app,studio.VERSION,{"mcpServers":{
            "media-transcriber":{"command":"unused","args":["mcp"]}}})
        self.addCleanup(listener.server_close)
        thread = threading.Thread(target=listener.serve_forever,args=(.05,),daemon=True)
        thread.start()
        self.addCleanup(thread.join,3)
        self.addCleanup(listener.shutdown)
        worker = Worker(self.library,self.state,studio.VERSION,"unused",[])
        core.save(worker.entry,{"port":listener.server_port,"token":listener.token})
        with self.assertRaisesRegex(core.Problem,"隔离设置"):
            Worker(self.library,self.state,studio.VERSION,"unused",["--isolated"]).connect()
        a = studio.parser().parse_args(["mcp","--allow-input",str(self.src)])
        a.incoming, a.profile = True, "1"*32
        ext = modules.Modules(app,worker,a)
        self.assertEqual(ext.permitted(),set())
        def invoke(tool,**args):
            return bridge.call(app.catalog,"media_transcriber_"+tool,args,False,ext)
        opts = dict(sources=[str(self.wav)],only=True,requestId="试验编号")
        self.assertFalse(invoke("scan",sources=["BV17x411w7KC"])["ok"])
        self.assertEqual(invoke("scan",sources=opts["sources"])["count"],1)
        for method in ("scan","batch"):
            with self.assertRaises(core.Problem):
                invoke(method,sources=opts["sources"],speakerRange={"min":5,"max":2},
                       **({"requestId":"限制"} if method=="batch" else {}))
        self.assertFalse(app.tasks.list())
        def fake(path, options, update):
            self.assertEqual(path.read_bytes(),self.wav.read_bytes())
            self.assertEqual(options["mode"],"only")
            update("处理","a"*24)
            return "收到"
        with patch.object(app,"prepare",side_effect=fake) as mock:
            result = invoke("batch",**opts)
            tid = result["items"][0]["task"]
            app.tasks.queue.join()
            again = invoke("batch",**opts)
            self.assertTrue(again["items"][0]["reused"])
            self.assertEqual(again["items"][0]["task"],tid)
            self.assertEqual(mock.call_count,1)
            changes = [invoke("batch",**opts,speakerRange={"min":low,"max":high})["items"][0]["task"]
                       for low,high in ((2,3),(6,10),(1,100))]
            app.tasks.queue.join()
            self.assertEqual(len(set([tid,*changes])),4)
            self.assertEqual([c.args[1]["speakerRange"] for c in mock.call_args_list[1:]],
                             [{"min":2,"max":3},{"min":6,"max":10},{"min":1,"max":100}])
            self.assertEqual(invoke("task",task=tid)["state"],"done")
            self.assertEqual(ext.permitted(),{"a"*24})
            self.assertEqual(modules.Modules(app,worker,a).permitted(),{"a"*24})
            a.profile = "2"*32
            other = modules.Modules(app,worker,a)
            self.assertEqual(other.permitted(),set())
            with self.assertRaisesRegex(core.Problem,"本连接"):
                other.call("media_transcriber_task",{"task":tid})
            self.assertEqual({t["id"] for t in worker.call("tasks",{})},{tid,*changes})
            self.assertNotIn(str(self.src),json.dumps(app.tasks.list(),ensure_ascii=False))
            self.assertFalse(list(app.catalog.base.glob("intake-*")))
