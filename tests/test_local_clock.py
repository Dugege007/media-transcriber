"""Only selected numeric clock data crosses the local helper boundary."""
import json
import threading
from unittest import TestCase
from unittest.mock import Mock, patch

from support import core
from video_learning.desk import local_clock, player, programme
import test_smart_recorder as fixtures


class Digits(TestCase):
    def test_subsecond_time_is_not_invented(self):
        self.assertEqual(programme.clock_digits("00:00"), (0, False))
        self.assertEqual(programme.clock_digits("1:00:00"), (3600000, False))
        self.assertEqual(programme.clock_digits("− 01：13：15"), (4395000, True))
        for bad in ("", "1:60", "9:75:12", "00:0", "l:12", "10:10 / 60:00", "--00:01"):
            with self.assertRaises(core.Problem):
                programme.clock_digits(bad)

    def test_hour_rollover_and_both_countdown_layouts(self):
        for layout, right in (("total", ["1:00:01"]*3), ("remaining", ["-00:03","-00:02","-00:01"]),
                              ("remaining", ["00:03","00:02","00:01"])):
            readings = local_clock.Readings(layout, None)
            for i, left in enumerate(("59:58", "59:59", "1:00:00")):
                c = readings.sample(left, right[i], 1+i)
                if i<2:
                    self.assertIsNone(c)
            self.assertEqual((c["position"], c["remaining"], c["source"]), (3600000, 1000, "ocr"))
            self.assertIsNone(c["eta"])
            self.assertIsNone(c["rate"])
            self.assertEqual(c["state"], "unknown")

    def test_bad_sample_cannot_change_time_or_trigger_control(self):
        for sample in [("00:09","01:00",4), ("00:50","01:00",4), ("00:11","01:02",4),
                       ("00:11","-01:00",4), ("-00:11","01:00",4), ("00:11","01:00",20)]:
            readings = local_clock.Readings("total", 60000)
            for i in range(3):
                readings.sample("00:10", "01:00", 1+i)
            with self.assertRaises(core.Problem):
                readings.sample(*sample)
            self.assertEqual(readings.count, 3)

    def test_no_sample_before_selection_or_after_cancellation_and_failure(self):
        for issue in ("window", "unavailable", "cancelled", "timeout"):
            reader = local_clock.Reader(fixtures.TARGET["id"], "total", None)
            reader.source = Mock()
            reader.source.exchange.return_value = {"error":issue}
            signal = threading.Event()
            notify = Mock()
            reader._work(signal, notify)
            self.assertEqual(reader.source.exchange.call_count, 1)
            self.assertEqual(reader.source.exchange.call_args.args, ("select",))
            reader.source.close.assert_called_once()
            notify.assert_called_once_with("visual", (reader, issue, None))
            reader.source.reset_mock()
            signal.set()
            reader._work(signal, notify)
            reader.source.exchange.assert_not_called()
        reader = local_clock.Reader(fixtures.TARGET["id"], "total", None)
        reader.cancel.set()
        with patch.object(player.Player, "exchange") as exchange:
            reader._work(threading.Event(), notify)
            exchange.assert_not_called()

    def test_stop_immediately_on_conflict_no_capture_retry(self):
        reader = local_clock.Reader(fixtures.TARGET["id"], "total", None)
        reader.source = Mock()
        reader.source.exchange.side_effect = [{"selected": True},
            {"left":"00:00","right":"01:00"}, {"left":"00:00","right":"01:00"},
            {"left":"00:00","right":"01:00"}, {"left":"00:01","right":"02:00"}]
        rows = []
        with patch.object(reader.cancel, "wait"):
            reader._work(threading.Event(), lambda _,row:rows.append(row))
        self.assertEqual([x[1] for x in rows], ["reading","ready","conflict"])
        self.assertEqual([c.args[0] for c in reader.source.exchange.call_args_list], ["select"]+["clock"]*4)
        reader.source.close.assert_called_once()


class Live(fixtures.Device):
    def test_opt_in_and_revocation_do_not_seal_or_discard_pcm(self):
        with patch.object(local_clock.Reader, "start") as run:
            info = self.start(rate=None)
            run.assert_not_called()
            with self.assertRaises(core.Problem):
                self.control("readClock", layout="total")
            with self.assertRaises(core.Problem):
                self.control("readClock", layout="invalid", confirmed=True)
            run.assert_not_called()
            self.receive(fixtures.PCM)
            self.control("readClock", layout="remaining", confirmed=True)
            reader = self.rec.smart.reader
            run.assert_called_once()
            clock = programme.reading(2720000, 7115000, source="ocr", state="unknown")
            self.rec.smart._put("visual", (reader, "ready", clock))
            self.wait(lambda: self.rec.status()["visual"]["state"] == "ready")
            self.assertEqual(self.rec.status()["visual"]["clock"]["remaining"], 4395000)
            self.assertEqual(self.rec.status()["clock"]["source"], "manual")
            self.control("stopClock")
            self.assertTrue(reader.cancel.is_set())
            self.rec.smart._put("visual", (reader, "ready", clock))
            self.receive(fixtures.OTHER)
            self.control("pause")
            self.assertIsNone(self.rec.status()["visual"])
            with self.assertRaises(core.Problem):
                self.control("readClock", layout="remaining", confirmed=True)
            self.stop()
            d = self.rec.detail(info["record"])
            self.assertEqual((d["seconds"], d["count"]), (2,1))
            self.assertNotIn("2720000", json.dumps(d))
            self.assertNotIn("ocr", json.dumps(d))

    def test_conflict_window_change_and_stop_release_memory_only_reader(self):
        self.start()
        self.receive(fixtures.PCM)
        with patch.object(local_clock.Reader, "start"):
            for issue in ("window", "timeout", "unavailable", "digits", "ready"):
                self.control("readClock", layout="total", confirmed=True)
                reader = self.rec.smart.reader
                bad = programme.reading(2720000, 7115000, source="ocr")
                self.rec.smart._put("visual", (reader, issue, bad if issue=="ready" else None))
                self.wait(lambda: self.rec.status()["visual"] is None)
                self.assertTrue(reader.cancel.is_set())
                self.assertEqual(self.rec.status()["state"], "recording")
            self.control("readClock", layout="remaining", confirmed=True)
            reader = self.rec.smart.reader
            self.stop()
            self.assertTrue(reader.cancel.is_set())
            self.assertIsNone(self.rec.status()["visual"])
