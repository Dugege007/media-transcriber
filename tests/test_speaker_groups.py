"""Voice group settings, version provenance and explicit local correction."""
import os
import wave
from unittest.mock import patch

from support import Sandbox, core, jobs, tracks
from video_learning import speakers
from video_learning.desk import grouping, reconcile, service


def bounds(low, high):
    return dict(speakerRange=dict(min=low,max=high))


def episode(app, uid="b"*24, duration=120):
    folder = jobs.directory(app.home,uid)
    audio = folder/"audio.wav"
    folder.mkdir(parents=True,exist_ok=True)
    with wave.open(str(audio),"wb") as out:
        out.setparams((1,2,16000,0,"NONE",""))
        out.writeframes(bytes(duration*32000))
    sha = core.fingerprint(audio)
    core.save(folder/"source"/"example.wav",audio.read_bytes())
    core.save(folder/"media.json",dict(title="圆桌讨论",sha256=sha,file="example.wav",duration=duration,
                                      video=None,audio=0,bytes=audio.stat().st_size,languages=["zh"]))
    core.save(folder/"source.json",dict(id=uid,site="Local",audio_index=0,url=""))
    core.save(folder/"audio.json",dict(seconds=duration,media=sha,sha256=sha))
    app.catalog.attach(uid)
    return folder


def turns(total,short=0):
    return [dict(start=i*22,end=i*22+(4 if i<short else 20),speaker_id=f"S{i+1:02d}") for i in range(total)]


