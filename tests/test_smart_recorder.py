"""Real filesystem, deterministic stereo and the same server-side recorder as the browser."""
import hashlib
import http.client
import os
import threading
import time
import wave
from unittest.mock import patch

from support import Sandbox, core
from video_learning.desk import record_store as store, recorder, server, service, smart_recorder, wasapi

RATE = wasapi.RATE
TARGET = {"id": "1034:456", "label": "测试播放器"}
PCM = b"\x01\x21\x56\x34" * RATE
OTHER = b"\xfa\x01\xac\x10" * RATE


class Document(Sandbox):
    def setUp(self):
        super().setUp()
        self.store = store.Store(self.library)
        self.doc = self.store.new("节目一", 90000, {"mode": "save"})
        self.uid = self.doc["id"]
        self.folder = self.store.folder(self.uid)
        self.session = dict(id=store.key(), frames=0, events=[])
        self.doc["sessions"].append(self.session)
        self.doc.update(state="recording")
        self.store.commit(self.doc)
        self.writer = store.Pieces(self.store, self.doc, self.session)
        self.addCleanup(self.writer.close)

    def read_pcm(self, part):
        with self.store.playback(self.uid, part["id"]) as f, wave.open(f, "rb") as source:
            self.assertEqual(source.getparams()[:4], (2, 2, RATE, part["frames"]))
            return source.readframes(part["frames"])

    def test_roll_preserves_exact_frames_including_boundary(self):
        pcm = b"".join(hashlib.shake_128(bytes([i])).digest(RATE*4) for i in range(62))
        self.writer.begin(0, 1)
        for i in range(0, len(pcm), 37772):
            self.writer.write(pcm[i:i+37772])
        self.writer.seal()
        pieces = list(store.parts(self.store.load(self.uid)))
        self.assertEqual([p["frames"] for p in pieces], [60*RATE, 2*RATE])
        self.assertEqual(b"".join(self.read_pcm(p) for p in pieces), pcm)
        self.assertTrue((self.folder/"previous.json").exists())
        with self.assertRaises(core.Problem):
            self.store.load(self.uid, 1)

    def test_recovery_uses_only_committed_prefix(self):
        self.writer.begin(30000, 1.5)
        self.writer.write(PCM * 7)
        self.writer.close()  # no seal
        entry = next(store.parts(self.doc))
        raw = store.audio_path(self.folder, entry)
        before = core.fingerprint(raw)
        with self.assertRaises(core.Problem):
            self.read_pcm(entry)
        restored = store.Store(self.library).recover(self.uid)
        repaired = next(store.parts(restored))
        self.assertNotEqual(repaired["id"], entry["id"])
        self.assertEqual(repaired["original"], entry["id"])
        self.assertEqual(repaired["extraBytes"], 2 * RATE * 4)
        self.assertEqual(self.read_pcm(repaired), PCM * 5)
        self.assertEqual(core.fingerprint(raw), before)
        self.assertEqual(self.store.recover(self.uid), restored)

    def test_manifest_write_fails_after_audio_flush(self):
        self.writer.begin(0, 1)
        self.writer.write(PCM * 5)
        original = self.store.load(self.uid)
        real_save = store.save

        def fail(path, data):
            if path.name == "record.json":
                raise OSError("disk full")
            real_save(path, data)

        with patch.object(store, "save", fail), self.assertRaises(OSError):
            self.writer.write(OTHER * 5)
        self.writer.close()
        self.assertEqual(self.store.load(self.uid), original)
        self.assertEqual(self.read_pcm(next(store.parts(self.store.recover(self.uid)))), PCM * 5)

    def test_missing_modified_truncated_replaced_and_unsupported(self):
        self.writer.begin(0, 1)
        self.writer.write(PCM)
        self.writer.seal()
        entry = next(store.parts(self.doc))
        path = store.audio_path(self.folder, entry)
        for body in (b"junk", store.header(RATE)+OTHER):
            path.write_bytes(body)
            with self.assertRaises(core.Problem):
                self.read_pcm(entry)
        path.rename(self.folder/"original.wav")
        with self.assertRaises(FileNotFoundError):
            self.read_pcm(entry)
        path.write_bytes(store.header(RATE)+PCM)
        with self.assertRaises(core.Problem):
            self.read_pcm(entry)
        self.doc["schema"] = 999
        core.save(self.folder/"record.json", dict(record=self.doc, digest=core.digest(core.encoded(self.doc))))
        self.assertEqual(self.store.history()[0]["state"], "readonly")
        with self.assertRaises(core.Problem):
            self.store.recover(self.uid)
        for invalid in ("../x", "a"*23, "A"*24):
            with self.assertRaises(core.Problem):
                self.store.folder(invalid)

    def test_truncated_unsealed_segment_and_foreign_hard_link_are_not_repaired(self):
        self.writer.begin(0, 1)
        self.writer.write(PCM * 6)
        self.writer.close()
        entry = next(store.parts(self.doc))
        path = store.audio_path(self.folder, entry)
        path.write_bytes(store.header(RATE)+PCM)
        with self.assertRaises(core.Problem):
            self.store.recover(self.uid)
        path.write_bytes(store.header(RATE*5)+PCM*5)
        os.link(path, self.folder/"other.wav")
        with self.assertRaises(core.Problem):
            self.store.recover(self.uid)

    def test_space_checks_and_library_lock(self):
        with self.store.writer(), self.assertRaises(core.Problem), self.store.writer():
            pass
        with patch.object(store.shutil, "disk_usage") as usage:
            usage.return_value.free = store.RESERVE + RATE * 4
            self.writer.begin(0, 1)
            with self.assertRaisesRegex(core.Problem, "空间"):
                self.writer.write(PCM)

    def test_copy_legacy_uses_only_offered_wav_and_never_changes_original(self):
        legacy = self.library/"录音"/"20261230-130000 已保存-abcdef.wav"
        legacy.write_bytes(store.header(RATE)+PCM)
        (legacy.parent/"other.wav").write_bytes(legacy.read_bytes())
        digest = core.fingerprint(legacy)
        offered = list(self.store.originals())
        self.assertEqual(len(offered), 1)
        token = offered[0][0]
        with self.assertRaises(core.Problem):
            self.store.import_original(str(legacy), store.key(), 0, 1, 1000)
        result = self.store.import_original(token, store.key(), None, 1, 1000)
        self.assertEqual(result["title"], "已保存")
        self.assertTrue(result["plan"]["unplaced"])
        self.assertEqual(core.fingerprint(legacy), digest)
        legacy.write_bytes(b"unrelated")
        with self.assertRaises(core.Problem):
            self.store.import_original(token, store.key(), 0, 1, 1000)


