"""Clocks, programme coverage, process identity and unavailable Windows sessions."""
import time
from unittest.mock import patch

from support import Sandbox, core
from video_learning.desk import player, programme, recorder


def run_at(start, seconds, ident="a", **extra):
    return dict(id=ident, position=start, frames=seconds * 48000, rate=1, **extra)


class Programme(Sandbox):
    def test_three_clocks_and_zero_are_distinct(self):
        c = programme.reading(**programme.anchor(2720000, 1.5, 7115000))
        self.assertEqual((c["percent"], c["remaining"], c["eta"]), (38.2, 4395000, 2930000))
        for opts in ({"state": "paused"}, {"state": "buffering"}, {"stale": True}, {"rate": None}):
            self.assertIsNone(programme.reading(0, 7115000, **{"rate": 1, **opts})["finish"])
        self.assertEqual(programme.reading(0, 6000, 1)["percent"], 0)
        self.assertIsNone(programme.reading(None, 6000, 1)["percent"])
        for values in ((False,), (-1,), (0, 0), (0, float("inf")), (50, 1, 30)):
            with self.assertRaises(core.Problem):
                programme.anchor(*values)
        self.assertEqual(programme.at_frame(dict(position=1000, rate=1.5), 48000), 2500)
        self.assertIsNone(programme.at_frame(dict(position=0, rate=None), 100))

    def test_system_time_origin_unknown_and_expired(self):
        row = dict(start=20000, end=80000, position=20000, rate=1, state="Playing", updated=30000)
        self.assertEqual(programme.timeline(row, 30100)["eta"], 60000)
        self.assertTrue(programme.timeline(row, 40000)["stale"])
        self.assertIsNone(programme.timeline(dict(row, rate=0), 31000)["eta"])
        for changes in (dict(start=None), dict(position=-1), dict(position=90000), dict(end=20000)):
            self.assertIsNone(programme.timeline(dict(row, **changes), 31000)["remaining"])

    def test_plans_prefix_tail_middle_and_unknown(self):
        tail = programme.gaps([run_at(0, 2720)], 7115000)
        self.assertEqual(tail["holes"], [dict(start=2720000, end=7115000, rewind=2705000, until=7115000)])
        self.assertEqual(programme.gaps([run_at(0, 8)], None)["holes"][0]["rewind"], 0)
        plan = programme.gaps([run_at(120000, 1680), run_at(1812000, 188), run_at(None, 80, "z")], 2000000)
        self.assertEqual(plan["holes"][0]["until"], 135000)
        self.assertEqual(plan["holes"][1], dict(start=1800000, end=1812000, rewind=1785000, until=1827000))
        self.assertEqual(plan["unplaced"], ["z"])
        self.assertEqual(plan["coveredMs"], 1868000)
        same_length = programme.gaps([run_at(0, 10), run_at(0, 10)], 20000)
        self.assertEqual(same_length["overlaps"], [[0, 10000]])
        self.assertEqual(same_length["coveredMs"], 10000)
        self.assertEqual(same_length["holes"][0]["start"], 10000)

    def test_unavailable_and_wrong_target_never_bind(self):
        r = recorder.Recorder(None)
        r.offered = {"123:456": "test"}
        with patch.object(player.Player, "_start", side_effect=OSError):
            with self.assertRaises(core.Problem):
                r.probe("123:457")
            self.assertEqual(r.probe("123:456")["error"], "unavailable")
            self.assertIsNone(r.pending_player)
        for reason in ("missing", "ambiguous", "changed", "timeout", "expired"):
            with patch.object(player.Player, "exchange", return_value=dict(error=reason)):
                view = r.probe("123:456")
                self.assertFalse(any(view["controls"].values()))
                self.assertIsNone(view["clock"]["position"])
                self.assertNotIn("binding", view)

    def test_binding_is_short_lived_and_read_is_not_seek(self):
        r = recorder.Recorder(None)
        self.addCleanup(r._release_probe)
        r.offered = {"123:456": "test"}
        row = dict(start=3000, position=3000, end=31000, rate=1, state="Playing",
                   updated=round(time.time()*1000), title="同名节目", min=3000, max=31000,
                   seek=False, play=False, pause=True)
        with patch.object(player.Player, "exchange", return_value=row) as read:
            one = r.probe("123:456")
            two = r.probe("123:456")
            self.assertNotEqual(one["binding"], two["binding"])
            self.assertTrue(one["controls"]["read"])
            self.assertFalse(one["controls"]["seek"])
            self.assertEqual(one["clock"]["position"], 0)
            r._release_probe(one["binding"])
            self.assertEqual(r.pending_player[0], two["binding"])
            r._release_probe(two["binding"])
            self.assertIsNone(r.pending_player)
            self.assertEqual(read.call_count, 2)
            read.assert_called_with()
