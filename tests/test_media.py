"""Test source selection, captions, track histories and real media preparation."""
import json
import shutil
import subprocess
import sys
import unittest
from unittest.mock import patch

from support import Sandbox, core, jobs, tracks
from video_learning import media, sources
from video_learning.core import Problem


class SourceTest(Sandbox):
    def test_identity(self):
        key = "BV17x411w7KC"
        url = "https://m.bilibili.com/video/" + key
        def uid(s):
            return sources.identify(s)[0]["id"]
        self.assertEqual(uid(key), uid(url + "/?p=1&share_source=test"))
        self.assertNotEqual(uid(key), uid(url+"?p=2"))
        self.assertEqual(uid("https://youtu.be/abcdefghijk?si=x"),
                         uid("https://www.youtube.com/watch?v=abcdefghijk&t=10"))
        for bad in [url+"?p=0", url+"?p=2&p=3", "https://www.bilibili.com/cheese/play/ss1",
                    "https://bilibili.com.example.net/video/"+key, "http://localhost/test",
                    "https://127.0.0.1/test", "https://name:pass@www.bilibili.com/video/"+key]:
            with self.assertRaises(ValueError):
                uid(bad)
        with self.assertRaises(Problem):
            sources.public_link("https://v.example/video?token=secret", ["v.example"])

    def test_page_mismatch(self):
        url = "https://www.bilibili.com/video/BV17x411w7KC?p=3"
        wrong = json.dumps({"id": "BV17x411w7KC_p1", "title": "测试", "duration": 12}).encode()
        with patch.object(sources, "run", return_value=wrong), patch.object(sources, "tool", return_value="bin"):
            with self.assertRaisesRegex(Problem, "分 P"):
                jobs.prepare(self.library, url)
            with self.assertRaisesRegex(Problem, "正片时长"):
                jobs.prepare(self.library, "https://www.bilibili.com/cheese/play/ep1")
        self.assertFalse(list(self.library.rglob("audio.wav")))

    def test_no_accidental_playlist_or_site(self):
        entry = {"url": "https://youtu.be/abcdefghijk"}
        with patch.object(sources, "run", return_value=json.dumps({"entries": [entry, entry]}).encode()), \
                patch.object(sources, "tool", return_value="bin"):
            with self.assertRaisesRegex(Problem, "重复"):
                sources.playlist("https://youtube.com/playlist?list=x")
        self.assertFalse(self.library.exists())
        with self.assertRaises(Problem):
            jobs.directory(self.library, "../x")
        with self.assertRaises(Problem):
            core.child(self.folder, "../x")

    def test_nonblocking_lock_and_error_privacy(self):
        with core.lock(self.folder), self.assertRaisesRegex(Problem, "独占"):
            with core.lock(self.folder):
                self.fail()
        with self.assertRaises(Problem) as err:
            core.run([sys.executable, "-c", "raise ValueError('PRIVATE')"], label="取材", timeout=10)
        self.assertNotIn("PRIVATE", str(err.exception))

    def test_site_subtitles_require_same_source_and_lang(self):
        src = sources.identify("https://www.bilibili.com/video/BV17x411w7KC?p=2")[0]
        info = {"duration":20,"external_id":"BV17x411w7KC_p2"}
        answer = {"duration":20,"id":info["external_id"], "subtitles":{
                "zh-Hans":[{"ext":"srt","url":"secret"}],"danmaku":[{"ext":"xml"}],
                "all":[{"ext":"vtt"}]}}
        def remote(cmd, cwd, **kw):
            self.assertIn("--skip-download",cmd)
            if "--write-auto-subs" not in cmd:
                (cwd/"caption.zh-Hans.srt").write_text(
                    "1\n00:00:00,000 --> 00:00:02,000\n测试",encoding="utf-8")
            return json.dumps(answer).encode()
        with patch.object(sources,"run",side_effect=remote), patch.object(sources,"_yt",return_value=[]):
            self.assertEqual(sources.captions(src,info),{"subtitles":["zh-Hans"],"automatic_captions":[]})
            text=sources.captions(src,info,lang="zh-Hans")
            self.assertEqual(tracks.parse(text)[0]["text"],"测试")
            for lang in ("all", "en.*", "en,zh", "live_chat"):
                with self.assertRaises(Problem):
                    sources.captions(src,info,lang=lang)
            for patch_meta in ({"id":"BV17x411w7KC_p1"},{"id":info["external_id"],"duration":12}):
                answer.update(patch_meta)
                with self.assertRaisesRegex(Problem,"变化"):
                    sources.captions(src,info,lang="zh-Hans")


