"""Typed transcript events. Display text alone is never evidence of a classification."""
import re

from .core import require

SPEECH = {"speech": "正常人声", "mixed": "音乐中讲话"}
EVENTS = {"music": "纯音乐", "prelude": "歌曲前奏", "intro": "片头音乐",
          "outro": "片尾音乐", "song": "歌曲", "interlude": "插曲",
          "ambient": "环境音", "effect": "音效", "silence": "静音"}
KINDS = {**SPEECH, **EVENTS}


def label(kind):
    return "【" + EVENTS[kind] + "】"


def event(row):
    return row.get("sound_kind") in EVENTS


def fields(row):
    data = {}
    if "sound_kind" in row:
        kind = row["sound_kind"]
        require(kind in KINDS and (kind in SPEECH or row["text"] == label(kind)),
                "声音类型和标记不一致，请重新核听")
        data["sound_kind"] = kind
    if "learned" in row:
        require(re.fullmatch("[a-f0-9]{18}", row["learned"]), "学习样本编号无效")
        data["learned"] = row["learned"]
    return data
