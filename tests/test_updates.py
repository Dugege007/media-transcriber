"""Stable update reminders with no contact to GitHub, user configuration or local packages."""
import json
from unittest.mock import patch

from support import Sandbox, core
from video_learning.desk import updates


class ReleaseNotice(Sandbox):
    def setUp(self):
        super().setUp()
        self.state = self.root / "测试设置"
        self.enterContext(patch.object(updates, "CURRENT", "0.2.9"))
        self.enterContext(patch.object(updates, "ROOT", self.root))
        self.clock = self.enterContext(patch.object(updates.time, "time", return_value=100000))
        self.connection = self.enterContext(patch.object(updates.providers, "_connection"))
        self.client = self.connection.return_value
        self.response = self.client.getresponse.return_value
        self.response.getheader.return_value = None
        self.release()

    def release(self, version="0.2.10", **kwargs):
        suffixes = ["源码.zip", "Windows-x64.zip", "Windows-x64-Setup.exe"]
        data = dict(tag_name="v"+version, draft=False, prerelease=False, body="订正与导出",
                    html_url="https://untrusted.invalid", assets=[
                        dict(name=f"media-transcriber-{version}-{suffix}", size=i+1, state="uploaded",
                             browser_download_url="https://untrusted.invalid/payload") for i,suffix in enumerate(suffixes)])
        self.response.status = 200
        self.response.read.return_value = json.dumps({**data, **kwargs}).encode()
        return data

    def request(self, action="status", **kwargs):
        return updates.handle(self.state, action=action, **kwargs)

    def test_opt_in_manual_override_throttle_and_fixed_destination(self):
        self.assertFalse(self.request()["enabled"])
        self.assertEqual(self.request("auto")["code"], "unchecked")
        self.connection.assert_not_called()
        self.assertFalse(self.state.exists())
        self.request("configure", enabled=True)
        self.connection.assert_not_called()
        notice = self.request("auto")
        self.assertEqual(notice["version"], "0.2.10")
        self.assertTrue(notice["notify"])
        self.assertNotIn("untrusted", str(notice))
        self.assertFalse(self.request("auto")["notify"])
        self.assertEqual(self.connection.call_count, 1)
        self.assertEqual(self.connection.call_args.args[0].geturl(),
                         "https://api.github.com/repos/Dugege007/media-transcriber/releases/latest")
        self.client.request.assert_called_once_with("GET", "/repos/Dugege007/media-transcriber/releases/latest",
                headers={"Accept":"application/vnd.github+json", "User-Agent":"media-transcriber"})
        self.client.close.assert_called_once()
        self.clock.return_value += updates.DAY-1
        self.request("auto")
        self.assertEqual(self.connection.call_count, 1)
        self.clock.return_value += 1
        self.assertTrue(self.request("auto")["notify"])
        self.request("configure", enabled=False)
        self.clock.return_value += updates.DAY
        self.request("auto")
        self.assertEqual(self.connection.call_count, 2)
        self.assertEqual(self.request("check")["code"], "available")
        self.assertFalse(self.request()["enabled"])

    def test_recommend_matching_source_portable_and_installed_assets(self):
        source = self.request("check")
        self.assertEqual(source["asset"], "media-transcriber-0.2.10-源码.zip")
        core.save(self.root / "runtime" / "python.exe", b"")
        portable = self.request()
        self.assertEqual(portable["asset"], "media-transcriber-0.2.10-Windows-x64.zip")
        core.save(self.root / updates.maintenance.RECEIPT, {})
        setup = self.request()
        self.assertEqual(setup["asset"], "media-transcriber-0.2.10-Windows-x64-Setup.exe")
        self.assertEqual([source["size"], portable["size"], setup["size"]], [1,2,3])
        self.assertEqual(self.connection.call_count, 1)
        self.assertNotIn("untrusted", (self.state/"updates.json").read_text(encoding="utf-8"))

    def test_only_consistent_stable_release_with_all_three_assets(self):
        for version, expected in [("0.2.9","current"), ("0.2.8","older"), ("0.2.10","available"),
                                  ("0.2.10-beta.1","invalid"), ("00.2.9","invalid"), ("main","invalid")]:
            self.release(version)
            self.assertEqual(self.request("check")["code"], expected)
        for field in ("prerelease", "draft"):
            self.release(**{field:True})
            self.assertEqual(self.request("check")["code"], "unstable")
        assets = self.release()["assets"]
        for wrong in (assets[:2], assets[1:], [*assets, assets[0]],
                      [*assets[1:], dict(assets[0], state="starter")],
                      [*assets[1:], dict(assets[0], size=0)],
                      [*assets[1:], dict(assets[0], name="media-transcriber-0.2.9-源码.zip")]):
            self.release(assets=wrong)
            self.assertEqual(self.request("check")["code"], "incomplete")

    def test_notices_may_be_deferred_or_skipped_and_rechecked(self):
        self.request("configure", enabled=True)
        self.request("check")
        with self.assertRaises(core.Problem):
            self.request("ignore", version="0.2.11")
        self.request("ignore", version="0.2.10")
        self.clock.return_value += updates.DAY
        self.assertFalse(self.request("auto")["notify"])
        manual = self.request("check")
        self.assertEqual(manual["code"], "available")
        self.assertTrue(manual["ignored"])
        self.clock.return_value += 100
        self.request("later", version="0.2.10")
        self.clock.return_value += updates.DAY - 100
        self.assertFalse(self.request("auto")["notify"])
        self.clock.return_value += updates.DAY
        self.assertTrue(self.request("auto")["notify"])
        self.request("ignore", version="0.2.10")
        self.release("0.2.11")
        self.clock.return_value += updates.DAY
        self.assertTrue(self.request("auto")["notify"])

    def test_bad_response_never_claims_current_and_previous_success_survives(self):
        success = self.request("check")["success"]
        self.clock.return_value += 60
        for code, expected in [(404, "none"), (429, "limited"), (500, "error"), (301, "error")]:
            self.response.status = code
            result = self.request("check")
            self.assertEqual(result["code"], expected)
            self.assertNotIn("version", result)
            self.assertEqual(result["success"], success)
        self.response.status = 403
        self.response.getheader.return_value = "0"
        self.assertEqual(self.request("check")["code"], "limited")
        self.response.status = 200
        for raw in [b"{", b'{"sha":"branch"}', b"\xfc", b" "* (updates.LIMIT+1)]:
            self.response.read.return_value = raw
            self.assertEqual(self.request("check")["code"], "invalid")
        self.connection.side_effect = TimeoutError("private details")
        self.request("configure", enabled=True)
        self.clock.return_value += updates.DAY
        self.assertEqual(self.request("auto")["code"], "offline")
        count = self.connection.call_count
        self.assertNotIn("private details", str(self.request("auto")))
        self.assertEqual(self.connection.call_count, count)

    def test_damaged_preference_fails_closed_and_concurrent_tabs_share_reservation(self):
        core.save(self.state/"updates.json", {"enabled":"false"})
        with self.assertRaises(core.Problem):
            self.request("auto")
        self.connection.assert_not_called()
        core.save(self.state/"updates.json", {"enabled":True})
        def parallel(*args, **kwargs):
            self.assertEqual(self.request("auto")["code"], "checking")
            self.request("configure", enabled=False)
        self.client.request.side_effect = parallel
        result = self.request("auto")
        self.assertFalse(result["notify"])
        self.assertFalse(result["enabled"])
        self.assertEqual(self.connection.call_count, 1)
