"""Isolated recordings, actual catalog writes, no speech models or network."""
from test_studio_desk import DeskFixture, core, service, tracks
from video_learning.desk import recording_notes


class RecordingNotes(DeskFixture):
    def test_extracts_across_recording_and_exports_without_rewriting(self):
        lines = ["嗯", "三月份的日均客流达到 125 人。", "好", "暑期延长开馆时间 ，增加夜场。",
                 "暑期延长开馆时间 ，增加夜场。", "我明白了", "是", "年底复核场馆的能源预算。。", "嗯"]
        rows = [dict(start=i*5, end=i*5+4, text=line) for i, line in enumerate(lines)]
        tid = tracks.register(self.dir, rows, "whisper")["track"]
        self.app.catalog.attach(self.uid, tid)
        messages = []
        result = recording_notes.generate(self.app, self.uid, tid, messages.append)
        self.assertIn("已保存到笔记", result)
        self.assertGreaterEqual(len(messages), 2)
        fresh = service.Workspace(self.library, self.root/"设置", inherit=False, background=False)
        note, = fresh.catalog.detail(self.uid)["notes"]
        self.assertEqual(note["track"], tid)
        self.assertEqual(note["episode"], self.uid)
        body = note["body"]
        for fragment in [tid, "[00:05.000] "+lines[1], "[00:15.000] "+lines[3],
                         "[00:35.000] "+lines[7], "检查 9 行", "3 行待核", "前的空格", "上一行相同",
                         "建议只保留一个「。」", "未改动逐字稿"]:
            self.assertIn(fragment, body)
        self.assertIn(body, service.export(self.library, self.uid, tid, "md"))
        self.assertEqual(tracks.load(self.dir, tid)[1]["rows"], rows)
        self.assertEqual(len(tracks.versions(self.dir)), 1)

    def test_unrecognized_parts_are_not_excerpts_or_proofreading_input(self):
        lines = ["本周核对预算", None, "本周核对预算", None, None, None,
                 "增加夜场。。", "周末开放", "下周复盘"]
        rows = [dict(start=i*4, end=i*4+4, text=line or f"【第 {i+1} 段待核，请回听原音】")
                for i, line in enumerate(lines)]
        tid = tracks.register(self.dir, rows, "本机待核草稿")["track"]
        self.app.catalog.attach(self.uid, tid)
        recording_notes.generate(self.app, self.uid, tid, str)
        note, = self.app.catalog.detail(self.uid)["notes"]
        body = note["body"]
        self.assertIn("4 段未识别", body)
        self.assertIn("已检查 5 行，共 1 行待核", body)
        self.assertIn("[00:24.000] 第 7 行", body)
        self.assertIn("本周核对预算", body)
        self.assertNotIn("上一行相同", body)
        self.assertNotIn("请回听原音", body)
        self.assertEqual(tracks.load(self.dir, tid)[1]["rows"], rows)

    def test_retry_preserves_manual_edit_and_different_tracks(self):
        tid = self.track()
        catalog = self.app.catalog
        recording_notes.generate(self.app, self.uid, tid, str)
        note, = catalog.detail(self.uid)["notes"]
        catalog.note(self.uid, tid, 1, "人工修订", note_id=note["id"], previous=note["updated"])
        before = catalog.load()
        recording_notes.generate(self.app, self.uid, tid, str)
        self.assertEqual(catalog.load(), before)
        other = tracks.register(self.dir, [dict(start=0, end=1, text="重转稿")], "other")["track"]
        catalog.switch(self.uid, other, catalog.load()["rev"])
        recording_notes.generate(self.app, self.uid, other, str)
        notes = catalog.detail(self.uid)["notes"]
        self.assertEqual(len(notes), 2)
        self.assertEqual(next(n["body"] for n in notes if n["track"] == tid), "人工修订")
        self.assertIn("重转稿", next(n["body"] for n in notes if n["track"] == other))

    def test_user_switch_during_processing_invalidates_save(self):
        tid = self.track()
        catalog = self.app.catalog
        other = tracks.register(self.dir, [dict(start=0, end=1, text="另一个版本")], "other")["track"]
        def advance(message):
            if "保存" in message:
                catalog.switch(self.uid, other, catalog.load()["rev"])
        with self.assertRaisesRegex(core.Problem, "底稿已变"):
            recording_notes.generate(self.app, self.uid, tid, advance)
        self.assertEqual(catalog.detail(self.uid)["notes"], [])
        self.assertEqual(catalog.detail(self.uid)["track"], other)

    def test_long_input_checks_all_lines_but_caps_excerpts_and_advice(self):
        rows = [dict(start=i, text=f"计划{i}。。") for i in range(3600)]
        rows[-1]["text"] = "Z"*20000
        body = recording_notes._body(rows, "a"*16)
        self.assertIn("3600 行待核，列出其中 12 行", body)
        self.assertLess(len(body), 3000)
        self.assertIn("断句", recording_notes._suggest("A"*120, None))
        self.assertIn("连续出现", recording_notes._suggest("今天下午今天下午", None))
        self.assertEqual(recording_notes._suggest("0.25 kg / 300 g", None), "")
