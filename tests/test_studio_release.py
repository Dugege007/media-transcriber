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
from video_learning.desk.maintenance import CHROME

BASE = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location("media_transcriber_build",BASE/"tools/build.py")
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
            self.assertEqual(CHROME,{p for p in hashes if p.startswith("chrome/")})
            self.assertEqual(CHROME,{p.relative_to(BASE).as_posix() for p in (BASE/"chrome").iterdir()
                                    if p.is_file()})
            self.assertIn("tools/browser_checks.py",hashes)
            self.assertIn("tests/test_web_audio.mjs",hashes)
            self.assertIn("tools/podcast_checks.py",hashes)
            self.assertIn("tests/test_podcast.mjs",hashes)
            self.assertEqual(json.loads(archive.read(prefix+"chrome/manifest.json"))["version"],bundle.VERSION)
            self.assertNotIn("app/video_learning/transport.py",hashes)
            self.assertNotIn("app/video_learning/library.py",hashes)
            archive.extractall(self.root)
        work=self.root/artifact.stem
        subprocess.run([sys.executable,"-B","-X","utf8","tools/smoke.py"],cwd=work,timeout=40,capture_output=True,check=True)
        subprocess.run([sys.executable,"-B","-X","utf8","tools/build.py","--out","dist"],cwd=work,timeout=20,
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


    def test_candidate_requires_all_three_exact_assets_and_consistent_metadata(self):
        folder = self.root/"发布 测试"
        folder.mkdir()
        with self.assertRaises(ValueError):
            bundle.release_files(folder,None)
        for kind, suffix in bundle.ASSETS.items():
            (folder/(bundle.PREFIX+suffix)).write_bytes(kind.encode())
        for name, data in bundle.release_files(folder,"a"*40).items():
            (folder/name).write_bytes(data)
        report = bundle.verify_release(folder)
        self.assertEqual(report["commit"],"a"*40)
        self.assertFalse(report["signed"])
        self.assertEqual(len(report["assets"]),3)
        self.assertEqual(len((folder/"SHA256SUMS.txt").read_text(encoding="utf-8").splitlines()),3)
        with self.assertRaises(ValueError):
            bundle.verify_release(folder,"b"*40)
        (folder/report["assets"][1]["name"]).write_bytes(b"other")
        with self.assertRaises(ValueError):
            bundle.verify_release(folder)

    def test_source_layout_and_product_name(self):
        path = Path(bundle.build(self.root)[0]["file"])
        self.assertEqual(path.name, f"media-transcriber-{bundle.VERSION}-源码.zip")
        with ZipFile(path) as archive:
            files = {name.removeprefix(path.stem + "/") for name in archive.namelist()}
            self.assertEqual({name for name in files if "/" not in name},
                             {"README.md", "CHANGELOG.md", "SHA256.json"})
            self.assertTrue({"tools/build.py", "tools/smoke.py", "docs/guide.md",
                             "docs/development.md", "docs/media-transcriber/SKILL.md"} <= files)
            for test in (BASE / "tests").glob("*.py"):
                self.assertIn("tests/" + test.name, files)
            for name in ("app/studio.py", "app/video_learning/desk/static/index.html",
                         "app/video_learning/desk/static/app.js", "app/shortcut.py", "README.md"):
                data = archive.read(path.stem + "/" + name).decode()
                self.assertIn("音视频转写助手", data)
