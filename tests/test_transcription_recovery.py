"""Offline fixture for a late overrun. No source media, network, or real model needed."""
import wave
from unittest.mock import patch

from support import Sandbox, core, tracks
from video_learning import speakers, windows


def failed_job(elapsed=3416.285):
    lane = dict(name="本机 Whisper small", model="small", provider="local",
                parts=122, count=118, length=5044.6, covered=4683.5015,
                reused=0, state="failed", message="77:19.188 分段的文字超出语音范围，请核听或改用普通转写")
    if elapsed is not None:
        lane["elapsed"] = elapsed
    return dict(id="a"*18, title="离线样例", state="failed", episode="b"*24,
                lanes=[lane], message=lane["message"], created="2026-12-31T14:19:43+00:00")


class LateOverrun(Sandbox):
    def setUp(self):
        super().setUp()
        self.rate = 2000  # reproduce the half-millisecond cut with a smaller silent fixture
        self.model = self.root / "model.bin"
        self.exe = self.root / "whisper"
        core.save(self.model, b"fake model")
        core.save(self.exe, b"fake cli")
        self.enterContext(patch.object(tracks, "tool", return_value=str(self.exe)))
        audio = self.folder / "audio.wav"
        marks = [round(4639.188*i/117, 3) for i in range(118)] + [4683.5015,4773.673,4864,4954,5044.5845]
        frames = round(marks[-1] * self.rate)
        with wave.open(str(audio), "wb") as out:
            out.setparams((1, 2, self.rate, 0, "NONE", ""))
            out.writeframes(bytes(2 * frames))
        sha = core.fingerprint(audio)
        core.save(self.folder / "media.json", dict(duration=5044.6,sha256="d"*64))
        core.save(self.folder / "audio.json", dict(seconds=5044.584,sha256=sha,media="d"*64))
        turns = [dict(speaker_id=str(i%2), start=round(a+.25,3), end=round(b-.25,3))
                 for i,(a,b) in enumerate(zip(marks,marks[1:]))]
        turns[117]["end"], turns[118]["start"] = 4683.164, 4683.839
        self.version, data = speakers.store(self.folder, turns, "fixture")
        self.offsets = windows.pauses(data["turns"],frames,self.rate,600)
        self.assertEqual(len(self.offsets),123)
        self.assertEqual([x/self.rate for x in self.offsets[117:119]], [4639.188,4683.5015])
        # Freeze v0.6.2 cache identity independently of the implementation under test.
        identity = [sha,core.fingerprint(self.model),core.fingerprint(self.exe),"auto",600,
                    {"method":"pauses-v1","offsets":self.offsets}]
        key = core.digest(core.encoded(identity))
        self.cache = self.folder / "asr" / key[:20]
        self.cache.mkdir(parents=True)
        for i,start in enumerate(self.offsets[:118]):
            rows = [dict(start=0,end=2,text="样例")]
            if i == 117:
                rows = [dict(start=n,end=n+2,text=f"片段 {n}") for n in range(0,46,2)]
            (self.cache / f"{start}.json").write_bytes(core.encoded(
                dict(key=key,start=start,rows=rows,hash=core.digest(core.encoded(rows)))))
        self.bad = self.cache / f"{self.offsets[117]}.json"

    def test_invalid_cached_end_does_not_publish_or_mutate(self):
        old = self.bad.read_bytes()
        with patch.object(tracks, "run") as engine:
            for _ in range(2):
                with self.assertRaisesRegex(core.Problem, "77:19.188.*超出语音"):
                    tracks.transcribe(self.folder, "auto", self.model, diarization=self.version)
            engine.assert_not_called()
        self.assertEqual(self.bad.read_bytes(), old)
        self.assertFalse((self.folder / "tracks").exists())
