"""Verify old Whisper checkpoints independently of inference. Always preserve raw evidence."""
from base64 import b64decode, b64encode
from dataclasses import dataclass, field, replace
import math
from pathlib import Path
import re
import wave

from . import jobs, speakers, windows
from .core import Problem, child, digest, encoded, fingerprint, immutable, read, require

CHUNK = 600
LANGUAGES = ("auto","zh","en","ja","fr","es","de","ko")
REPAIR = "resegment-v1"
INVALID = "转写分片校验未通过，已保留原始文件"


class Unresolved(Problem):
    """An inference returned unusable text. Cancellation and I/O errors propagate separately."""


@dataclass(frozen=True)
class Plan:
    folder: Path
    key: str
    offsets: list
    rate: int
    method: str
    learned: dict = field(default_factory=dict)
    changed: dict = field(default_factory=dict)

    def overlay(self, matches):
        """Keep the native plan identity. Never store learned text in the model cache."""
        if not matches:
            return self
        require(not self.learned and self.method!="joint", "学习样本仅用于本机单路")
        offsets = self.offsets
        known = {}
        for hit in matches:
            a,b = hit["start"],hit["stop"]
            require(0 <= a < b <= self.offsets[-1], "学习片段超出原音")
            # Nearby original boundaries may be a fraction of a millisecond away.
            # Merge only the cut, never the uncovered audio itself.
            offsets = [x for x in offsets if x in (0,self.offsets[-1]) or
                       x < a-self.rate*.25 or x > b+self.rate*.25]
            known[a] = hit
        cuts = sorted(set(offsets).union(known, (h["stop"] for h in matches)))
        native = set(zip(self.offsets,self.offsets[1:]))
        changed = {}
        for start,stop in zip(cuts,cuts[1:]):
            if start in known:
                require(stop==known[start]["stop"], "学习片段重叠，请核对样本")
            elif (start,stop) not in native:
                changed[start] = digest(encoded(["interval-v1",self.key,start,stop]))
        return replace(self,offsets=cuts,learned=known,changed=changed)

    def part_key(self,start):
        return self.changed.get(start,self.key)

    def absolute(self, row, start, stop):
        # Clamp at the original frame. Re-adding the span can round a half-ms
        # boundary differently from the same end point in an existing draft.
        result = dict(start=start/self.rate+row["start"],
                      end=min(stop/self.rate,start/self.rate+row["end"]), text=row["text"])
        if start in self.learned:
            item = self.learned[start]
            result.update(learned=item["id"],sound_kind=item["kind"],end=stop/self.rate)
        return result

    @property
    def cache(self):
        return child(self.folder,"asr",self.key[:20])

    def pieces(self):
        return enumerate(zip(self.offsets,self.offsets[1:]),1)

    def path(self, start, key):
        return child(self.folder,"asr",key[:20],f"{start}.json")

    def store(self, start, rows, key=None, **evidence):
        key = key or self.part_key(start)
        immutable(self.path(start,key),dict(key=key,start=start,rows=rows,hash=digest(encoded(rows)),**evidence))

    def broken_key(self, start):
        return digest(encoded(["invalid-srt-v1",self.part_key(start),start]))

    def keep_invalid(self, start, exc):
        # A legacy reader must never treat a malformed SRT as a silent piece.
        self.store(start,[],self.broken_key(start),invalidOutput=exc.reason,
                   sourceHash=digest(exc.data),source=b64encode(exc.data).decode("ascii"))

    def candidate(self, start, stop, attempt, data):
        """Keep repair evidence with the private checkpoint, never in the event log."""
        key = digest(encoded([REPAIR,"candidate",self.key,start,stop,attempt,digest(data)]))
        immutable(self.path(start,key),dict(key=key,plan=self.key,start=start,stop=stop,attempt=attempt,
                                            sourceHash=digest(data),source=b64encode(data).decode("ascii")))

    def load(self, start, key):
        file = self.path(start,key)
        if not file.exists():
            return None
        try:
            record = read(file)
            rows = record["rows"]
            require(record["key"]==key and record["start"]==start and
                    isinstance(rows,list) and record["hash"]==digest(encoded(rows)),INVALID)
            for r in rows:
                require(all(type(r[k]) in (int,float) and math.isfinite(r[k]) for k in ("start","end"))
                        and isinstance(r["text"],str) and r["text"].strip() and "\0" not in r["text"],INVALID)
            if record.get("invalidOutput"):
                require(not rows and record["invalidOutput"] in ("encoding","format"),INVALID)
                data = b64decode(record["source"],validate=True)
                require(key==self.broken_key(start) and digest(data)==record["sourceHash"],INVALID)
                raise InvalidOutput(record["invalidOutput"],data)
            return rows
        except (KeyError,TypeError,ValueError):
            raise Problem(INVALID) from None

    def neighbor(self, stop):
        if stop>=self.offsets[-1]:
            return []
        right = self.offsets[self.offsets.index(stop)+1]
        rows,issue,_ = self.inspect(stop,right,check_next=False)
        return rows if issue is None else []

    def inspect(self, start, stop, *, check_next=True):
        if start in self.learned:
            item = self.learned[start]
            return [dict(start=0,end=(stop-start)/self.rate,text=item["text"])],None,None
        rows = self.load(start,self.part_key(start))
        if rows is None:
            try:
                require(self.load(start,self.broken_key(start)) is None,INVALID)
            except InvalidOutput as exc:
                key = digest(encoded([REPAIR,self.key,start,stop,exc.reason,digest(exc.data)]))
                return self.check_repair(start,stop,[],0.,key,check_next)
            return None, None, None
        if self.method=="joint":
            return rows,None,None  # only text is used on the common timeline
        if not rows and self.silent(start,stop):
            return rows,None,None
        span = (stop-start)/self.rate
        issue = timing_error(rows,span)
        if issue is None:
            return rows,None,None
        key = digest(encoded([REPAIR,self.key,start,stop,digest(encoded(rows))]))
        return self.check_repair(start,stop,rows,issue,key,check_next)

    def silent(self,start,stop):
        """Allow an empty checkpoint only for provably silent PCM on the native timeline."""
        with wave.open(str(child(self.folder,"audio.wav")),"rb") as audio:
            if audio.getsampwidth()!=2 or stop>audio.getnframes():
                return False
            audio.setpos(start)
            for at in range(start,stop,self.rate*10):
                samples=audio.readframes(min(stop-at,self.rate*10))
                if not samples or samples.count(0)!=len(samples):
                    return False
        return True

    def check_repair(self, start, stop, rows, issue, key, check_next):
        repaired = self.load(start,key)
        if repaired is not None:
            require(_covers(repaired,rows,(stop-start)/self.rate),INVALID)
            following = self.neighbor(stop) if check_next else None
            if not following or not _same_edge(repaired,following):
                return repaired,None,key
            # The right neighbor may have been missing when we first repaired this
            # part. Keep the first repair as evidence, and bind retries to that edge.
            key = digest(encoded([key,"right",digest(encoded(following))]))
            alternate = self.load(start,key)
            if alternate is not None:
                require(_covers(alternate,rows,(stop-start)/self.rate) and
                        not _same_edge(alternate,following),INVALID)
                return alternate,None,key
        return rows,issue,key

    def preview(self):
        problems = []
        reusable = missing = 0
        snapshot = []
        for index,(start,stop) in self.pieces():
            rows,issue,repair = self.inspect(start,stop)
            snapshot.append([start,repair,digest(encoded(rows)) if rows is not None else None])
            if start in self.learned:
                snapshot[-1].append(self.learned[start])
            if rows is None:
                missing += 1
            elif issue is not None:
                problems.append(dict(part=index,begin=start/self.rate,end=stop/self.rate,overrun=round(issue,4)))
            else:
                reusable += 1
        return dict(parts=len(self.offsets)-1,reusable=reusable,missing=missing,problems=problems,
                    learned=len(self.learned),
                    method=self.method,signature=digest(encoded([self.key,snapshot])))

    def draft(self):
        """Use only verified checkpoints. Leave visible markers for every unresolved interval."""
        from . import tracks
        rows = []
        pending = []
        for index,(start,stop) in self.pieces():
            part,issue,_ = self.inspect(start,stop)
            require(part is not None and self.method!="joint","请先处理尚未转写的部分")
            a,b = start/self.rate,stop/self.rate
            if issue is not None:
                pending.append(index)
                rows.append(dict(start=a,end=b,text=f"【第 {index} 段待核，请回听原音】"))
            else:
                rows.extend(self.absolute(r,start,stop) for r in part)
        require(pending and len(rows)>len(pending),"没有可另存的待核草稿")
        result = tracks.register(self.folder,rows,"本机待核草稿")
        return dict(result,pending_parts=pending,learned_chunks=len(self.learned)),len(pending)


