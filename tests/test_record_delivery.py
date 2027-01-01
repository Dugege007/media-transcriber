"""Recording delivery survives release of the live recorder and task-history pruning."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import os
import threading
from unittest.mock import patch

from support import Sandbox, core, jobs
from video_learning.desk import (record_delivery as delivery, record_store as storage,
                                 recorder, service)


class Delivery(Sandbox):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ))
        self.app = service.Workspace(self.library, self.root/"settings", inherit=False)
        self.addCleanup(self.app.tasks.queue.join)
        self.rec = recorder.Recorder(self.app)
        self.store = self.rec.store
        self.doc = self.store.new("测试", 5000, {"mode":"save"})
        self.uid = self.doc["id"]
        session = dict(id=storage.key(), frames=0)
        self.doc["sessions"].append(session)
        self.store.commit(self.doc)
        writer = storage.Pieces(self.store, self.doc, session)
        writer.begin(0, 1)
        writer.write(hashlib.shake_128(b"demo").digest(48000*4*5))
        writer.seal()
        self.doc["state"] = "saved"
        self.store.commit(self.doc)
        self.view = self.build()
        self.enterContext(patch.object(self.app.components, "inspect", return_value=dict(
            ready={"ffmpeg":True}, model="small", models=["small"], local=True)))
        self.prepared = self.enterContext(patch.object(self.app, "prepare", side_effect=self.process))
        self.enterContext(patch.object(self.app.catalog, "detail", return_value={"track":"chosen"}))
        self.notes = self.enterContext(patch.object(delivery.recording_notes, "generate", return_value="笔记"))

    def process(self, path, options, progress, *, expected_hash):
        self.assertEqual(core.fingerprint(path), expected_hash)
        progress("已保存原件", "e"*24)
        return "已处理"

    def build(self):
        revision = self.store.load(self.uid)["revision"]
        plan = self.rec.review(self.uid, revision, storage.key(), "preview")
        return self.rec.review(self.uid, revision, storage.key(), "compose",
                               scope="whole", confirmed=True, proof=plan["proof"])

    def send(self, mode="only", retry=None):
        return self.rec.deliver(self.uid, self.view["revision"], self.view["current"],
                                {"mode":mode}, True, retry)

    def receipts(self):
        self.app.tasks.queue.join()
        return self.rec.detail(self.uid)["receipts"]

    def test_single_intent_all_modes_and_history_pruned(self):
        self.assertEqual(self.send("save")["state"], "saved")
        self.assertEqual(self.app.tasks.list(), [])
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(self.send, "notes") for _ in range(2)]
            rows = [f.result() for f in futures]
        self.assertEqual(rows[0]["task"], rows[1]["task"])
        self.send()
        self.send("local")
        rows = self.receipts()
        self.assertEqual(len(rows), 4)
        self.assertEqual(self.prepared.call_count, 3)
        self.notes.assert_called_once()
        job = next(v for v in rows.values() if v["mode"]=="notes")
        self.assertEqual((job.get("state"),job.get("track"),job.get("notes")), ("done","chosen",True), job)
        self.assertGreaterEqual(job["elapsed"],0)
        for i in range(105):
            self.app.tasks.submit(str(i),lambda progress: "ok")
        self.app.tasks.queue.join()
        self.assertEqual(len(self.app.tasks.list()), 100)
        self.assertNotIn(job["task"], {j["id"] for j in self.app.tasks.list()})
        again = recorder.Recorder(service.Workspace(self.library,self.root/"settings",inherit=False))
        self.addCleanup(again.app.tasks.queue.join)
        with patch.object(again.app.components,"inspect",self.app.components.inspect):
            reused = again.deliver(self.uid,self.view["revision"],self.view["current"],{"mode":"notes"},True)
            self.assertTrue(reused["reused"])
            self.assertEqual(reused["task"], job["task"])
            self.assertEqual(reused["elapsed"],job["elapsed"])
        self.assertFalse(again.app.tasks.busy())

    def test_failed_enqueue_and_unknown_receipt_require_decision(self):
        with patch.object(self.app.tasks, "save", side_effect=OSError("disk full")), self.assertRaises(OSError):
            self.send()
        self.assertFalse(self.app.tasks.busy())
        old = self.send()
        self.assertTrue(old["reused"])
        self.assertEqual(old["state"], "failed")
        self.assertFalse(self.prepared.called)
        row = self.send(retry=old["request"])
        self.assertEqual(self.receipts()[row["key"]]["state"], "done")
        self.assertNotIn("parentTask", self.app.tasks.list()[0])
        self.assertEqual(self.prepared.call_count, 1)
        # Simulate an intent that has lost both queue and receipt evidence.
        path = self.store.folder(self.uid)/"receipts"/(row["key"]+".json")
        delivery._write(path, dict(row,state="pending",request="a"*64))
        self.assertEqual(self.send()["state"],"unknown")
        self.assertEqual(self.send(retry="a"*64)["state"], "unknown")
        self.assertEqual(self.prepared.call_count, 1)

    def test_retry_links_only_the_previous_execution_of_this_step(self):
        self.prepared.side_effect = core.Problem("未能保存")
        first = self.send()
        self.assertEqual(self.receipts()[first["key"]]["state"], "failed")
        second = self.send(retry=first["request"])
        self.assertEqual(self.receipts()[second["key"]]["state"], "failed")
        with patch.object(self.app.tasks, "save", side_effect=OSError("disk full")), self.assertRaises(OSError):
            self.send(retry=second["request"])
        missed = self.receipts()[first["key"]]
        self.assertFalse(missed["task"])
        self.prepared.side_effect = self.process
        retry = self.send(retry=missed["request"])
        self.assertEqual(self.receipts()[retry["key"]]["state"], "done")
        self.send("local")
        self.app.tasks.queue.join()
        other, latest, failed, old = self.app.tasks.list()
        self.assertNotIn("parentTask", other)
        self.assertEqual((latest["attemptKind"], latest["parentTask"]), ("retry", failed["id"]))
        self.assertEqual(failed["parentTask"], old["id"])
        self.assertEqual((old["state"], old["message"]), ("failed", "未能保存"))

    def test_lost_submit_response_and_concurrent_new_version(self):
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def held(*args, **kwargs):
            entered.set()
            self.assertTrue(release.wait(6))
            return self.process(*args, **kwargs)

        self.prepared.side_effect = held
        write = delivery._write

        def lose(path, row):
            if row["state"] == "queued":
                raise OSError("response lost")
            write(path,row)

        with patch.object(delivery, "_write", lose), self.assertRaises(OSError):
            self.send()
        self.assertTrue(entered.wait(4))
        self.assertTrue(self.send()["reused"])
        first = self.view["current"]
        new = self.build()
        self.assertNotEqual(new["current"],first)
        with self.assertRaisesRegex(core.Problem, "更新"):
            self.send()
        release.set()
        row = next(iter(self.receipts().values()))
        self.assertEqual(row["version"], first)
        self.assertEqual(row["state"], "done")
        self.assertEqual(self.prepared.call_count, 1)

    def test_changed_audio_rejected_before_import(self):
        file = storage.audio_path(self.store.folder(self.uid),self.view["versions"][0])
        with self.assertRaisesRegex(core.Problem, "变化"):
            jobs.prepare(self.library,file,expected_hash="0"*64)
        file.write_bytes(b"changed")
        with self.assertRaisesRegex(core.Problem, "变更"):
            self.send()
        self.assertFalse(self.app.tasks.list())

    def test_last_receipt_write_failure_preserves_track_evidence_in_queue(self):
        write = delivery._write

        def fail(path, row):
            if row["state"] == "done":
                raise OSError("disk unavailable")
            write(path, row)

        with patch.object(delivery, "_write", fail):
            sent = self.send("notes")
            row = self.receipts()[sent["key"]]
        self.assertEqual(row["track"], "chosen")
        self.assertTrue(row["notes"])
        self.assertIn("独立回执未保存", row["message"])
        self.assertEqual(self.send("notes")["task"], sent["task"])
        self.prepared.assert_called_once()
