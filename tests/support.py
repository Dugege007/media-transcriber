"""Isolated filesystem for standalone application tests."""
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from video_learning import core, jobs, tracks  # noqa: E402


class Sandbox(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.library = self.root / "私有材料"
        self.folder = self.root / "track-fixture"
        self.folder.mkdir()
        core.save(self.folder / "media.json", {"duration": 20, "sha256": "a"*64})
