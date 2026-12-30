"""Standalone use cases. Real loopback HTTP and disk I/O with synthetic local speech only."""
import http.client
import json
import os
from pathlib import Path
import threading
from unittest.mock import patch
import wave

from support import Sandbox, core, jobs, tracks
from video_learning.desk import bridge, components, credentials, online, providers, server, service, tasks


class Storage(Sandbox):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.object(Path, "home", return_value=self.root))
        self.enterContext(patch.dict(os.environ, VIDEO_LEARNING_HOME=""))
        self.current = self.root / "Documents" / "音视频转写"
        self.previous = self.root / "Documents" / "视频学习"

    def test_default_library_and_explicit_overrides(self):
        import studio

        self.assertEqual(jobs.home(), self.current)
        studio.execute(studio.parser().parse_args(["list"]))
        self.assertFalse(self.current.exists())
        os.environ["VIDEO_LEARNING_HOME"] = str(self.library)
        self.assertEqual(jobs.home(), self.library)
        selected = self.root / "手动指定"
        args = studio.parser().parse_args(["--home", str(selected), "config"])
        config = studio.execute(args)["mcpServers"]["media-transcriber"]["args"]
        self.assertEqual(config[config.index("--home")+1], str(selected))
        self.assertFalse(self.library.exists())

    def test_old_library_is_recognized_without_moving_or_merging(self):
        from video_learning.desk.catalog import Catalog

        self.previous.mkdir(parents=True)
        self.assertEqual(jobs.home(), self.current)
        (self.previous / ".tingyu").mkdir()
        series = Catalog(self.previous).make_series("已有系列")["series"]
        self.assertEqual(jobs.home(), self.previous)
        self.assertIn(series, Catalog(jobs.home()).listing()["series"])
        self.assertFalse(self.current.exists())
        self.current.mkdir()
        self.assertEqual(jobs.home(), self.current)
        self.assertNotIn(series, Catalog(jobs.home()).listing()["series"])
        self.assertIn(series, Catalog(self.previous).listing()["series"])

    def test_legacy_items_before_first_catalog_write(self):
        core.save(self.previous / "items" / "other" / "source.json", {})
        self.assertEqual(jobs.home(), self.current)
        uid = "a" * 24
        core.save(jobs.directory(self.previous, uid) / "source.json", {"id":uid})
        self.assertEqual(jobs.home(), self.previous)

    def test_new_and_existing_libraries_keep_separate_indexes(self):
        from video_learning.desk.catalog import Catalog

        current = Catalog(self.library)
        self.assertEqual(current.base, self.library / ".media-transcriber")
        uid = current.make_series("新节目")["series"]
        self.assertIn(uid, Catalog(self.library).listing()["series"])

        other = self.root / "已有资料"
        legacy = other / ".tingyu"
        legacy.mkdir(parents=True)
        old = Catalog(other)
        self.assertEqual(old.base, legacy)
        series = old.make_series("已有节目")["series"]
        self.assertIn(series, Catalog(other).listing()["series"])
        self.assertFalse((other / ".media-transcriber").exists())

        # A stale legacy folder must not override an existing current library.
        (self.library / ".tingyu").mkdir()
        self.assertIn(uid, Catalog(self.library).listing()["series"])

    def test_default_profile_and_explicit_override(self):
        import studio

        def profile(*args):
            parsed = studio.parser().parse_args(["--home",str(self.library),*args,"config"])
            config = studio.execute(parsed)["mcpServers"]["media-transcriber"]["args"]
            return Path(config[config.index("--state")+1])

        self.assertEqual(profile(), self.root / ".media-transcriber")
        legacy = self.root / ".tingyu"
        legacy.mkdir()
        self.assertEqual(profile(), legacy)
        custom = self.root / "指定位置"
        self.assertEqual(profile("--state",str(custom)), custom)
        self.assertFalse((self.root / ".media-transcriber").exists())


