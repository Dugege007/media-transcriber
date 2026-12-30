"""Read-only evidence for a multi-lane transcript. Agreement is not ground truth."""
from collections import Counter, defaultdict
from difflib import SequenceMatcher
import json
import re

from .. import jobs, tracks
from ..core import require, stamp
from . import reconcile
from .catalog import Catalog, choose

METHOD = ("各路按非空段占比 40%、与其他模型的文字一致率 40%、数字一致率 20% 加权。"
          "后两项只比较有文字的独立模型对，数字只计至少一方有数字的对。"
          "同模型多配置只算一票，内部冲突弃票。无样本项不计权，无可比模型不打总分。"
          "比较忽略常用中文停顿标点。分数只反映覆盖和共识，不代表识别准确率。")
REFERENCE = ("参考稿逐段、逐字比较，含空格和标点。字符错误率为各段增删改字符总数除以参考字符总数，"
             "可超过 100%。参考稿由用户指定，未经独立核实。")
PAUSES = str.maketrans("", "", "，。；、")
NUMBER = re.compile(r"[+-]?\d+(?:[.,]\d+)*[%％]?|[零〇一二两三四五六七八九十百千万亿]+(?:点[零〇一二三四五六七八九]+)?")
NEGATIVE = re.compile(r"[不没无勿未非否别]|禁止|\b(?:no|not|never|cannot)\b|n['’]t\b", re.I)


def _percent(count, total):
    return round(100 * count / total, 2) if total else None


def _distance(text, reference):
    """Bit-parallel Levenshtein distance for one aligned interval, in Unicode characters."""
    if text == reference:
        return 0
    if len(text) > len(reference):
        text, reference = reference, text
    if not text:
        return len(reference)
    masks = defaultdict(int)
    for i, ch in enumerate(text):
        masks[ch] |= 1 << i
    top = 1 << (len(text) - 1)
    distance, positive, negative = len(text), -1, 0
    for ch in reference:
        active = masks.get(ch, 0) | negative
        zero = (((active & positive) + positive) ^ positive) | active
        up = negative | ~(zero | positive)
        down = positive & zero
        distance += bool(up & top) - bool(down & top)
        up = (up << 1) | 1
        positive, negative = (down << 1) | ~(zero | up), up & zero
    return distance


def _lane(index, model, rows, reference):
    n = covered = matches = comparisons = digits = equal_numbers = errors = 0
    for row in rows:
        text = row["candidates"][index]
        if reference:
            errors += _distance(text, reference[row["line"]-1])
        if not text:
            continue
        n += 1
        covered += row["end"] - row["start"]
        for key, other in row["votes"].items():
            if key == model.casefold() or not other:
                continue
            comparisons += 1
            matches += text.translate(PAUSES) == other.translate(PAUSES)
            a, b = NUMBER.findall(text), NUMBER.findall(other)
            if a or b:
                digits += 1
                equal_numbers += a == b
    coverage = _percent(n, len(rows))
    agreement = _percent(matches, comparisons)
    numeric = _percent(equal_numbers, digits)
    score = None
    if comparisons:
        score = round((2 * coverage + 2 * agreement + (numeric or 0)) / (5 if digits else 4), 2)
    return dict(lane=index+1, model=model, score=score, nonempty=n, coverage=coverage,
                durationCoverage=_percent(covered, sum(r["end"]-r["start"] for r in rows)),
                agreement=agreement, comparisons=comparisons, numberAgreement=numeric, numberComparisons=digits,
                errors=errors if reference else None, cer=_percent(errors, sum(map(len, reference))) if reference else None)


def decisions(base, matrix):
    """Preview the exact local decision for every row, without using a supplied reference."""
    locked = set(matrix["reviewed"])
    for i, (row, values) in enumerate(zip(base["rows"], matrix["candidates"], strict=True), 1):
        models = matrix["models"]
        votes = reconcile.votes(values, models)
        counts = Counter(v.translate(PAUSES) for v in votes.values() if v)
        winner, support = counts.most_common(1)[0] if counts else ("", 0)
        current = row["text"]
        risks = []
        if not all(values):
            risks.append("有空白候选")
        if len({tuple(NUMBER.findall(s)) for s in [*values, current]}) > 1:
            risks.append("数字不一致")
        if len({tuple(NEGATIVE.findall(s)) for s in [*values, current]}) > 1:
            risks.append("可能存在否定含义分歧")
        if len(votes) < 2:
            risks.append("独立模型不足")
        elif all(values) and not all(votes.values()):
            risks.append("同模型内部冲突")
        if not winner or support <= len(votes) / 2:
            risks.append("无独立多数")
        if row.get("speaker_issue"):
            risks.append("说话人归属待核")
        previous = matrix["advice"].get(str(i), {})
        if previous.get("uncertain"):
            risks.append("此前审校存疑")
        proposed = current
        if not risks and i not in locked:
            options = [v for v in votes.values() if v.translate(PAUSES) == winner]
            # Keep an existing majority reading. Only use actual returned text for a change.
            if current not in options:
                proposed = Counter(options).most_common(1)[0][0]
                if SequenceMatcher(None, current, proposed).ratio() < .65:
                    risks.append("与当前文字差异较大")
                    proposed = current
        reason = ("已确认，保留当前文字" if i in locked else "、".join(risks) if risks else
                  f"{support}/{len(votes)} 个独立模型读法一致，忽略常用中文停顿标点")
        yield dict(line=i, start=row["start"], end=row["end"], candidates=values, votes=votes,
                   original=reconcile._choose(values, models), current=current, proposed=proposed,
                   locked=i in locked, risks=risks, reason=reason, support=support)


