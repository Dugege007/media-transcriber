"""Offline regressions for queue timing, missing clocks and safe logs."""
from support import Sandbox, core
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
