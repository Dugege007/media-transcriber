"""One confirmation binds this audio, these services and their outstanding requests."""
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
import math
from pathlib import Path
import secrets
import threading
import time
import wave

from .. import core, fragments, jobs, speakers, tracks
from ..core import Problem, child, digest, encoded, immutable, lock, read, require, save
from .credentials import Vault
from .providers import Declined, transcribe
from . import learning, reconcile, timing
from .tasks import Cancelled


def intervals(length, turns):
    """Approximate time spans only; preserve all audio even when no voices were detected."""
    boundaries, end, last = [], None, None
    for t in turns:
        changed = last and t.get("speaker_id") and last != t["speaker_id"]
        if end is not None and t["start"] - end >= (0 if changed else .2):
            boundaries.append(round((end+t["start"])/2, 3))
        if end is None or t["end"] >= end:
            last = t.get("speaker_id")
        end = max(end or 0, t["end"])
    result = []
    left = 0
    for right in [x for x in boundaries if x < length-.5]+[length]:
        if right-left < .8 and right != length:
            continue
        parts = max(1, math.ceil((right-left)/45))
        for i in range(parts):
            result.append([round(left+(right-left)*i/parts, 3), round(left+(right-left)*(i+1)/parts, 3)])
        left = right
    return result


class Tickets:
    def __init__(self):
        self.plans = {}
        self.mutex = threading.RLock()

    def issue(self, data):
        with self.mutex:
            clock = time.monotonic()
            self.plans = {k:v for k,v in self.plans.items() if v[0] > clock}
            require(len(self.plans) < 128, "待确认计划过多，请稍后再试")
            token = secrets.token_hex(16)
            self.plans[token] = (clock+300, data)
            return token

    def take(self, ticket):
        with self.mutex:
            entry = self.plans.pop(ticket, None)
            require(entry and entry[0] > time.monotonic(), "确认已过期，请重新查看发送范围")
            return entry[1]


def marker_state(directory, index):
    if child(directory, f"{index}.json").exists():
        return "done"
    marker = child(directory, f"{index}.pending")
    if marker.exists():
        try:
            saved = read(marker)
        except (ValueError,OSError):
            raise Problem("此前请求的计费标记无法核验，未重发。请核对本机记录和账单") from None
        if not (isinstance(saved,dict) and set(saved)=={"declined"} and saved["declined"] is True):
            return "pending-"+digest(encoded(saved))
    return "new"


def checked_receipt(path, job, index):
    try:
        item = read(path)
        require(item["job"] == job and item["index"] == index and isinstance(item["text"],str)
                and digest(encoded(item["text"])) == item["hash"], "回执不匹配")
        return item
    except (OSError,ValueError,TypeError,KeyError):
        raise Problem(f"第 {index+1} 段回执损坏，已暂停发送，请核对原有结果") from None


def selector(c):
    return digest(encoded([c["id"],c["revision"]]))


