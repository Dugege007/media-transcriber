"""Media observation, transport consent and device boundaries. No real transport is used."""
import threading
from unittest import TestCase
from unittest.mock import Mock, call, patch

from support import core
from video_learning.desk import player, programme, record_store
import test_smart_recorder as fixtures


def observed(pos, update, state="playing", rate=1, duration=30000, stale=False, seek=True):
    clock = programme.reading(pos, duration, rate, state=state, updated=update, stale=stale, source="system")
    return dict(title="可控样本", clock=clock, controls=dict(seek=seek, read=True, play=True, pause=True),
                minimum=0, maximum=duration)


class Timeline(TestCase):
    def test_follow_never_interprets_stationary_or_old_values_as_the_end(self):
        monitor = player.Timeline()
        def event(pos, ms, state="playing", **kw):
            return monitor.observe(observed(pos, ms, state, **kw)["clock"], ms / 1000)
        self.assertEqual(event(0, 100), "initial")
        self.assertEqual(event(600, 700), "playing")
        self.assertEqual(event(600, 4000), "stale")
        self.assertEqual(event(600, 5000, "paused"), "pause")
        self.assertEqual(event(600, 7000, "paused"), "hold")
        self.assertEqual(event(900, 8000), "resume")
        self.assertEqual(event(1800, 8600, rate=1.5), "rate")
        self.assertEqual(event(29000, 9000, rate=1.5), "jump")
        self.assertEqual(event(29000, 9001, "stopped"), "stopped")
        self.assertEqual(event(0, 9100), "resume")
        self.assertEqual(event(1100, 9200, stale=True), "stale")
        self.assertEqual(event(0, 9150, duration=35000), "changed")

    def test_ending_requires_continuous_fresh_forward_motion_and_stop(self):
        for state in ("paused", "buffering", "stopped", "playing", "unknown"):
            with self.subTest(state=state):
                t = player.Timeline()
                for i in range(3):
                    result = t.observe(observed(27500+i*750, 500+i*750)["clock"], i*.75)
                    self.assertNotEqual(result, "ended")
                result = t.observe(observed(30000, 3000, state)["clock"], 2.5)
                self.assertEqual(result == "ended", state == "stopped")
        for change in (dict(rate=None), dict(duration=None)):
            t = player.Timeline()
            for i in range(4):
                c = observed(27000+i*1000, 1000+i*1000, "stopped" if i==3 else "playing", **change)
                self.assertNotEqual(t.observe(c["clock"], i), "ended")

    def test_regression_future_unknown_values_and_reverse_reset_end_evidence(self):
        t = player.Timeline()
        for i in range(3):
            t.observe(observed(27900+900*i, 1000+900*i)["clock"], i)
        self.assertEqual(t.observe(observed(28000, 3000, "stopped")["clock"], 3), "stopped")
        self.assertEqual(t.observe(observed(28200, 900)["clock"], 3.5), "stale")
        self.assertEqual(t.observe(observed(29000, None)["clock"], 4), "stale")
        self.assertEqual(t.observe(observed(29500, 5000)["clock"], 5), "resume")
        self.assertEqual(t.observe(observed(0, 5500)["clock"], 5.5), "jump")


class Transport(TestCase):
    def setUp(self):
        self.source = Mock()
        self.start = observed(20000, 1, "paused")
        self.back = observed(5000, 20, "paused")
        self.play = observed(5200, 300)
        self.source.observe.side_effect = [self.start, self.back, self.play]
        self.source.exchange.return_value = {"accepted": True}
        self.stop = threading.Event()
        self.notice = Mock()
        self.watch = player.Watch(self.source, self.start, rewind=5000)

    def locate(self):
        return self.watch._locate(self.stop, self.notice)

    def test_one_seek_then_read_before_and_after_play(self):
        self.assertTrue(self.locate())
        self.assertFalse(self.locate())
        self.assertEqual(self.source.method_calls, [call.observe(), call.exchange("seek", position=5000),
                                                   call.observe(), call.exchange("play"), call.observe()])
        self.notice.assert_called_once_with("located", self.back["clock"])

    def test_denial_timeout_changed_and_wrong_readback_do_not_press_play(self):
        for failed in (dict(accepted=False), dict(error="timeout"), dict(error="denied")):
            self.setUp()
            self.source.exchange.return_value = failed
            self.assertFalse(self.locate())
            self.source.exchange.assert_called_once_with("seek", position=5000)
        for bad in (player.probe_error("changed"), self.play, self.start):
            self.setUp()
            self.source.observe.side_effect = [self.start, bad]
            with patch.object(player.time, "monotonic", side_effect=[1, 1.2, 4]):
                self.assertFalse(self.locate())
            self.source.exchange.assert_called_once_with("seek", position=5000)

    def test_read_only_range_stale_wrong_state_and_explicit_cancellation(self):
        for row in (dict(self.start, maximum=4500), self.play, observed(5000, 1, "paused", seek=False),
                    observed(5000, 1, "paused", stale=True), player.probe_error("ambiguous")):
            self.setUp()
            self.source.observe.side_effect = [row]
            self.assertFalse(self.locate())
            self.source.exchange.assert_not_called()
        self.setUp()
        self.notice.side_effect = lambda *_: self.watch.cancel.set()
        self.assertFalse(self.locate())
        self.source.exchange.assert_called_once_with("seek", position=5000)

    def test_no_play_retry_after_inconsistent_result(self):
        self.source.observe.side_effect = [self.start, self.back, observed(21000, 100)]
        self.assertFalse(self.locate())
        self.assertFalse(self.locate())
        self.assertEqual(self.source.exchange.call_count, 2)

    def test_monitor_only_never_controls(self):
        watch = player.Watch(self.source, self.start, follow=True, finish=True)
        watch._watch(self.stop, lambda *_: self.stop.set())
        self.source.exchange.assert_not_called()
        self.source.close.assert_called_once()