class Device(Sandbox):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ))
        self.app = service.Workspace(self.library, self.root/"settings", inherit=False)
        self.rec = recorder.Recorder(self.app)
        self.rec.offered = {TARGET["id"]: TARGET["label"]}
        self.device = self.enterContext(patch.object(wasapi, "capture", side_effect=self.capture))
        self.ready = threading.Event()
        self.closed = threading.Event()
        self.addCleanup(self.stop)

    def capture(self, target, stop, receive, *, on_start, on_gap):
        self.receive, self.gap = receive, on_gap
        on_start()
        self.ready.set()
        while not stop.wait(.01) and not self.closed.is_set():
            pass

    def start(self, limit=0, **values):
        self.ready.clear()
        info = self.rec.start(TARGET["id"], {"mode": "save"}, limit=limit, title="样本",
                              smart=dict(request=store.key(), **{"position": 0, "rate": 1, **values}))
        self.assertTrue(self.ready.wait(4))
        self.wait(lambda: self.rec.status()["state"] == "recording")
        return info

    def wait(self, check):
        end = time.monotonic() + 5
        while not check():
            self.assertLess(time.monotonic(), end, self.rec.status())
            time.sleep(.01)

    def stop(self):
        if self.rec.busy():
            self.rec.stop(self.rec.status()["id"])
        self.wait(lambda: not self.rec.busy())
        return self.rec.status()

    def control(self, op, **opts):
        view = self.rec.status()
        return self.rec.control(view["id"], op, view["generation"], store.key(), **opts)


