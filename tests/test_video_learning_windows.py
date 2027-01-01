"""Pure pause planning and a fake Whisper, with no network or bundled tool dependency."""
from pathlib import Path
from unittest.mock import patch
import wave

from support import Sandbox, core, tracks
from video_learning import speakers, windows


def turn(start, end, speaker):
    return {"start": start, "end": end, "speaker_id": speaker}


class PausePlan(Sandbox):
    def test_pause_cuts_never_skip_audio_or_use_nested_silence(self):
        turns = [turn(0, 23, "A"), turn(2, 4, "B"), turn(19, 22, "B"),
                 turn(23.1, 25, "C"), turn(27, 39, "A"), turn(41, 69, "B")]
        marks = windows.pauses(turns, 7000, 100, 600)
        self.assertEqual(marks, [0, 2600, 4000, 7000])
        self.assertEqual(windows.pauses([], 130001, 100, 600), [0, 60000, 120000, 130001])
        short = [turn(0, 1, "A"), turn(2, 26, "B"), turn(27, 29, "C")]
        self.assertEqual(windows.pauses(short, 3000, 100, 600), [0, 3000])
        with self.assertRaises(ValueError):
            windows.pauses([], -1, 100, 600)

    def test_when_to_use_the_pause_plan(self):
        groups = {"diarization": "abc", "count": 2}
        self.assertIsNone(tracks.conversation_plan(None, 5000))
        self.assertIsNone(tracks.conversation_plan(groups, 59))
        self.assertIsNone(tracks.conversation_plan(dict(groups, count=1), 5000))
        self.assertEqual(tracks.conversation_plan(groups, 90), "abc")

    def fixture(self):
        src = self.folder / "audio.wav"
        with wave.open(str(src), "wb") as audio:
            audio.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
            audio.writeframes(bytes(100 * 16000 * 2))
        core.save(self.folder / "media.json", dict(sha256="a"*64, duration=100))
        core.save(self.folder / "audio.json", dict(seconds=100, sha256=core.fingerprint(src), media="a"*64))
        self.model = self.root / "model.bin"
        core.save(self.model, b"model")
        turns = [turn(i*10, i*10+9, str(i%2)) for i in range(10)]
        return speakers.store(self.folder, turns, "fixture")[0]

    def fake_whisper(self, cmd, *, cwd, **kwargs):
        with wave.open(str(cwd / cmd[cmd.index("-f")+1]), "rb") as clip:
            span = clip.getnframes()/clip.getframerate()
        marker = core.stamp(span + self.extra)
        token = cmd[cmd.index("-of")+1]
        core.save(cwd / (token+".srt"), f"1\n00:00.000 --> {marker}\n句子\n".encode())

    def test_independent_cache_absolute_timestamps_and_clamping(self):
        version = self.fixture()
        with patch.object(tracks, "tool", return_value=Path(__file__)), \
                patch.object(tracks, "run", side_effect=self.fake_whisper) as cli:
            self.extra = 1  # the existing last-cue tolerance includes exactly one second
            first = tracks.transcribe(self.folder, "zh", self.model, diarization=version)
            self.assertEqual(first["chunks"], 5)
            self.assertEqual(first["clipped_ends"], [1, 2, 3, 4, 5])
            self.assertEqual(first["windowing"], "pauses")
            rows = tracks.load(self.folder, first["track"])[1]["rows"]
            self.assertEqual([r["end"] for r in rows], [19.5, 39.5, 59.5, 79.5, 100])
            self.assertEqual([r["start"] for r in rows], [0, 19.5, 39.5, 59.5, 79.5])
            self.extra = 0
            legacy = tracks.transcribe(self.folder, "zh", self.model)
            self.assertEqual(legacy["windowing"], "fixed")
            self.assertNotEqual(legacy["track"], first["track"])
            again = tracks.transcribe(self.folder, "zh", self.model, diarization=version)
            self.assertEqual(again["track"], first["track"])
            self.assertEqual(again["reused_chunks"], 5)
            self.assertEqual(again["clipped_ends"], first["clipped_ends"])
            self.assertEqual(cli.call_count, 6)
            with self.assertRaises(core.Problem):
                tracks.transcribe(self.folder, "zh", self.model, window=(0, 10), diarization=version)

    def test_resume_and_reject_large_overrun(self):
        version = self.fixture()
        self.extra = 0
        completed = []
        def stop_after_first(*args, **kwargs):
            if completed:
                raise core.Problem("模拟中断")
            self.fake_whisper(*args, **kwargs)
            completed.append(True)
        with patch.object(tracks, "tool", return_value=Path(__file__)), \
                patch.object(tracks, "run", side_effect=stop_after_first) as cli:
            with self.assertRaisesRegex(core.Problem, "模拟中断"):
                tracks.transcribe(self.folder, "zh", self.model, diarization=version)
            cli.side_effect = self.fake_whisper
            result = tracks.transcribe(self.folder, "zh", self.model, diarization=version)
            self.assertEqual(result["reused_chunks"], 1)
            self.extra = 4
            with self.assertRaisesRegex(core.Problem, "超出语音"):
                tracks.transcribe(self.folder, "en", self.model, diarization=version)
