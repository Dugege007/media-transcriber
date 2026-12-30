"""Process capture checks. The optional device test only records its own children."""
from array import array
import ctypes as ct
import os
import subprocess
import sys
import threading
import time
import unittest
from unittest.mock import patch

from support import core
from video_learning.desk import wasapi


class Loopback(unittest.TestCase):
    def test_unsupported_system_never_opens_a_device(self):
        with patch.object(sys, "platform", "linux"):
            for action in (wasapi.targets, lambda: wasapi.capture("123:123", threading.Event(), self.fail)):
                with self.assertRaisesRegex(core.Problem, "Windows"):
                    action()

    def test_no_system_mix_and_no_pid_only(self):
        with patch.object(wasapi, "_supported"):
            for key in (None, "system", "0:1", "321", "4294967296:432", f"{os.getpid()}:11"):
                with self.subTest(key=key), self.assertRaises(core.Problem):
                    wasapi.capture(key, threading.Event(), self.fail)

    def test_empty_result_can_leave_stale_frame_count(self):
        stop = threading.Event()
        packets, releases = [], []
        buf = ct.create_string_buffer(b"\x01\x02\x03\x04")
        events = iter([(0, 1), (0, 3), (0x8890001, 0)])
        gaps = []

        def get(reader, data, frames, flags, *positions):
            status, bits = next(events)
            if status:
                stop.set()
                return status  # previous frames/data are invalid, must not ReleaseBuffer
            ct.cast(data, ct.POINTER(wasapi.PTR))[0] = None if bits & 2 else ct.addressof(buf)
            ct.cast(flags, ct.POINTER(wasapi.DWORD))[0] = bits
            ct.cast(frames, ct.POINTER(wasapi.DWORD))[0] = 1
            return 0

        def release(reader, frames):
            releases.append(frames.value)
            return 0

        with patch.object(wasapi, "_method", side_effect=[get, release]), patch.object(wasapi, "_alive"):
            wasapi._read(None, None, stop, packets.append, lambda: gaps.append(len(packets)))
        self.assertEqual(gaps, [1])
        self.assertEqual(packets, [buf.raw[:4], bytes(4)])
        self.assertEqual(releases, [1, 1])


@unittest.skipUnless(sys.platform == "win32" and sys.getwindowsversion().build >= 20348
                     and ct.sizeof(wasapi.PTR) == 8, "Windows process loopback")
class NativeLoopback(unittest.TestCase):
    def test_process_lifetime(self):
        with subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.read()"],
                              stdin=subprocess.PIPE) as proc:
            with wasapi._process(proc.pid) as (handle, key), patch.object(wasapi, "_activate") as activate:
                wrong_key = f"{proc.pid}:{int(key.split(':')[1]) + 1}"
                with self.assertRaisesRegex(core.Problem, "重新选择"):
                    wasapi.capture(wrong_key, threading.Event(), self.fail)
                activate.assert_not_called()
                proc.stdin.close()
                proc.wait(timeout=5)
                with self.assertRaisesRegex(core.Problem, "已退出"):
                    wasapi._alive(handle)

    @unittest.skipUnless(os.environ.get("MT_TEST_AUDIO_DEVICE") == "1", "opt-in synthetic playback")
    def test_active_child_isolated_from_silent_child(self):
        tone = """
import array, io, math, wave, winsound
buf = io.BytesIO()
with wave.open(buf, 'wb') as f:
    f.setparams((1, 2, 48000, 0, 'NONE', ''))
    # A listed render session can still be playing its silent lead-in.
    f.writeframesraw(bytes(48000 * 2 * 4 // 5))
    f.writeframes(array.array('h', (int(130 * math.sin(i * math.tau * 660 / 48000))
                                   for i in range(144000))).tobytes())
winsound.PlaySound(buf.getvalue(), winsound.SND_MEMORY | winsound.SND_NODEFAULT)
"""
        with subprocess.Popen([sys.executable, "-c", tone]) as playing, \
                subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.read()"],
                                 stdin=subprocess.PIPE) as quiet:
            with wasapi._process(playing.pid) as (_, key), wasapi._process(quiet.pid) as (_, silent):
                deadline = time.monotonic() + 2
                while key not in {t["id"] for t in wasapi.targets()}:
                    self.assertLess(time.monotonic(), deadline, "missing test render session")
                    time.sleep(.05)
                for target in (key, silent):
                    samples = array("h")
                    stop = threading.Event()
                    window = int(.65 * wasapi.RATE) * wasapi.CHANNELS

                    def receive(block):
                        # Allow bounded startup only for the audible control.
                        # Check the silent process from its very first packet.
                        if target == key and not samples and max(map(abs, memoryview(block).cast("h"))) <= 5:
                            return
                        samples.frombytes(block)
                        if len(samples) >= window:
                            stop.set()

                    timer = threading.Timer(3, stop.set)
                    timer.start()
                    try:
                        wasapi.capture(target, stop, receive)
                    finally:
                        timer.cancel()
                        timer.join()
                    duration = len(samples) / (wasapi.RATE * wasapi.CHANNELS)
                    self.assertTrue(.65 <= duration <= .8, duration)
                    if target == key:
                        self.assertGreater(max(map(abs, samples[:window//2])), 5)
                        self.assertGreater(max(map(abs, samples[window//2:])), 5)
                    else:
                        self.assertIsNone(playing.poll())
                        self.assertLessEqual(max(map(abs, samples)), 2)  # PCM conversion dither
        self.assertEqual(playing.returncode, 0)
