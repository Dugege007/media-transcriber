"""All install attempts use synthetic content, injected registration and temporary paths."""
from argparse import Namespace
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import Mock, patch

from support import Sandbox
import maintenance as wizard
from video_learning.core import Problem, fingerprint, lock, read, save
from video_learning.desk import maintenance as m
from video_learning.desk.catalog import Catalog


class Maintenance(Sandbox):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.object(Path, "home", return_value=self.root))
        self.enterContext(patch.dict(m.os.environ, {"VIDEO_LEARNING_HOME": ""}))
        self.reg = {}
        self.enterContext(patch.object(m, "registry", return_value=self.reg))
        self.package = self.root / "运行包"
        self.dest = self.root / "自选 安装目录"
        self.state = self.root / "组件 设置"
        files = ["app/studio.py", "app/maintenance.py", m.MANAGER, "runtime/pythonw.exe"]
        for name in files:
            save(self.package/name, b"not executable")
        save(self.package/"SHA256.json", {k:fingerprint(self.package/k) for k in files})

    def install(self):
        def register(root, row):
            self.reg.update(InstallLocation=str(root), ReceiptDigest=fingerprint(root/m.RECEIPT),
                            DisplayVersion=row["version"])
        return m.install(self.package, self.dest, self.state, self.library, register)

    def test_fresh_install_and_read_only_plan(self):
        self.install()
        before = list(self.root.rglob("*"))
        plan = m.preview(self.dest)
        self.assertEqual(list(self.root.rglob("*")), before)
        self.assertEqual(plan["defaults"], ["app", "tools", "models", "cache", "settings", "integrations"])
        self.assertEqual([a["path"] for a in plan["actions"]], [str(self.dest)])
        args = Namespace(home=None, state=None, action="config")
        m.apply_installation(args, self.dest)
        self.assertEqual((args.home, args.state), (self.library, self.state))
        m.os.environ["VIDEO_LEARNING_HOME"] = str(self.root/"override")
        args = Namespace(home=None, state=None, action="config")
        m.apply_installation(args, self.dest)
        self.assertIsNone(args.home)
        self.assertEqual(m.jobs.home(), self.root/"override")

    def test_repair_rollback_and_untrusted_receipt(self):
        self.install()
        def abort(*_):
            raise PermissionError("simulated registration failure")
        old = (self.dest / m.RECEIPT).read_bytes()
        with self.assertRaises(PermissionError):
            m.install(self.package, self.dest, self.state, self.library, abort)
        self.assertEqual(old, (self.dest / m.RECEIPT).read_bytes())
        item = read(self.dest/m.RECEIPT)
        item["state"] = str(self.package)
        save(self.dest/m.RECEIPT, item)
        with self.assertRaisesRegex(Problem, "收据"):
            m.preview(self.dest)

    def test_extension_is_optional_but_unlisted_or_partial_trees_are_refused(self):
        manifest = self.package/"SHA256.json"
        files = read(manifest)
        for name in sorted(m.CHROME):
            save(self.package/name,b"fixture")
            files[name] = fingerprint(self.package/name)
        save(manifest,files)
        m.verify_app(self.package)
        save(manifest,{k:v for k,v in files.items() if k != "chrome/open.js"})
        with self.assertRaisesRegex(Problem,"扩展"):
            m.verify_app(self.package)
        extra = "chrome/unlisted.js"
        save(self.package/extra,b"untracked")
        save(manifest,{**files,extra:fingerprint(self.package/extra)})
        with self.assertRaisesRegex(Problem,"扩展"):
            m.verify_app(self.package)

    def test_upgrade_only_accepts_complete_old_extension_with_its_original_receipt(self):
        manifest = self.package/"SHA256.json"
        files = read(manifest)
        for name in m.CHROME_060:
            save(self.package/name, b"old chrome fixture")
            files[name] = fingerprint(self.package/name)
        save(manifest, files)
        with patch.object(m, "VERSION", "0.6.0"), patch.object(m, "CHROME", m.CHROME_060):
            self.install()
        before = read(self.dest/m.RECEIPT)
        m.verify_app(self.dest, before)
        with self.assertRaisesRegex(Problem, "扩展"):
            m.verify_app(self.package)
        with self.assertRaisesRegex(Problem, "扩展"):
            m.verify_app(self.dest, dict(before, version="0.5.1"))
        with self.assertRaisesRegex(Problem, "清单已变化"):
            m.verify_app(self.dest, dict(before, manifest="0"*64))
        save(self.library/"keep.wav", b"original")
        for name in m.CHROME:
            save(self.package/name, b"current chrome fixture")
            files[name] = fingerprint(self.package/name)
        save(manifest, files)
        self.install()
        after = read(self.dest/m.RECEIPT)
        self.assertEqual(after["version"], m.VERSION)
        self.assertEqual((self.library/"keep.wav").read_bytes(), b"original")
        self.assertEqual((self.dest/"chrome/podcast.mjs").read_bytes(), b"current chrome fixture")
        m.verify_app(self.dest, after)

    def test_retains_unknown_contents_and_shared_settings(self):
        self.install()
        save(self.state/"preferences.json", {"tutorial": "local"})
        save(self.state/"installations"/"other.json", {"id": "other"})
        save(self.dest/"未知记录.txt", b"private")
        plan = m.preview(self.dest)
        self.assertFalse(plan["actions"])
        self.assertTrue(any("共享" in s for s in plan["keep"]))
        with self.assertRaises(Problem):
            self.install()
        self.assertEqual((self.dest/"未知记录.txt").read_bytes(), b"private")

    def test_refuses_overlap_and_busy_library(self):
        with self.assertRaisesRegex(Problem,"重叠"):
            m.install(self.package, self.dest, self.state, self.state/"items", lambda *_: None)
        with lock(m.storage_dir(self.library)/"worker"):
            with self.assertRaisesRegex(Problem, "独占"):
                self.install()
        self.assertFalse(self.dest.exists())

    def test_library_not_default_and_other_files_block_cleanup(self):
        self.install()
        Catalog(self.library).make_series("样例")
        plan = m.preview(self.dest)
        self.assertNotIn("library", plan["defaults"])
        self.assertIn("library", [a["group"] for a in plan["actions"]])
        save(self.library/"用户原件.wav", b"user")
        self.assertNotIn("library", [a["group"] for a in m.preview(self.dest)["actions"]])

    def test_legacy_library_and_connections(self):
        Catalog(self.library).make_series("保留")
        self.install()
        owner = read(self.dest/m.RECEIPT)["id"]
        skill = self.root / ".agents" / "skills" / "media-transcriber"
        save(skill/"SKILL.md", b"skill")
        save(skill/".media-transcriber-skill.json", dict(owner=owner, sha256=fingerprint(skill/"SKILL.md")))
        profile = "a"*32
        save(self.state/"connections"/(profile+".json"),
             dict(owner=owner,id=profile,appRoot=str(self.dest),active=False))
        plan = m.preview(self.dest)
        self.assertEqual([a["group"] for a in plan["actions"]].count("integrations"), 2)
        self.assertNotIn("library", [a["group"] for a in plan["actions"]])
        save(skill/"SKILL.md", b"personal")
        self.assertEqual([a["group"] for a in m.preview(self.dest)["actions"]].count("integrations"), 1)

    def test_decline_recycling_does_not_fall_back_or_unregister(self):
        self.install()
        Catalog(self.library).make_series("不删除")
        snapshot = wizard.run(dict(op="preview", root=str(self.dest)))
        actions = {a["group"]:a for a in snapshot["actions"]}
        registry = Mock()
        with patch.dict("sys.modules", {"winreg": registry}), patch.object(wizard, "recycle", return_value=False) as move:
            command = dict(key=snapshot["key"], selected=[actions["library"]["key"], actions["app"]["key"]])
            with self.assertRaisesRegex(Problem, "确认"):
                wizard.remove(self.dest, command)
            move.assert_not_called()
            result = wizard.remove(self.dest, dict(**command, confirmation=self.library.name))
            self.assertIn("停止", result["message"])
            move.assert_called_once_with(actions["library"])
            registry.DeleteKey.assert_not_called()
            self.assertTrue((self.dest/m.RECEIPT).exists())
            self.assertTrue(Catalog(self.library).load()["series"])

    def test_replaced_directory_and_stale_selection_are_not_accepted(self):
        self.install()
        Catalog(self.library).make_series("第一份")
        plan = wizard.run(dict(op="preview", root=str(self.dest)))
        self.library.rename(self.root/"原资料")
        Catalog(self.library).make_series("新目录")
        self.assertNotIn("library", [a["group"] for a in m.preview(self.dest)["actions"]])
        with patch.dict("sys.modules", {"winreg": Mock()}), patch.object(wizard, "recycle") as move:
            with self.assertRaisesRegex(Problem, "发生变化"):
                wizard.remove(self.dest, dict(key=plan["key"], selected=[a["key"] for a in plan["actions"]]))
            move.assert_not_called()

    def test_corrupt_metadata_preserves_files_without_blocking_program(self):
        self.install()
        owner = read(self.dest/m.RECEIPT)["id"]
        bad = ["installations/"+owner+".json", "preferences.json", "updates.json", "sessions/"+"a"*20+".json"]
        for name in bad:
            save(self.state/name, b"{broken")
        save(self.state/"sessions"/("b"*20+".json"), dict(port=45000,token="1"*64))
        plan = m.preview(self.dest)
        self.assertEqual([a["group"] for a in plan["actions"]], ["app", "cache"])
        for name in bad:
            self.assertIn(str(self.state/name), "\n".join(plan["keep"]))
            self.assertEqual((self.state/name).read_bytes(), b"{broken")

    def test_repair_replaces_truncated_file_without_discarding_old_copy(self):
        self.install()
        save(self.dest/"app/studio.py", b"")
        self.assertNotIn("app", [a["group"] for a in m.preview(self.dest)["actions"]])
        backup = Path(self.install()["backup"])
        self.assertEqual((backup/"app/studio.py").read_bytes(), b"")
        self.assertEqual((self.dest/"app/studio.py").read_bytes(), b"not executable")
        save(self.dest/"SHA256.json", {})
        with self.assertRaisesRegex(Problem, "清单"):
            self.install()

    def test_active_connection_cannot_be_left_behind(self):
        self.install()
        profile = "c"*32
        save(self.state/"connections"/(profile+".json"),
             dict(id=profile, owner=read(self.dest/m.RECEIPT)["id"], appRoot=str(self.dest), active=True))
        plan = wizard.run(dict(op="preview", root=str(self.dest)))
        with patch.dict("sys.modules", {"winreg": Mock()}), patch.object(wizard, "recycle") as move:
            with self.assertRaisesRegex(Problem, "MCP"):
                wizard.remove(self.dest, dict(key=plan["key"], selected=[
                    a["key"] for a in plan["actions"] if a["group"]=="app"]))
            move.assert_not_called()

    def test_registration_failure_leaves_no_new_entry_and_can_retry(self):
        # An in-memory registry and plain byte fixtures only. No Windows registration or link API.
        registry = Mock(KEY_READ=1, KEY_SET_VALUE=2, REG_SZ=1)
        records = {}
        reject = set()
        def open_key(hive, key, *args):
            if key not in records:
                raise FileNotFoundError()
            return nullcontext(records[key])
        def lookup(key, name):
            if name not in key:
                raise FileNotFoundError()
            return key[name]
        def update(key, name, _, kind, value):
            if name in reject:
                raise PermissionError("simulated registry write")
            key[name] = value, kind
        registry.OpenKey.side_effect = open_key
        registry.CreateKey.side_effect = lambda hive, key: nullcontext(records.setdefault(key, {}))
        registry.QueryValueEx.side_effect = lookup
        registry.SetValueEx.side_effect = update
        registry.QueryInfoKey.side_effect = lambda key: (0, len(key), 0)
        registry.DeleteValue.side_effect = lambda key, name: key.pop(name)
        registry.DeleteKey.side_effect = lambda hive, key: records.pop(key)
        desktop = self.root/"mock desktop"
        desktop.mkdir()
        links = Mock()
        links.create.side_effect = lambda root, folder: save(folder/"音视频转写助手.lnk", b"mock")
        def commit(root, row):
            wizard.register(root, row, [desktop])
        with patch.dict("sys.modules", {"winreg":registry, "shortcut":links}):
            for name in ("DisplayName", "InstallLocation", "ReceiptDigest"):
                reject.clear()
                reject.add(name)
                with self.assertRaises(PermissionError):
                    m.install(self.package, self.dest, self.state, self.library, commit)
                self.assertFalse(records)
                self.assertFalse(self.dest.exists())
                self.assertFalse(list(desktop.iterdir()))
            reject.clear()
            m.install(self.package, self.dest, self.state, self.library, commit)
            self.assertEqual(records[m.REGISTRY]["ReceiptDigest"][0], fingerprint(self.dest/m.RECEIPT))
            self.assertEqual((desktop/"音视频转写助手.lnk").read_bytes(), b"mock")

    def activation_fault(self, codes):
        rename = Path.rename
        def inject(source, target):
            if source.name.startswith(".mt-stage-") and target == self.dest and codes:
                error = PermissionError("simulated stage in use")
                error.winerror = codes.pop(0)
                raise error
            return rename(source, target)
        return patch.object(Path, "rename", inject)

    def test_staged_rename_retries_short_windows_denials_during_install_and_upgrade(self):
        for code in (5, 32):
            with self.activation_fault([code]), patch.object(m, "sleep") as delay:
                self.install()
                delay.assert_called_once_with(.05)
                m.verify_app(self.dest, m.receipt(self.dest))

    def test_staged_rename_gives_up_and_rolls_back_without_replacing_user_files(self):
        self.install()
        old = m.receipt(self.dest)
        save(self.library/"old.wav", b"old")
        for code, pauses in ((5, 4), (3, 0)):
            with self.activation_fault([code]*10), patch.object(m, "sleep") as delay:
                with self.assertRaises(PermissionError):
                    self.install()
                self.assertEqual(delay.call_count, pauses)
            self.assertEqual(m.receipt(self.dest), old)
            m.verify_app(self.dest, old)
            self.assertEqual((self.library/"old.wav").read_bytes(), b"old")

    def test_changed_stage_is_not_published_after_a_denial(self):
        self.install()
        old = m.receipt(self.dest)
        def alter(_):
            stage, = self.root.glob(".mt-stage-*")
            save(stage/"app/studio.py", b"changed")
        with self.activation_fault([5]), patch.object(m, "sleep", side_effect=alter):
            with self.assertRaisesRegex(Problem, "已修改"):
                self.install()
        self.assertEqual(m.receipt(self.dest), old)
        m.verify_app(self.dest, old)

    def test_missing_stage_still_restores_previous_installation(self):
        self.install()
        old = m.receipt(self.dest)
        def remove_from_staging(_):
            stage, = self.root.glob(".mt-stage-*")
            stage.rename(self.root/"interrupted")
        with self.activation_fault([5]), patch.object(m, "sleep", side_effect=remove_from_staging):
            with self.assertRaises((FileNotFoundError, Problem)):
                self.install()
        self.assertEqual(m.receipt(self.dest), old)
        m.verify_app(self.dest, old)

    def test_no_retry_into_a_newly_occupied_target(self):
        def competing(_):
            save(self.dest/"other.txt", b"keep")
        with self.activation_fault([5]), patch.object(m, "sleep", side_effect=competing):
            with self.assertRaisesRegex(Problem, "目录"):
                self.install()
        self.assertEqual((self.dest/"other.txt").read_bytes(), b"keep")
        self.assertFalse(self.reg)

    def test_retry_rejects_a_rewritten_receipt(self):
        self.install()
        old = m.receipt(self.dest)
        def alter(_):
            stage, = self.root.glob(".mt-stage-*")
            save(stage/m.RECEIPT, {"version": "other"})
        with self.activation_fault([5]), patch.object(m, "sleep", side_effect=alter):
            with self.assertRaisesRegex(Problem, "收据已变化"):
                self.install()
        self.assertEqual(m.receipt(self.dest), old)
        m.verify_app(self.dest, old)

    def test_rollback_does_not_activate_a_replaced_backup(self):
        self.install()
        old = m.receipt(self.dest)
        saved = self.root/"old-app"
        def swap(_):
            backup, = self.root.glob(".mt-before-*")
            backup.rename(saved)
            save(backup/"unknown.txt", b"other")
            stage, = self.root.glob(".mt-stage-*")
            save(stage/"app/studio.py", b"changed")
        with self.activation_fault([5]), patch.object(m, "sleep", side_effect=swap):
            with self.assertRaisesRegex(Problem, "备份目录已变化"):
                self.install()
        self.assertFalse(self.dest.exists())
        m.verify_app(saved, old)
