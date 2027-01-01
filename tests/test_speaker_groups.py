"""Voice group settings, version provenance and explicit local correction."""
import os
import wave
from unittest.mock import patch

from support import Sandbox, core, jobs, tracks
from video_learning import speakers
from video_learning.desk import grouping, service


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