class Smart(Device):
    def test_pause_reopen_and_out_of_order_commands(self):
        s = self.start(duration=80000)
        self.receive(PCM * 10)
        first = store.key()
        out = self.rec.control(s["id"], "pause", 0, first)
        self.assertEqual(out["state"], "paused")
        self.assertEqual(out["point"], 10000)
        self.assertEqual(self.rec.control(s["id"], "pause", 0, first)["generation"], 1)
        with self.assertRaises(core.Problem):
            self.rec.control(s["id"], "resume", 0, store.key())
        with self.assertRaises(core.Problem):
            self.start()
        self.receive(PCM)
        self.gap()
        self.assertEqual(self.rec.status()["state"], "paused")
        self.control("resume", position=70000, rate=1)
        self.receive(OTHER * 10)
        self.control("pause")
        r = self.stop()
        self.assertEqual(r["state"], "saved")
        again = recorder.Recorder(self.app)
        self.assertFalse(again.busy())
        d = again.detail(s["record"])
        self.assertEqual(d["seconds"], 20)
        self.assertEqual(d["plan"]["holes"], [dict(start=10000, end=70000, rewind=0, until=80000)])
        self.assertEqual([p["frames"] for p in store.parts(d)], [10*RATE, 10*RATE])
        with again.store.playback(s["record"], d["runs"][1]["parts"][0]["id"]) as f:
            self.assertEqual(f.read()[44:], OTHER * 10)

    def test_gap_before_silent_packet_persists_when_sound_returns(self):
        s = self.start()
        self.receive(PCM)
        self.gap()
        self.receive(bytes(len(PCM)))
        self.receive(OTHER)
        self.control("pause")
        self.stop()
        d = self.rec.detail(s["record"])
        self.assertEqual(d["plan"]["last"], 1000)
        self.assertEqual(len(d["plan"]["unplaced"]), 1)
        self.assertEqual(d["sessions"][0]["events"][0]["frame"], RATE)
        self.assertIn("中断", d["sessions"][0]["events"][0]["reason"])
        self.assertFalse(self.app.tasks.list())

    def test_timer_target_exit_and_pause_hard_deadline(self):
        s = self.start(limit=2)
        self.receive(PCM*3)
        self.wait(lambda: not self.rec.busy())
        self.assertEqual(self.rec.detail(s["record"])["seconds"], 2)
        second = self.start()
        self.receive(PCM)
        self.closed.set()
        self.wait(lambda: not self.rec.busy())
        self.assertEqual(self.rec.detail(second["record"])["state"], "interrupted")
        self.closed.clear()
        self.start()
        self.control("pause")
        self.rec.smart.started -= smart_recorder.HARD_LIMIT
        self.wait(lambda: not self.rec.busy())
        self.assertIn("硬截止", self.rec.smart.ending)

    def test_start_replay_after_restart_does_not_open_device_again(self):
        request = store.key()
        self.rec.start(TARGET["id"], {"mode": "save"}, smart={"request": request})
        self.assertTrue(self.ready.wait(3))
        self.stop()
        again = recorder.Recorder(self.app)
        again.offered = self.rec.offered
        with self.assertRaisesRegex(core.Problem, "已受理"):
            again.start(TARGET["id"], {"mode": "save"}, smart={"request": request})
        self.assertEqual(self.device.call_count, 1)

    def test_authenticated_playback_checks_record_piece_and_range(self):
        s = self.start()
        self.receive(PCM)
        self.control("pause")
        self.stop()
        entry = next(store.parts(self.rec.detail(s["record"])))
        http = server.LocalServer(self.app, "test", {})
        self.addCleanup(http.server_close)
        threading.Thread(target=http.serve_forever, args=(.02,), daemon=True).start()
        self.addCleanup(http.shutdown)
        path = f'/files/{http.media_key}/{s["record"]}/piece-{entry["id"]}'
        for address, status in ((path, 206), (path.replace(http.media_key, "0"*48), 404),
                                (path.replace(s["record"], "b"*24), 404),
                                (path.replace(entry["id"],"f"*24), 404)):
            with http_client(http.server_port) as client:
                client.request("GET", address, headers={"Range":"bytes=44-59"})
                response = client.getresponse()
                self.assertEqual(response.status, status)
                if status == 206:
                    self.assertEqual(response.read(), PCM[:16])


def http_client(port):
    from contextlib import closing
    return closing(http.client.HTTPConnection("127.0.0.1", port, timeout=3))