def inputs(folder, model, exe):
    path,audio = jobs.sound(folder)
    with wave.open(str(path),"rb") as wav:
        return (audio["sha256"],fingerprint(model),fingerprint(Path(exe)),wav.getnframes(),wav.getframerate())


def plan(folder, source, language, *, diarization=None, slices=None, window=None, offsets=None, strategy=""):
    """Keep v0.6.2's cache key exactly, including sample boundaries."""
    audio,model,exe,frames,rate = source
    identity = [audio,model,exe,language,CHUNK]
    require(strategy=="" or (window and strategy in ("conservative","beam")),"请选择有效的单段转写策略")
    left,right = 0,frames
    method = "fixed"
    if slices:
        require(not window and not diarization and slices[0][0]==0 and
                abs(slices[-1][1]-frames/rate)<=.001, "联合转写须覆盖整段音频")
        method = "joint"
        offsets = [0]+[round(b*rate) for _,b in slices[:-1]]+[frames]
    elif diarization:
        require(window is None,"局部转写不能同时使用整期按停顿切分")
        method = "pauses"
        if offsets is None:
            turns = speakers.load(folder,diarization)["turns"]
            offsets = windows.pauses(turns,frames,rate,CHUNK)
    elif window:
        require(0 <= window[0] < window[1] <= frames/rate + .5,"转写窗口超出音轨")
        identity.append(window)
        if strategy:
            identity.append(strategy+"-v1")
        left,right = round(window[0]*rate),min(round(window[1]*rate),frames)
    if method!="fixed":
        identity.append(dict(method=method+"-v1",offsets=offsets))
    else:
        offsets = [*range(left,right,CHUNK*rate),right]
    require(len(offsets)>=2 and all(a<b for a,b in zip(offsets,offsets[1:])),"转写切点无效")
    return Plan(folder,digest(encoded(identity)),offsets,rate,method)


