"""No real identity data. Test local profile policy, version safety and role assignment."""
from unittest.mock import patch

from support import Sandbox, core, jobs, tracks
from video_learning.desk import identity
from video_learning.desk.catalog import Catalog


class Profiles(Sandbox):
    def setUp(self):
        super().setUp()
        self.c = Catalog(self.library)
        self.a = self.c.make_series("A")["series"]
        self.b = self.c.make_series("B")["series"]
        for m in ("a", "b", "c"):
            uid = m*24
            folder = jobs.directory(self.library, uid)
            core.save(folder/"source/recording.wav", b"fixture")
            meta = dict(title="example", sha256=core.digest(b"fixture"), file="recording.wav",
                        duration=20, video=None, audio=0, bytes=7, languages=["zh"])
            core.save(folder/"media.json", meta)
            core.save(folder/"source.json", dict(id=uid, site="Local", audio_index=0, url=""))
            rows = [dict(start=i*5, end=i*5+4, text=str(i), speaker_id="AB"[i%2]) for i in range(4)]
            tid = tracks.register(folder, rows, "test")["track"]
            self.c.attach(uid,tid,self.a if m != "c" else self.b)
        self.x, self.y, self.z = [m*24 for m in "abc"]

    def test_unknown_near_ties_collisions(self):
        refs = {"p": [[1, 0]], "q": [[0, 1]]}
        def result(v):
            return identity.decide({"s": v}, refs)["s"]["status"]
        self.assertEqual(result([[1,0],[1,0]]), "auto")
        self.assertEqual(result([[1,0]]), "review")
        self.assertEqual(result([[-1,0],[-1,0]]), "unknown")
        self.assertEqual(result([[.71,.70],[.71,.70]]), "review")
        self.assertEqual(result([[1,0],[0,1]]), "review")
        self.assertTrue(all(r["status"]=="review" for r in identity.decide(
            {"s":[[1,0]]*2, "t":[[1,0]]*2},refs).values()))

    def test_skip_overlaps_short_and_unresolved(self):
        rows=[{"start":s,"end":e,"speaker_id":p} for s,e,p in
              [(0,6,"A"),(2,5,"B"),(7,8,"C"),(9,18,None),(19,24,"D")]]
        self.assertEqual(set(identity.select_clips({"rows":rows})),{"D"})

    def test_concurrent_edits_and_source_safety(self):
        d = self.c.detail(self.x)
        self.c.position(self.x,1)
        change = dict(uid=self.x,tid=d["track"],rev=d["rev"],line=1,before="0",after="开场",sid="B",basis="确认")
        t = self.c.correct(**change)["track"]
        self.assertNotEqual(t, d["track"])
        with self.assertRaises(core.Problem):
            self.c.correct(**change)
        self.c.attach(self.x, d["track"])
        self.assertEqual(self.c.detail(self.x)["track"],t)
        self.c.switch(self.x,d["track"],self.c.load()["rev"])
        self.assertEqual(self.c.detail(self.x)["rows"][0]["text"], "0")
        n=self.c.note(self.x,d["track"],1,"想法")["note"]
        with self.assertRaises(core.Problem):
            self.c.note(self.y,d["track"],1,"不能错配",note_id=n)
        self.assertEqual(self.c.listing()["notes"][0]["body"],"想法")

    def match(self, uid):
        d = self.c.detail(uid)
        self.c.match(uid,d["track"],d["rev"])
        return self.c.detail(uid)

    def fake(self, folder, clips):
        return "model", {k: ([[1,0]] if (k=="A") == (folder.name==self.x) else [[0,1]])*len(v)
                         for k,v in clips.items()}

    @patch.object(identity, "protect", lambda value, decrypt=False:value)
    def test_separate_series_confirm_only_and_forget(self):
        with patch.object(identity, "extract", self.fake):
            d = self.c.detail(self.x)
            with self.assertRaises(core.Problem):
                self.c.label(self.x,d["track"],d["rev"],"A","小宇",remember=True,indices=[2],basis="脚本")
            p = self.c.label(self.x,d["track"],d["rev"],"A","小宇","主持人",remember=True,
                             indices=[0],basis="脚本")["person"]
            m = self.match(self.y)
            self.assertTrue(m["labels"]["B"]["automatic"])
            self.assertNotIn("A",m["labels"])
            self.assertNotIn("value",self.c.listing()["people"][p]["samples"][0])
            self.assertEqual(len(self.c.load()["people"][p]["samples"]),1)
            self.assertFalse(self.match(self.z)["labels"])
            self.c.update_series(self.b,"其他系列",True,self.c.load()["rev"])
            d=self.match(self.z)
            self.assertTrue(d["matches"]["B"]["cross"])
            self.assertFalse(d["labels"])
            self.c.label(self.z,d["track"],d["rev"],"B",person=p,role="嘉宾",basis="手工核实")
            self.assertEqual(self.c.detail(self.z)["labels"]["B"]["role"],"嘉宾")
            self.c.manage(p,"pause",self.c.load()["rev"])
            self.assertFalse(self.match(self.y)["labels"])
            self.c.manage(p,"resume",self.c.load()["rev"])
            self.assertTrue(self.match(self.y)["labels"])
            self.c.manage(p,"withdraw",self.c.load()["rev"],uid=self.x,sid="A")
            self.assertFalse(self.match(self.y)["labels"])
            self.c.manage(p,"forget",self.c.load()["rev"])
            self.assertFalse(self.c.listing()["people"])