class DeskFixture(Sandbox):
    def setUp(self):
        super().setUp()
        env = patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        self.app = service.Workspace(self.library, self.root / "设置", inherit=False)
        self.uid = "a" * 24
        self.dir = jobs.directory(self.library, self.uid)
        self.source = self.dir / "source" / "录音.wav"
        self.source.parent.mkdir(parents=True)
        with wave.open(str(self.source), "wb") as w:
            w.setparams((1, 2, 16000, 0, "NONE", ""))
            w.writeframes(bytes(16000 * 2 * 46))
        self.sha = core.fingerprint(self.source)
        core.save(self.dir / "source.json", dict(id=self.uid, url="", site="Local", audio_index=0))
        core.save(self.dir / "media.json", dict(title="节目", duration=46, file=self.source.name,
                                                bytes=self.source.stat().st_size, video=None, audio=0,
                                                sha256=self.sha, languages=["zh"]))
        core.save(self.dir / "audio.wav", self.source.read_bytes())
        core.save(self.dir / "audio.json", dict(media=self.sha, sha256=self.sha, seconds=46))
        self.app.catalog.attach(self.uid)
        self.addCleanup(self.app.tasks.queue.join)

    def vault_fixture(self):
        # A test double with no plaintext on disk, independent of OS and desktop login.
        sealed = {}
        def codec(raw, decrypt=False):
            if decrypt:
                return sealed[raw]
            handle = os.urandom(32)
            sealed[handle] = raw
            return handle
        self.enterContext(patch.object(credentials, "protect", codec))
        self.enterContext(patch.object(credentials, "AVAILABLE", True))

    def account(self, provider="openai", secret="dummy-test-key", name=None, **changes):
        settings = providers.SERVICES[provider]
        data = dict(provider=provider, secret=secret, name=name or provider,
                    endpoint=settings["endpoint"], model=settings["model"])
        return self.app.rpc("saveProfile", {**data, **changes})

    def track(self):
        raw = "1\n00:00:00,050 --> 00:00:04,003\n开场\n\n2\n00:00:06,000 --> 00:00:09,200\n下文\n"
        return self.app.import_text(self.uid, raw)["track"]

