"""Synthetic packages only. Never execute a user's installed tools or access the network."""
import errno
from io import BytesIO
import json
import os
import ssl
from pathlib import Path
from urllib.error import HTTPError
from unittest.mock import patch
from zipfile import ZipFile

from support import Sandbox, core
from video_learning.desk import components


class ComponentChecks(Sandbox):
    def setUp(self):
        super().setUp()
        env = patch.dict(os.environ, MEDIA_TRANSCRIBER_OWNER="test-install")
        env.start()
        self.addCleanup(env.stop)
        self.packs = components.Components(self.root / "临时 组件", inherit=False)
        net = patch.object(components.urllib.request, "build_opener",
                           side_effect=AssertionError("unexpected network"))
        self.record = [].append
        self.net = net.start()
        self.addCleanup(net.stop)

    def test_placeholders_are_not_ready(self):
        for name in ("ffmpeg/ffmpeg.exe", "ffmpeg/ffprobe.exe", "whisper/whisper-cli.exe",
                     "tiny/ggml-tiny.bin", "speakers/embedding.onnx", "speakers/segmentation.onnx"):
            core.save(self.packs.path / name, b"")
        with patch.object(core, "run", side_effect=AssertionError("untrusted program")):
            self.packs.apply()
            status = self.packs.inspect()
            self.assertFalse(status["local"])
            for k in ("ffmpeg", "whisper", "tiny", "speakers"):
                self.assertFalse(status["ready"][k])
                self.assertEqual(status["diagnostics"][k]["status"], "damaged")
            self.assertIn("whisper.dll", status["diagnostics"]["whisper"]["message"])
            self.assertFalse(status["voice"]["sherpa"])
            self.assertFalse(self.packs.verify()["local"])

    def fixture(self, group):
        label, _, sources = components.PACKAGES[group]
        name = next(iter(sources))
        path = self.packs.offline / name
        path.parent.mkdir(exist_ok=True, parents=True)
        if group in ("ffmpeg", "whisper"):
            prefix = "Release/" if group == "whisper" else "ffmpeg-9.1-essentials_build/bin/"
            with ZipFile(path, "w") as archive:
                for file in components.REQUIRED[group]:
                    # Only enough header for legacy format detection. No runnable code.
                    archive.writestr(prefix+file, b"MZ"+bytes(58)+(64).to_bytes(4,"little")+b"PE\0\0"+file.encode())
        else:
            path.write_bytes(b"synthetic-"+name.encode())
        package = [label, 1, {name: ["https://example.invalid/"+name, core.fingerprint(path)]}]
        pin = patch.dict(components.PACKAGES, {group:package})
        pin.start()
        self.addCleanup(pin.stop)
        return path

    def synthetic_runtime(self):
        for mock in (patch.object(self.packs, "available", return_value=True),
                     patch.object(components, "probe"), patch.object(core, "run", side_effect=AssertionError)):
            mock.start()
            self.addCleanup(mock.stop)
        # Unit fixtures run without access to the account vault, even on Windows.
        mock = patch.object(components, "protect", side_effect=lambda b, *args:b)
        mock.start()
        self.addCleanup(mock.stop)
        return components.probe

    def test_offline_plan_install_validate_reopen_and_damage(self):
        probe = self.synthetic_runtime()
        plan = self.packs.plan(["tiny", "ffmpeg"], mode="offline")
        self.assertFalse(self.packs.state.exists())
        self.assertEqual(plan["groups"], ["ffmpeg", "whisper", "tiny"])
        self.assertEqual(plan["missing"], ["ffmpeg.zip","whisper-1.8.4.zip","ggml-tiny.bin"])
        for group in plan["groups"]:
            self.fixture(group)
        self.assertTrue(self.packs.install(["tiny","ffmpeg"], self.record, mode="offline")["local"])
        self.assertEqual(probe.call_count, 3)
        with patch.object(components, "fingerprint", wraps=core.fingerprint) as digests:
            again = components.Components(self.packs.state, inherit=False)
            self.assertTrue(again.inspect()["local"])
            self.assertNotIn("ggml-tiny.bin", [call.args[0].name for call in digests.call_args_list])
        self.assertTrue(again.verify()["local"])
        self.assertEqual(probe.call_count, 6)
        for name in ("whisper/whisper.dll","tiny/ggml-tiny.bin"):
            (again.path/name).write_bytes(b"corrupt")
        self.assertFalse(again.inspect()["local"])
        self.assertEqual(again.inspect()["models"], {})
        with self.assertRaises(core.Problem):
            again.ensure("whisper")
        again.ensure("ffmpeg")
        self.assertEqual(again.verify()["components"]["tiny"]["code"], "CHANGED")
        self.net.assert_not_called()

    def test_independent_failure_retry_and_safe_repair(self):
        probe = self.synthetic_runtime()
        for group in ("ffmpeg","downloader","whisper"):
            self.fixture(group)
        self.packs.offline.joinpath("yt-dlp.exe").write_bytes(b"bad")
        with self.assertRaisesRegex(core.Problem, "已完成 ffmpeg、whisper.*downloader.*OFFLINE_HASH"):
            self.packs.install(["ffmpeg","downloader","whisper"], self.record, mode="offline")
        self.fixture("downloader")
        self.packs.install(["ffmpeg","downloader","whisper"], self.record, mode="offline")
        self.assertEqual(probe.call_count, 3)
        old = self.packs.path/"ffmpeg"
        user = old/"用户保留.txt"
        user.write_bytes(b"notes")
        (old/"ffprobe.exe").write_bytes(b"")
        with self.assertRaisesRegex(core.Problem, "NEED_REPAIR"):
            self.packs.install(["ffmpeg"], self.record)
        probe.side_effect = core.Problem("bad runtime")
        with self.assertRaisesRegex(core.Problem, "bad runtime"):
            self.packs.install(["ffmpeg"], self.record, repair=True)
        self.assertEqual(user.read_bytes(), b"notes")
        probe.side_effect = None
        result = self.packs.install(["ffmpeg"], self.record, repair=True, mode="offline")
        self.assertTrue(result["ready"]["ffmpeg"])
        saved = list((self.packs.path/"preserved").glob("*/ffmpeg"))
        self.assertEqual(len(saved), 1)
        self.assertEqual((saved[0]/user.name).read_bytes(), b"notes")
        self.assertEqual(core.read(old/components.RECEIPT)["owner"], "test-install")

    def test_pure_offline_and_bad_dependency_never_fetch(self):
        self.synthetic_runtime()
        self.fixture("tiny")
        with self.assertRaisesRegex(core.Problem, "OFFLINE_MISSING.*whisper-1.8.4.zip.*DEPENDENCY"):
            self.packs.install(["tiny"], self.record, mode="offline")
        self.assertFalse((self.packs.path/"tiny").exists())
        self.net.assert_not_called()

    def test_redaction_and_tutorial(self):
        with patch.object(core, "tool", side_effect=lambda k,_: "private-token.mp4" if k == "deno" else None):
            status = self.packs.inspect()
        self.assertEqual(status["diagnostics"]["deno"]["status"], "external")
        self.assertEqual(status["diagnostics"]["node"]["status"], "missing")
        report = json.dumps(status["report"], ensure_ascii=False)
        self.assertNotIn("private-token",report)
        self.assertNotIn(self.root.name,report)
        core.save(self.packs.prefs, {"other":"keep"})
        self.packs.tutorial("subtitle")
        again = components.Components(self.packs.state, inherit=False)
        self.assertEqual(again.inspect()["tutorial"],"subtitle")
        self.assertEqual(again.config()["other"],"keep")
        with self.assertRaises(core.Problem):
            self.packs.tutorial("made up")

    def test_error_categories(self):
        for exc, expected in ((TimeoutError(), "NET_TIMEOUT"), (ssl.SSLError(), "TLS_CERT"),
                              (HTTPError("sensitive",407,"denied",None,None),"NET_PROXY"),
                              (HTTPError("sensitive",429,"rate",None,None),"NET_RATE"),
                              (HTTPError("sensitive",404,"gone",None,None),"NET_GONE")):
            msg = str(components.network_problem(exc,"a.zip","example.invalid"))
            if isinstance(exc, HTTPError):
                exc.close()
            self.assertIn(expected,msg)
            self.assertNotIn("sensitive",msg)
        self.assertIn("DISK_FULL",str(components.disk_problem(OSError(errno.ENOSPC,"test"))))
        self.assertIn("DISK_DENIED",str(components.disk_problem(PermissionError())))

    def test_switch_failure_restores_original(self):
        stage, dest = self.root/"stage", self.root/"tiny"
        stage.mkdir()
        core.save(dest/"user.txt",b"mine")
        rename = Path.rename
        def fail(path, new):
            if path == stage:
                raise PermissionError()
            return rename(path,new)
        with patch.object(Path,"rename",fail), patch.object(components.time,"sleep"):
            with self.assertRaises(PermissionError):
                components.promote(stage,dest,self.record)
        self.assertEqual((dest/"user.txt").read_bytes(),b"mine")

    def test_legacy_manifest_compatible_but_never_auto_executed(self):
        self.synthetic_runtime()
        for group in ("whisper","tiny","ffmpeg"):
            path = self.fixture(group)
            dest = self.packs.path/group
            dest.mkdir(parents=True)
            components.expand(group, [path], dest)
        self.packs.apply()
        report = self.packs.verify()
        self.assertTrue(report["local"])
        self.assertEqual(report["components"]["whisper"]["status"], "legacy")
        components.probe.assert_not_called()
        self.packs.ensure("whisper","ffmpeg","tiny")
        (self.packs.path/"whisper/whisper.dll").write_bytes(b"changed")
        self.assertFalse(self.packs.inspect()["local"])
        with self.assertRaises(core.Problem):
            self.packs.ensure("whisper")

    def test_version_mismatch_and_nested_library_protection(self):
        self.synthetic_runtime()
        self.fixture("ffmpeg")
        self.packs.install(["ffmpeg"], self.record, mode="offline")
        root = self.packs.path/"ffmpeg"
        receipt = core.read(root/components.RECEIPT)
        core.save(root/components.RECEIPT, {**receipt, "package":"old"})
        self.assertEqual(self.packs.inspect()["diagnostics"]["ffmpeg"]["status"], "incompatible")
        original = root/"sample"/"items"/"recording"
        core.save(original, b"keep")
        with self.assertRaisesRegex(core.Problem, "资料库"):
            self.packs.install(["ffmpeg"], self.record, repair=True, mode="offline")
        self.assertEqual(original.read_bytes(), b"keep")

    def test_a_bad_offline_file_requires_explicit_network_mode(self):
        self.synthetic_runtime()
        offline = self.fixture("downloader")
        good = offline.read_bytes()
        offline.write_bytes(b"old")
        with self.assertRaisesRegex(core.Problem, "OFFLINE_HASH"):
            self.packs.install(["downloader"], self.record)
        self.net.assert_not_called()
        with patch.object(components.urllib.request, "build_opener") as mock:
            mock.return_value.open.return_value = BytesIO(b"bad")
            with self.assertRaisesRegex(core.Problem, "NET_HASH"):
                self.packs.install(["downloader"], self.record, mode="online")
            mock.return_value.open.return_value = BytesIO(good)
            self.assertTrue(self.packs.install(["downloader"], self.record, mode="online")["ready"]["downloader"])
        self.assertEqual(offline.read_bytes(), b"old")

    def test_deep_check_engine_failure_keeps_models(self):
        probe = self.synthetic_runtime()
        for name in ("ffmpeg","whisper","tiny"):
            self.fixture(name)
        self.packs.install(["ffmpeg","tiny"], self.record, mode="offline")
        def fail(group, *args):
            if group == "whisper":
                raise core.Problem("failed")
        probe.side_effect = fail
        report = self.packs.verify()
        self.assertFalse(report["local"])
        self.assertEqual(report["components"]["whisper"]["code"],"RUNTIME")
        self.assertEqual(report["components"]["tiny"]["status"],"ready")
        probe.side_effect = None
        self.assertTrue(self.packs.verify()["local"])
