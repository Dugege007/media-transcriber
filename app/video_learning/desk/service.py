"""Use cases shared by the local application and terminal. No personal server imports."""
from pathlib import Path
import re
import tempfile

from .. import editions, jobs, media, sounds, sources, speakers, tracks
from ..core import Problem, child, digest, encoded, fingerprint, immutable, lock, read, require, stamp
from .catalog import Catalog, series_of
from .components import Components
from .online import Online
from . import assessment, grouping, learn_backup, learn_hints, learn_terms, learning
from . import partial, reconcile, resume, review, timing, updates
from .tasks import Tasks


def validate(params):
    speakers.options(params)
    require(params.get("lang","auto") in ("zh","en","ja","auto","ko","es","fr","de"), "请选择可用语言")
    require(params.get("mode","local") in ("local","only","align"), "处理方式无效")


def canonical_link(value):
    require(isinstance(value, str) and len(value) <= 2048 and
            (value.startswith("https://") or re.fullmatch(sources.BV, value)),
            "请输入完整的公开视频链接或 BV 号")
    item, local = sources.identify(value)
    require(local is None and "/cheese/" not in item["url"], "课程请在本人有权使用时通过完整成片导入")
    return item["url"]


def export(home, uid, tid, fmt):
    cat = Catalog(home)
    folder = jobs.directory(home,uid)
    _, meta = jobs.source_media(folder, recheck=False)
    db = cat.load()
    title = db["episodes"].get(uid, {}).get("title") or meta["title"]
    body = [f"# {title}", ""]
    if tid:
        _, track = tracks.load(folder,tid)
        rows = tracks.select(track)
        if fmt == "srt":
            def clock(t):
                ms = round(t*1000)
                return f"{ms//3600000:02}:{ms//60000%60:02}:{ms//1000%60:02},{ms%1000:03}"
            blocks = []
            for r in rows:
                who = r.get("speaker_label", "")
                blocks.append(f"{r['line']}\n{clock(r['start'])} --> {clock(r['end'])}\n{who} {r['text']}\n")
            return "\n".join(blocks)
        body += [f"文字版本 `{tid}`", ""]
        if track["engine"].startswith("openai-approx") or track.get("online"):
            body += ["在线转写仅提供片段时间，引用前请回听。", ""]
        if track.get("online", {}).get("matrix"):
            status = reconcile.inspect(folder, track)
            body += ["全文订正稿" if status["complete"] else
                     f"审校中 · 尚有 {len(rows)-len(status['reviewed'])} 段待核", ""]
        for r in rows:
            body.append(f"**[{stamp(r['start'])}]** {r.get('speaker_label','')}　{r['text']}\n")
    require(fmt == "md", "请选择可用导出格式")
    notes = sorted((n for n in db["notes"].values() if n["episode"]==uid), key=lambda n:n["at"])
    if notes:
        body += ["## 学习笔记", ""]
        for n in notes:
            body += [f"**[{stamp(n['at'])}]** {n['body']}", ""]
    return "\n".join(body)


def choose_model(components, name=None):
    model = components.models().get(name or components.model)
    require(model, "本期已保留。请先在设置中配置本地转写模型")
    return Path(model)


