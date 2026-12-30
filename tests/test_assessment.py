"""Independent scores, local review, and recorded evidence on real temporary tracks."""
import json
from unittest.mock import patch

from test_studio_desk import DeskFixture, core, providers, tracks
from video_learning.desk import assessment, reconcile


class Assessment(DeskFixture):
    def combined(self, models, rows):
        configs = [dict(name="私人配置"+str(i), model=model) for i, model in enumerate(models)]
        cuts = [[i*5, (i+1)*5] for i in range(len(rows))]
        tid = reconcile.draft(self.dir, cuts, configs, list(zip(*rows)), None)["track"]
        self.app.catalog.attach(self.uid, tid)
        return tid, self.app.catalog.load()["rev"]

    def test_vote_excludes_duplicate_models_and_absent_evidence(self):
        tid, rev = self.combined(["alpha", "Alpha", "beta"],
                                 [["早上好", "早上好", "晚上好"], ["甲", "乙", "甲"], ["", "", ""]])
        report = assessment.report(self.library, self.uid)
        self.assertEqual(report["summary"]["independent"], 2)
        self.assertEqual(report["summary"]["eligible"], 0)
        self.assertEqual(report["lanes"][2]["comparisons"], 1)
        self.assertEqual(report["lanes"][2]["agreement"], 0)
        self.assertEqual(report["lanes"][0]["coverage"], 66.67)
        self.assertIsNone(report["lanes"][0]["numberAgreement"])
        self.assertIsNone(report["lanes"][0]["cer"])
        self.assertNotIn("私人配置", str(report))
        self.assertIn("同模型内部冲突", report["rows"][1]["risks"])
        with self.assertRaisesRegex(core.Problem, "尚无"):
            self.app.review.auto(self.uid, tid, rev)
        self.assertEqual(self.app.catalog.load()["rev"], rev)
        self.assertEqual(len(tracks.versions(self.dir)), 1)

    def test_one_model_cannot_self_confirm(self):
        self.combined(["same", "same"], [["完整文本", "完整文本"]])
        result = assessment.report(self.library, self.uid)
        self.assertEqual(result["summary"]["eligible"], 0)
        for lane in result["lanes"]:
            self.assertIsNone(lane["score"])
            self.assertIsNone(lane["agreement"])

    def test_rpc_review_checks_each_line_and_keeps_disputed_negation_pending(self):
        tid, rev = self.combined(["a", "b", "c"], [
            ["今天开放", "今天开放", "今天不开放"], ["同意", "同意", "同意"]])
        args = dict(uid=self.uid, tid=tid)
        preview = self.app.rpc("assessment", args)
        self.assertEqual(preview["summary"]["eligible"], 1)
        self.assertIn("可能存在否定含义分歧", preview["rows"][0]["risks"])
        result = self.app.rpc("autoCorrect", dict(**args, rev=rev))
        self.assertEqual(result["remaining"], 1)
        saved = self.app.rpc("assessmentExport", dict(uid=self.uid, tid=result["track"], fmt="json"))
        rows = json.loads(saved["content"])["rows"]
        self.assertFalse(rows[0]["locked"])
        self.assertTrue(rows[1]["locked"])
        self.assertEqual(rows[1]["history"][0]["before"], rows[1]["current"])
        with self.assertRaises(core.Problem):
            self.app.rpc("autoCorrect", dict(**args, rev=rev))

    def test_reference_is_exactly_aligned_optional_and_not_a_vote(self):
        tid, _ = self.combined(["a", "b"], [["天气", "天"], ["5月", "6月"]])
        reference = tracks.register(self.dir, [{"start":0, "end":5, "text":"天气"},
                                               {"start":5, "end":10, "text":"5月"}], "subtitle")["track"]
        a, b = assessment.report(self.library, self.uid, tid, reference)["lanes"]
        self.assertEqual((a["errors"], a["cer"]), (0, 0))
        self.assertEqual((b["errors"], b["cer"]), (2, 50))
        self.assertEqual(a["numberAgreement"], 0)
        self.assertEqual(a["numberComparisons"], 1)
        self.assertEqual(a["score"], 40)
        self.assertEqual(b["score"], 40)
        self.assertEqual(assessment._distance("明天有雨", "雨"), 3)
        self.assertEqual(assessment._distance("", "天气"), 2)
        other = self.track()
        for ref in [tid, other]:
            with self.assertRaises(core.Problem):
                assessment.report(self.library, self.uid, tid, ref)
        with self.assertRaisesRegex(core.Problem, "多路"):
            assessment.report(self.library, self.uid, other)

    def test_auto_preserves_locks_records_changes_and_exposes_only_current_branch(self):
        tid, rev = self.combined(["甲", "乙", "丙"], [
            ["原话", "原话", "原话"],
            ["今天天气很号", "今天天气很好", "今天天气很好。"],
            ["共同读法"]*3, ["3人", "3人", "4人"], ["第五号", "第五号", "第六号"], ["", "原话", "原话"]])
        self.app.catalog.correct(self.uid, tid, rev, 1, "原话", "已回听修订", "", "人工记录")
        row = self.app.detail(self.uid)
        report = assessment.report(self.library, self.uid)
        self.assertEqual(report["summary"]["eligible"], 2)
        self.assertEqual(report["summary"]["proposedChanges"], 1)
        self.assertEqual(report["summary"]["riskCounts"]["数字不一致"], 2)
        self.assertEqual(report["rows"][0]["history"][0]["reason"], "人工记录")
        with self.assertRaises(core.Problem):
            self.app.review.auto(self.uid, tid, row["rev"])
        for wrong in (None, rev, True):
            with self.assertRaises(core.Problem):
                self.app.review.auto(self.uid, row["track"], wrong)
        with patch.object(providers, "review", side_effect=AssertionError):
            result = self.app.review.auto(self.uid, row["track"], row["rev"])
        self.assertEqual(result["remaining"], 3)
        final = assessment.report(self.library, self.uid)
        self.assertEqual(final["track"], result["track"])
        self.assertEqual(final["summary"]["reviewed"], 3)
        self.assertEqual(final["summary"]["changed"], 2)
        self.assertEqual(final["rows"][0]["current"], "已回听修订")
        self.assertEqual(final["rows"][1]["original"], "今天天气很号")
        self.assertEqual(final["rows"][1]["current"], "今天天气很好")
        self.assertEqual(final["rows"][1]["history"][0]["source"], "consensus")
        self.assertTrue(all(not x["locked"] for x in final["rows"][3:]))
        self.assertEqual(assessment.report(self.library, self.uid, tid)["summary"]["changed"], 0)
        self.assertEqual(len(tracks.versions(self.dir)), 3)
        md = assessment.export(self.library, self.uid)["content"]
        self.assertIn("今天天气很号 → 今天天气很好", md)
        self.assertIn("人工记录", md)
        self.assertEqual(json.loads(assessment.export(self.library, self.uid, fmt="json")["content"]), final)

    def test_proposal_is_not_displaced_and_reference_markup_is_escaped(self):
        text = "![图](https://example.test) <img>"
        tid, rev = self.combined(["a", "b"], [[text, text]])
        md = assessment.export(self.library, self.uid)["content"]
        self.assertNotIn("![图](", md)
        self.assertNotIn("<img>", md)
        data = dict(id=tid, rows=[dict(line=1, text=text, reason="保留", uncertain=False)])
        reply = self.app.review.receive(self.uid, tid, json.dumps(data))
        with self.assertRaisesRegex(core.Problem, "已有审校建议"):
            self.app.review.auto(self.uid, tid, rev)
        self.app.review.apply(self.uid, tid, rev, reply["hash"])
        self.assertEqual(assessment.report(self.library, self.uid)["summary"]["remaining"], 0)
        with self.assertRaises(core.Problem):
            assessment.export(self.library, self.uid, fmt="xml")