class Binding(fixtures.Device):

    def setUp(self):
        super().setUp()
        self.reader = self.enterContext(patch.object(player.Player, "observe", return_value=observed(0, 100)))
        self.watch = self.enterContext(patch.object(player.Watch, "start"))
        self.addCleanup(self.rec._release_probe)

    def bind(self):
        return self.rec.probe(fixtures.TARGET["id"])["binding"]

    def event(self, name, pos, state="playing", **kw):
        self.rec.smart._put("observe", (name, observed(pos, 500, state, **kw)))

    def test_revoked_cross_process_and_missing_consent_do_not_open_device(self):
        for opts in (dict(follow=True), dict(finish=True), dict(replay=True), dict(binding="x")):
            with self.assertRaises(core.Problem):
                self.start(**opts)
        token = self.bind()
        self.rec.offered["1034:457"] = "新进程"
        with self.assertRaises(core.Problem):
            self.rec.start("1034:457", {"mode":"save"}, smart=dict(request=record_store.key(), binding=token))
        with self.assertRaises(core.Problem):
            self.start(binding=token, replay=True)
        with self.assertRaises(core.Problem):
            self.start(binding=token)
        self.device.assert_not_called()

    def test_follow_and_manual_pause_have_distinct_resume_authority(self):
        s = self.start(binding=self.bind(), follow=True)
        self.receive(fixtures.PCM)
        self.event("pause", 1000, "paused")
        self.wait(lambda: self.rec.status()["state"]=="paused")
        self.assertTrue(self.rec.status()["following"])
        self.receive(fixtures.OTHER)
        self.event("resume", 1100)
        self.wait(lambda: self.rec.status()["state"]=="recording")
        self.receive(fixtures.PCM)
        with self.assertRaises(core.Problem):
            self.control("calibrate", position=33000)
        self.assertFalse(self.rec.smart.player.cancel.is_set())
        self.control("pause")
        self.assertTrue(self.rec.smart.player.cancel.is_set())
        self.event("resume", 2000)
        self.receive(fixtures.OTHER)
        self.control("resume", position=4000, rate=1)
        self.receive(fixtures.PCM)
        self.stop()
        doc = self.rec.detail(s["record"])
        self.assertEqual(doc["seconds"], 3)
        self.assertEqual([r["source"] for r in doc["runs"]], ["system", "system", "manual"])
        self.assertEqual(doc["runs"][0]["observed"]["position"], 1000)

    def test_ended_stops_once_while_incomplete_not_a_whole_version(self):
        s = self.start(binding=self.bind(), finish=True)
        self.receive(fixtures.PCM)
        self.event("ended", 30000, "stopped")
        self.wait(lambda: not self.rec.busy())
        self.rec.stop(s["id"])
        d = self.rec.detail(s["record"])
        self.assertEqual(len(d["sessions"]), 1)
        self.assertTrue(d["plan"]["holes"])
        self.assertIsNone(d["current"])
        self.assertIn("结束", d["reason"])

    def test_identity_change_protects_the_tail_and_revokes_the_binding(self):
        s = self.start(binding=self.bind())
        self.receive(fixtures.PCM)
        self.rec.smart._put("lost", "changed")
        self.wait(lambda: not self.rec.busy())
        d = self.rec.detail(s["record"])
        self.assertTrue(d["plan"]["unplaced"])
        self.assertEqual(d["state"], "interrupted")
        self.assertIsNone(self.rec.pending_player)

    def test_seek_is_after_device_and_failed_seek_falls_back(self):
        s = self.start()
        self.receive(fixtures.PCM)
        self.control("pause")
        self.stop()
        doc = self.rec.detail(s["record"])
        self.reader.return_value = observed(6000, 200, "paused")
        self.start(binding=self.bind(), replay=True, record=s["record"], revision=doc["revision"], confirmed=True)
        self.watch.assert_called_once()
        self.receive(fixtures.PCM)
        self.rec.smart._put("link_failed")
        self.wait(lambda: not self.rec.status()["tracking"])
        self.receive(fixtures.OTHER)
        self.stop()
        d = self.rec.detail(s["record"])
        self.assertEqual(d["seconds"], 2)
        self.assertTrue(d["plan"]["unplaced"])
