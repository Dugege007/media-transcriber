"""Recovery previews are rebuilt locally. Never use paths or cut points supplied by clients."""
from pathlib import Path

from .. import core, fragments, jobs, speakers, tracks, windows
from ..core import Problem, digest, encoded, lock, require
from . import learning, partial, timing


def previous(tasks, task):
    job = next((item for item in tasks.list() if item["id"]==task),None)
    require(job and job.get("episode") and job["state"] in ("failed","cancelled")
            and job.get("attemptKind")!="part",
            "请从最近的失败或已停止任务查看恢复计划")
    return job


def locate(folder, lane, source):
    """Old jobs have no execution descriptor. Match a unique existing content-addressed cache."""
    spec = lane.get("input")
    if spec:
        version = spec.get("version")
        language = spec["language"]
        plan = fragments.plan(folder,source,language,diarization=version)
        require(plan.key==spec["key"], "原音轨、模型、转写程序或切点已变更，请重新选择转写方式")
        return plan,language,version
    candidates = []
    for version in [None,*jobs.status(folder)["diarizations"]]:
        cuts = None
        if version:
            turns = speakers.load(folder,version)["turns"]
            cuts = windows.pauses(turns,source[3],source[4],fragments.CHUNK)
        for lang in fragments.LANGUAGES:
            plan = fragments.plan(folder,source,lang,diarization=version,offsets=cuts)
            if len(plan.offsets)!=lane.get("parts",0)+1 or not plan.cache.is_dir():
                continue
            count = lane.get("count",0)
            if count and (not 0<count<len(plan.offsets) or abs(plan.offsets[count]/plan.rate-lane["covered"])>.002):
                continue
            if (plan.path(plan.offsets[0],plan.key).is_file()
                    and not any(plan.key==x[0].key for x in candidates)):
                candidates.append((plan,lang,version))
    require(len(candidates)==1, "未能唯一匹配旧任务的语言、模型和分段。请从本机处理重新选择，不会自动重算")
    return candidates[0]


def preview(app, job):
    uid=job["episode"]
    folder=jobs.directory(app.home,uid)
    lanes=job.get("lanes",[])
    require(len(lanes)==1 and lanes[0]["provider"]=="local",
            "旧任务没有保留完整的服务设置，请在转写服务重新选择并核对在线回执")
    lane=lanes[0]
    model=app.components.models().get(lane["model"])
    require(model,"原模型不可用，请先在本机组件中核对")
    source=fragments.inputs(folder,Path(model),core.tool("whisper-cli"))
    plan,lang,version=locate(folder,lane,source)
    known=[] if job.get("origin") else learning.matches(app.catalog,folder)
    plan=plan.overlay(known)
    result=dict(plan.preview(),kind="local",uid=uid,language=lang,version=version,model=lane["model"])
    if version:
        try:
            alt=fragments.plan(folder,source,lang).overlay(known).preview()
            result["ordinary"]={k:alt[k] for k in ("parts","reusable","signature")}
        except (ValueError, OSError):
            result["ordinaryError"]="普通转写的旧分片无法核验，仍可按原切点续转"
    return result


def start(app, task, signature, *, draft=False, ordinary=False):
    job=previous(app.tasks,task)
    uid=job["episode"]
    require(isinstance(signature,str) and len(signature)==64,"请先查看恢复计划")
    folder=jobs.directory(app.home,uid)
    mode="draft" if draft else "ordinary" if ordinary else "resume"
    request=digest(encoded([mode,task,signature]))

    def work(update):
        with lock(app.components.path), lock(folder):
            update("正在复核原任务与缓存")
            with timing.stage(update,"validate"):
                p=preview(app,job)
                if ordinary:
                    require(p.get("ordinary"),"请先检查普通转写的切点和缓存")
                    p.update(p["ordinary"],version=None)
                require(p["signature"]==signature,"恢复计划有变化，请重新核验缓存")
                ready = not ordinary and p["problems"] and p["reusable"] and not p["missing"]
                if not (draft or ready):
                    app.components.ensure("whisper",p["model"])
                app.preserve(uid)
            model=Path(app.components.models()[p["model"]])
            params=learning.inputs(None if job.get("origin") else app.catalog,folder)
            if draft or ready:
                with timing.stage(update,"save"):
                    plan,_,_=locate(folder,job["lanes"][0],fragments.inputs(folder,model,core.tool("whisper-cli")))
                    plan=plan.overlay(params.get("learned",()))
                    require(plan.preview()["signature"]==signature,"检查期间分片已变化，请重新核对")
                    if params:
                        params["guard"]()
                    result,n=plan.draft()
                    chosen=learning.attach(app.catalog,uid,result["track"],result,update)
                    return "已复用缓存，未重复识别。"+partial.delivered(update,result["track"],n,chosen["selected"])
            config=dict(provider="local",name="本机 Whisper "+p["model"],model=p["model"])
            with timing.measure(update,config,jobs.status(folder)["duration"],p["parts"]) as meter:
                result=tracks.transcribe(folder,p["language"],model,diarization=p["version"],meter=meter,
                                         expected=signature,allow_draft=True,**params)
            with timing.stage(update,"save"):
                chosen=learning.attach(app.catalog,uid,result["track"],result,update)
        if result.get("pending_parts"):
            return partial.delivered(update,result["track"],len(result["pending_parts"]),chosen["selected"])
        suffix = ("原稿仍在使用，可从版本列表切换" if chosen["selected"]!=result["track"]
                  else "已保存文字，可沿用当前文字重新分人")
        return f"复用 {result['reused_chunks']} 段，修复 {result['repaired_chunks']} 段。{suffix}"

    title = ("另存待核草稿 · " if draft else "普通转写 · " if ordinary else "续转 · ")+app.catalog.detail(uid)["title"]
    # Only collapse concurrent clicks. A failed draft must be retryable, and
    # registering identical draft content already reuses its stored version.
    return app.tasks.submit(title,work,uid,request=request,parent=task,attempt_kind=mode,live_only=True)
