"""Offline fixture for a late overrun. No source media, network, or real model needed."""
import wave
import os
from unittest.mock import patch

from support import Sandbox, core, tracks
from video_learning import speakers, windows, fragments
from video_learning.desk import service, resume


def failed_job(elapsed=3416.285):
    lane = dict(name="本机 Whisper small", model="small", provider="local",
                parts=122, count=118, length=5044.6, covered=4683.5015,
                reused=0, state="failed", message="77:19.188 分段的文字超出语音范围，请核听或改用普通转写")
    if elapsed is not None:
        lane["elapsed"] = elapsed
    return dict(id="a"*18, title="离线样例", state="failed", episode="b"*24,
                lanes=[lane], message=lane["message"], created="2026-12-31T14:19:43+00:00")


class LateOverrun(Sandbox):
    def setUp(self):
        super().setUp()
        self.rate = 2000  # reproduce the half-millisecond cut with a smaller silent fixture
        self.model = self.root / "model.bin"
        self.exe = self.root / "whisper"
        core.save(self.model, b"fake model")
        core.save(self.exe, b"fake cli")
        self.enterContext(patch.object(tracks, "tool", return_value=str(self.exe)))
        audio = self.folder / "audio.wav"
        marks = [round(4639.188*i/117, 3) for i in range(118)] + [4683.5015,4773.673,4864,4954,5044.5845]
        frames = round(marks[-1] * self.rate)
        with wave.open(str(audio), "wb") as out:
            out.setparams((1, 2, self.rate, 0, "NONE", ""))
            out.writeframes(bytes(2 * frames))
        sha = core.fingerprint(audio)
        core.save(self.folder / "media.json", dict(duration=5044.6,sha256="d"*64))
        core.save(self.folder / "audio.json", dict(seconds=5044.584,sha256=sha,media="d"*64))
        turns = [dict(speaker_id=str(i%2), start=round(a+.25,3), end=round(b-.25,3))
                 for i,(a,b) in enumerate(zip(marks,marks[1:]))]
        turns[117]["end"], turns[118]["start"] = 4683.164, 4683.839
        self.version, data = speakers.store(self.folder, turns, "fixture")
        self.offsets = windows.pauses(data["turns"],frames,self.rate,600)
        self.assertEqual(len(self.offsets),123)
        self.assertEqual([x/self.rate for x in self.offsets[117:119]], [4639.188,4683.5015])
        # Freeze v0.6.2 cache identity independently of the implementation under test.
        identity = [sha,core.fingerprint(self.model),core.fingerprint(self.exe),"auto",600,
                    {"method":"pauses-v1","offsets":self.offsets}]
        key = core.digest(core.encoded(identity))
        self.cache = self.folder / "asr" / key[:20]
        self.cache.mkdir(parents=True)
        for i,start in enumerate(self.offsets[:118]):
            rows = [dict(start=0,end=2,text="样例")]
            if i == 117:
                rows = [dict(start=n,end=n+2,text=f"片段 {n}") for n in range(0,46,2)]
            (self.cache / f"{start}.json").write_bytes(core.encoded(
                dict(key=key,start=start,rows=rows,hash=core.digest(core.encoded(rows)))))
        self.bad = self.cache / f"{self.offsets[117]}.json"


    def plan(self):
        source=fragments.inputs(self.folder,self.model,self.exe)
        return fragments.plan(self.folder,source,"auto",diarization=self.version)

    def transcribe(self, **kwargs):
        return tracks.transcribe(self.folder,"auto",self.model,diarization=self.version,**kwargs)

    def fake(self,cmd,*,cwd,**kwargs):
        with wave.open(str(cwd / cmd[cmd.index("-f")+1]),"rb") as clip:
            span=clip.getnframes()/clip.getframerate()
        self.inferences.append(span)
        stamp=core.stamp(span + (3 if self.reject and span<60 else 0))
        token=cmd[cmd.index("-of")+1]
        data=f"1\n00:00.000 --> {stamp}\n片段 {len(self.inferences)}\n"
        core.save(cwd/(token+".srt"),data.encode())

    def test_preview_repair_and_second_resume_do_not_mutate_raw(self):
        old = self.bad.read_bytes()
        p=self.plan().preview()
        self.assertEqual((p["reusable"],p["missing"],p["parts"]),(117,4,122))
        self.assertEqual(p["problems"],[dict(part=118,begin=4639.188,end=4683.5015,overrun=1.6865)])
        self.inferences,self.reject=[],False
        with patch.object(tracks,"run",side_effect=self.fake):
            result=self.transcribe(expected=p["signature"])
            self.assertEqual((result["reused_chunks"],result["repaired_chunks"]),(117,1))
            self.assertEqual(len(self.inferences),6)
            self.assertAlmostEqual(sum(self.inferences[:2]),44.3135)
            self.assertTrue(all(x>60 for x in self.inferences[2:]))
            self.assertEqual(self.plan().preview()["reusable"],122)
            rows=tracks.load(self.folder,result["track"])[1]["rows"]
            self.assertEqual(rows[117]["start"],4639.188)
            self.assertEqual(rows[118]["end"],rows[119]["start"])
            with self.assertRaisesRegex(core.Problem,"计划有变化"):
                self.transcribe(expected=p["signature"])
            again=self.transcribe()
            self.assertEqual(again["track"],result["track"])
            self.assertEqual(again["reused_chunks"],122)
            self.assertEqual(len(self.inferences),6)
        self.assertEqual(self.bad.read_bytes(),old)

    def test_bad_repair_preserves_remaining_work_with_no_false_success(self):
        old = self.bad.read_bytes()
        self.inferences,self.reject=[],True
        with patch.object(tracks,"run",side_effect=self.fake):
            with self.assertRaisesRegex(core.Problem,"77:19.188.*超出语音"):
                self.transcribe()
            self.assertEqual(len(self.inferences),7)
            p=self.plan().preview()
            self.assertEqual((p["reusable"],p["missing"],len(p["problems"])),(121,0,1))
            self.assertFalse((self.folder / "tracks").exists())
            self.reject=False
            self.assertEqual(self.transcribe()["reused_chunks"],121)
            self.assertEqual(len(self.inferences),9)
        self.assertEqual(self.bad.read_bytes(),old)

    def test_automatic_draft_marks_only_failed_text_and_stops_repeating_exhausted_calls(self):
        original = self.bad.read_bytes()
        self.inferences,self.reject=[],True
        with patch.object(tracks,"run",side_effect=self.fake) as cli:
            result=self.transcribe(allow_draft=True)
        self.assertEqual(result["pending_parts"],[118])
        self.assertEqual((result["chunks"],result["reused_chunks"]),(122,117))
        self.assertEqual(sum("-nf" in call.args[0] for call in cli.call_args_list),1)
        data=tracks.load(self.folder,result["track"])[1]
        self.assertEqual(data["engine"],"本机待核草稿")
        self.assertEqual(data["rows"][117],dict(start=4639.188,end=4683.502,
                                               text="【第 118 段待核，请回听原音】"))
        self.assertEqual(len(data["rows"]),122)
        with patch.object(tracks,"run",side_effect=AssertionError("exhausted")):
            again=self.transcribe(allow_draft=True)
            self.assertEqual(again["track"],result["track"])
            self.assertEqual(again["reused_chunks"],121)
            self.assertEqual(self.bad.read_bytes(),original)
            core.save(self.bad,dict(core.read(self.bad),hash="bad"))
            with self.assertRaisesRegex(core.Problem,"校验未通过"):
                self.transcribe(allow_draft=True)

    def test_unreadable_legacy_output_switches_decoder_without_repeating_bad_splits(self):
        plan=self.plan()
        start=self.offsets[118]
        plan.keep_invalid(start,fragments.InvalidOutput("encoding",b"SRT\xfc"))
        raw=plan.path(start,plan.broken_key(start)).read_bytes()
        self.inferences,self.reject=[],False
        with patch.object(tracks,"run",side_effect=self.fake) as cli:
            result=self.transcribe(allow_draft=True)
        # Two split calls for 118, a conservative call for 119 and 120–122.
        self.assertEqual(cli.call_count,6)
        self.assertIn("-nf",cli.call_args_list[2].args[0])
        self.assertIn("-sns",cli.call_args_list[2].args[0])
        self.assertFalse(result.get("pending_parts"))
        self.assertEqual(result["repaired_chunks"],2)
        self.assertEqual(plan.path(start,plan.broken_key(start)).read_bytes(),raw)

    def test_cached_bad_encoding_remains_explicit_if_conservative_output_is_not_usable(self):
        self.inferences,self.reject=[],False
        plan=self.plan()
        plan.keep_invalid(self.offsets[119],fragments.InvalidOutput("encoding",b"\xfc"))
        stamp=core.stamp((self.offsets[120]-self.offsets[119])/self.rate)
        def decode(cmd,*,cwd,**kwargs):
            if "-nf" in cmd:
                core.save(cwd/(cmd[cmd.index("-of")+1]+".srt"),
                          f"1\n00:00.000 --> {stamp}\n\ufffd\n".encode())
            else:
                self.fake(cmd,cwd=cwd,**kwargs)
        with patch.object(tracks,"run",side_effect=decode):
            result=self.transcribe(allow_draft=True)
        self.assertEqual(result["pending_parts"],[120])
        self.assertEqual(plan.preview()["reusable"],121)
        with patch.object(tracks,"run",side_effect=AssertionError("already exhausted")):
            self.assertEqual(self.transcribe(allow_draft=True)["track"],result["track"])

    def test_window_uses_only_requested_interval_and_isolates_decoder_cache(self):
        self.inferences,self.reject=[],True
        def part(strategy):
            return tracks.transcribe(self.folder,"auto",self.model,window=(10,20),strategy=strategy)
        with patch.object(tracks,"run",side_effect=self.fake) as cli:
            for _ in range(2):
                with self.assertRaises(fragments.Unresolved):
                    part("")
            self.reject=False
            result=part("conservative")
            self.assertEqual((result["rows"][0]["start"],result["rows"][0]["end"]),(10,20))
            self.assertEqual(part("conservative")["reused_chunks"],1)
            self.assertEqual(self.inferences,[10,10])
            self.assertNotIn("-nf",cli.call_args_list[0].args[0])
            self.assertIn("-nf",cli.call_args_list[1].args[0])
            self.assertIn("-bs",cli.call_args_list[1].args[0])
            with self.assertRaises(core.Problem):
                part("unknown")
        self.assertFalse((self.folder/"tracks").exists())

    def test_draft_requires_verified_text_and_never_converts_system_failures_to_success(self):
        with patch.object(tracks,"run",side_effect=OSError("disk")):
            with self.assertRaises(OSError):
                self.transcribe(allow_draft=True)
        with patch.object(tracks,"run",side_effect=core.Problem("已停止")):
            with self.assertRaisesRegex(core.Problem,"已停止"):
                self.transcribe(allow_draft=True)
        with wave.open(str(self.folder/"audio.wav"),"wb") as wav:
            wav.setparams((1,2,self.rate,0,"NONE",""))
            wav.writeframes(b"\x01\x00"*(2*self.rate))
        core.save(self.folder/"audio.json",dict(seconds=2,sha256=core.fingerprint(self.folder/"audio.wav"),
                                               media="d"*64))
        def broken(cmd,*,cwd,**kw):
            core.save(cwd/(cmd[cmd.index("-of")+1]+".srt"),b"broken\xff")
        with patch.object(tracks,"run",side_effect=broken):
            with self.assertRaises(fragments.Unresolved):
                tracks.transcribe(self.folder,"auto",self.model,allow_draft=True)
        self.assertFalse((self.folder/"tracks").exists())

    def test_rejects_unsafe_inputs_and_modified_checkpoints(self):
        source=fragments.inputs(self.folder,self.model,self.exe)
        current=self.plan()
        for lang,spec in (("zh",source),("auto",("a"*64,*source[1:])),("auto",("d","m","e",*source[3:]))):
            self.assertEqual(fragments.plan(self.folder,spec,lang,diarization=self.version).preview()["reusable"],0)
        self.assertNotEqual(fragments.plan(self.folder,source,"auto").key,current.key)
        doc=core.read(self.bad)
        for field in ("start","key","hash"):
            core.save(self.bad,dict(doc,**{field:"altered"}))
            with self.assertRaisesRegex(core.Problem,"校验未通过"):
                current.preview()

    def test_invalid_bytes_never_become_a_silent_legacy_checkpoint_or_completed_text(self):
        self.inferences,self.reject=[],False
        def bad_output(cmd, *, cwd, **kwargs):
            self.fake(cmd,cwd=cwd,**kwargs)
            if len(self.inferences) in (3,4,5):
                core.save(cwd/(cmd[cmd.index("-of")+1]+".srt"),b"SRT\xfc")
        with patch.object(tracks,"run",side_effect=bad_output):
            with self.assertRaisesRegex(core.Problem,"第 119 段"):
                self.transcribe()
        plan=self.plan()
        self.assertEqual([p["part"] for p in plan.preview()["problems"]],[119])
        self.assertFalse(plan.path(plan.offsets[118],plan.key).exists())
        data=plan.path(plan.offsets[118],plan.broken_key(plan.offsets[118]))
        self.assertEqual(core.read(data)["sourceHash"],core.digest(b"SRT\xfc"))
        core.save(data,dict(core.read(data),source="not valid"))
        with self.assertRaisesRegex(core.Problem,"校验未通过"):
            plan.preview()

    def test_cancel_during_repair_can_resume_without_changing_original(self):
        self.inferences,self.reject=[],False
        old=self.bad.read_bytes()
        def stop(note):
            if self.inferences:
                raise core.Problem("已停止")
        token=core.progress.set(stop)
        try:
            with patch.object(tracks,"run",side_effect=self.fake):
                with self.assertRaisesRegex(core.Problem,"已停止"):
                    self.transcribe()
        finally:
            core.progress.reset(token)
        self.assertEqual(len(self.inferences),1)
        self.assertEqual(self.bad.read_bytes(),old)
        self.assertEqual(self.plan().preview()["reusable"],117)
        with patch.object(tracks,"run",side_effect=self.fake):
            self.assertEqual(self.transcribe()["reused_chunks"],117)

    def test_no_blanket_clipping_or_duplicate_at_a_recut(self):
        for rows in ([(5,6)],[(1,6),(2,4)],[(4,7)],[(1,1)],[(2,4),(1,2)]):
            self.assertIsNotNone(fragments.timing_error([dict(start=a,end=b) for a,b in rows],5))
        self.assertIsNone(fragments.timing_error([dict(start=2,end=6)],5))
        self.assertTrue(fragments._same_edge([{"text":"相同的语句。"}],[{"text":"相同的语句"}]))

    def test_repair_is_checked_again_when_the_next_segment_becomes_available(self):
        self.inferences,self.reject=[],False
        def repeat(cmd,*,cwd,**kwargs):
            self.fake(cmd,cwd=cwd,**kwargs)
            n=len(self.inferences)
            if n in (2,3):
                srt=cwd/(cmd[cmd.index("-of")+1]+".srt")
                core.save(srt,srt.read_bytes().replace(f"片段 {n}".encode(),"两段接缝的同一句话".encode()))
        with patch.object(tracks,"run",side_effect=repeat):
            with self.assertRaisesRegex(core.Problem,"接缝重复"):
                self.transcribe()
        p=self.plan().preview()
        self.assertEqual((p["reusable"],p["problems"][0]["part"]),(121,118))
        with patch.object(tracks,"run",side_effect=self.fake):
            self.assertEqual(self.transcribe()["reused_chunks"],121)
        self.assertEqual(self.plan().preview()["reusable"],122)

    def test_silent_native_piece_is_not_hallucinated(self):
        plan=self.plan()
        a,b=plan.offsets[118:120]
        plan.store(a,[])
        self.assertEqual(plan.inspect(a,b),([],None,None))

    def workspace(self):
        self.enterContext(patch.dict(os.environ))
        app=service.Workspace(self.library,self.root/"settings",inherit=False)
        self.addCleanup(app.tasks.queue.join)
        self.enterContext(patch.object(app.components,"ensure"))
        self.enterContext(patch.object(app.components,"models",return_value={"small":str(self.model)}))
        self.enterContext(patch.object(core,"tool",return_value=str(self.exe)))
        job=failed_job()
        dest=self.library/"items"/job["episode"]
        dest.parent.mkdir(parents=True)
        # Make a separate library fixture from the synthetic files.
        import shutil
        shutil.copytree(self.folder,dest)
        self.folder=dest
        core.save(dest/"source.json",dict(id=dest.name,site="Local",url="",audio_index=0))
        (dest/"source").mkdir()
        core.save(dest/"source"/"sample.wav",b"local")
        core.save(dest/"media.json",dict(core.read(dest/"media.json"),title="离线测试",
                  languages=["zh"],audio=0,video=None,file="sample.wav",bytes=5))
        app.catalog.attach(dest.name)
        app.tasks.history.append(job)
        return app,job

    def test_resume_from_old_job_keeps_selected_draft_and_uses_checked_plan(self):
        app,job=self.workspace()
        selected=app.import_text(self.folder.name,"1\n00:00.000 --> 00:01.000\n初稿\n")["track"]
        plan=app.rpc("recovery",dict(task=job["id"]))
        self.assertEqual((plan["kind"],plan["reusable"],plan["missing"]),("local",117,4))
        self.assertEqual(plan["version"],self.version)
        self.inferences,self.reject=[],False
        with patch.object(tracks,"run",side_effect=self.fake):
            args=dict(task=job["id"],signature=plan["signature"])
            first=app.rpc("resume",args)
            second=app.rpc("resume",args)
            app.tasks.queue.join()
        self.assertEqual(first["task"],second["task"])
        finished=app.tasks.list()[0]
        self.assertEqual(finished["state"],"done",finished)
        self.assertEqual(finished["parentTask"],job["id"])
        self.assertEqual(finished["attemptKind"],"resume")
        self.assertEqual(finished["lanes"][0]["reused"],117)
        self.assertEqual(finished["lanes"][0]["calls"],6)
        self.assertEqual(app.detail(self.folder.name)["track"],selected)
        self.assertEqual(len(app.detail(self.folder.name)["versions"]),2)

    def test_ordinary_plan_recounts_new_cuts_and_binds_to_original_model(self):
        app,job=self.workspace()
        alt=app.recovery(job["id"])["ordinary"]
        self.assertEqual((alt["parts"],alt["reusable"]),(9,0))
        self.inferences,self.reject=[],False
        with patch.object(tracks,"run",side_effect=self.fake):
            app.rpc("resumeOrdinary",dict(task=job["id"],signature=alt["signature"]))
            app.tasks.queue.join()
        item=app.tasks.list()[0]
        self.assertEqual(item["attemptKind"],"ordinary")
        self.assertEqual(item["state"],"done",item)
        self.assertEqual(len(self.inferences),9)
        self.assertEqual(item["lanes"][0]["model"],"small")
        self.assertIsNone(item["lanes"][0]["input"]["version"])
        after=app.recovery(job["id"])
        self.assertEqual((after["ordinary"]["reusable"],after["reusable"]),(9,117))

    def test_legacy_assignment_must_be_unique_and_current(self):
        app,job=self.workspace()
        source=fragments.inputs(self.folder,self.model,self.exe)
        other=fragments.plan(self.folder,source,"zh",diarization=self.version)
        other.store(0,[dict(start=0,end=2,text="合成")])
        with self.assertRaisesRegex(core.Problem,"唯一匹配"):
            app.recovery(job["id"])
        job["lanes"][0]["input"]=dict(language="auto",key=self.plan().key,version=self.version)
        self.assertEqual(app.recovery(job["id"])["language"],"auto")
        core.save(self.model,b"new")
        with self.assertRaisesRegex(core.Problem,"已变更"):
            app.recovery(job["id"])

    def test_draft_can_retry_after_cancellation_and_failure_without_another_inference(self):
        app,job=self.workspace()
        self.inferences,self.reject=[],True
        with patch.object(tracks,"run",side_effect=self.fake):
            with self.assertRaisesRegex(core.Problem,"待核"):
                self.transcribe()
        args=dict(task=job["id"],signature=app.recovery(job["id"])["signature"])
        with patch.object(tracks,"run",side_effect=AssertionError) as run:
            with app.tasks.mutex:
                cancelled=app.rpc("recoveryDraft",args)["task"]
                self.assertEqual(app.rpc("recoveryDraft",args)["task"],cancelled)
                app.tasks.cancel(cancelled)
            app.tasks.queue.join()
            self.assertEqual(app.tasks.list()[0]["state"],"cancelled")
            with patch.object(app.catalog,"attach",side_effect=OSError("write failure")):
                failed=app.rpc("recoveryDraft",args)["task"]
                app.tasks.queue.join()
            self.assertNotEqual(failed,cancelled)
            self.assertEqual(app.tasks.list()[0]["state"],"failed")
            saved=app.rpc("recoveryDraft",args)["task"]
            app.tasks.queue.join()
            self.assertNotIn(saved,(cancelled,failed))
            self.assertEqual(app.tasks.list()[0]["state"],"done")
            self.assertEqual({t["attemptKind"] for t in app.tasks.list()[:3]},{"draft"})
            self.assertEqual(len(tracks.versions(self.folder)),1)
            run.assert_not_called()

    def test_explicit_incomplete_draft_can_be_heard_without_retry_or_overwriting(self):
        app,job=self.workspace()
        selected=app.import_text(self.folder.name,"1\n00:00.000 --> 00:01.000\n初稿\n")["track"]
        self.inferences,self.reject=[],True
        with patch.object(tracks,"run",side_effect=self.fake):
            with self.assertRaisesRegex(core.Problem,"待核"):
                self.transcribe()
        before=app.recovery(job["id"])
        self.assertEqual(before["reusable"],121)
        with patch.object(tracks,"run",side_effect=AssertionError) as run:
            app.rpc("recoveryDraft",dict(task=job["id"],signature=before["signature"]))
            app.tasks.queue.join()
            self.assertEqual(run.call_count,0)
        self.assertEqual(app.tasks.list()[0]["state"],"done")
        self.assertEqual(app.detail(self.folder.name)["track"],selected)
        other,=[v for v in tracks.versions(self.folder) if v["track"]!=selected]
        self.assertIn("待核",other["engine"])
        r=tracks.load(self.folder,other["track"])[1]["rows"][117]
        self.assertIn("第 118 段待核",r["text"])
        self.assertEqual(r["start"],4639.188)
        aligned=speakers.annotate(self.folder,other["track"],self.version)
        gap=tracks.load(self.folder,aligned["track"])[1]["rows"][117]
        self.assertNotIn("speaker_id",gap)
        self.assertEqual(gap["speaker_issue"],"unmatched")
        self.assertEqual(app.recovery(job["id"]),before)