class Workspace:
    def __init__(self, home, state, *, inherit=True, background=True):
        self.home = home.resolve()
        self.catalog = Catalog(self.home)
        self.components = Components(state, inherit=inherit)
        self.online = Online(self.components,self.catalog)
        self.review = review.Review(self)
        self.tasks = Tasks(self.catalog.base) if background else None

    def settings(self):
        cloud = self.online.settings()
        return {**self.components.inspect(), "api": any(x["provider"] != "review" for x in cloud["profiles"]),
                "home": str(self.home), "cloud": cloud, "soundKinds": sounds.KINDS}

    def prepare(self, source, options, progress, *, expected_hash=None):
        with lock(self.components.path):
            return self._prepare(source,options,progress,expected_hash=expected_hash)

    def _prepare(self, source, options, progress, *, expected_hash=None, tab_hash=None):
        validate(options)
        self.components.ensure("ffmpeg")
        if not isinstance(source,Path):
            self.components.ensure("downloader")
        sid = series_of(self.catalog.load(), options.get("series",""))
        progress("正在核验原件")
        with timing.stage(progress,"prepare"):
            item = jobs.prepare(self.home, source, audio_index=options.get("audio_index",0),
                                expected_hash=expected_hash)
        uid = item["id"]
        if tab_hash:
            folder = jobs.directory(self.home,uid)
            with lock(folder):
                immutable(child(folder, "tab-" + tab_hash + ".json"), {
                    "webm":tab_hash, "ogg":expected_hash, "scope":"fragment", "codec":"opus"})
        self.catalog.attach(uid, series=sid)
        progress("已保存待核录音" if tab_hash else "已保存原件", uid)
        if item["tracks"]:
            return "已有文字版本，保留现有校订。可在详情选择分人或重新转写"
        if not item["languages"]:
            return "已保存无声视频"
        return self._process(uid,options,progress,tab_recording=tab_hash is not None)

    def process(self, uid, options, progress):
        with lock(self.components.path):
            return self._process(uid,options,progress)

    def _process(self, uid, options, progress, *, tab_recording=False):
        validate(options)
        self.components.ensure("ffmpeg")
        if options.get("speakers") is not None or options.get("speakerRange") is not None:
            self.components.ensure("speakers")
        folder = jobs.directory(self.home,uid)
        before = self.catalog.detail(uid)
        tid = before["track"]
        if tid and not self.catalog.load()["episodes"].get(uid, {}).get("track"):
            self.catalog.attach(uid,tid)
        mode = options.get("mode","local")
        notice = ""
        with lock(folder):
            info = jobs.status(folder)
            require(info["languages"], "未找到声音轨道")
            if mode == "local":
                model_name = options.get("model") or self.components.model
                require(isinstance(model_name,str) and model_name, "本期已保留。请先在设置中配置本地转写模型")
                local = dict(provider="local", model=model_name, name="本机 Whisper "+model_name)
                meter = timing.measure(progress, local, info["duration"], 1)
            if not (folder/"audio.json").is_file():
                with timing.stage(progress,"audio"):
                    src, meta = jobs.source_media(folder)
                    sound = media.extract_audio(src, meta, child(folder, "audio.wav"))
                    immutable(child(folder,"audio.json"), dict(sound,media=meta["sha256"]))
            try:
                seg = grouping.detect(folder,options,progress)
            except speakers.UnusableTurns as exc:
                seg,notice = None,str(exc)
            if seg:
                notice = grouping.describe(seg)
                if hasattr(progress,"remember"):
                    progress.remember(groupingResult={k:seg[k] for k in
                        ("diarization","count","decision","autoCount","reused","autoReused","notice") if k in seg})
                if seg["count_mismatch"]:
                    seg = None
            if mode == "only":
                message = "已保存 Ogg 片段和音轨" if tab_recording else "已保存原件和音轨"
                return message+(" · "+notice if notice else "")
            if mode == "align":
                if not seg and notice:
                    return notice+"。原稿和原分段已保留"
                require(tid and seg, "请先选择逐字稿和分人方式")
                _, base = tracks.load(folder, tid)
                require(not base.get("labels") or seg["diarization"] == base.get("diarization"),
                        "当前稿件已有姓名。换分段时请先选择未标注的版本")
                source_tid = tid
            else:
                plan = tracks.conversation_plan(seg, info["duration"])
                with meter as advance:
                    model = choose_model(self.components, model_name)
                    self.components.ensure("whisper",model_name)
                    transcript = tracks.transcribe(folder,options.get("lang","auto"),model,
                                                   diarization=plan, meter=advance, allow_draft=True,
                                                   **learning.inputs(None if options.get("origin") else self.catalog,folder))
                source_tid = transcript["track"]
            pending = 0
            if seg:
                with timing.stage(progress,"align"):
                    result = speakers.annotate(folder,source_tid,seg["diarization"])
                source_tid, pending = result["track"], result.get("pending",0)
        # On retranscription protect the selected version. Only explicit alignment advances it.
        with timing.stage(progress,"save"):
            selected = (self.catalog.attach(uid,source_tid,replace=tid) if mode=="align" else
                        learning.attach(self.catalog,uid,source_tid,transcript,progress))
        if mode == "local" and transcript.get("pending_parts"):
            return partial.delivered(progress,source_tid,len(transcript["pending_parts"]),selected["selected"])
        if selected["selected"] != source_tid:
            return "新稿已另存。原版仍在使用，可从版本列表切换"+(" · "+notice if notice else "")
        if seg:
            d = self.catalog.detail(uid)
            prefix = notice
            if d["series"] and not d["labels"] and not seg["suspect"]:
                progress("比对同系列已确认样本")
                with timing.stage(progress,"match"):
                    matched = self.catalog.match(uid,source_tid,d["rev"])
                n = sum(r["status"]=="auto" for r in matched["matches"].values())
                prefix += f" · 匹配 {n} 人"
            return prefix+f" · {pending} 行归属待核"
        return "本地转写完成"+(" · "+notice if notice else "")

    def submit_tab(self, source, options, cleanup=None):
        """Explicit file import only. No browser connection or automatic transcription."""
        validate(options)
        require(options.get("mode") in ("local","only") and options.get("audio_index",0) == 0,
                "请选择保存录音或本机转写")
        series_of(self.catalog.load(),options.get("series",""))
        require(isinstance(source,Path) and source.suffix.lower() == ".webm"
                and source.is_file() and not source.is_symlink()
                and 0 < source.stat().st_size <= media.TAB_LIMIT, "请核对标签录音文件")
        original = fingerprint(source)

        def convert(update):
            with lock(self.components.path), tempfile.TemporaryDirectory(dir=self.catalog.base) as work:
                self.components.ensure("ffmpeg")
                update("正在核对标签录音并无损重封装")
                dest = child(Path(work), "标签录音-待核片段-" + original[:12] + ".ogg")
                media.remux_tab(source,dest)
                require(fingerprint(source) == original, "导入期间录音已变化，请重新选择")
                return self._prepare(dest,options,update,expected_hash=fingerprint(dest),tab_hash=original)

        return self.tasks.submit("标签录音 · 待核片段",convert,cleanup=cleanup,
                                 request=digest(encoded(["tab",original,options])),live_only=True)

    def submit_source(self, source, options, cleanup=None):
        validate(options)
        series_of(self.catalog.load(),options.get("series",""))
        if isinstance(source, Path):
            title = source.name
        else:
            source = title = canonical_link(source)
        request = options.get("requestId")
        if request is not None:
            require(isinstance(request,str) and 0 < len(request) <= 120, "请求编号格式不符")
            request = digest(encoded([title,options]))
        return self.tasks.submit(title,lambda update:self.prepare(source,options,update),cleanup=cleanup,
                                 request=request,origin=options.get("origin"))

    def links(self, urls, options):
        require(isinstance(urls, list) and 1 <= len(urls) <= 100, "请每次输入 1 到 100 条链接")
        canonical = {}
        for n, value in enumerate(urls, 1):
            try:
                canonical[canonical_link(value)] = None
            except ValueError as exc:
                reason = str(exc) if isinstance(exc, Problem) else "请核对链接格式"
                raise Problem(f"第 {n} 条链接无效，整批尚未提交。{reason}") from None
        tasks = [self.submit_source(url, options)["task"] for url in canonical]
        return {"tasks": tasks, "duplicates": len(urls) - len(tasks)}

    def local(self, uid, options):
        validate(options)
        detail = self.catalog.detail(uid)
        if options.get("mode") == "align":
            require(detail["track"] and detail["track"] == options.get("track"), "请先确认底稿")
        def process(update):
            if options.get("mode") == "align":
                require(self.catalog.detail(uid)["track"] == options["track"], "底稿已改变，请重新选择")
            return self.process(uid,options,update)
        return self.tasks.submit(detail["title"],process,uid)

    def send(self, uid, ticket, version=None, acknowledge=False, parentTask=None):
        folder = jobs.directory(self.home, uid)
        info = jobs.status(folder)
        if parentTask:
            require(resume.previous(self.tasks,parentTask)["episode"]==uid,"恢复任务和资料不匹配")
        self.preserve(uid)

        def invoke(update):
            with lock(self.components.path):
                result = self.online.execute(folder,version,ticket,update,acknowledge)
            tid = result["track"]
            with timing.stage(update,"save"):
                selected = learning.attach(self.catalog,uid,tid,result,update)
            if result.get("pending_parts"):
                return partial.delivered(update,tid,len(result["pending_parts"]),selected["selected"])
            if version and selected["selected"] == tid:
                current = self.catalog.detail(uid)
                if current["series"] and not current["labels"]:
                    update("比对同系列已确认样本")
                    with timing.stage(update,"match"):
                        self.catalog.match(uid,tid,current["rev"])
            if selected["selected"] != tid:
                return "已另存，保留原有底稿。请在版本中切换到新稿"
            if result["engine"] == "joint-asr":
                return "已合成为一份稿件，请打开资料，在全文审校中检查每段"
            return "转写完成，可在资料中回听"
        return self.tasks.submit("转写 · "+info["title"],invoke,uid,parent=parentTask,
                                 request=digest(encoded(["send",ticket])) if parentTask else None)

    def recovery(self, task):
        job = resume.previous(self.tasks,task)
        if job.get("plan",{}).get("kind")=="online":
            return self.online.recovery(jobs.directory(self.home,job["episode"]),job["plan"])
        return resume.preview(self,job)

    def install(self, groups, mode="auto", repair=False):
        def invoke(update):
            self.components.install(groups,update,mode=mode,repair=repair)
            return "安装完成，已核对组件"
        return self.tasks.submit("安装所选组件",invoke)

    def preserve(self, uid):
        detail = self.catalog.detail(uid)
        if detail["track"] and not self.catalog.load()["episodes"].get(uid, {}).get("track"):
            self.catalog.attach(uid,detail["track"])

    def import_text(self, uid, content):
        folder = jobs.directory(self.home, uid)
        self.preserve(uid)
        with lock(folder):
            result = tracks.register(folder, tracks.parse(content), "subtitle")
        current = self.catalog.attach(uid,result["track"])
        return {"track":result["track"], **current}

    def preview(self, uid):
        folder = jobs.directory(self.home, uid)
        def invoke(update):
            with lock(folder):
                path, info = jobs.source_media(folder)
            with lock(self.components.path):
                self.components.ensure("ffmpeg")
                media.preview(path,info,folder)
            return "兼容播放副本已准备"
        return self.tasks.submit("制作兼容副本",invoke,uid)

    def detail(self, uid):
        result = self.catalog.detail(uid)
        folder = jobs.directory(self.home, uid)
        result["preview"] = child(folder,"preview.json").exists()
        result["audit"] = None
        result["pendingParts"] = []
        if result["track"]:
            _, base = tracks.load(folder, result["track"])
            result["pendingParts"] = partial.pending(folder,result["track"],base)
            db = self.catalog.load()
            if db["rev"]==result["rev"]:
                result["termHints"] = learn_terms.suggestions(db,db["episodes"].get(uid,{}),base)
            audit = reconcile.inspect(folder, base)
            if audit:
                result["audit"] = dict(audit, proposal=review.proposal(folder, result["track"]))
        result["diarizations"] = jobs.status(folder)["diarizations"]
        result["groupings"] = grouping.gallery(folder,result["diarizations"],base if result["track"] else None)
        entries = []
        for rid in result["reports"]:
            try:
                order = editions.show(folder,rid)
                entries.append({k:order[k] for k in ("track","report","model","message")})
            except (ValueError, OSError, KeyError, TypeError):
                entries.append({"report":rid, "error":"该版本需要核对原始文件"})
        result["editions"] = entries
        return result

    def file(self, uid, slot):
        folder = jobs.directory(self.home,uid)
        path, info = jobs.source_media(folder,recheck=False)
        if slot == "media":
            return path
        if slot == "voice":
            return child(folder,"audio.wav")
        if slot == "preview":
            preview = child(folder,"preview.m4a" if info.get("video",0) is None else "preview.mp4")
            require(read(child(folder,"preview.json"))["media"] == info["sha256"], "副本来源不一致")
            return preview
        match = re.fullmatch(r"report-([a-f0-9]{16})-([012])",slot)
        if match:
            files = editions.show(folder,match[1])["files"]
            target = Path(files[int(match[2])])
            require(target.resolve().is_relative_to(folder.resolve()), "成果位置异常")
            return target
        raise Problem("未知材料")

    def rpc(self, action, data):
        c = self.catalog
        methods = {"list": c.listing, "detail": self.detail, "settings": self.settings,
                   "newSeries": c.make_series, "series": c.update_series, "editItem": c.edit_item,
                   "note": c.note, "position": c.position, "match": c.match, "label": c.label,
                   "manage": c.manage, "switch": c.switch, "correct": c.correct,
                   "learnConfirm": lambda **kw: learning.confirm(c,**kw),
                   "learning": lambda: learning.listing(c),
                   "learnListen": lambda sample: learning.listen(c,sample),
                   "learnHints": lambda **kw: learn_hints.hints(c,**kw),
                   "learnTerm": lambda **kw: learn_terms.save(c,**kw),
                   "learnState": lambda **kw: learning.change(c,**kw),
                   "learnEnable": lambda **kw: learning.enable(c,**kw),
                   "learnRevise": lambda **kw: learning.revise(c,**kw),
                   "learnFeedback": lambda **kw: learning.feedback(c,**kw),
                   "learnExport": lambda: learn_backup.export(c),
                   "learnImport": lambda **kw: learn_backup.restore(c,**kw),
                   "previewMerge":lambda **kw:grouping.preview_merge(c,**kw),
                   "briefSpeech":lambda uid,version:grouping.brief_speech(self.home,uid,version),
                   "mergeGroups":lambda **kw:grouping.commit_merge(c,**kw),
                   "importText": self.import_text, "preview": self.preview, "local": self.local,
                   "saveProfile": self.online.vault.put, "changeProfile": self.online.change,
                   "testProfile": self.online.vault.test, "send": self.send, "install": self.install,
                   "plan": lambda uid,version=None,choices=None,language="auto":
                       self.online.plan(jobs.directory(self.home,uid),version,choices,language),
                   "worksheet": self.review.worksheet, "receiveReview": self.review.receive,
                   "assessment": lambda **kw: assessment.report(self.home, **kw),
                   "assessmentExport": lambda **kw: assessment.export(self.home, **kw),
                   "autoCorrect": self.review.auto,
                   "verifyComponents": self.components.verify, "componentPlan": self.components.plan,
                   "tutorial": self.components.tutorial,
                   "updates": lambda **kw: updates.handle(self.components.state, **kw),
                   "applyReview": self.review.apply, "reviewPlan": self.review.plan,
                   "sendReview": self.review.send,
                   "selectModel": self.components.set_model,
                   "links": self.links, "link": lambda url,options:self.submit_source(url,options),
                   "export": lambda uid,tid,fmt:{"content":export(self.home,uid,tid,fmt)},
                   "tasks": lambda:partial.task_list(self), "cancel": self.tasks.cancel,
                   "retryPart":lambda **args:partial.retry(self,**args),
                   "attempts": self.tasks.attempts, "retryLogs": self.tasks.retry_logs,
                   "diagnosis": self.tasks.diagnosis, "recovery":self.recovery,
                   "resume":lambda task,signature:resume.start(self,task,signature),
                   "resumeOrdinary":lambda task,signature:resume.start(self,task,signature,ordinary=True),
                   "recoveryDraft":lambda task,signature:resume.start(self,task,signature,draft=True)}
        require(action in methods and isinstance(data,dict), "请求无效")
        return methods[action](**data)