class Online:
    def __init__(self, components, catalog=None):
        self.components = components
        self.catalog = catalog
        self.vault = Vault(components.state)
        self.tickets = Tickets()

    def settings(self):
        cfg = self.vault.settings()
        local = []
        engine = core.tool("whisper-cli", False)
        if engine and (not Path(engine).is_relative_to(self.components.path)
                       or self.components.inspect()["ready"]["whisper"]):
            for model in self.components.models():
                local.append(dict(id="local-"+model, name="本机 Whisper "+model, provider="local",
                                  model=model, endpoint="", revision=model))
        first = "local-"+str(self.components.model)
        local.sort(key=lambda c:c["id"] != first)
        services = [r for r in cfg["profiles"] if r["provider"] != "review"]
        services.sort(key=lambda c:c["provider"] != "doubao")
        services.extend(local)
        if cfg["default"] not in {c["id"] for c in services}:
            cfg["default"] = services[0]["id"] if services else ""
        services.sort(key=lambda c:c["id"] != cfg["default"])
        cfg["options"] = services
        return cfg

    def change(self, uid, revision, action):
        if uid.startswith("local-"):
            require(action == "default" and uid == "local-"+revision and revision in self.components.models(),
                    "请核对本机模型")
        return self.vault.change(uid, revision, action)

    def _spec(self, folder, version, choices, language):
        cfg = self.settings()
        options = {s["id"]:s for s in cfg["options"]}
        if choices is None:
            require(cfg["default"], "请先在设置中添加转写服务")
            choices = [options[cfg["default"]]]
        require(isinstance(choices, list) and 1 <= len(choices) <= 4, "请选择 1 到 4 路转写服务")
        configs = []
        for item in choices:
            row = options.get(item["id"])
            require(row and row["revision"] == item["revision"], "配置已变更，请重新选择服务")
            require(row not in configs, "同一服务只能选择一次")
            configs.append(row)
        require(language in ("auto","zh","en","fr","es","de","ja","ko"), "请核对本机语言")
        wav, info = jobs.sound(folder)
        turns = speakers.load(folder, version)["turns"] if version else []
        length = info["seconds"]
        require(length > 0, "音频过短，无法转写")
        cuts = intervals(length, turns)
        density = min(1, sum(t["end"]-t["start"] for t in turns)/length) if turns else 1
        lanes = []
        for c in configs:
            local = c["provider"] == "local"
            if local:
                engine = Path(core.tool("whisper-cli"))
                if engine.is_relative_to(self.components.path):
                    self.components.ensure("whisper")
                identity = [c["id"], language, core.fingerprint(Path(self.components.models()[c["model"]])),
                            core.fingerprint(engine)]
            else:
                identity = [c[k] for k in ("id", "endpoint", "model", "provider")]
            job = digest(encoded([identity, info["sha256"], cuts, version]))
            out = child(folder, "remote-asr", job)
            states = [] if local else [marker_state(out, i) for i in range(len(cuts))]
            todo = [i+1 for i,s in enumerate(states) if s!="done"]
            pending = [i+1 for i,s in enumerate(states) if s not in ("new","done")]
            done = states.count("done")
            for i,state in enumerate(states):
                if state=="done":
                    states[i] = checked_receipt(child(out,f"{i}.json"),job,i)["hash"]
            if local and len(configs)>1:
                model = Path(self.components.models()[c["model"]])
                common = fragments.plan(folder,fragments.inputs(folder,model,engine),language,slices=cuts)
                preview = common.preview()
                done = preview["reusable"]
                states = [preview["signature"]]
            # A v0.1 OpenAI interruption must not become an unannounced paid replay.
            legacy = False
            if c["provider"] == "openai" and c["model"] == "gpt-transcribe" and done < len(cuts):
                old_cuts = intervals(length, [dict(start=t["start"], end=t["end"]) for t in turns])
                old = digest(encoded(["api.openai.com", c["model"], info["sha256"], old_cuts, version]))
                legacy = child(folder, "remote-asr", old).is_dir()
            lanes.append(dict(**c, job=job, done=done, pending=bool(pending) or legacy,
                              pendingParts=todo if legacy else pending, requestParts=todo,
                              snapshot=digest(encoded(states)), parts=len(cuts), requests=0 if local else len(cuts)-done))
        return wav, cuts, lanes, density

    def plan(self, folder, version=None, choices=None, language="auto"):
        _, cuts, lanes, _ = self._spec(folder, version, choices, language)
        selected = [dict(id=c["id"],revision=c["revision"]) for c in lanes]
        token = self.tickets.issue((folder.name, version, selected, language, digest(encoded(lanes))))
        return dict(ticket=token, seconds=cuts[-1][1], parts=len(cuts), lanes=lanes,
                    native=len(lanes) == 1 and lanes[0]["provider"] == "local",
                    done=sum(c["done"] for c in lanes), pending=any(c["pending"] for c in lanes),
                    requests=sum(c["requests"] for c in lanes))

    def recovery(self,folder,original):
        options = {selector(c):c for c in self.settings()["options"]}
        require(all(k in options for k in original["choices"]),"原服务已更改，请重新选择并核对费用")
        choices = [options[k] for k in original["choices"]]
        result = self.plan(folder,original["version"],choices,original["language"])
        require([r["job"] for r in result["lanes"]]==original["jobs"],
                "原音轨、模型或切点有变化，请重新选择服务")
        return dict(result,kind="online",uid=folder.name,version=original["version"])

    def _remote(self, folder, wav, cuts, lane, progress, advance):
        directory = child(folder, "remote-asr", lane["job"])
        results = []
        with wave.open(str(wav), "rb") as source:
            for i, (a, b) in enumerate(cuts):
                progress("正在处理音频片段")
                receipt = child(directory, f"{i}.json")
                marker = child(directory, f"{i}.pending")
                cached = receipt.exists()
                if not cached:
                    require(i+1 in lane["requestParts"] and
                            (marker_state(directory,i)=="new" or i+1 in lane["pendingParts"]),
                            "回执状态已变化，请重新确认发送范围")
                    source.setpos(round(a*16000))
                    pcm = BytesIO()
                    with wave.open(pcm, "wb") as chunk:
                        chunk.setparams(source.getparams())
                        chunk.writeframes(source.readframes(round(b*16000)-round(a*16000)))
                    config = self.vault.resolve(lane)
                    save(marker, {"request": secrets.token_hex(12)})
                    attempted = False
                    try:
                        with timing.call(advance,i+1,a,b):
                            attempted = True
                            value = transcribe(pcm.getvalue(), config)
                    except Cancelled:
                        if not attempted:
                            save(marker, {"declined": True})
                        raise
                    except Declined:
                        save(marker, {"declined": True})
                        raise
                    except Exception:
                        raise Problem("在线请求的计费状态待核。已停止，未重发") from None
                    try:
                        immutable(receipt, dict(text=value, index=i, job=lane["job"], hash=digest(encoded(value))))
                    except (OSError,Problem):
                        raise Problem("在线回执未能保存，可能已经计费。请核对资料库，未重发") from None
                item = checked_receipt(receipt,lane["job"],i)
                results.append(item["text"])
                advance(i+1, b, cuts[min(i+1,len(cuts)-1)][1], cached)
        return results

    def execute(self, folder, version, ticket, progress, acknowledge=False):
        uid, seg, choices, language, signature = self.tickets.take(ticket)
        require((uid,seg) == (folder.name,version), "资料或分段已变更，请重新确认")
        with lock(folder):
            with timing.stage(progress,"validate"):
                wav, cuts, lanes, density = self._spec(folder, version, choices, language)
                require(digest(encoded(lanes)) == signature, "配置或回执已变更，请重新确认发送范围")
            if hasattr(progress,"remember") and (len(lanes)>1 or lanes[0]["provider"]!="local"):
                progress.remember(plan=dict(kind="online",language=language,version=version,
                                            choices=[selector(c) for c in choices],jobs=[c["job"] for c in lanes]))
            require(acknowledge is True or not any(c["pending"] for c in lanes),
                    "此前可能已经计费，请核对后手动授权")
            meters = [timing.measure(progress, c, cuts[-1][1], len(cuts), density) for c in lanes]
            def run(lane, meter):
                token = core.progress.set(progress)
                try:
                    with meter as advance:
                        progress("正在转写 · "+lane["name"])
                        if lane["provider"] == "local":
                            model = Path(self.components.models()[lane["model"]])
                            if len(lanes) == 1:
                                return tracks.transcribe(folder, language, model, diarization=version,
                                                         meter=advance, allow_draft=True,
                                                         **learning.inputs(self.catalog,folder))
                            return tracks.transcribe(folder, language, model, slices=cuts, meter=advance)
                        return self._remote(folder, wav, cuts, lane, progress, advance)
                finally:
                    core.progress.reset(token)

            # Prepare every receipt directory before a lane can incur charges.
            # This also avoids resolving the shared parent as another lane creates it.
            for lane in lanes:
                if lane["provider"] != "local":
                    child(folder, "remote-asr", lane["job"]).mkdir(parents=True, exist_ok=True)
            results, failures = [], []
            with ThreadPoolExecutor(max_workers=len(lanes)) as pool:
                futures = [pool.submit(run, c, meter) for c,meter in zip(lanes,meters)]
                for lane, future in zip(lanes, futures):
                    try:
                        results.append(future.result())
                    except Cancelled:
                        raise
                    except Exception as exc:
                        reason = str(exc) if isinstance(exc, Problem) else "执行失败，请检查服务和组件"
                        failures.append(lane["name"]+" · "+reason)
            require(not failures, "。".join(failures)+"。已完成分段保留，重新选择服务可继续")
            progress("核对整期覆盖范围")
            if len(lanes) == 1 and lanes[0]["provider"] == "local":
                if version:
                    with timing.stage(progress,"align"):
                        aligned = speakers.annotate(folder, results[0]["track"], version)
                        aligned["learned_chunks"] = results[0].get("learned_chunks",0)
                        if results[0].get("pending_parts"):
                            aligned["pending_parts"] = results[0]["pending_parts"]
                        return aligned
                return results[0]
            with timing.stage(progress,"combine"):
                return reconcile.draft(folder, cuts, lanes, results, version)
