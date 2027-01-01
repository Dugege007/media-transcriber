"""Exercise local partial delivery across the queue, catalog and actual cache."""
from concurrent.futures import ThreadPoolExecutor, wait
from threading import Event
import unittest
from unittest.mock import patch
import wave

from support import core, tracks
from test_studio_desk import DeskFixture
import test_transcription_recovery as recovery
from video_learning import speakers
from video_learning.desk import catalog, service


class PartialRecovery(unittest.TestCase):
    def setUp(self):
        self.case = recovery.LateOverrun()
        self.addCleanup(self.case.doCleanups)
        self.case.setUp()
        self.app, self.job = self.case.workspace()
        self.uid = self.job["episode"]
        self.case.inferences, self.case.reject = [], True

    def resume(self):
        plan = self.app.recovery(self.job["id"])
        self.app.rpc("resume", dict(task=self.job["id"],signature=plan["signature"]))
        self.app.tasks.queue.join()
        t, old = self.app.rpc("tasks",{})
        self.assertEqual((t["state"],t["parentTask"],old["state"]),("done",self.job["id"],"failed"),t)
        self.assertEqual(t["pendingCount"],1)
        return t

    def test_remaining_work_then_automatic_draft_and_manual_correction(self):
        with patch.object(tracks,"run",side_effect=self.case.fake):
            t = self.resume()
        self.assertEqual(t["lanes"][0]["verified"],121)
        self.assertEqual(t["currentPending"],1)
        d = self.app.detail(self.uid)
        gap, = d["pendingParts"]
        self.assertEqual((gap["part"],gap["start"]),(118,4639.188))
        before = d["rows"][gap["line"]-1]["text"]
        self.app.catalog.correct(self.uid,d["track"],d["rev"],gap["line"],before,"补上原话","","回听")
        self.assertEqual(self.app.detail(self.uid)["pendingParts"],[])
        self.assertEqual(self.app.rpc("tasks",{})[0]["currentPending"],0)
        self.assertNotIn("currentPending",self.app.tasks.list()[0])
        self.assertEqual(self.app.tasks.list()[0]["pendingCount"],1)

    def test_old_finished_cache_skips_model_and_keeps_current_version(self):
        selected = self.app.import_text(self.uid,"1\n00:00.000 --> 00:01.000\n初稿\n")["track"]
        with patch.object(tracks,"run",side_effect=self.case.fake), self.assertRaises(core.Problem):
            self.case.transcribe()
        with patch.object(tracks,"run",side_effect=AssertionError) as run:
            t = self.resume()
            run.assert_not_called()
        self.assertNotIn("currentPending",t)
        self.assertEqual(self.app.detail(self.uid)["track"],selected)
        self.assertNotEqual(selected,t["draftTrack"])