class TrackTest(Sandbox):
    def test_roundtrip(self):
        srt = "1\r\n00:00:00,500 --> 00:00:03,000\r\n蓝色\r\n\r\n2\r\n00:00:10,000 --> 00:00:19,200\r\n风扇"
        reg = tracks.register(self.folder, tracks.parse(srt), "本地字幕")
        self.assertEqual(reg["gaps"], [[3, 10]])
        base, rows = tracks.load(self.folder)
        self.assertEqual(tracks.select(rows, 3, 15)[0]["line"], 2)
        fixes = [{"line": 1, "before": "蓝色", "after": "红色", "basis": "00:02 画面核实"}]
        out = tracks.correct(self.folder, base, fixes)
        self.assertNotEqual(base, out["track"])
        self.assertEqual(tracks.load(self.folder, base)[1]["rows"][0]["text"], "蓝色")
        new = tracks.load(self.folder, out["track"])[1]
        self.assertEqual(len(tracks.compare(rows, new)), 1)
        self.assertEqual(new["parent"], base)
        with self.assertRaises(Problem):
            tracks.correct(self.folder, out["track"], fixes)
        with self.assertRaises(Problem):
            tracks.load(self.folder)
        file = self.folder / "tracks" / (base+".json")
        file.write_text("{}", encoding="utf-8")
        with self.assertRaises(Problem):
            tracks.load(self.folder, base)

    def test_vtt(self):
        data = tracks.parse("WEBVTT\n\n00:01.001 --> 00:05.120 align:start\n<b>foo</b>\nbar")
        self.assertEqual(data, [{"start": 1.001, "end": 5.12, "text": "foo bar"}])
        for invalid in [[], data + [{"start": .5, "end": 1, "text": "x"}],
                        [{"start": 1, "end": 21, "text": "X"}], [{"start": float("nan"), "text":"x"}]]:
            with self.assertRaises(Problem):
                tracks.normalize(invalid, 20)
        self.assertAlmostEqual(core.seconds("01:01:09.987"), 3669.987)
        self.assertEqual(core.stamp(3669.987), "61:09.987")


@unittest.skipUnless(core.tool("ffmpeg", False) and core.tool("ffprobe", False), "需要 FFmpeg 工具链")
class MediaTest(Sandbox):
    def create(self, name="片2.mp4", audio=True):
        source = self.root / name
        cmd = [core.tool("ffmpeg"), "-nostdin", "-v", "error", "-f", "lavfi", "-i",
               "testsrc2=size=320x180:rate=10:duration=3"]
        if audio:
            cmd += ["-f", "lavfi", "-i", "anullsrc=r=16000:cl=mono:d=3", "-c:a", "aac"]
        subprocess.run(cmd+["-c:v", "mpeg4", "-threads", "1", source], timeout=20, check=True)
        return source

    def test_reuse_verify_and_cache(self):
        src = self.create()
        before = core.fingerprint(src)
        with self.assertRaisesRegex(Problem, "时长"):
            jobs.prepare(self.library, src, expected=60)
        self.assertFalse(list(self.library.rglob("audio.wav")))
        out = jobs.prepare(self.library, src, expected=3)
        copy = self.root / "新名字.mp4"
        shutil.copyfile(src, copy)
        with patch.object(media, "extract_audio", side_effect=AssertionError):
            self.assertTrue(jobs.prepare(self.library, copy)["reused"])
        folder = jobs.directory(self.library, out["id"])
        first = jobs.clips(folder, [0, 1, 1])
        self.assertEqual(len(first), 2)
        with patch.object(media, "frame", side_effect=AssertionError):
            self.assertEqual(jobs.clips(folder, [0, 1]), first)
        with self.assertRaises(Problem):
            jobs.clips(folder, [4])
        self.assertEqual(core.fingerprint(src), before)
        self.assertAlmostEqual(jobs.sound(folder)[1]["seconds"], 3, delta=.1)
        with (folder / "source/video.mp4").open("r+b") as target:
            target.write(b"tamper")
        with self.assertRaises(Problem):
            jobs.prepare(self.library, src)
