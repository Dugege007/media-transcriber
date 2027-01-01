"""Offline regressions for queue timing, missing clocks and safe logs."""
import json
import shutil
from unittest.mock import patch

from support import Sandbox, core
from video_learning.desk import journal, maintenance, storage_dir, timing
from test_transcription_recovery import failed_job
from video_learning.desk.tasks import Tasks


class Clock:
    def __init__(self):
        self.seconds = 1000

    def __call__(self):
        return self.seconds

    def spend(self, seconds):
        self.seconds += seconds


class Timing(Sandbox):
    def test_old_failure_zero_and_missing_elapsed_are_distinct(self):
        tasks = [failed_job(),failed_job(0),failed_job(None)]
        for i,task in enumerate(tasks):
            task["id"]=str(i)*18
        core.save(self.folder/"tasks.json",tasks)
        rows = Tasks(self.folder).list()
        self.assertEqual([t["lanes"][0].get("elapsed") for t in rows],[3416.285,0,None])
        self.assertTrue(all("elapsed" not in t for t in rows))

    def worker(self):
        self.clock = Clock()
        return Tasks(self.folder,background=False,clock=self.clock)

    def test_parallel_wall_time_is_independent_of_order_and_sum(self):
        worker = self.worker()
        clock = self.clock
        configs = [dict(provider=p, model="small", name="同名配置") for p in ("local","compatible","compatible")]
        def execute(update):
            with update.stage("prepare"):
                clock.spend(4)
            one,two,three = (timing.measure(update,c,100,1) for c in configs)
            with one:
                with two:
                    try:
                        with three:
                            with three.call(1,0,100):
                                clock.spend(38)
                                raise TimeoutError("private response")
                    except TimeoutError:
                        pass
                    clock.spend(64)
                    self.assertEqual([r["elapsed"] for r in worker.list()[0]["lanes"]],[102,102,38])
                    two(1,100,100,True)
                clock.spend(138)
                one(1,100,100)
            with update.stage("save"):
                clock.spend(8)
            raise core.Problem("未合成")

        worker.submit("测试",execute)
        self.clock.spend(18)
        with patch("time.time",return_value=-1000):
            task = worker.run_next()
        self.assertEqual((task["wait"],task["elapsed"],task["state"]),(18,252,"failed"))
        self.assertEqual([(r["lane"],r["elapsed"],r["state"]) for r in task["lanes"]],
                         [(1,240,"done"),(2,102,"done"),(3,38,"failed")])
        self.assertEqual(task["lanes"][2]["code"],"timeout")
        self.assertEqual(task["lanes"][1]["calls"],0)
        self.assertEqual(task["lanes"][1]["reused"],1)
        self.assertEqual(len((self.folder/journal.SUMMARY).read_text().splitlines()),3)
        self.assertNotIn("private response",(self.folder/journal.EVENTS).read_text())

    def test_wait_cancel_and_run_cancel_are_different(self):
        worker = self.worker()
        first=worker.submit("一",lambda update:self.fail("should never run"))
        self.clock.spend(3)
        worker.cancel(first["task"])
        self.clock.spend(6)
        job=worker.run_next()
        self.assertEqual(job["wait"],3)
        self.assertNotIn("elapsed",job)
        self.assertEqual(job["state"],"cancelled")

        def stop(update):
            with update.meter(dict(name="a",model="small",provider="local"),6,1) as lane:
                self.clock.spend(1)
                worker.cancel(next_task["task"])
                self.clock.spend(5)
                lane(1,6,6)
        next_task=worker.submit("二",stop)
        task=worker.run_next()
        self.assertEqual((task["state"],task["elapsed"]),("cancelled",6))
        self.assertEqual(task["lanes"][0]["elapsed"],6)

    def test_exit_before_first_heartbeat_freezes_completed_and_live_lanes(self):
        worker=self.worker()
        snapshot=self.root/"进程中断"
        def action(update):
            first,second,_=(update.meter(dict(provider=p,name="服务",model="small"),12,2)
                            for p in ("local","compatible","doubao"))
            with second:
                with first:
                    self.clock.spend(5)
                    first(2,12,12)
                with second.call(1,0,6):
                    self.clock.spend(1)
                second(1,6,12)
                with second.call(2,6,12):
                    shutil.copytree(self.folder,snapshot)
        worker.submit("运行中",action)
        worker.submit("排队中",lambda update:"")
        worker.run_next()
        self.clock.spend(3600)
        for _ in range(2):
            reopened=Tasks(snapshot,background=False,clock=self.clock)
            queued,job=reopened.list()
            self.assertNotIn("elapsed",queued)
            self.assertEqual((job["elapsed"],job["lowerBound"]),(6,True))
            a,b,c=job["lanes"]
            self.assertEqual((a["state"],a["elapsed"]),("done",5))
            self.assertEqual((b["state"],b["elapsed"],b["lowerBound"],b["calls"]),("failed",6,True,2))
            self.assertEqual(c["state"],"skipped")
            self.assertNotIn("elapsed",c)
            self.assertEqual(len((snapshot/journal.SUMMARY).read_text().splitlines()),2)
            self.assertEqual(sum(e["event"]=="task_end" for e in reopened.journal.events()),2)

    def test_stale_task_and_durable_success_receive_one_terminal_record(self):
        worker = self.worker()
        def action(update):
            with update.meter(dict(provider="local",name="test",model="base"),10,2) as lane:
                self.clock.spend(3)
                lane(1,5,10)
                self.clock.spend(1)
                lane(2,10,10)
        worker.submit("例",action)
        job=worker.run_next()
        job.update(state="running",elapsed=3)
        job["lanes"][0].update(state="running",elapsed=3)
        other=failed_job()
        other.update(timingVersion=2,state="running",elapsed=11)
        other["lanes"][0].update(lane=1,state="running",started="2026-12-31T14:19:43+00:00",elapsed=9)
        core.save(worker.file,[job,other])
        for _ in range(2):
            restarted=self.worker()
            one,two=restarted.list()
            self.assertEqual((one["lanes"][0]["state"],one["lanes"][0]["elapsed"]),("done",4))
            self.assertTrue(two["interrupted"])
            self.assertTrue(two["lanes"][0]["lowerBound"])
            self.assertEqual(two["lanes"][0]["elapsed"],9)
            self.assertEqual(len((self.folder/journal.SUMMARY).read_text().splitlines()),2)

    def test_sanitized_logs_survive_rotation_damaged_tail_and_write_failure(self):
        worker=self.worker()
        uid="a"*24
        private="dummy-test-key"
        def action(update):
            with update.meter(dict(provider="compatible",name="https://test.invalid",model=private),2,1) as lane:
                with lane.call(1,0,2):
                    self.clock.spend(2)
                lane(1,2,2)
            return "个人录音或正文"
        with patch.object(worker.journal,"_append",side_effect=PermissionError("test")):
            worker.submit("个人标题",action,uid)
            row=worker.run_next()
            self.assertEqual(row["state"],"done")
            self.assertTrue(row["logIssue"])
            report=json.dumps(worker.diagnosis(row["id"]),ensure_ascii=False)
            for forbidden in (private,"https://","个人"):
                self.assertNotIn(forbidden,report)
        self.assertEqual(worker.retry_logs()["remaining"],0)
        with (self.folder/journal.EVENTS).open("ab") as f:
            f.write(b'{"corrupt":')
        worker.submit("C:/private",action,uid)
        worker.run_next()
        with patch.object(journal,"ROTATE",300):
            worker.submit("后续",action,uid)
            worker.run_next()
        self.assertGreater(worker.journal.volumes,0)
        self.assertEqual(len(worker.journal.history(uid)),3)
        for path in self.folder.glob("*.jsonl"):
            raw=path.read_text(encoding="utf-8")
            for forbidden in (private,"https://","个人","C:/private"):
                self.assertNotIn(forbidden,raw)
        self.assertEqual([json.loads(line)["calls"] for line in
                          (self.folder/journal.SUMMARY).read_text(encoding="utf-8").splitlines()],[1,1,1])
        self.assertTrue(worker.retry_logs()["damaged"])

    def test_pruned_attempts_survive_volume_backup_and_untrusted_files_are_preserved(self):
        base=storage_dir(self.library)
        uid="d"*24
        core.save(base/"catalog.json",dict(format=1,episodes={},notes={},people={},series={},rev=0))
        worker=Tasks(base,background=False)
        def action(update):
            with update.meter(dict(name="私密名称",provider="local",model="small"),10,1) as lane:
                lane(1,10,10,True)
        with patch.object(journal,"ROTATE",24000):
            for i in range(104):
                worker.submit("标题",action if i==0 else lambda update:"完成",uid)
                worker.run_next()
        self.assertEqual(len(worker.list()),100)
        self.assertGreater(worker.journal.volumes,0)
        before=worker.attempts(uid)
        self.assertEqual(len(before),104)
        self.assertEqual(before[-1]["lanes"][0]["reused"],1)
        self.assertNotIn("私密",str(before[-1]))
        _,inventory=maintenance.library_details(self.library)
        self.assertTrue(any(journal.VOLUME.fullmatch(p.name) for p in inventory.values()))
        copied=self.root/"恢复测试"
        shutil.copytree(self.library,copied)
        restored=Tasks(storage_dir(copied),background=False)
        self.assertEqual([t["id"] for t in restored.attempts(uid)],[t["id"] for t in before])
        self.assertEqual(set(maintenance.library_details(copied)[1]),set(inventory))
        core.save(storage_dir(copied)/"transcription-events.000099.jsonl",dict(text="其他材料"))
        with self.assertRaisesRegex(core.Problem,"日志格式"):
            maintenance.library_details(copied)
        core.save(base/"transcription-events.backup.jsonl",dict(text="无关文件"))
        with self.assertRaisesRegex(core.Problem,"未登记"):
            maintenance.library_details(self.library)

    def test_flush_failed_after_write_does_not_duplicate_records_on_retry(self):
        worker=self.worker()
        append=worker.journal._append
        def fragile(name,data):
            append(name,data)
            raise OSError("insufficient space")
        def action(update):
            with update.meter(dict(provider="local",name="语音",model="base"),10,1) as lane:
                lane(1,10,10,True)
        with patch.object(worker.journal,"_append",side_effect=fragile):
            worker.submit("名称",action)
            worker.run_next()
        self.assertEqual(worker.retry_logs()["remaining"],0)
        self.assertEqual(len((self.folder/journal.SUMMARY).read_text().splitlines()),1)
        events=list(worker.journal.events())
        self.assertEqual(len(events),len({e["id"] for e in events}))
        self.assertEqual(len([e for e in events if e["event"]=="task_end"]),1)