class Desk(DeskFixture):
    def test_preserve_version_and_notes_export(self):
        tid = self.track()
        next_tid = self.app.import_text(self.uid, "WEBVTT\n\n00:00:01.000 --> 00:00:02.000\n修订\n")
        self.assertNotEqual(next_tid["track"], tid)
        self.assertEqual(next_tid["selected"], tid)
        catalog = self.app.catalog
        first = catalog.note(self.uid, tid, 1.25, "看原话")["note"]
        last = catalog.listing()["notes"][0]
        with self.assertRaises(core.Problem):
            catalog.note(self.uid,tid,1.25,"不能覆盖", note_id=first, previous="older")
        catalog.note(self.uid,tid,1.25,"新笔记",note_id=first,previous=last["updated"])
        md = service.export(self.library,self.uid,tid,"md")
        self.assertIn("新笔记",md)
        self.assertNotIn("修订",md)
        sub = service.export(self.library,self.uid,tid,"srt")
        self.assertNotIn("笔记",sub)
        self.assertEqual(tracks.parse(sub), tracks.load(self.dir,tid)[1]["rows"])
        self.assertEqual(core.fingerprint(self.source),self.sha)
        with self.assertRaises(core.Problem):
            self.app.import_text(self.uid, "1\n00:01:30,000 --> 00:01:32,000\n越界\n")

    def test_local_access_and_formats(self):
        for file in ("../bad.mp4","a:b.mp3","CON.mp4","Lpt2.wav",".hidden.mp4","readme.py","dir\\s.wav"):
            with self.assertRaises(core.Problem):
                server.source_name(file)
        self.assertEqual(server.source_name("播客 (1).m4a"),"播客 (1).m4a")
        self.assertEqual(server.region("bytes=-3",20),(17,20))
        self.assertEqual(server.region("bytes=18-",20),(18,20))
        for r in ("bytes=20-","bytes=4-1","bytes=0-1,3-4","bytes=-0","bytes=-"):
            with self.assertRaises(core.Problem):
                server.region(r,20)
        with self.assertRaises(core.Problem):
            self.app.file(self.uid,"../catalog.json")
        with self.assertRaises(core.Problem):
            self.app.submit_source(str(self.source),{})
        with self.assertRaises(core.Problem):
            self.app.submit_source("https://localhost/private",{})

    def test_batch_reject_before_enqueue_and_deduplicate(self):
        key = "BV17x411w7KC"
        urls = [key,"https://www.bilibili.com/video/"+key+"?share_source=foo",
                "https://www.bilibili.com/video/"+key+"?p=2",
                "https://youtu.be/abcdefghijk?si=x"]
        with patch.object(self.app.tasks,"submit",return_value={"task":"task"}) as submit:
            with self.assertRaisesRegex(core.Problem,"第 5 条"):
                self.app.links(urls+["file:///tmp/video.mp4"],{})
            submit.assert_not_called()
            self.assertEqual(self.app.links(urls, {})["duplicates"],1)
            self.assertEqual(submit.call_count,3)
            self.assertNotIn("share_source",str(submit.call_args_list))
        with self.assertRaises(core.Problem):
            self.app.links(urls*26,{})

    def test_remote_opt_in_no_plaintext_on_disk_no_automatic_replay(self):
        self.vault_fixture()
        client = self.app.online
        secret = "test-non-billable-value"
        with self.assertRaises(core.Problem):
            client.plan(self.dir)
        with patch.object(online,"transcribe",side_effect=["开场",TimeoutError("outage"),"结尾"]) as remote:
            c = self.account(secret=secret)
            plan = client.plan(self.dir)
            self.assertEqual(plan["parts"],2)
            remote.assert_not_called()
            c = self.account(secret=secret, uid=c["id"], revision=c["revision"])
            def send(ticket, ack=False):
                return client.execute(self.dir, None, ticket, lambda s: None, ack)
            with self.assertRaises(core.Problem):
                send(plan["ticket"])
            remote.assert_not_called()
            ticket = client.plan(self.dir)["ticket"]
            with self.assertRaisesRegex(core.Problem,"未重发"):
                send(ticket)
            self.assertEqual(remote.call_count,2)
            with self.assertRaises(core.Problem):
                send(ticket)
            plan = client.plan(self.dir)
            self.assertTrue(plan["pending"])
            self.assertEqual(plan["done"],1)
            with self.assertRaisesRegex(core.Problem,"手动授权"):
                send(plan["ticket"])
            self.assertEqual(remote.call_count,2)
            tid = send(client.plan(self.dir)["ticket"], True)["track"]
            self.assertIn("片段时间",service.export(self.library, self.uid, tid, "md"))
            self.assertEqual(send(client.plan(self.dir)["ticket"])["track"],tid)
            self.assertEqual(remote.call_count,3)
            self.assertTrue(all(c.args[0].startswith(b"RIFF") for c in remote.call_args_list))
            self.assertNotIn(secret,json.dumps(self.app.settings()))
            for p in self.root.rglob("*"):
                if p.is_file() and p.suffix!=".wav":
                    self.assertNotIn(secret.encode(),p.read_bytes())
            client.change(c["id"], c["revision"], "remove")
            self.assertFalse(self.app.settings()["api"])

    def test_online_times_contiguous_and_bound_to_audio(self):
        turns = [{"start":0,"end":4},{"start":6,"end":21}]
        pieces = online.intervals(147.3,turns)
        self.assertEqual(pieces[0],[0,5])
        self.assertEqual(pieces[-1][-1],147.3)
        self.assertTrue(all(a[1]==b[0] and a[1]-a[0]<=45.001 for a,b in zip(pieces,pieces[1:])))
        client = self.app.online
        self.vault_fixture()
        self.account()
        token = client.plan(self.dir)["ticket"]
        core.save(self.dir/"audio.wav",b"changed")
        with patch.object(online,"transcribe") as send, self.assertRaises(core.Problem):
            client.execute(self.dir,None,token,lambda t:None)
        send.assert_not_called()

    def test_stdio_exposes_only_selected_records(self):
        tid = self.track()
        def call(tool,args,write=False):
            data = dict(jsonrpc="2.0",id=8,method="tools/call",params={"name":tool,"arguments":args})
            return bridge.dispatch(self.app.catalog,data,"0.1",write)["result"]
        result = call("media_transcriber_find",{"query":"节目"})
        self.assertEqual(call("tingyu_find",{"query":"节目"}),result)
        self.assertNotIn(str(self.library),str(result))
        self.assertNotIn("开场",str(result))
        args = {"uid":self.uid,"body":"本地笔记","at":0}
        self.assertTrue(call("tingyu_add_note",args)["isError"])
        self.assertTrue(call("media_transcriber_add_note",args)["isError"])
        self.assertNotIn("isError",call("media_transcriber_add_note",args,True))
        self.assertIn("本地笔记",str(call("media_transcriber_notes",{"uid":self.uid})))
        self.assertIn("开场",str(call("media_transcriber_lines",{"uid":self.uid,"track":tid,"limit":1})))
        self.assertTrue(call("media_transcriber_lines",{"uid":self.uid,"limit":201})["isError"])
        self.assertTrue(call("media_transcriber_lines",{"uid":"../secret"})["isError"])
        self.assertTrue(call("media_transcriber_install",{})["isError"])
        self.assertIsNone(bridge.dispatch(self.app.catalog,dict(method="notifications/initialized"),"0.1"))

    def test_current_tool_names_and_permissions(self):
        init = bridge.dispatch(self.app.catalog,dict(jsonrpc="2.0",id=1,method="initialize"),"test")
        self.assertEqual(init["result"]["serverInfo"]["name"],"media-transcriber")
        names = {"media_transcriber_find","media_transcriber_lines","media_transcriber_notes"}
        self.assertEqual({t["name"] for t in bridge.methods()},names)
        self.assertEqual({t["name"] for t in bridge.methods(True)},names | {"media_transcriber_add_note"})

    def test_tasks_cancel_cleanup_crash_and_reopen(self):
        worker = self.app.tasks
        stopped = threading.Event()
        started = threading.Event()
        clean = []
        def block(update):
            started.set()
            self.assertTrue(stopped.wait(5))
            update("after")
        current = worker.submit("运行",block)["task"]
        self.assertTrue(started.wait(5))
        pending = worker.submit("排队",lambda update:clean.append("ran"),cleanup=lambda:clean.append("cleanup"))
        worker.cancel(current)
        worker.cancel(pending["task"])
        stopped.set()
        worker.queue.join()
        self.assertEqual(clean,["cleanup"])
        self.assertEqual([x["state"] for x in worker.list()],["cancelled","cancelled"])
        core.save(worker.file,[{"id":"old","state":"running","message":"before"}])
        other=tasks.Tasks(worker.file.parent)
        self.assertEqual(other.list()[0]["state"],"failed")
        self.assertFalse(other.busy())

    def test_unicode_whisper_alias_and_cross_volume_fallback(self):
        model=self.root/"模型 路径"/"中文.bin"
        core.save(model,b"test model")
        checksum=core.fingerprint(model)
        cache=self.root/"示例"/"cache"
        cache.mkdir(parents=True)
        with tracks.model_argument(model,cache,checksum,windows=True) as arg:
            self.assertTrue(arg.isascii())
            self.assertEqual(core.fingerprint(cache/arg),checksum)
        self.assertFalse(list(cache.iterdir()))
        with patch.object(os,"link",side_effect=OSError("different volumes")):
            with tracks.model_argument(model,cache,checksum,windows=True) as arg:
                self.assertTrue(arg.isascii())
                self.assertEqual(core.fingerprint(cache/arg),checksum)
            with self.assertRaises(core.Problem):
                with tracks.model_argument(model,cache,"incorrect",windows=True):
                    self.fail("changed copy should never reach the engine")
        self.assertFalse(list(cache.iterdir()))
        self.assertEqual(core.fingerprint(model),checksum)

    def test_model_and_offline_validation(self):
        packs=self.app.components
        self.assertFalse(packs.inspect()["local"])
        self.assertFalse(packs.inspect()["ready"]["speakers"])
        with self.assertRaises(core.Problem):
            packs.set_model("small")
        with self.assertRaises(core.Problem):
            packs.install(["../unsuitable"],lambda s:None)
        first=next(iter(components.PACKAGES["tiny"][2]))
        core.save(packs.offline/first,b"corrupt")
        with patch.object(packs,"available",return_value=True),patch.object(components.urllib.request,"build_opener") as net:
            with self.assertRaisesRegex(core.Problem,"离线包未通过"):
                packs.install(["tiny"],lambda s:None)
            net.assert_not_called()
        self.assertFalse((packs.path/"tiny").exists())

    def test_loopback_handshake_request_origin_ranges_and_secret(self):
        listener=server.LocalServer(self.app,"0.1",{})
        self.addCleanup(listener.server_close)
        thread=threading.Thread(target=listener.serve_forever, args=(.05,), daemon=True)
        thread.start()
        self.addCleanup(thread.join,3)
        self.addCleanup(listener.shutdown)
        def request(url="/", headers=None, post=False, body=b""):
            client=http.client.HTTPConnection("127.0.0.1",listener.server_port,timeout=5)
            try:
                client.request("POST" if post else "GET",url,body,headers or {})
                r=client.getresponse()
                return r.status,r.read(),r.headers
            finally:
                client.close()
        ok,html,h=request()
        self.assertEqual(ok,200)
        self.assertIn("frame-ancestors 'none'",h["Content-Security-Policy"])
        self.assertNotIn(listener.token.encode(),html)
        self.assertNotIn(listener.media_key.encode(),html)
        for static in server.FILES:
            self.assertEqual(request("/"+static)[0],200)
        self.assertEqual(request("/../studio.py")[0],404)
        self.assertEqual(request("/ping",{"Host":"localhost"})[0],403)
        headers={"Content-Type":"application/json","Origin":"http://"+listener.host}
        body=b'{"action":"boot"}'
        self.assertEqual(request("/api",headers,True,body)[0],403)
        headers["Authorization"]="Bearer "+listener.token
        self.assertEqual(request("/api",dict(headers,Origin="https://example.org"),True,body)[0],403)
        self.assertEqual(request("/api",headers,True,body)[0],200)
        url=f"/files/{listener.media_key}/{self.uid}/media"
        self.assertEqual(request(url.replace(listener.media_key,"0"*48))[0],404)
        status,payload,h=request(url,{"Range":"bytes=0-3"})
        self.assertEqual((status,payload),(206,b"RIFF"))
        self.assertIn("bytes 0-3/",h["Content-Range"])
        self.assertEqual(request(url,{"Range":"bytes=-0"})[0],416)
        self.assertEqual(request("/upload",dict(headers,**{"X-Name":"..%2Fa.wav","X-Options":"%7B%7D"}),True,b"123")[0],400)
        entry=self.root/"test-session.json"
        core.save(entry, {"port":listener.server_port,"token":listener.token})
        self.assertEqual(server.active(entry)["port"],listener.server_port)
        self.assertEqual(request("/api",headers,True,b'{"action":"exit"}')[0],200)
        self.assertTrue(listener.stop.wait(2))

    def test_first_upload_without_series_or_settings_bootstraps_folders(self):
        app=service.Workspace(self.root/"首次使用",self.root/"预装组件",inherit=False)
        self.assertFalse(app.catalog.base.exists())
        listener=server.LocalServer(app,"0.1",{})
        self.addCleanup(listener.server_close)
        thread=threading.Thread(target=listener.serve_forever,args=(.05,),daemon=True)
        thread.start()
        self.addCleanup(thread.join,3)
        self.addCleanup(listener.shutdown)
        incoming=[]
        def prepare(path,options,update):
            incoming.append((path.name,path.read_bytes()))
            return "ok"
        with patch.object(app,"prepare",side_effect=prepare):
            for f in ("first.mp4","second.wav"):
                client=http.client.HTTPConnection("127.0.0.1",listener.server_port,timeout=4)
                try:
                    client.request("POST","/upload",b"input",
                                   {"Authorization":"Bearer "+listener.token,"X-Name":f,"X-Options":"%7B%7D"})
                    reply=client.getresponse()
                    self.assertEqual(reply.status,200)
                    self.assertIn("task",json.loads(reply.read())["result"])
                finally:
                    client.close()
            app.tasks.queue.join()
        self.assertEqual(incoming,[("first.mp4",b"input"),("second.wav",b"input")])
        self.assertFalse(list(app.catalog.base.glob("intake-*")))

    def test_exit_waits_until_response_and_does_not_drop_active_upload(self):
        listener=server.LocalServer(self.app,"0.1",{})
        self.addCleanup(listener.server_close)
        listener.timeout=.03
        thread=threading.Thread(target=listener.loop,daemon=True)
        thread.start()
        self.addCleanup(thread.join,3)
        self.addCleanup(listener.stop.set)
        def exit_request():
            client=http.client.HTTPConnection("127.0.0.1",listener.server_port,timeout=3)
            try:
                client.request("POST","/api",b'{"action":"exit"}',
                               {"Content-Type":"application/json","Authorization":"Bearer "+listener.token})
                reply=client.getresponse()
                return reply.status, json.loads(reply.read())
            finally:
                client.close()
        with listener.lifecycle:
            listener.inflight=1
        self.assertEqual(exit_request()[0],400)
        self.assertFalse(listener.stop.is_set())
        with listener.lifecycle:
            listener.inflight=0
        original=server.Handler.respond
        during=[]
        def check_before_headers(handler,*args,**kwargs):
            during.append((listener.stopping,listener.stop.is_set()))
            return original(handler,*args,**kwargs)
        with patch.object(server.Handler,"respond",check_before_headers):
            self.assertEqual(exit_request(),(200,{"result":{"closed":True}}))
        self.assertEqual(during,[(True,False)])
        self.assertTrue(listener.stop.wait(2))
