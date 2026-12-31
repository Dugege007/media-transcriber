"""Local WebM/Opus handoff. No browser profile, external input or device."""
import http.client
import json
import os
from pathlib import Path
import shutil
import subprocess
import threading
import unittest
from unittest.mock import patch
from urllib.parse import quote

from support import Sandbox, core, jobs
from video_learning import media
from video_learning.desk import maintenance, server, service


class TabIntake(Sandbox):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ))
        self.app = service.Workspace(self.library,self.root/"state",inherit=False)
        self.addCleanup(self.app.tasks.queue.join)

    def test_upload_is_opt_in_bounded_and_authenticated(self):
        listener = server.LocalServer(self.app,"0.1",{})
        self.addCleanup(listener.server_close)
        worker = threading.Thread(target=listener.serve_forever,args=(.03,),daemon=True)
        worker.start()
        self.addCleanup(worker.join,3)
        self.addCleanup(listener.shutdown)

        def request(name,tab,token=listener.token):
            client = http.client.HTTPConnection("127.0.0.1",listener.server_port,timeout=5)
            try:
                headers = {"Authorization":"Bearer "+token,"X-Name":quote(name),
                           "X-Options":quote(json.dumps({"tabRecording":tab,"mode":"only"}))}
                client.request("POST","/upload",b"fixture",headers)
                response = client.getresponse()
                response.read()
                return response.status
            finally:
                client.close()

        def accept(file,options,cleanup):
            self.assertEqual(file.read_bytes(),b"fixture")
            self.assertEqual(options,{"mode":"only"})
            cleanup()
            return {"task":"demo"}

        with patch.object(self.app,"submit_tab",side_effect=accept) as selected, \
                patch.object(self.app,"submit_source",side_effect=accept) as normal:
            self.assertEqual(request("clip.webm",True,"bad"),403)
            self.assertEqual(request("clip.webm","true"),400)
            self.assertEqual(request("clip.mp4",True),400)
            with patch.object(media,"TAB_LIMIT",6):
                self.assertEqual(request("clip.webm",True),400)
            self.assertEqual(request("clip.webm",True),200)
            self.assertEqual(request("clip.webm",False),200)
            selected.assert_called_once()
            normal.assert_called_once()
        self.assertFalse(list(self.app.catalog.base.glob("intake-*")))

    def test_reject_options_before_scheduling(self):
        file = self.root / "外部.webm"
        file.write_bytes(b"test")
        for options in ({},{"mode":"align"},{"mode":"local","audio_index":1},{"mode":"online"}):
            with self.assertRaises(core.Problem):
                self.app.submit_tab(file,options)
        self.assertEqual(self.app.tasks.list(),[])

    def test_live_duplicate_reuses_task_and_failure_allows_retry(self):
        file = self.root / "clip.webm"
        file.write_bytes(b"test")
        start,release = threading.Event(),threading.Event()

        def fail(*args):
            start.set()
            release.wait(4)
            raise core.Problem("fixture")

        opts = {"mode":"only"}
        with patch.object(self.app.components,"ensure"), patch.object(media,"remux_tab",side_effect=fail):
            a = self.app.submit_tab(file,opts)
            try:
                self.assertTrue(start.wait(3))
                cleaned = []
                b = self.app.submit_tab(file,opts,lambda:cleaned.append(True))
                self.assertEqual(b,{"task":a["task"],"reused":True})
                self.assertEqual(cleaned,[True])
            finally:
                release.set()
            self.app.tasks.queue.join()
            self.assertEqual(self.app.tasks.list()[0]["state"],"failed")
            self.assertNotEqual(self.app.submit_tab(file,opts)["task"],a["task"])
            self.app.tasks.queue.join()
        self.assertFalse(list(self.library.glob("items/*")))


