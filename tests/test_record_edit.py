"""Calibration and hold-out sets have different seeds. Checks cover the final waveform."""
import hashlib
import threading
from array import array
from unittest.mock import patch

from support import Sandbox, core
from video_learning.desk import record_edit as edit, record_store as storage, wave_match

RATE, FRAME = storage.RATE, storage.FRAME
S = RATE * FRAME


def fixture(seed, seconds):
    """Stereo with independent short windows, varying energy and brief quiet intervals."""
    return b"".join(hashlib.shake_128(f"{seed}/{i}".encode()).digest(S//10)
                    if i % 13 else bytes(S//10) for i in range(seconds*10))


class Match(Sandbox):
    def test_replay_gain_crossing_quiet_threshold_needs_independent_evidence(self):
        source = array("h", fixture("speech-with-quiet-tail", 8))
        # A soft syllable with a few transients. Its variance drops below the
        # anchor threshold when replayed even slightly more quietly.
        first = 3*RATE*2
        stop = first+RATE*2//5
        source[first:stop] = array("h", (v//466 for v in source[first:stop]))
        source[first+16] = source[first+17] = 177
        original = source[:12*RATE].tobytes()
        for gain in (.95, .75, .5):
            with self.subTest(gain=gain):
                replay = array("h", (round(v*gain) for v in source[4*RATE:]))
                for a, b in [(original, replay.tobytes()),
                             (array("h", (round(v*gain) for v in source[:12*RATE])).tobytes(),
                              source[4*RATE:].tobytes())]:
                    result = wave_match.match(a, b)
                    self.assertTrue(result["automatic"], result)
                    self.assertEqual(result["frames"], 4*RATE)
                # Changing just the quiet right channel must still invalidate the join.
                at = first-4*RATE+1
                region = slice(at, at+stop-first, 2)
                replay[region] = array("h", (-v for v in replay[region]))
                self.assertFalse(wave_match.match(original, replay.tobytes())["automatic"])

    def test_compare_in_integer_pcm_steps_and_never_count_weak_windows(self):
        reference = array("h", fixture("gain-proof", 2))
        playback = array("h", (round(v * .4999) for v in reference))
        a = array("h", [0]) * (RATE*2)
        b = a[:]
        a[4], b[4] = 176, 90  # 90 / .4999 rounds to 180, four steps from 176.

        def compare(trim=0):
            left, right = reference[trim:] + a, playback[trim:] + b
            return wave_match._evidence(left, right, len(left)//2)

        score, count, reason = compare()
        self.assertFalse(reason)
        self.assertEqual(count, 10)
        self.assertGreaterEqual(score, wave_match.PEAK)
        self.assertTrue(compare(RATE*2//5)[2])  # only nine clear windows
        b[4] = 91  # six steps, no longer explained by rounding
        self.assertTrue(compare()[2])

    def test_quiet_channel_cannot_borrow_gain_from_the_other_channel(self):
        original = array("h", fixture("channel-evidence", 4))
        original[1::2] = array("h", [0]) * (len(original)//2)
        original[17] = 154
        replay = array("h", (v//2 for v in original))
        result = wave_match.match(original.tobytes(), replay.tobytes())
        self.assertFalse(result["automatic"])
        self.assertIn("声道", result["reason"])

    def test_low_level_replay_keeps_both_sides_for_manual_review(self):
        quiet = array("h", (n//256 for n in memoryview(fixture("low-gain", 8)).cast("h")))
        # A small quantization difference prevents a byte-identical anchor.
        a = quiet[:12*RATE].tobytes()
        b = array("h", (n+1 for n in quiet[4*RATE:])).tobytes()
        result = wave_match.match(a,b)
        self.assertFalse(result["automatic"])
        self.assertIn("太轻",result["reason"])

    def test_quieter_channel_cannot_be_masked_by_the_louder_one(self):
        source = array("h", fixture("two channels", 11))
        source[1::2] = array("h", (sample//50 for sample in source[1::2]))
        first = source[:16*RATE].tobytes()
        right = source[4*RATE:]
        self.assertTrue(wave_match.match(first, right.tobytes())["automatic"])
        # One of the two language tracks changed for a second. The combined
        # correlation of both channels is still > .999.
        right[6*RATE+1:8*RATE:2] = array("h", (-s for s in right[6*RATE+1:8*RATE:2]))
        self.assertFalse(wave_match.match(first, right.tobytes())["automatic"])

    def test_quiet_transient_is_not_a_mismatch_or_an_anchor(self):
        quiet = bytearray(S//5)
        quiet[:2] = (108).to_bytes(2, "little")
        voice = fixture("quiet", 6)
        source = voice[:S*2] + bytes(quiet) + voice[2*S:]
        self.assertTrue(wave_match.match(source, source)["automatic"])
        self.assertFalse(wave_match.match(bytes(quiet)*20, bytes(quiet)*20)["automatic"])

    def test_calibration_exact_frames_and_gain(self):
        source = fixture("calibration", 14)
        right = source[4*S+212:]
        expected = 6*RATE-53
        for pcm in (right, (b"".join((i//2).to_bytes(2, "little", signed=True)
                                    for i in memoryview(right).cast("h")))):
            res = wave_match.match(source[:10*S], pcm)
            self.assertTrue(res["automatic"], res)
            self.assertEqual(res["frames"], expected)
            self.assertGreater(res["windows"], 10)

    def test_challenge_set_has_positive_controls_and_no_wrong_auto_match(self):
        a = fixture("hold-out-2", 24)
        b = fixture("hold-out-3", 24)
        ref = a[:16*S]
        right = a[9*S:]
        ok = wave_match.match(ref, right)
        self.assertEqual(ok["frames"], 7*RATE)
        self.assertTrue(ok["automatic"])
        loop = a[:4*S]
        for name, first, second in (
            ("no speech", bytes(8*S), bytes(7*S)),
            ("constant", b"\x00\x02"*4*S, b"\x00\x02"*4*S),
            ("loop", loop*4, loop*3),
            ("one shared title", ref, right[:2*S]+b[2*S:]),
            ("changed ad", ref, right[:4*S]+b[:S]+right[5*S:]),
            ("clock drift", ref, right[:4*S]+right[4*S+20:]),
            ("wrong episode", ref, b),
            ("short", ref, a[15*S:]),
            ("missing block", ref, right[:3*S]+bytes(S)+right[4*S:]),
        ):
            with self.subTest(name=name):
                self.assertFalse(wave_match.match(first, second)["automatic"])


class Edit(Sandbox):
    def setUp(self):
        super().setUp()
        self.store = storage.Store(self.library)
        self.stop = threading.Event()

    def create(self, duration, runs):
        self.doc = self.store.new("接缝核验", duration*1000 if duration else None, {"mode":"save"})
        self.uid = self.doc["id"]
        self.folder = self.store.folder(self.uid)
        self.store.commit(self.doc)
        for position, signal, rate in runs:
            session = dict(id=storage.key(), frames=0)
            self.doc["sessions"].append(session)
            writer = storage.Pieces(self.store, self.doc, session)
            writer.begin(position*1000 if position is not None else None, rate)
            try:
                writer.write(signal)
                writer.seal()
            finally:
                writer.close()
        self.doc.update(state="saved")
        self.store.commit(self.doc)

    def review(self, op, **data):
        return edit.review(self.store, self.uid, self.store.load(self.uid)["revision"],
                           storage.key(), op, self.stop, **data)

    def result(self, plan, scope="whole"):
        result = self.review("compose", confirmed=True, proof=plan["proof"], scope=scope,
                             selected=[k["run"] for k in plan["keep"]])
        with self.store.playback(self.uid, result["current"]) as stream:
            return stream.read()[44:]

    def test_exact_prefix_suffix_and_actual_overlap_not_default(self):
        source = fixture("hold-out-length", 72)
        for overlap in (5, 15, 17, 30):
            with self.subTest(overlap=overlap):
                # 17 s actual, though the operator aimed for 15 s.
                typed = 25 if overlap == 17 else 40-overlap
                self.create(72, [(0, source[:40*S], 1), (typed, source[(40-overlap)*S:], 1)])
                plan = self.review("preview")
                self.assertTrue(plan["whole"], plan)
                self.assertEqual(plan["seams"][0]["frames"], overlap*RATE)
                self.assertEqual(self.result(plan), source)
        self.create(72, [(20, source[20*S:], 1), (0, source[:35*S], 1)])
        self.assertEqual(self.result(self.review("preview")), source)

    def test_middle_requires_both_sides_and_preserves_every_frame(self):
        src = fixture("middle-unstaged", 85)
        self.create(85, [(0,src[:30*S],1), (42,src[42*S:],1), (15,src[15*S:57*S],1)])
        plan = self.review("preview")
        self.assertEqual([s["frames"] for s in plan["seams"]], [15*RATE]*2)
        self.assertEqual(self.result(plan), src)
        wrong = fixture("episode-other", 23)
        self.create(85, [(0,src[:30*S],1), (42,src[42*S:],1), (15,src[15*S:42*S]+wrong,1)])
        bad = self.review("preview")
        self.assertFalse(bad["ready"])
        self.assertTrue(bad["seams"][0]["automatic"])
        with self.assertRaises(core.Problem):
            self.result(bad)
        self.assertFalse(self.store.load(self.uid)["versions"])

    def test_unknown_position_selection_and_manual_cut_are_explicit(self):
        src = fixture("hand", 16)
        self.create(16, [(None,src[:6*S],1),(6,src[6*S:],1)])
        left, right = self.doc["runs"]
        subset = self.review("preview", selected=[left["id"]])
        self.assertFalse(subset["whole"])
        self.assertEqual(self.result(subset, "excerpt"), src[:6*S])
        old = self.store.load(self.uid)["current"]
        self.review("place", run=left["id"], position=0, rate=1, duration=16000, confirmed=True)
        self.assertFalse(self.review("preview")["ready"])
        cuts = {right["id"]:dict(leftEnd=6*RATE, rightStart=0)}
        plan = self.review("preview", cuts=cuts)
        self.assertTrue(plan["whole"])
        with self.assertRaises(core.Problem):
            self.review("compose", cuts=cuts, proof="bad", confirmed=True, scope="whole")
        v = self.review("compose", cuts=cuts, proof=plan["proof"], confirmed=True, scope="whole")
        self.assertNotEqual(v["current"],old)
        with self.store.playback(self.uid,v["current"]) as stream:
            self.assertEqual(stream.read()[44:], src)
        self.assertEqual(self.review("select", version=old)["current"], old)
        self.assertIsNone(self.review("select", version=None)["current"])
        self.assertEqual(len(self.store.load(self.uid)["versions"]), 2)

    def test_hole_equal_total_and_mismatched_speed_cannot_claim_full(self):
        src = fixture("gap", 20)
        self.create(20, [(0,src[:10*S],1),(12,src[10*S:],1)])
        right = self.doc["runs"][1]
        cuts = {right["id"]:dict(leftEnd=10*RATE, rightStart=0)}
        plan = self.review("preview", cuts=cuts)
        self.assertEqual(plan["frames"],20*RATE)
        self.assertFalse(plan["whole"])
        with self.assertRaises(core.Problem):
            self.review("compose", cuts=cuts, proof=plan["proof"], confirmed=True, scope="whole")
        self.create(20, [(0,src[:15*S],1),(10,src[10*S:],1.5)])
        self.assertIn("倍速", self.review("preview")["seams"][0]["reason"])

    def test_abort_write_failure_stale_version_and_retry(self):
        self.create(10, [(0,fixture("preserved",10),1)])
        plan = self.review("preview")
        before = {p: core.fingerprint(p) for p in self.folder.glob("*.wav")}
        with patch.object(edit, "flush", side_effect=OSError("full")), self.assertRaises(OSError):
            self.result(plan)
        self.stop.set()
        with self.assertRaisesRegex(core.Problem,"取消"):
            self.result(plan)
        self.stop.clear()
        self.assertEqual(before, {p: core.fingerprint(p) for p in before})
        self.assertFalse(self.store.load(self.uid)["versions"])
        k, rev = storage.key(), self.doc["revision"]
        def retry(request, op="compose"):
            return edit.review(self.store,self.uid,rev,request,op,self.stop,
                               proof=plan["proof"],confirmed=True,scope="whole")
        result = retry(k)
        self.assertEqual(result,retry(k))
        with self.assertRaises(core.Problem):
            retry(k,"select")
        with self.assertRaises(core.Problem):
            retry(storage.key())