class RetryPart(DeskFixture):
    def setUp(self):
        super().setUp()
        self.model = self.root/"base.bin"
        self.exe = self.root/"whisper"
        core.save(self.model,b"model")
        core.save(self.exe,b"cli")
        self.enterContext(patch.object(tracks,"tool",return_value=str(self.exe)))
        self.enterContext(patch.object(self.app.components,"models",return_value={"base":str(self.model)}))
        self.enterContext(patch.object(self.app.components,"ensure"))
        self.rows = [dict(start=0,end=10,text="前一段已核实"),
                     dict(start=10,end=25,text="【第 120 段待核，请回听原音】"),
                     dict(start=25,end=46,text="后一段已核实")]

    def create(self,engine="本机待核草稿",select=True):
        tid = tracks.register(self.dir,self.rows,engine)["track"]
        if select:
            self.app.catalog.attach(self.uid,tid)
        d = self.app.detail(self.uid)
        return dict(uid=self.uid,tid=tid,rev=d["rev"],line=2,model="base",language="zh")

    def retry(self,args):
        self.app.rpc("retryPart",args)
        self.app.tasks.queue.join()
        return self.app.rpc("tasks",{})[0]

    def test_decoder_fallback_only_on_original_interval_and_rollback(self):
        args = self.create(select=False)  # unique unselected legacy leaf
        options = []
        def run(cmd,*,cwd,**kwargs):
            with wave.open(str(cwd/cmd[cmd.index("-f")+1]),"rb") as clip:
                self.assertEqual(clip.getnframes(),15*clip.getframerate())
            self.assertEqual(cmd[cmd.index("-l")+1],"zh")
            options.append(cmd[cmd.index("-np")+1:])
            value = b"\xff" if len(options)==1 else "1\n00:00.000 --> 00:14.900\n补转文字\n".encode()
            core.save(cwd/(cmd[cmd.index("-of")+1]+".srt"),value)
        with patch.object(tracks,"run",side_effect=run):
            t = self.retry(args)
        self.assertEqual(t["state"],"done",t)
        self.assertEqual(options,[["-nf","-sns","-bs","1"],["-nf","-sns","-bs","3"]])
        self.assertEqual((t["attemptKind"],t["currentPending"]),("part",0))
        self.assertNotIn("problemPart",t["lanes"][0])
        tid = t["draftTrack"]
        self.assertEqual(tracks.load(self.dir,args["tid"])[1]["rows"],self.rows)
        expected = [dict(r) for r in self.rows]
        expected[1]["text"]="补转文字"
        self.assertEqual(tracks.load(self.dir,tid)[1]["rows"],expected)
        for selected,n in [(args["tid"],1),(tid,0)]:
            self.app.catalog.switch(self.uid,selected,self.app.detail(self.uid)["rev"])
            self.assertEqual(self.app.rpc("tasks",{})[0]["currentPending"],n)
        with self.assertRaises(core.Problem):
            self.retry(args)

    def test_rejected_candidates_do_not_replace_text_or_recompute(self):
        args = self.create()
        def invalid(cmd,*,cwd,**kwargs):
            body = "1\n00:00.000 --> 00:14.900\n"+"同一句"*12+"\n"
            core.save(cwd/(cmd[cmd.index("-of")+1]+".srt"),body.encode())
        with patch.object(tracks,"run",side_effect=invalid) as run:
            first = self.retry(args)
            second = self.retry(args)
            self.assertEqual(run.call_count,2)
        self.assertEqual(second["parentTask"],first["id"])
        self.assertEqual(second["currentPending"],1)
        self.assertEqual(second["lanes"][0]["verified"],0)
        self.assertEqual(second["lanes"][0]["calls"],0)
        self.assertEqual(len(self.app.detail(self.uid)["versions"]),1)

    def test_rejects_wrong_slot_model_and_imported_lookalike(self):
        args = self.create()
        for changes in (dict(line=1),dict(line=True),dict(model="missing"),dict(language="xx")):
            with self.assertRaises(core.Problem):
                self.retry(dict(args,**changes))
        other = tracks.register(self.dir,self.rows,"subtitle")["track"]
        self.app.catalog.switch(self.uid,other,args["rev"])
        d = self.app.detail(self.uid)
        self.assertEqual(d["pendingParts"],[])
        with self.assertRaises(core.Problem):
            self.retry(dict(args,tid=other,rev=d["rev"]))
        self.assertEqual(self.app.tasks.list(),[])

    def test_queue_poll_waits_for_player_to_finish_replacing_catalog(self):
        args = self.create()
        self.app.tasks.history.append(dict(id="1"*18,episode=self.uid,state="done",
                                           draftTrack=args["tid"],pendingCount=1))
        replacing, reading, release = Event(), Event(), Event()
        def saving(path, value):
            replacing.set()
            self.assertTrue(release.wait(5))
            core.save(path,value)
        def poll():
            reading.set()
            return self.app.rpc("tasks",{})[0]
        with patch.object(catalog,"save",side_effect=saving), ThreadPoolExecutor(2) as pool:
            player = pool.submit(self.app.catalog.position,self.uid,11)
            try:
                self.assertTrue(replacing.wait(5))
                queue = pool.submit(poll)
                self.assertTrue(reading.wait(5))
                self.assertFalse(wait([queue],.1).done)
            finally:
                release.set()
            player.result()
            self.assertEqual(queue.result()["currentPending"],1)

    def test_storage_error_and_concurrent_edit_do_not_replace_original(self):
        args = self.create()
        with patch.object(tracks,"transcribe",side_effect=OSError("read failed")) as run:
            failed = self.retry(args)
        self.assertEqual((failed["state"],run.call_count),("failed",1))
        with self.assertRaises(core.Problem):
            self.app.recovery(failed["id"])
        def changed(*a,**kwargs):
            self.app.catalog.make_series("并发变更")
            return {"rows":[dict(start=10,end=25,text="旧请求结果")]}
        with patch.object(tracks,"transcribe",side_effect=changed):
            stale = self.retry(args)
        self.assertEqual(stale["state"],"failed")
        self.assertEqual(self.app.detail(self.uid)["track"],args["tid"])
        self.assertEqual(len(tracks.versions(self.dir)),1)

    def test_local_processing_passes_draft_through_to_task(self):
        def transcribe(folder,language,model,**kwargs):
            self.assertTrue(kwargs["allow_draft"])
            return dict(tracks.register(folder,self.rows,"本机待核草稿"),pending_parts=[120])
        with patch.object(tracks,"transcribe",side_effect=transcribe):
            self.app.local(self.uid,dict(mode="local",model="base"))
            self.app.tasks.queue.join()
        t = self.app.rpc("tasks",{})[0]
        self.assertEqual(t["state"],"done",t)
        self.assertEqual(t["currentPending"],1)
        self.assertIn("段待核",service.export(self.library,self.uid,t["draftTrack"],"srt"))

    def test_single_local_lane_with_speakers_retains_gap_and_alignment(self):
        version,_ = speakers.store(self.dir,[dict(start=0,end=46,speaker_id="S1")],"test")
        def transcribe(folder,language,model,**kwargs):
            self.assertTrue(kwargs["allow_draft"])
            return dict(tracks.register(folder,self.rows,"本机待核草稿"),pending_parts=[120])
        with patch.object(core,"tool",return_value=str(self.exe)), \
                patch.object(tracks,"transcribe",side_effect=transcribe):
            plan = self.app.online.plan(self.dir,version,[dict(id="local-base",revision="base")])
            self.assertEqual(plan["requests"],0)
            self.app.send(self.uid,plan["ticket"],version)
            self.app.tasks.queue.join()
        t = self.app.rpc("tasks",{})[0]
        self.assertEqual(t["state"],"done",t)
        d = self.app.detail(self.uid)
        self.assertEqual(d["pendingParts"][0]["part"],120)
        self.assertEqual(t["draftTrack"],d["track"])
        self.assertEqual(tracks.load(self.dir,d["track"])[1]["diarization"],version)
        with patch.object(tracks,"transcribe",return_value={"rows":[dict(start=10,end=25,text="补转文字")]}):
            saved = self.retry(dict(uid=self.uid,tid=d["track"],rev=d["rev"],line=2,model="base"))
        self.assertEqual(saved["currentPending"],0)
        self.assertEqual(saved["parentTask"],t["id"])
        self.assertEqual(tracks.load(self.dir,saved["draftTrack"])[1]["diarization"],version)
