"""Checks for the standalone source bundle. No external downloads, user installs or real media."""
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
from zipfile import ZipFile

from support import Sandbox
from video_learning.desk.server import FILES

BASE = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("media_transcriber_build",BASE/"build.py")
bundle = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(bundle)


class Release(Sandbox):
    def test_clean_source_rebuild_and_smoke(self):
        folder=self.root/"独立 构建"
        first=bundle.build(folder)[0]
        self.assertEqual(first,bundle.build(folder)[0])
        artifact=Path(first["file"])
        self.assertEqual(sha256(artifact.read_bytes()).hexdigest(),first["sha256"])
        prefix=artifact.stem+"/"
        with ZipFile(artifact) as archive:
            names=set(archive.namelist())
            hashes=json.loads(archive.read(prefix+"SHA256.json"))
            self.assertEqual(names,{prefix+"SHA256.json"}|{prefix+f for f in hashes})
            for name, expected in hashes.items():
                body=archive.read(prefix+name)
                self.assertEqual(sha256(body).hexdigest(),expected)
                self.assertFalse({"sessions","components","offline","items",".git"} & set(Path(name).parts))
                self.assertNotIn(Path(name).suffix.lower(),{".lnk",".exe",".onnx",".bin",".wav",".mp4"})
                self.assertNotIn(str(Path.home()).encode(),body)
            for leaf in FILES.values():
                self.assertIn("app/video_learning/desk/static/"+leaf,hashes)
            self.assertNotIn("app/video_learning/transport.py",hashes)
            self.assertNotIn("app/video_learning/library.py",hashes)
            archive.extractall(self.root)
        work=self.root/artifact.stem
        subprocess.run([sys.executable,"-B","-X","utf8","smoke.py"],cwd=work,timeout=40,capture_output=True,check=True)
        subprocess.run([sys.executable,"-B","-X","utf8","build.py","--out","dist"],cwd=work,timeout=20,
                       capture_output=True,check=True)
        self.assertEqual(artifact.read_bytes(),(work/"dist"/artifact.name).read_bytes())

    def test_unverified_runtime_and_manual_replacement_refused(self):
        wrong=self.root/"invalid.zip"
        wrong.write_bytes(b"wrong-runtime")
        with self.assertRaises(ValueError):
            bundle.runtime(wrong)
        path=Path(bundle.build(self.root)[0]["file"])
        path.write_bytes(b"manual")
        with self.assertRaises(FileExistsError):
            bundle.build(self.root)
        self.assertEqual(path.read_bytes(),b"manual")
        example=self.root/"private.py"
        example.write_text("owner = 'C:" + "/Users/Example/work'",encoding="utf-8")
        with self.assertRaises(ValueError):
            bundle.source_file(example,self.root)


    def test_source_includes_portable_tests_and_new_name(self):
        path = Path(bundle.build(self.root)[0]["file"])
        self.assertEqual(path.name, f"media-transcriber-{bundle.VERSION}-源码.zip")
        with ZipFile(path) as archive:
            for test in (BASE / "tests").glob("*.py"):
                self.assertIn(path.stem + "/tests/" + test.name, archive.namelist())
            for name in ("app/studio.py", "app/video_learning/desk/static/index.html",
                         "app/video_learning/desk/static/app.js", "shortcut.py"):
                data = archive.read(path.stem + "/" + name).decode()
                self.assertIn("音视频转写助手", data)
                self.assertNotIn("听" + "屿", data)