class Groups(Sandbox):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ))
        self.app = service.Workspace(self.library,self.root/"state",inherit=False)
        self.addCleanup(self.app.tasks.queue.join)
        self.folder = episode(self.app,duration=30)
        self.uid = self.folder.name
        self.assets = self.root/"models"
        for name in ("embedding.onnx","segmentation.onnx"):
            core.save(self.assets/name,b"model")
        self.enterContext(patch.object(speakers,"model_path",return_value=self.assets))
        self.enterContext(patch.object(speakers,"available",return_value={"sherpa":True}))
        self.enterContext(patch.object(self.app.components,"ensure"))
        self.model = self.enterContext(patch.object(speakers,"run",side_effect=self.predict))
        self.calls = []
        self.auto = 43
        self.limited = None

    def predict(self,args,**kwargs):
        n = args[-2]
        self.calls.append(n)
        count = (n if self.limited is None else self.limited) if n else self.auto
        return core.encoded([dict(start=i*28/count,end=(i+1)*28/count-.01,speaker_id=i) for i in range(count)])

    def test_normalization_cli_and_all_invalid_forms(self):
        for low,high in [(2,3),(6,10),(1,100)]:
            self.assertEqual(speakers.cli_options(f"{low}-{high}")["speakerRange"],dict(min=low,max=high))
            self.assertEqual(speakers.options(bounds(low,high))["speakerRange"],dict(min=low,max=high))
        self.assertEqual(speakers.cli_options(None),{"speakers":None})
        self.assertEqual(speakers.cli_options("4-4"),{"speakers":4})
        self.assertEqual(speakers.cli_options("auto"),{"speakers":0})
        self.assertEqual(speakers.cli_options("23"),{"speakers":23})
        for bad in ["4-","1.5-5","-2","0-10","2-101","foo","10-9"]:
            with self.assertRaises(core.Problem):
                speakers.cli_options(bad)
        for args in [bounds(0,2),bounds(2,101),bounds(True,3),bounds(2,3.5),bounds(6,5),
                     dict(speakerRange={"min":2}),dict(speakerRange=[1,2]),dict(speakerRange={}),
                     dict(speakers=False),dict(speakers=2,**bounds(1,3)),dict(speakers=0,**bounds(1,3))]:
            with self.subTest(args=args),self.assertRaises(core.Problem):
                self.app.local(self.uid,args)
        self.assertEqual(self.app.tasks.list(),[])

    def detect(self,a,b):
        return grouping.detect(self.folder,bounds(a,b),lambda *_:None)

    def test_auto_and_boundary_cache_keep_versions_and_group_statistics_separate(self):
        x=self.detect(3,5)
        self.assertEqual(self.calls,[0,5])
        self.assertEqual((x["count"],x["autoCount"],x["decision"]),(5,43,"upper"))
        self.assertIn("按上限 5 重分",x["label"])
        self.assertTrue(self.detect(3,5)["reused"])
        self.assertNotEqual(self.detect(2,5)["diarization"],x["diarization"])
        self.assertEqual(self.detect(1,100)["decision"],"within")
        self.assertEqual(self.calls,[0,5])
        core.save(self.assets/"embedding.onnx",b"updated")
        self.assertNotEqual(self.detect(3,5)["diarization"],x["diarization"])
        self.assertEqual(self.calls,[0,5,0,5])
        previous=speakers.load(self.folder,x["diarization"])
        self.assertEqual(previous["settings"]["speakerRange"],dict(min=3,max=5))
        self.assertEqual(speakers.load(self.folder,previous["settings"]["chosen"])["turns"],previous["turns"])
        self.assertEqual(len(self.app.detail(self.uid)["groupings"]),8)

    def test_low_boundary_and_equal_endpoints(self):
        self.auto=2
        x=self.detect(4,8)
        self.assertEqual((x["count"],x["decision"]),(4,"lower"))
        self.assertEqual(self.calls,[0,4])
        self.assertEqual(self.detect(7,7)["requested"],7)
        self.assertEqual(self.calls,[0,4,7])

    def test_warnings_do_not_remove_short_voices_or_register_people(self):
        for total,short,warn in [(9,8,False),(10,4,False),(10,5,True),(43,22,True),(43,21,False)]:
            data=dict(settings={"count":0},turns=turns(total,short),engine="fixture")
            g=speakers.summary("a"*16,data)
            self.assertEqual((g["count"],g["shortCount"],g["suspect"]),(total,short,warn))
        unlabelled=[dict(start=i*4,end=i*4+3,speaker_id="S") for i in range(7)]
        unlabelled.append(dict(start=27,end=27.4,speaker_id="guest"))
        v,_=speakers.store(self.folder,unlabelled,"fixture")
        g=self.app.detail(self.uid)["groupings"][0]
        self.assertEqual(g["diarization"],v)
        self.assertEqual(g["confirmed"],0)
        self.assertIn("guest",g["anchors"])
        self.assertNotIn("guest",g["clips"])
        self.assertEqual([ab[0] for ab in g["clips"]["S"]],[.22,12.22,24.22])
        self.assertEqual(self.app.catalog.load()["people"],{})

    def test_unlinked_group_preview_is_read_only_and_keeps_uncertain_lines(self):
        rows=[dict(start=0,end=1,text="开场"),dict(start=1,end=2,text="一起说话"),
              dict(start=2,end=3,text="【歌曲前奏】",sound_kind="prelude"),
              dict(start=3,end=4,text="回答"),dict(start=27,end=29,text="末尾")]
        tid=tracks.register(self.folder,rows,"fixture")["track"]
        self.app.catalog.attach(self.uid,tid)
        before=self.app.detail(self.uid)
        self.assertNotIn("speakerPreview",before)
        turns=[dict(start=i*2,end=i*2+2,speaker_id=f"S{i+1}") for i in range(10)]
        turns.append(dict(start=1,end=2,speaker_id="S2"))
        version,_=speakers.store(self.folder,turns,"fixture")
        db=self.app.catalog.load()
        files={p:core.fingerprint(p) for p in self.folder.rglob("*.json")}
        detail=self.app.detail(self.uid)
        self.assertTrue(detail["groupings"][0]["suspect"])
        self.assertEqual(detail["speakerPreview"],dict(diarization=version,rows={
            "1":dict(speaker_id="S1"),
            "2":dict(speaker_issue="overlap",speaker_label="重叠发言待核"),
            "4":dict(speaker_id="S2"),
            "5":dict(speaker_issue="unmatched",speaker_label="发言人待核")}))
        for field in ("track","rows","people","labels","clips","pending","versions"):
            self.assertEqual(detail[field],before[field])
        for fmt in ("srt","md"):
            exported=service.export(self.app.home,self.uid,tid,fmt)
            self.assertNotIn("S1",exported)
            self.assertNotIn("重叠发言待核",exported)
        self.assertEqual(self.calls,[])
        self.assertEqual(db,self.app.catalog.load())
        self.assertEqual(files,{p:core.fingerprint(p) for p in self.folder.rglob("*.json")})
        speakers.store(self.folder,turns[:2],"fixture")
        self.assertNotIn("speakerPreview",self.app.detail(self.uid))

    def test_preview_never_replaces_existing_assignments_or_pending_decisions(self):
        version,_=speakers.store(self.folder,turns(2,2),"fixture")
        self.assertNotIn("speakerPreview",self.app.detail(self.uid))
        row=dict(start=0,end=1,text="开场")
        for fields,metadata in [({"speaker_id":"嘉宾"},{}),({"speaker_issue":"unmatched"},{}),
                                ({},{"labels":{"S01":{"name":"小张"}}}),({},{"diarization":version}),
                                ({"sound_kind":"silence","text":"【静音】"},{})]:
            with self.subTest(fields=fields,metadata=metadata):
                tid=tracks.register(self.folder,[dict(row,**fields)],"fixture",**metadata)["track"]
                self.app.catalog.switch(self.uid,tid,self.app.catalog.load()["rev"])
                self.assertNotIn("speakerPreview",self.app.detail(self.uid))

    def test_preview_requires_valid_multiple_speakers_without_count_mismatch(self):
        self.app.import_text(self.uid,"1\n00:00.000 --> 00:01.000\n原话\n")
        version,_=speakers.store(self.folder,turns(2,2),"fixture",settings=dict(count=3))
        self.assertNotIn("speakerPreview",self.app.detail(self.uid))
        core.save(self.folder/"diarizations"/(version+".json"),{})
        self.assertNotIn("speakerPreview",self.app.detail(self.uid))
        speakers.store(self.folder,turns(1),"fixture")
        self.assertNotIn("speakerPreview",self.app.detail(self.uid))

    def run_align(self,tid,low,high):
        with patch.object(tracks,"transcribe",side_effect=AssertionError) as local,patch.object(
                self.app.online,"execute",side_effect=AssertionError) as online:
            self.app.local(self.uid,dict(mode="align",track=tid,**bounds(low,high)))
            self.app.tasks.queue.join()
            self.assertEqual((local.call_count,online.call_count),(0,0))
        job = self.app.tasks.list()[0]
        self.assertEqual(job["state"],"done",job)
        self.assertFalse(job["lanes"])
        return job

    def test_invalid_voice_end_keeps_transcription_and_never_publishes_invalid_turns(self):
        # A real 9.441 s sample produced a last turn ending at 9.953 s.
        last=dict(start=.031,end=9.953,speaker_id=2)
        with self.assertRaisesRegex(core.Problem,"发言时间超出"):
            speakers.normalize_turns([last],9.441)
        self.assertEqual(speakers.normalize_turns([dict(last,end=9.941)],9.441)[0]["end"],9.441)
        self.model.side_effect=lambda *a,**kw:core.encoded([dict(last,end=30.512)])
        tid=self.app.import_text(self.uid,"1\n00:00.000 --> 00:02.000\n示例\n")["track"]
        self.assertIn("人数待核",self.run_align(tid,1,2)["message"])
        with patch.object(service,"choose_model",return_value=self.assets),patch.object(
                tracks,"transcribe",return_value={"track":tid}) as transcribe:
            self.app.local(self.uid,dict(mode="local",model="small",**bounds(1,2)))
            self.app.tasks.queue.join()
        transcribe.assert_called_once()
        self.assertIsNone(transcribe.call_args.kwargs["diarization"])
        job=self.app.tasks.list()[0]
        self.assertEqual((job["state"],job["lanes"][0]["state"]),("done","done"))
        self.assertIn("人数待核",job["message"])
        self.assertEqual(self.app.detail(self.uid)["track"],tid)
        self.assertEqual(self.app.detail(self.uid)["groupings"],[])
        self.assertFalse(list((self.folder/"speaker-cache").glob("*.json")))

    def test_realign_keeps_words_and_times_but_does_not_invent_people(self):
        tid=self.app.import_text(self.uid,"1\n00:00.000 --> 00:02.000\n示例\n")["track"]
        self.auto=0
        self.assertIn("人数待核",self.run_align(tid,2,3)["message"])
        self.auto,self.limited=6,1
        job=self.run_align(tid,2,3)
        self.assertIn("人数待核",job["message"])
        self.assertEqual(self.app.detail(self.uid)["track"],tid)
        self.limited=None
        job=self.run_align(tid,2,4)
        self.assertEqual([s["name"] for s in job["stages"]],["speakers","fixed","align","save"])
        self.assertEqual(job["grouping"]["speakerRange"],dict(min=2,max=4))
        self.assertTrue(job["groupingResult"]["autoReused"])
        detail=self.app.detail(self.uid)
        self.assertNotEqual(detail["track"],tid)
        self.assertEqual(detail["rows"][0]["text"],"示例")
        self.assertEqual(detail["rows"][0]["end"],2)
        self.assertEqual(detail["labels"],{})
        self.assertEqual(len(detail["versions"]),2)

    def start_merge(self,labels=None):
        data=[("a",0,4),("b",3,6),("c",7,11),("a",12,16),("b",17,21)]
        v,_=speakers.store(self.folder,[dict(speaker_id=k,start=a,end=b) for k,a,b in data],"test")
        original=reconcile.draft(self.folder,[(0,2),(2,5),(7,10),(12,15),(17,20),(20,29)],
                                 [dict(name=k,model=k) for k in "AB"],
                                 [[k+str(i) for i in range(6)] for k in "AB"],v)
        tid=original["track"]
        _,track=tracks.load(self.folder,tid)
        self.assertEqual(track["rows"][1]["speaker_issue"],"overlap")
        self.assertEqual(track["rows"][-1]["speaker_issue"],"weak")
        corrected=tracks.correct(self.folder,tid,[dict(line=1,before="A0",after="校订文字",basis="回听")])
        tid=corrected["track"]
        if labels:
            _,md=tracks.load(self.folder,tid)
            tid=tracks.register(self.folder,md["rows"],"labeled",parent=tid,diarization=v,
                                labels=labels,speaker_notes=["原依据"])["track"]
        self.app.catalog.attach(self.uid,tid)
        self.app.catalog.note(self.uid,tid,3.8,"关于这句话")
        return dict(uid=self.uid,tid=tid,rev=self.app.catalog.load()["rev"],version=v,source="a",target="b")

    def test_merge_preserves_matrix_words_overlap_and_notes_and_switches_back(self):
        args=self.start_merge({"a":dict(name="主持人",basis="介绍"),"c":dict(name="来宾",basis="介绍"),
                               "b":dict(name="自动甲",automatic=True,basis="待核")})
        before=self.app.detail(self.uid)
        old=self.app.catalog.load()
        files={p:core.fingerprint(p) for p in self.folder.rglob("*.json")}
        plan=self.app.rpc("previewMerge",args)
        self.assertEqual(plan["confirmed"],"主持人")
        self.assertEqual((plan["affected"],plan["pending"],plan["overlaps"],plan["automatic"]),(3,1,1,1))
        self.assertEqual(old,self.app.catalog.load())
        self.assertEqual(files,{p:core.fingerprint(p) for p in self.folder.rglob("*.json")})
        commit=dict(args,signature=plan["signature"])
        with self.assertRaisesRegex(core.Problem,"确认"):
            self.app.rpc("mergeGroups",commit)
        with patch.object(tracks,"transcribe",side_effect=AssertionError),patch.object(
                self.app.online,"execute",side_effect=AssertionError):
            result=self.app.rpc("mergeGroups",dict(commit,confirm=True))
        self.assertEqual(self.model.call_count,0)
        after=self.app.detail(self.uid)
        self.assertEqual(after["track"],result["track"])
        self.assertEqual(before["audit"],after["audit"])
        self.assertEqual(before["notes"],after["notes"])
        self.assertEqual(old["people"],self.app.catalog.load()["people"])
        self.assertEqual(after["labels"]["b"],before["labels"]["a"])
        self.assertNotIn("a",after["labels"])
        self.assertEqual(after["rows"][0]["text"],"校订文字")
        self.assertEqual(after["rows"][1]["candidates"],["b"])
        for old_row,new_row in zip(before["rows"],after["rows"]):
            for k in ("start","end","text","speaker_issue"):
                self.assertEqual(old_row.get(k),new_row.get(k))
            self.assertNotIn("a",new_row.get("candidates",[]))
        self.assertEqual(after["people"],["b","c"])
        self.assertTrue(all(a>=12 for a,_ in after["clips"]["b"]))
        g,=[g for g in after["groupings"] if g["active"]]
        self.assertEqual(g["count"],2)
        self.assertEqual(g["seconds"]["b"],14)
        self.assertEqual(g["confirmed"],2)
        exported=service.export(self.app.home,self.uid,result["track"],"srt")
        self.assertIn("主持人（b） 校订文字",exported)
        self.assertIn("重叠发言待核",exported)
        self.assertIn("语音依据不足待核",exported)
        self.assertNotIn("自动甲",exported)
        self.assertTrue(all(core.fingerprint(p)==h for p,h in files.items()))
        self.app.catalog.switch(self.uid,args["tid"],after["rev"])
        restored=self.app.detail(self.uid)
        for key in ("rows","clips","labels","notes","audit","people"):
            self.assertEqual(restored[key],before[key])

    def test_merge_rejects_cross_episode_self_scope_conflict_and_stale_preview(self):
        args=self.start_merge({"a":dict(name="甲",person="p"),"b":dict(name="乙",person="q")})
        for fields in ({},{"target":"a"},{"target":"not_present"},{"version":"a"*16},
                       {"rev":None},{"uid":"c"*24}):
            with self.assertRaises(core.Problem):
                self.app.rpc("previewMerge",dict(args,**fields))
        args["target"]="c"
        plan=self.app.rpc("previewMerge",args)
        commit=dict(args,signature=plan["signature"],confirm=True)
        with self.assertRaisesRegex(core.Problem,"范围"):
            self.app.rpc("mergeGroups",dict(commit,source="b"))
        self.app.catalog.note(self.uid,args["tid"],0,"新修改")
        with self.assertRaisesRegex(core.Problem,"更新"):
            self.app.rpc("mergeGroups",commit)
        self.assertEqual(self.app.detail(self.uid)["track"],args["tid"])

    def test_pause_concealing_a_short_guest_can_be_heard_without_inference(self):
        # A single long group can contain two voices. Mark the listening window, never guess a name.
        with wave.open(str(self.folder/"audio.wav"),"wb") as out:
            out.setparams((1,2,16000,0,"NONE",""))
            for seconds,level in [(9,500),(1,0),(3,600),(17,0)]:
                out.writeframes(level.to_bytes(2,"little")*(16000*seconds))
        meta=core.read(self.folder/"audio.json")
        core.save(self.folder/"audio.json",dict(meta,sha256=core.fingerprint(self.folder/"audio.wav")))
        v,_=speakers.store(self.folder,[dict(start=0,end=13,speaker_id="A"),
                                       dict(start=14,end=15,speaker_id="B")],"fixture")
        original=self.app.catalog.load()
        clips=self.app.rpc("briefSpeech",dict(uid=self.uid,version=v))
        self.assertEqual(clips,[dict(start=10,end=13,sid="A",kind="pause"),
                                dict(start=14,end=15,sid="B",kind="turn")])
        self.assertEqual(self.app.catalog.load(),original)
        self.assertEqual(self.calls,[])
