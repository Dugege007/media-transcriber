"""Authenticated browser workflow with a controlled process audio stream."""
import http.client
import json
import os
from pathlib import Path
import threading
import time
from unittest.mock import patch
import wave

from support import Sandbox, core
from video_learning.desk import recorder, recording_notes, server, service, wasapi


TARGET = {"id": "123:456", "label": "播放器"}
SOUND = b"\x00\x40\x00\xc0" * 4800


class Recording(Sandbox):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ))
        self.app = service.Workspace(self.library, self.root / "settings", inherit=False)
        self.addCleanup(self.app.tasks.queue.join)
        self.device = recorder.Recorder(self.app)
        self.enterContext(patch.object(wasapi, "targets", return_value=[TARGET]))
        self.capture = self.enterContext(patch.object(wasapi, "capture", side_effect=self.play))
        self.device.sources()
        self.ready = threading.Event()
        self.addCleanup(self.finish)

    def play(self, target, stop, receive, *, on_start, on_gap):
        self.assertEqual(target, TARGET["id"])
        on_start()
        receive(SOUND)
        self.ready.set()
        stop.wait(4)

    def finish(self):
        if self.device.busy():
            self.device.stop(self.device.status()["id"])
        return self.wait()

    def wait(self):
        end = time.monotonic() + 5
        while self.device.busy():
            self.assertLess(time.monotonic(), end)
            time.sleep(.01)
        return self.device.status()

    def start(self, **kwargs):
        return self.device.start(**{"target": TARGET["id"], "options": {"mode": "save"}, **kwargs})

    def test_scoped_browser_control_and_no_exit_during_recording(self):
        httpd = server.LocalServer(self.app, "test", {})
        self.addCleanup(httpd.server_close)
        self.device = httpd.recorder
        thread = threading.Thread(target=httpd.serve_forever, args=(.02,), daemon=True)
        thread.start()
        self.addCleanup(httpd.shutdown)

        def post(op, data=None, status=200, token=httpd.token):
            con = http.client.HTTPConnection("127.0.0.1", httpd.server_port, timeout=3)
            try:
                con.request("POST", "/api", json.dumps({"action": op, "data": data or {}}),
                            {"Authorization": "Bearer " + token, "Content-Type": "application/json"})
                response = con.getresponse()
                body = json.loads(response.read())
                self.assertEqual(response.status, status, body)
                return body.get("result", body.get("error"))
            finally:
                con.close()

        post("recordSources", status=403, token="invalid")
        self.assertEqual(post("recordSources")["targets"], [TARGET])
        data = {"target": TARGET["id"], "options": {"mode": "save"}}
        post("recordStart", data, 403, "invalid")
        self.capture.assert_not_called()
        session = post("recordStart", data)
        self.assertTrue(self.ready.wait(2))
        live = post("recordStatus")
        self.assertTrue(live["heard"])
        self.assertGreater(live["elapsed"], 0)
        self.assertEqual(live["level"], .5)
        post("recordStart", data, 400)
        post("recordStop", {"id": "old"}, 400)
        self.assertIn("内录", post("exit", status=400))
        post("recordStop", {"id": session["id"]})
        report = self.wait()
        self.assertEqual(report["state"], "saved")
        self.assertEqual(post("recordStop", {"id": session["id"]}), report)
        self.assertEqual(self.app.tasks.list(), [])
        with wave.open(report["path"]) as wav:
            self.assertEqual(wav.getparams()[:3], (2, 2, 48000))
            self.assertEqual(wav.readframes(4800), SOUND)
        self.assertEqual(Path(report["path"]).parent, self.library / "录音")
        preview = f"/files/{httpd.media_key}/{session['id']}/recording"
        for url, expected in ((preview, 206), (preview.replace(httpd.media_key, "0"*48), 404),
                              (preview.replace(session["id"], "0"*24), 404)):
            con = http.client.HTTPConnection("127.0.0.1", httpd.server_port, timeout=3)
            try:
                con.request("GET", url, headers={"Range": "bytes=0-3"})
                response = con.getresponse()
                self.assertEqual(response.status, expected)
                if expected == 206:
                    self.assertEqual(response.read(), b"RIFF")
            finally:
                con.close()

    def test_timer_preserves_pauses_even_if_no_packets_arrive(self):
        self.start(limit=1)
        result = self.wait()
        self.assertEqual(result["state"], "saved")
        with wave.open(result["path"]) as wav:
            self.assertEqual(wav.getnframes(), 48000)
            wav.setpos(47999)
            self.assertEqual(wav.readframes(1), bytes(4))

    def test_early_timer_wake_respects_recording_deadline_and_manual_stop(self):
        timer = threading.Timer
        with patch.object(recorder.threading,"Timer",side_effect=lambda seconds,fn:timer(.1,fn)):
            self.start(limit=1)
            result = self.wait()
            self.assertEqual(result["state"],"saved")
            with wave.open(result["path"]) as wav:
                self.assertEqual(wav.getnframes(),48000)
            self.ready.clear()
            self.start(limit=10)
            self.assertTrue(self.ready.wait(2))
            self.assertFalse(self.device.signal.wait(.2))
            self.assertLess(self.finish()["elapsed"],10)

    def test_setup_time_does_not_use_up_timer(self):
        proceed = threading.Event()
        def delayed(target, stop, receive, *, on_start, on_gap):
            self.ready.set()
            if proceed.wait(3):
                on_start()
                receive(SOUND)
                stop.wait(3)
        self.capture.side_effect = delayed
        self.start(limit=1)
        self.assertTrue(self.ready.wait(2))
        self.assertFalse(self.device.signal.wait(1.1))
        view = self.device.status()
        self.assertEqual((view["state"], view["elapsed"]), ("starting", 0))
        proceed.set()
        result = self.wait()
        self.assertEqual((result["state"], result["elapsed"]), ("saved", 1))

    def test_silence_is_not_a_successful_recording(self):
        def silent(target, stop, receive, *, on_start, on_gap):
            on_start()
            receive(bytes(400))
            receive(b"\x01\x00\xff\xff" * 100)
            self.ready.set()
            stop.wait(2)
        self.capture.side_effect = silent
        self.start()
        self.assertTrue(self.ready.wait(2))
        result = self.finish()
        self.assertEqual(result["state"], "failed")
        self.assertFalse(result["heard"])
        self.assertFalse(list(self.library.rglob("*.wav")))

    def test_invalid_requests_never_activate(self):
        for args in (dict(target="123"), dict(title="../file"), dict(limit=18001),
                     dict(limit=True), dict(limit=-1), dict(options={"mode": "online"}),
                     dict(options={"mode": "only", "series": "unknown"}),
                     dict(options={"mode": "save", "path": "arbitrary"}), dict(options={"mode": "notes"})):
            with self.subTest(args=args), self.assertRaises(core.Problem):
                self.start(**args)
        self.capture.assert_not_called()

    def test_source_failure_closes_partial_wav_without_queueing(self):
        def gone(target, stop, receive, *, on_start, on_gap):
            on_start()
            receive(SOUND)
            raise core.Problem("播放进程已退出")
        self.capture.side_effect = gone
        with patch.object(self.app.components, "inspect", return_value={"ready": {"ffmpeg": True}}):
            self.start(options={"mode": "only"})
        result = self.wait()
        self.assertEqual(result["state"], "failed")
        self.assertIn("已退出", result["message"])
        with wave.open(result["path"]) as wav:
            self.assertEqual(wav.getnframes(), 4800)
        self.assertEqual(self.app.tasks.list(), [])

    def test_gap_preserves_subsequent_audio_and_skips_processing(self):
        def glitch(target, stop, receive, *, on_start, on_gap):
            on_start()
            receive(SOUND)
            on_gap()
            receive(SOUND)
            self.ready.set()
            stop.wait(2)
        self.capture.side_effect = glitch
        with patch.object(self.app.components, "inspect", return_value={"ready": {"ffmpeg": True}}):
            self.start(options={"mode": "only"})
        self.assertTrue(self.ready.wait(2))
        result = self.finish()
        self.assertEqual(result["state"], "failed")
        self.assertIn("缺音", result["message"])
        with wave.open(result["path"]) as wav:
            self.assertEqual(wav.readframes(9600), SOUND * 2)
        self.assertEqual(self.app.tasks.list(), [])

    def test_failed_queue_write_leaves_wav_and_allows_exit(self):
        with patch.object(self.app.components, "inspect", return_value={"ready": {"ffmpeg": True}}), \
                patch.object(self.app.tasks, "save", side_effect=OSError("full")):
            self.start(options={"mode": "only"})
            self.assertTrue(self.ready.wait(2))
            result = self.finish()
        self.assertEqual(result["state"], "failed")
        self.assertTrue(Path(result["path"]).is_file())
        self.assertFalse(self.app.tasks.busy())

    def test_processing_failure_does_not_discard_wav(self):
        with patch.object(self.app.components, "inspect", return_value={"ready": {"ffmpeg": True}}), \
                patch.object(self.app, "prepare", side_effect=core.Problem("导入失败")):
            self.start(options={"mode": "only"})
            self.assertTrue(self.ready.wait(2))
            result = self.finish()
            self.app.tasks.queue.join()
        task, = self.app.tasks.list()
        self.assertEqual((task["id"], task["state"]), (result["task"], "failed"))
        self.assertTrue(Path(result["path"]).is_file())

    def test_automatic_notes_use_local_transcript_and_selected_episode(self):
        settings = dict(ready={"ffmpeg": True}, local=True, models={"base": "local"}, model="base")
        def prepare(path, options, progress):
            self.assertTrue(path.is_file())
            self.assertEqual(options, dict(mode="local", model="base", lang="zh", series=""))
            progress("已导入", "episode")
            return "转写完成"
        with patch.object(self.app.components, "inspect", return_value=settings), \
                patch.object(self.app, "prepare", side_effect=prepare), \
                patch.object(self.app.catalog, "detail", return_value={"track": "track"}), \
                patch.object(recording_notes, "generate", return_value="摘要已保存") as notes:
            self.start(options={"mode": "notes", "lang": "zh"})
            self.assertTrue(self.ready.wait(2))
            result = self.finish()
            self.app.tasks.queue.join()
        task, = self.app.tasks.list()
        self.assertEqual((task["id"], task["state"]), (result["task"], "done"))
        self.assertEqual(notes.call_args.args[:3], (self.app, "episode", "track"))
        self.assertIn("摘要", task["message"])
