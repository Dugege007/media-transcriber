"""Only local temporary recordings and synthetic signals. No accounts, model or network."""
import json
import random
from unittest.mock import patch
import wave

from support import core, tracks
from test_studio_desk import DeskFixture
from video_learning import sounds, speakers
from video_learning.desk import identity, learning, recording_notes, service


def noise(seconds, seed=1, rate=16000):
    return random.Random(seed).randbytes(int(2*seconds*rate))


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