@unittest.skipUnless(core.tool("ffmpeg",False) and core.tool("ffprobe",False),"需要 FFmpeg 工具链")
class Opus(Sandbox):
    def make(self,stem="片段",*,silence=False,video=False,codec="libopus",double=False):
        path = self.root / (stem+".webm")
        audio = "anullsrc=r=48000:cl=mono:d=2" if silence else "sine=f=421:r=48000:d=2"
        args = [core.tool("ffmpeg"),"-nostdin","-v","error","-f","lavfi","-i",audio]
        if video:
            args += ["-f","lavfi","-i","color=s=32x32:d=2:r=2","-map","1:v","-c:v","libvpx"]
        if double:
            args += ["-map","0:a"]
        subprocess.run([*args,"-map","0:a","-c:a",codec,"-f","webm","-n",path],
                       check=True,timeout=25)
        return path

    def test_reject_silence_mixed_track_rename_and_invalid_container(self):
        for index,options in enumerate([{"video":True},{"silence":True},{"double":True},
                                        {"codec":"libvorbis"}]):
            with self.subTest(options=options),self.assertRaises(core.Problem):
                media.remux_tab(self.make(str(index),**options),self.root/(str(index)+".ogg"))
        bad = self.root/"bad.webm"
        for content in (b"",b"#EXTM3U\nhttps://example.invalid/",b"OggS",b"RIFF"):
            bad.write_bytes(content)
            with self.assertRaises(core.Problem):
                media.remux_tab(bad,self.root/"out.ogg")
        self.assertFalse((self.root/"out.ogg").exists())

    def test_copy_is_repeatable_and_ordinary_webm_still_requires_video(self):
        src = self.make()
        original = core.fingerprint(src)
        with self.assertRaisesRegex(core.Problem,"画面"):
            media.probe(src)
        output = self.root/"a.ogg"
        second = self.root/"b.ogg"
        info = media.remux_tab(src,output)
        self.assertAlmostEqual(info["duration"],2,delta=.03)
        self.assertIsNone(info["video"])
        media.verify(output,info)
        self.assertEqual(output.read_bytes()[:4],b"OggS")
        with self.assertRaises(core.Problem):
            media.remux_tab(src,output)
        media.remux_tab(src,second)
        self.assertEqual(core.fingerprint(second),core.fingerprint(output))
        self.assertEqual(core.fingerprint(src),original)

    def test_handoff_is_local_reusable_and_marked_as_fragment(self):
        self.enterContext(patch.dict(os.environ))
        app = service.Workspace(self.library,self.root/"state")
        self.addCleanup(app.tasks.queue.join)
        src = self.make()
        other = self.root/"renamed.webm"
        shutil.copyfile(src,other)
        ids = []
        with patch.object(app.components,"ensure"):
            for file in (src,other):
                app.submit_tab(file,{"mode":"only"})
                app.tasks.queue.join()
                row = app.tasks.list()[0]
                self.assertEqual(row["state"],"done",row["message"])
                ids.append(row["episode"])
        self.assertEqual(ids[0],ids[1])
        folder = jobs.directory(self.library,ids[0])
        saved,info = jobs.source_media(folder)
        self.assertEqual(saved.suffix,".ogg")
        self.assertIn("待核片段",info["title"])
        self.assertFalse(jobs.status(folder)["tracks"])
        self.assertAlmostEqual(jobs.sound(folder)[1]["seconds"],2,delta=.03)
        note, = folder.glob("tab-*.json")
        self.assertEqual(core.read(note),{"scope":"fragment","webm":core.fingerprint(src),
                                         "ogg":core.fingerprint(saved),"codec":"opus"})
        self.assertNotIn(str(Path(src).parent),note.read_text(encoding="utf8"))
        _,files = maintenance.library_details(self.library)
        self.assertIn(note.relative_to(self.library).as_posix(),files)
        core.save(note,{**core.read(note),"ogg":"0"*64})
        with self.assertRaisesRegex(core.Problem,"标签录音"):
            maintenance.library_details(self.library)