def _history(folder, tid, base):
    """Collect recorded evidence on this branch only. Never attribute a new reason to a past edit."""
    history = defaultdict(list)
    seen = set()
    matrix = base["online"]["matrix"]
    while base.get("online", {}).get("matrix") == matrix:
        require(tid not in seen, "稿件版本链异常")
        seen.add(tid)
        for item in base.get("changes", []):
            if "after" in item:
                history[item["line"]].append(dict(track=tid, source=base["engine"], before=item["before"],
                                                   after=item["after"], reason=item["basis"]))
        if not base.get("parent"):
            break
        tid, base = tracks.load(folder, base["parent"])
    return history


def report(home, uid, tid=None, reference=None):
    folder = jobs.directory(home, uid)
    if tid is None:
        tid, _ = choose(folder, Catalog(home).load()["episodes"].get(uid, {}))
    require(isinstance(tid, str) and tid, "请先选择多路综合稿")
    tid, base = tracks.load(folder, tid)
    matrix = reconcile.inspect(folder, base)
    require(matrix, "当前版本没有多路对照记录，请先选择多路综合稿")
    target = None
    if reference is not None:
        require(isinstance(reference, str) and reference and reference != tid, "请选择另一份已核对的参考稿")
        _, other = tracks.load(folder, reference)
        require([(r["start"], r["end"]) for r in base["rows"]] ==
                [(r["start"], r["end"]) for r in other["rows"]], "参考稿时间轴不同，无法逐段比较")
        target = [r["text"] for r in other["rows"]]
    rows = list(decisions(base, matrix))
    lanes = [_lane(i, model, rows, target) for i, model in enumerate(matrix["models"])]
    history = _history(folder, tid, base)
    for r in rows:
        r.pop("votes")
        r["history"] = list(reversed(history[r["line"]]))
        advice = matrix["advice"].get(str(r["line"]))
        if advice:
            r["advice"] = dict(text=advice["text"], reason=advice["reason"], uncertain=advice["uncertain"])
    reviewed = len(matrix["reviewed"])
    summary = dict(total=len(rows), reviewed=reviewed, remaining=len(rows)-reviewed,
                   different=len(matrix["different"]), changed=sum(r["original"] != r["current"] for r in rows),
                   independent=len({m.casefold() for m in matrix["models"]}),
                   eligible=sum(not r["locked"] and not r["risks"] for r in rows),
                   proposedChanges=sum(r["current"] != r["proposed"] for r in rows),
                   riskCounts=dict(Counter(risk for r in rows for risk in r["risks"] if not r["locked"])))
    return dict(uid=uid, track=tid, reference=reference, summary=summary, lanes=lanes, rows=rows,
                method=METHOD + (REFERENCE if target else ""))


def _md(text):
    # ASR text and model replies are data, even in a rendered Markdown export.
    return re.sub(r"([\\\`*_{}\[\]()<>#+.!|~-])", r"\\\1", " ".join(str(text).split()))


def _rate(value):
    return "—" if value is None else f"{value}%"


def export(home, uid, tid=None, reference=None, fmt="md"):
    require(fmt in ("json", "md"), "请使用 Markdown 或 JSON")
    data = report(home, uid, tid, reference)
    if fmt == "json":
        return {"content": json.dumps(data, ensure_ascii=False, indent=2)}
    summary = data["summary"]
    body = ["# 多路对比与订正记录", "", f"节目 {uid} · 版本 {data['track']} · 参考稿 {reference or '未提供'}",
            f"共 {summary['total']} 段，已核 {summary['reviewed']} 段，待核 {summary['remaining']} 段，"
            f"分歧 {summary['different']} 段，当前文字与初稿不同 {summary['changed']} 段。", "",
            data["method"], "", "| 路 | 模型 | 综合分 | 非空段 | 非空时长 | 文字一致 | 数字一致 | 参考稿字符错误率 |",
            "|---|---|---|---|---|---|---|---|"]
    for lane in data["lanes"]:
        fields = [_rate(lane[k]) for k in ("coverage", "durationCoverage", "agreement", "numberAgreement", "cer")]
        score = lane["score"] if lane["score"] is not None else "—"
        body.append(f"| {lane['lane']} | {_md(lane['model'])} | {score} | " + " | ".join(fields) + " |")
    body += ["", "## 逐段依据", "", "原文为综合初稿。待核段和建议均须回听。"]
    for row in data["rows"]:
        body += ["", f"### {row['line']} · {stamp(row['start'])} – {stamp(row['end'])} · "
                 + ("已核" if row["locked"] else "待核"), "",
                 "- 原文　" + _md(row["original"]), "- 当前　" + _md(row["current"])]
        body += [f"- 第 {i} 路　{_md(text) or '〔空白〕'}" for i, text in enumerate(row["candidates"], 1)]
        if not row["locked"]:
            body.append("- 本机预判　" + _md(row["reason"]) + " · " + _md(row["proposed"]))
        if row.get("advice"):
            body.append("- 审校意见　" + _md(row["advice"]["reason"]) + " · " + _md(row["advice"]["text"]))
        for event in row["history"]:
            body.append(f"- {event['track']} · {_md(event['source'])}　{_md(event['before'])} → "
                        f"{_md(event['after'])} · {_md(event['reason'])}")
    return {"content": "\n".join(body) + "\n"}
