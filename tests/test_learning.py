"""Only local temporary recordings and synthetic signals. No accounts, model or network."""
from array import array
import json
import math
import random
from unittest.mock import patch
import wave

from support import core, tracks
from test_studio_desk import DeskFixture
from video_learning import fragments, sounds, speakers
from video_learning.desk import identity, learn_hints, learning, recording_notes, service


def noise(seconds, seed=1, rate=16000):
    return random.Random(seed).randbytes(2*round(seconds*rate))


def softer(raw):
    return array("h",(v//2 for v in memoryview(raw).cast("h"))).tobytes()


def audio(folder, raw, rate=16000):
    path = folder/"audio.wav"
    with wave.open(str(path),"wb") as out:
        out.setparams((1,2,rate,0,"NONE",""))
        out.writeframes(raw)
    core.save(folder/"audio.json", dict(sha256=core.fingerprint(path),
              media=core.read(folder/"media.json")["sha256"],seconds=len(raw)/(2*rate)))


class LearningFixture(DeskFixture):
    def setUp(self):
        super().setUp()
        self.raw = noise(46)
        audio(self.dir,self.raw)
        self.cat = self.app.catalog
        self.rpc = self.app.rpc

    def original(self, *, gap=True, sid=False):
        rows = [dict(start=1,end=7,text="上文已核实"),
                dict(start=10,end=25.559,text="【第 120 段待核，请回听原音】" if gap else "错误文字"),
                dict(start=27,end=40,text="下文已核实")]
        if sid:
            for r in rows:
                r.update(speaker_id="S1")
        tid = tracks.register(self.dir,rows,"本机待核草稿" if gap else "fixture")["track"]
        self.cat.attach(self.uid,tid)
        return tid

    def submit(self, **changes):
        d = self.app.detail(self.uid)
        i = changes.get("line",2)
        args = dict(uid=self.uid,tid=d["track"],rev=d["rev"],line=i,
                    before=d["rows"][i-1]["text"],after="",basis="",kind="prelude",remember=True)
        return self.rpc("learnConfirm",dict(args,**changes))

    def learned(self):
        return self.rpc("learning",{})

    def second(self,raw=None,*,text="仍需回听",sid=None,ident="b"):
        folder = self.library/"items"/(ident*24)
        full = noise(10,21)+(raw if raw is not None else self.raw[320000:817888])+noise(20.441,22)
        source = folder/"source"/"different.wav"
        core.save(source,full)
        core.save(folder/"media.json",dict(core.read(self.dir/"media.json"),file=source.name,
                  sha256=core.fingerprint(source),title="第二期" if ident=="b" else "第三期",bytes=len(full)))
        core.save(folder/"source.json",dict(id=folder.name,url="",site="Local",audio_index=0))
        audio(folder,full)
        row = dict(start=10,end=25.559,text=text)
        if sid:
            row["speaker_id"]=sid
        tid = tracks.register(folder,[row],"fixture")["track"] if text else None
        self.cat.attach(folder.name,tid)
        return dict(uid=folder.name,tid=tid,rev=self.cat.load()["rev"],line=1)


class Decisions(LearningFixture):
    def test_classify_gap_without_transcribing_music_and_keep_original(self):
        tid = self.original()
        before = core.read(self.cat.file)
        self.assertFalse(self.learned()["samples"])
        self.assertEqual(core.read(self.cat.file),before)
        self.assertNotIn("learning",before)
        saved = self.submit()
        current = self.app.detail(self.uid)
        self.assertEqual(current["pendingParts"],[])
        r = current["rows"][1]
        self.assertEqual((r["text"],r["sound_kind"]),("【歌曲前奏】","prelude"))
        self.assertEqual(saved["track"],current["track"])
        self.assertEqual(tracks.load(self.dir,tid)[1]["rows"][1]["text"],"【第 120 段待核，请回听原音】")
        sample, = self.learned()["samples"]
        self.assertEqual(sample["id"],saved["sample"])
        self.assertEqual(sample["source"],tid)
        self.assertFalse(sample["auto"])
        self.assertNotIn("clip",sample)
        self.assertNotIn("learning",self.cat.listing())
        self.assertEqual(self.rpc("learnListen",{"sample":sample["id"]}),
                         dict(episode=self.uid,start=10,end=25.559))
        with self.assertRaises(core.Problem):
            self.submit(rev=before["rev"])
        self.cat.switch(self.uid,tid,current["rev"])
        self.assertEqual(self.app.detail(self.uid)["pendingParts"][0]["part"],120)

    def test_regular_false_positive_is_not_a_speaker_or_a_quote(self):
        old = self.original(gap=False,sid=True)
        tid = self.submit(remember=False)["track"]
        self.assertFalse(self.learned()["samples"])
        marked = tracks.load(self.dir,tid)[1]
        self.assertEqual(marked["changes"][0]["before"],"错误文字")
        self.assertFalse(marked["rows"][1].get("speaker_id"))
        self.assertEqual(speakers.stats(marked)["pending"],0)
        version,_ = speakers.store(self.dir,[dict(start=0,end=46,speaker_id="S1")],"fixture")
        aligned = speakers.annotate(self.dir,tid,version)["track"]
        aligned = tracks.load(self.dir,aligned)[1]
        self.assertTrue(sounds.event(aligned["rows"][1]))
        self.assertEqual(identity.select_clips(aligned,self.dir),{})
        recording_notes.generate(self.app,self.uid,tid,str)
        note, = self.cat.detail(self.uid)["notes"]
        self.assertIn("1 段已标为无对白",note["body"])
        self.assertNotIn("歌曲前奏",note["body"])
        self.assertIn("【歌曲前奏】",service.export(self.library,self.uid,tid,"srt"))
        self.assertEqual(tracks.load(self.dir,old)[1]["rows"][1]["text"],"错误文字")
        self.submit(kind="mixed",after="重新核实有对白",basis="回听",sid="S1",remember=False)
        restored = self.cat.detail(self.uid)["rows"][1]
        self.assertEqual(restored["speaker_id"],"S1")
        self.assertEqual(restored["sound_kind"],"mixed")

    def test_mixed_content_remains_speech_can_enroll_an_unchanged_row(self):
        self.original(gap=False,sid=True)
        result = self.submit(kind="mixed",after="现场说话",basis="听到背景中有对白",auto=True)
        row = self.cat.detail(self.uid)["rows"][1]
        self.assertEqual(row["speaker_id"],"S1")
        self.assertFalse(sounds.event(row))
        self.assertIn("现场说话",recording_notes._body([row],"a"*16))
        r = self.submit(kind="mixed",after="现场说话",basis="再次核实")
        self.assertEqual(r["track"],result["track"])
        items = self.learned()["samples"]
        self.assertEqual(sorted(s["state"] for s in items),["active","withdrawn"])
        self.assertFalse(any(s["auto"] for s in items))

    def test_same_text_cannot_forge_typed_classification_or_learned_origin(self):
        content = json.dumps([dict(start=0,end=2,text="【歌曲前奏】",sound_kind="prelude",
                                   learned="a"*18)])
        self.app.import_text(self.uid,content)
        r = self.cat.detail(self.uid)["rows"][0]
        self.assertFalse(sounds.event(r))
        self.assertNotIn("learned",r)

    def test_invalid_consent_conflict_and_missing_audio(self):
        tid = self.original()
        for bad in (dict(kind="unknown"),dict(remember=1),dict(auto=True,remember=False),
                    dict(scope="series"),dict(sid="S1"),dict(kind="speech",after=""),
                    dict(before="旧稿"),dict(kind="mixed",after="【第 120 段待核，请回听原音】")):
            with self.assertRaises(core.Problem):
                self.submit(**bad)
        with patch.object(learning.learn_audio,"capture",side_effect=OSError("private")):
            with self.assertRaisesRegex(core.Problem,"取消收录"):
                self.submit()
            self.assertEqual(self.cat.detail(self.uid)["track"],tid)
            self.submit(remember=False)
        self.assertEqual(self.learned()["samples"],[])

    def test_missing_reference_never_plays_wrong_sound(self):
        self.original()
        saved = self.submit()
        audio(self.dir,noise(46,seed=22))
        with self.assertRaisesRegex(core.Problem,"原音"):
            self.rpc("learnListen",dict(sample=saved["sample"]))


class ExactAudio(LearningFixture):
    def setUp(self):
        super().setUp()
        self.original(gap=False)
        self.other = self.library/"items"/("b"*24)
        core.save(self.other/"media.json",{"sha256":"b"*64})
        self.fragment = self.raw[10*32000:round(25.559*16000)*2]

    def find(self, raw=None):
        if raw is not None:
            audio(self.other,raw)
        return learning.matches(self.cat,self.other)

    def test_shifted_start_crosses_scan_blocks_and_no_assumed_origin(self):
        sample = self.submit(auto=True)["sample"]
        offset,_ = learning.learn_audio._anchor(self.fragment,2)
        prefix = 524288-offset-32
        with patch.object(learning.learn_audio,"SCAN_BYTES",131072):
            hit, = self.find(noise(prefix/32000,2)+self.fragment+noise(7,3))
            self.assertEqual((hit["start"],hit["stop"]),(prefix//2,(prefix+len(self.fragment))//2))
            self.assertEqual((hit["kind"],hit["id"]),("prelude",sample))
            self.assertEqual(self.find(self.fragment)[0]["start"],0)
        # One sample changed outside the probe must invalidate the entire match.
        self.assertFalse(self.find(self.fragment[:-2]+b"\x01\x01"))
        self.assertFalse(self.find(self.fragment*2))
        self.assertFalse(self.find(self.fragment+noise(.05)))
        audio(self.other,self.fragment,8000)
        self.assertFalse(self.find())

    def test_consent_series_and_source_must_remain_valid(self):
        series = self.cat.make_series("限定系列")["series"]
        with self.cat.edit() as db:
            db["episodes"][self.uid]["series"] = series
        self.submit(auto=True,scope="series")
        self.assertFalse(self.find(self.fragment))
        with self.cat.edit() as db:
            db["episodes"][self.other.name] = {"series":series}
        self.assertTrue(self.find())
        with self.cat.edit() as db:
            db["learning"]["enabled"] = False
        self.assertFalse(self.find())
        with self.cat.edit() as db:
            db["learning"]["enabled"] = True
            db["episodes"][self.uid]["series"] = ""
        self.assertFalse(self.find())
        with self.cat.edit() as db:
            db["episodes"][self.uid]["series"] = series
        audio(self.dir,noise(46,22))
        self.assertFalse(self.find())

    def test_no_permission_no_reuse_and_conflicts_do_not_choose_a_winner(self):
        sample = self.submit(auto=False)["sample"]
        self.assertFalse(self.find(self.fragment))
        with self.cat.edit() as db:
            ref = db["learning"]["samples"][sample]
            ref["auto"]=True
            db["learning"]["samples"]["b"*18] = dict(ref,id="b"*18,kind="speech",text="有人说话",auto=False)
        self.assertFalse(self.find())
        with self.cat.edit() as db:
            db["learning"]["samples"]["b"*18]["state"]="withdrawn"
        self.assertTrue(self.find())
        with self.cat.edit() as db:
            db["learning"]["samples"][sample]["state"]="paused"
        self.assertFalse(self.find())

    def test_overlapping_samples_and_silent_or_short_cues(self):
        sample = self.submit(auto=True)["sample"]
        with self.cat.edit() as db:
            ref = db["learning"]["samples"][sample]
            db["learning"]["samples"]["b"*18] = dict(ref,id="b"*18,kind="speech",text="片中一句",
                clip=learning.learn_audio.capture(self.dir,dict(start=14,end=17)))
        self.assertFalse(self.find(self.fragment))
        audio(self.dir,bytes(len(self.raw)))
        self.submit(auto=True)
        self.assertFalse(self.find(bytes(len(self.fragment))))


class Inference(LearningFixture):
    def setUp(self):
        super().setUp()
        self.model = self.root/"base.bin"
        self.exe = self.root/"whisper"
        core.save(self.model,b"model")
        core.save(self.exe,b"cli")
        for mod in (core,tracks):
            self.enterContext(patch.object(mod,"tool",return_value=str(self.exe)))
        self.enterContext(patch.object(self.app.components,"models",return_value={"base":str(self.model)}))
        self.enterContext(patch.object(self.app.components,"ensure"))
        self.calls = []
        self.runner = self.enterContext(patch.object(tracks,"run",side_effect=self.infer))
        self.initial = self.original()
        self.saved = self.submit(auto=True)
        self.source = fragments.inputs(self.dir,self.model,self.exe)

    def infer(self,cmd,*,cwd,**kwargs):
        with wave.open(str(cwd/cmd[cmd.index("-f")+1]),"rb") as w:
            self.calls.append(w.readframes(w.getnframes()))
        core.save(cwd/(cmd[cmd.index("-of")+1]+".srt"),"1\n00:00.000 --> 00:01.000\n普通对白\n".encode())

    def finished(self):
        self.app.tasks.queue.join()
        task = self.rpc("tasks",{})[0]
        self.assertEqual(task["state"],"done",task)
        return task

    def run_local(self):
        self.app.local(self.uid,dict(mode="local",model="base",lang="zh"))
        return self.finished()

    def test_real_plan_skips_only_known_audio_preserves_raw_cache_and_selected_version(self):
        plan = fragments.plan(self.dir,self.source,"zh")
        task = self.run_local()
        self.assertEqual(task["learnedCount"],1)
        self.assertEqual(self.calls,[self.raw[:10*32000],self.raw[round(25.559*16000)*2:]])
        self.assertEqual(plan.preview()["missing"],1)
        self.assertEqual(self.app.detail(self.uid)["track"],self.saved["track"])
        tid = task["learnedTrack"]
        before,r,after = tracks.load(self.dir,tid)[1]["rows"]
        self.assertEqual((before["start"],after["start"]),(0,25.559))
        self.assertEqual((r["learned"],r["sound_kind"],r["text"]),(self.saved["sample"],"prelude","【歌曲前奏】"))
        self.assertEqual(self.run_local()["learnedTrack"],tid)
        self.assertEqual(len(self.calls),2)
        self.assertEqual(len(self.cat.load()["learning"]["uses"]),1)
        with self.cat.edit() as db:
            db["learning"]["enabled"] = False
        self.assertNotIn("learnedCount",self.run_local())
        self.assertEqual(self.calls[-1],self.raw)
        self.assertEqual(plan.preview()["reusable"],1)
        self.assertEqual(plan.load(0,plan.key)[0]["text"],"普通对白")

    def test_retry_and_correction_pause_reuse_and_keep_revision(self):
        self.cat.switch(self.uid,self.initial,self.cat.load()["rev"])
        self.rpc("retryPart",dict(uid=self.uid,tid=self.initial,rev=self.cat.load()["rev"],line=2,model="base"))
        task = self.finished()
        self.assertEqual((task["learnedCount"],task["currentPending"]),(1,0))
        self.assertFalse(self.calls)
        self.submit(remember=False,kind="mixed",after="背景里有人在说话",basis="回听")
        self.assertFalse(learning.matches(self.cat,self.dir))
        use, = self.cat.load()["learning"]["uses"].values()
        self.assertEqual(use["feedback"],"wrong")
        self.assertEqual(self.learned()["samples"][0]["state"],"paused")
        self.cat.switch(self.uid,self.initial,self.cat.load()["rev"])
        self.assertEqual(len(self.app.detail(self.uid)["pendingParts"]),1)

    def test_immutable_preview_resume_and_single_lane_speaker_alignment(self):
        from test_transcription_recovery import failed_job
        job = failed_job()
        job["episode"]=self.uid
        plan = fragments.plan(self.dir,self.source,"zh")
        job["lanes"][0].update(model="base",input=dict(key=plan.key,language="zh"))
        self.app.tasks.history.append(job)
        p = self.app.recovery(job["id"])
        self.assertEqual((p["learned"],p["reusable"],p["missing"]),(1,1,2))
        self.rpc("resume",dict(task=job["id"],signature=p["signature"]))
        self.assertEqual(self.finished()["learnedCount"],1)
        self.assertEqual(len(self.calls),2)
        v,_ = speakers.store(self.dir,[dict(start=0,end=46,speaker_id="S1")],"test")
        proposed = self.app.online.plan(self.dir,v,[dict(id="local-base",revision="base")])
        self.app.send(self.uid,proposed["ticket"],v)
        t = self.finished()
        self.assertEqual(t["learnedCount"],1)
        row = tracks.load(self.dir,t["learnedTrack"])[1]["rows"][1]
        self.assertTrue(sounds.event(row))
        self.assertNotIn("speaker_id",row)
        self.assertEqual(len(self.cat.load()["learning"]["uses"]),1)

    def test_guard_scope_changes_and_strict_paths(self):
        params = learning.inputs(self.cat,self.dir)
        plan = fragments.plan(self.dir,self.source,"zh")
        known = plan.overlay(params["learned"])
        old = known.preview()["signature"]
        with self.cat.edit() as db:
            db["learning"]["enabled"]=False
        with self.assertRaisesRegex(core.Problem,"恢复计划"):
            tracks.transcribe(self.dir,"zh",self.model,expected=old,allow_draft=True)
        with self.assertRaisesRegex(core.Problem,"学习库"):
            tracks.transcribe(self.dir,"zh",self.model,allow_draft=True,**params)
        self.assertFalse(self.cat.load()["learning"]["uses"])
        self.assertEqual(plan.preview()["missing"],1)
        rows = tracks.transcribe(self.dir,"zh",self.model,slices=[(0,46)],**params)
        self.assertEqual(rows,["普通对白"])
        self.assertEqual(self.calls[-1],self.raw)

    def test_learned_chunk_survives_other_unresolved_piece(self):
        plan = fragments.plan(self.dir,self.source,"zh").overlay(learning.matches(self.cat,self.dir))
        plan.store(0,[dict(start=0,end=80,text="时间越界")])
        with self.assertRaisesRegex(core.Problem,"尚未转写"):
            plan.draft()
        plan.store(plan.offsets[2],[dict(start=0,end=80,text="时间越界")])
        result,n = plan.draft()
        self.assertEqual((result["learned_chunks"],n),(1,2))
        row = tracks.load(self.dir,result["track"])[1]["rows"][1]
        self.assertEqual(row["learned"],self.saved["sample"])

    def test_half_millisecond_draft_endpoint_stays_identical_after_resume(self):
        plan = fragments.Plan(self.dir,"a"*64,[0,8000,16056,48000],16000,"pauses")
        clipped = plan.absolute(dict(start=0,end=.52,text="边界附近"),8000,16056)
        self.assertEqual(clipped["end"],16056/16000)
        self.assertEqual(tracks.normalize([clipped],3)[0]["end"],1.004)
        overlay = plan.overlay([dict(start=8000,stop=16056,id="a"*18,kind="music",text="【纯音乐】")])
        exact = overlay.absolute(overlay.inspect(8000,16056)[0][0],8000,16056)
        self.assertEqual(exact["end"],16056/16000)

    def test_external_batch_and_readers_do_not_receive_library_records(self):
        from video_learning.desk import bridge
        target = self.second(ident="c",text=None)
        self.app.local(target["uid"],dict(mode="local",model="base",origin="1"*64))
        self.assertNotIn("learnedCount",self.finished())
        self.assertEqual(len(self.calls),1)
        self.assertEqual(len(self.calls[0]),len(self.raw))
        task = self.run_local()
        selection = bridge.call(self.cat,"media_transcriber_lines",
                                dict(uid=self.uid,track=task["learnedTrack"]))
        self.assertEqual(selection["items"][1]["text"],"【歌曲前奏】")
        self.assertNotIn(self.saved["sample"],str(selection))
        self.assertNotIn("sample",str(self.rpc("tasks",{})))
        with self.assertRaises(core.Problem):
            bridge.call(self.cat,"media_transcriber_learning",{})

    def test_full_recording_and_cancellation_during_lookup(self):
        from video_learning.desk.tasks import Cancelled
        tid = tracks.register(self.dir,[dict(start=0,end=46,text="需要核听")],"fixture")["track"]
        self.cat.switch(self.uid,tid,self.cat.load()["rev"])
        with self.cat.edit() as db:
            db["learning"]["samples"][self.saved["sample"]]["state"]="withdrawn"
        self.submit(line=1,auto=True,kind="speech",after="已核实的人声",basis="回听确认")
        def cancel(message):
            if message=="比对本机已核音频":
                raise Cancelled("取消")
        token = core.progress.set(cancel)
        try:
            with self.assertRaises(Cancelled):
                learning.matches(self.cat,self.dir)
        finally:
            core.progress.reset(token)
        self.assertFalse(self.cat.load()["learning"]["uses"])
        result = self.run_local()
        self.assertEqual(result["learnedCount"],1)
        row, = tracks.load(self.dir,result["learnedTrack"])[1]["rows"]
        self.assertEqual(row["text"],"已核实的人声")
        self.assertFalse(self.calls)


class ListeningAids(LearningFixture):
    def test_volume_mixture_and_shift_are_suggestions_only(self):
        self.original()
        sample = self.submit(auto=True)["sample"]
        clip = self.raw[320000:817888]
        quiet = softer(clip)
        shifted = noise(.13,8)+quiet[:-4160]
        args = self.second(shifted)
        db = self.cat.load()
        target = self.library/"items"/args["uid"]
        self.assertFalse(learning.matches(self.cat,target))
        result = self.rpc("learnHints",args)
        item, = result["options"]
        self.assertFalse(item["exact"])
        self.assertEqual((item["kind"],item["id"]),("prelude",sample))
        self.assertNotIn("clip",item)
        self.assertEqual(db,self.cat.load())
        self.assertEqual(self.app.detail(args["uid"])["rows"][0]["text"],"仍需回听")
        # The strong common bed is NOT permission to replace an overlaid voice.
        mixed = quiet[:160000]+noise(2,9)+quiet[224000:]
        audio(target,noise(10)+mixed+noise(20.441))
        self.assertFalse(learning.matches(self.cat,target))
        self.assertTrue(self.rpc("learnHints",args)["options"])
        audio(target,noise(46,8))
        self.assertFalse(self.rpc("learnHints",args)["options"])
        with self.cat.edit() as db:
            db["learning"]["samples"][sample]["state"]="withdrawn"
        with self.assertRaises(core.Problem):
            self.rpc("learnHints",args)
        audio(target,noise(10)+quiet+noise(20.441))
        self.assertFalse(self.rpc("learnHints",dict(args,rev=self.cat.load()["rev"]))["options"])

    def test_tone_silence_no_audio_and_unknown_are_not_decisions(self):
        tone = array("h",(round(6500*math.sin(i*2*math.pi*250/16000)) for i in range(48000))).tobytes()
        self.assertEqual(learn_hints.character(tone,16000,1),"music")
        self.assertEqual(learn_hints.character(tone[:8000],16000,1),"")
        self.assertEqual(learn_hints.character(noise(3),16000,1),"")
        args = self.second(bytes(497888))
        self.assertEqual(self.rpc("learnHints",args),dict(hint="silence",options=[]))
        self.assertFalse(self.learned()["samples"])
        with self.assertRaises(core.Problem):
            self.rpc("learnHints",dict(args,line=0))

    def test_exact_reference_without_permission_is_only_a_candidate(self):
        self.original()
        saved = self.submit(auto=False)
        args = self.second()
        entry, = self.rpc("learnHints",args)["options"]
        self.assertTrue(entry["exact"])
        self.assertEqual(entry["id"],saved["sample"])
        self.assertFalse(learning.matches(self.cat,self.library/"items"/args["uid"]))


class Words(LearningFixture):
    def word(self,before="深海",after="声海",**extra):
        return self.rpc("learnTerm",dict(rev=self.cat.load()["rev"],before=before,after=after,**extra))["term"]

    def state(self,term,value):
        self.rpc("learnState",dict(rev=self.cat.load()["rev"],ident=term,group="terms",state=value))

    def test_correction_is_atomic_and_only_suggests_in_its_series(self):
        old = self.original(gap=False)
        series = self.cat.make_series("访谈")["series"]
        with self.cat.edit() as db:
            db["episodes"][self.uid]["series"]=series
        args = dict(kind="speech",after="校对文字",basis="回听核实")
        with self.assertRaisesRegex(core.Problem,"原文"):
            self.submit(term=dict(before="从来没说过",after="校对",scope="series"),**args)
        self.assertEqual(self.app.detail(self.uid)["track"],old)
        self.assertFalse(self.learned()["samples"])
        saved = self.submit(term=dict(before="错误",after="校对",scope="series"),**args)
        self.assertTrue(saved.get("sample") and saved.get("term"))
        args = self.second(text="还有错误文字。")
        uid = args["uid"]
        self.assertFalse(self.app.detail(uid)["termHints"])
        self.cat.edit_item(uid,self.cat.load()["rev"],"同系列",series)
        d = self.app.detail(uid)
        hint, = d["termHints"]["1"]
        self.assertEqual((hint["id"],hint["at"],hint["after"]),(saved["term"],2,"校对"))
        self.assertEqual(d["rows"][0]["text"],"还有错误文字。")
        self.state(saved["term"],"paused")
        self.assertFalse(self.app.detail(uid)["termHints"])
        self.state(saved["term"],"active")
        self.assertTrue(self.app.detail(uid)["termHints"])
        self.state(saved["term"],"withdrawn")
        self.assertFalse(self.app.detail(uid)["termHints"])
        self.assertEqual(self.learned()["terms"][0]["state"],"withdrawn")

    def test_member_requires_manual_and_active_identity(self):
        tid = self.original(gap=False,sid=True)
        series = self.cat.make_series("同系列")["series"]
        with self.cat.edit() as db:
            db["episodes"][self.uid]["series"]=series
            pid = "c"*18
            db["people"][pid] = dict(active=True,name="样例",series=[series],samples=[])
        self.word("错误","正确",series=series,person=pid)
        self.assertFalse(self.app.detail(self.uid)["termHints"])
        d = self.app.detail(self.uid)
        selected = self.cat.label(self.uid,tid,d["rev"],"S1",person=pid,basis="确认发言人")
        self.assertTrue(self.app.detail(self.uid)["termHints"])
        base = tracks.load(self.dir,selected["track"])[1]
        base["labels"]["S1"]["automatic"]=True
        auto = tracks.register(self.dir,base["rows"],"auto",labels=base["labels"])["track"]
        self.cat.switch(self.uid,auto,self.cat.load()["rev"])
        self.assertFalse(self.app.detail(self.uid)["termHints"])
        with self.assertRaisesRegex(core.Problem,"常驻人物"):
            self.submit(kind="speech",after="校对文字",basis="回听",term=dict(before="错误",after="校对",scope="person"))
        self.cat.switch(self.uid,selected["track"],self.cat.load()["rev"])
        self.cat.manage(pid,"pause",self.cat.load()["rev"])
        self.assertFalse(self.app.detail(self.uid)["termHints"])
        archive = self.rpc("learnExport",{})
        with self.cat.edit() as db:
            db.pop("learning")
        restored = self.rpc("learnImport",dict(archive=archive,rev=self.cat.load()["rev"]))
        self.assertEqual(restored["terms"],1)
        self.assertEqual(self.learned()["terms"][0]["state"],"paused")
        with self.assertRaisesRegex(core.Problem,"常驻人物"):
            self.state(self.learned()["terms"][0]["id"],"active")

    def test_edit_ambiguity_and_boundaries(self):
        args = self.second(text="📣深海和深海，Testers，李老师")
        uid = args["uid"]
        tid = self.word()
        self.word(after="申海",term=tid)
        self.word(after="森海")
        self.word("Test","TEST")
        self.word("李","李老师")
        with self.assertRaisesRegex(core.Problem,"相同"):
            self.word(after="森海")
        with self.assertRaises(core.Problem):
            self.word(after="深海")
        d = self.app.detail(uid)
        options = d["termHints"]["1"]
        self.assertEqual({v["after"] for v in options},{"申海","森海"})
        self.assertEqual(options[0]["at"],1)
        self.assertEqual(d["track"],args["tid"])
        with self.cat.edit() as db:
            db["learning"]["enabled"]=False
        self.assertFalse(self.app.detail(uid)["termHints"])


class Control(LearningFixture):
    def setUp(self):
        super().setUp()
        self.old = self.original()
        self.saved = self.submit(auto=True)
        self.sample = self.saved["sample"]
        self.cat.switch(self.uid,self.old,self.cat.load()["rev"])
        self.version = learning.fill_slot(self.cat,self.uid,self.old,self.cat.load()["rev"],
                                          dict(line=2,start=10,end=25.559))
        self.use = self.learned()["uses"][0]["id"]
        self.command("learnTerm",before="声音",after="声因")

    def command(self,op,**kwargs):
        return self.rpc(op,dict(rev=self.cat.load()["rev"],**kwargs))

    def change(self,kind="prelude",auto=False,**extra):
        return self.command("learnRevise",sample=self.sample,kind=kind,after="",basis="重新回听",
                            scope="library",auto=auto,**extra)

    def test_feedback_counts_and_reversible_controls(self):
        self.assertEqual(self.learned()["stats"],dict(total=1,correct=0,wrong=0,unchecked=1))
        for value in ("correct","correct","wrong"):
            self.command("learnFeedback",ident=self.use,value=value)
            stats = self.learned()["stats"]
            self.assertEqual((stats[value],stats["total"],stats["unchecked"]),(1,1,0))
        self.assertFalse(learning.matches(self.cat,self.dir))
        self.command("learnFeedback",ident=self.use,value="")
        self.assertFalse(learning.matches(self.cat,self.dir))
        self.assertEqual(self.learned()["stats"]["unchecked"],1)
        for state in ("withdrawn","active"):
            self.command("learnState",group="samples",ident=self.sample,state=state)
            self.assertFalse(learning.matches(self.cat,self.dir))
        current = self.learned()["samples"][0]
        self.command("learnRevise",sample=self.sample,kind="prelude",after="",basis=current["basis"],
                     scope="library",auto=True)
        self.assertEqual(len(self.learned()["samples"]),1)
        self.assertTrue(learning.matches(self.cat,self.dir))
        self.command("learnEnable",enabled=False)
        self.assertFalse(learning.matches(self.cat,self.dir))
        self.command("learnEnable",enabled=True)
        self.assertTrue(learning.matches(self.cat,self.dir))
        self.assertEqual(self.app.detail(self.uid)["track"],self.version)

    def test_backup_restores_paused_and_respects_feedback_and_prior_decisions(self):
        self.command("learnFeedback",ident=self.use,value="correct")
        new = self.change(kind="outro",auto=True)["sample"]
        self.assertNotEqual(new,self.sample)
        self.assertEqual(learning.matches(self.cat,self.dir)[0]["kind"],"outro")
        self.assertEqual(self.app.detail(self.uid)["rows"][1]["sound_kind"],"prelude")
        archive = self.rpc("learnExport",{})
        self.assertNotIn("auto",archive["records"]["samples"][0])
        self.assertNotIn(str(self.dir),json.dumps(archive,ensure_ascii=False))
        before = self.cat.load()
        self.assertEqual(self.command("learnImport",archive=archive)["skipped"],4)
        self.assertEqual(before,self.cat.load())
        self.command("learnState",group="samples",ident=new,state="withdrawn")
        self.command("learnImport",archive=archive)
        self.assertEqual(self.cat.load()["learning"]["samples"][new]["state"],"withdrawn")
        with self.cat.edit() as db:
            db.pop("learning")
        result = self.command("learnImport",archive=archive)
        self.assertEqual(result,dict(terms=1,samples=2,uses=1,skipped=0))
        self.assertEqual(self.learned()["stats"]["correct"],1)
        self.assertFalse(learning.matches(self.cat,self.dir))
        self.assertTrue(all(not s["auto"] and s["state"]!="active" for s in self.learned()["samples"]))
        self.assertEqual(self.learned()["terms"][0]["state"],"paused")
        self.assertEqual(self.app.detail(self.uid)["track"],self.version)

    def test_invalid_archive_cannot_inject_audio_paths_or_permission_or_fake_feedback(self):
        before = self.cat.load()
        for field,value in (("auto",True),("episode","../bad"),("track","0"*16),("text","伪造"),
                            ("kind","song"),("line",True),("previous",self.sample),("basis","<x>")):
            archive = self.rpc("learnExport",{})
            archive["records"]["samples"][0][field]=value
            archive["checksum"]=core.digest(core.encoded(archive["records"]))
            with self.assertRaises(core.Problem):
                self.command("learnImport",archive=archive)
        for group,key,value in (("uses","feedback","fake"),("terms","person","x"),("samples","clip",{})):
            archive = self.rpc("learnExport",{})
            archive["records"][group][0][key]=value
            archive["checksum"]=core.digest(core.encoded(archive["records"]))
            with self.assertRaises(core.Problem):
                self.command("learnImport",archive=archive)
        self.assertEqual(self.cat.load(),before)
        archive = self.rpc("learnExport",{})
        audio(self.dir,noise(46,4))
        with self.assertRaises(core.Problem):
            self.command("learnImport",archive=archive)
        self.assertEqual(self.cat.load(),before)