def timing_error(rows, span):
    """Only the final cue may straddle the end by up to one second."""
    if not rows:
        return 0.
    last = 0
    for n,r in enumerate(rows):
        start,end = r["start"],r["end"]
        if (start<last or start>=span or end<=start or
                round(min(end,span),3)<=round(start,3) or
                end>span+(1 if n==len(rows)-1 else 0)):
            return max(0.,end-span)
        last = start
    return None


def _quiet_cut(wav, start, stop):
    """Find a short, relatively quiet gap away from both ends, in samples."""
    rate = wav.getframerate()
    if stop-start < 8*rate or wav.getsampwidth()!=2 or wav.getnchannels()!=1:
        return None
    center = (start+stop)//2
    a = max(start+3*rate,center-10*rate)
    b = min(stop-3*rate,center+10*rate)
    wav.setpos(a)
    samples = memoryview(wav.readframes(b-a)).cast("h")
    size = max(1,rate//10)
    energy = [sum(abs(x) for x in samples[i:i+size:4]) for i in range(0,len(samples)-size+1,size)]
    if not energy:
        return None
    n = min(range(len(energy)),key=lambda j:(energy[j],abs(j-len(energy)/2)))
    if energy[n]*3 > sum(energy)/len(energy):
        return None
    return a+n*size+size//2


def _same_edge(left, right):
    compact = lambda t: re.sub(r"[\W_]+","",t.casefold())
    a = compact("".join(r["text"] for r in left[-2:]))
    b = compact("".join(r["text"] for r in right[:2]))
    return any(a[-n:]==b[:n] for n in range(5,min(32,len(a),len(b))+1))


def _covers(rows, original, span):
    """Reject results which lose a long run of previously detected speech."""
    if timing_error(rows,span) is not None:
        return False
    if any(a["end"]>b["start"]+.001 for a,b in zip(rows,rows[1:])):
        return False
    if not original and (rows[0]["start"]>3 or rows[-1]["end"]<span-3):
        return False
    for cue in original:
        start,stop = cue["start"],min(cue["end"],span)
        if stop > start and not any(r["start"]<stop+1 and r["end"]>start-1 for r in rows):
            return False
    return True


class InvalidOutput(Exception):
    """The engine completed but the new SRT cannot be trusted. Never log its contents."""
    def __init__(self, reason, data):
        self.reason = reason
        self.data = data
        super().__init__(reason)


def adaptive_repair(wav, plan, start, stop, raw, key, infer, previous, following, cached):
    """Never retry an exhausted automatic repair with identical inputs."""
    # A failure marker lives outside both the original and repaired text caches.
    # The repair key binds the audio, model, CLI, language, cuts and failed result.
    exhausted = digest(encoded(["exhausted-v1",key]))
    marker = plan.path(start,exhausted)
    proof = dict(key=exhausted,start=start,stop=stop)
    if marker.exists():
        require(read(marker)==proof,INVALID)
        return None
    # Older versions already attempted the same cuts on unparseable subtitles.
    # Reopening them must not repeat several expensive calls on identical audio.
    if raw or not cached:
        repaired = repair(wav,plan,start,stop,raw,key,infer,previous,following)
        if repaired is not None:
            return repaired
    try:
        alternative = infer(start,stop,3)
    except InvalidOutput:
        alternative = []
    if (_covers(alternative,raw,(stop-start)/plan.rate) and
            not _same_edge(previous,alternative) and not _same_edge(alternative,following or [])):
        plan.store(start,alternative,key,method="conservative-v1",stop=stop)
        return alternative
    immutable(marker,proof)
    return None


def repair(wav, plan, start, stop, raw, key, infer, previous, following=None):
    """Two bounded local strategies. Never trim an ambiguous borrowed sentence."""
    rate = plan.rate
    span = (stop-start)/rate
    cut = _quiet_cut(wav,start,stop)
    if cut:
        try:
            left = infer(start,cut,1)
            right = infer(cut,stop,1)
        except InvalidOutput:
            left = right = []
        mid = (cut-start)/rate
        if (timing_error(left,mid) is None and timing_error(right,span-mid) is None and
                not _same_edge(left,right) and not _same_edge(previous,left)
                and not _same_edge(right,following or [])):
            merged = [dict(r,end=min(r["end"],mid)) for r in left]
            merged.extend(dict(r,start=r["start"]+mid,end=r["end"]+mid) for r in right)
            if _covers(merged,raw,span):
                plan.store(start,merged,key,method=REPAIR,cut=cut,stop=stop)
                return merged
    a,b = max(0,start-2*rate),min(wav.getnframes(),stop+2*rate)
    for hit in plan.learned.values():
        if hit["stop"]<=start:
            a = max(a,hit["stop"])
        elif hit["start"]>=stop:
            b = min(b,hit["start"])
    if a==start and b==stop:
        return None
    try:
        context = infer(a,b,2)
    except InvalidOutput:
        return None
    offset = (start-a)/rate
    if timing_error(context,(b-a)/rate) is not None:
        return None
    inside = [dict(r,start=r["start"]-offset,end=r["end"]-offset) for r in context
              if r["end"]>offset and r["start"]<offset+span]
    if (inside and inside[0]["start"]>=0 and (b==stop or inside[-1]["end"]<=span)
            and _covers(inside,raw,span) and not _same_edge(previous,inside)
            and not _same_edge(inside,following or [])):
        plan.store(start,inside,key,method=REPAIR,context=[a,b],stop=stop)
        return inside
    return None
