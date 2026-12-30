"""Verify an archived reading without importing the renderer or personal delivery adapters."""
import json
import re

from .core import child, digest, encoded, fingerprint, read, require

ROLES = ("订正版原文.md", "读后感.md", "思维导图.png")


def show(folder, rid):
    require(re.fullmatch(r"[0-9a-f]{16}", rid), "整理版本无效")
    report = read(child(folder, "reports", rid+".json"))
    edition = child(folder, "editions", rid)
    data = read(child(edition, "input", "analysis.json"))
    require(rid == report["report"] == digest(encoded(data))[:16]
            and data["model"] == report["model"] and data["track"] == report["track"]
            and data["media"] == report["media"] and data["id"] == folder.name, "整理版本绑定不一致")
    directory = child(edition, "output", report["prefix"])
    manifest = child(directory, ".reading.json")
    require(fingerprint(manifest) == report["manifest"], "成品清单已变化")
    index = read(manifest)
    require(index["prefix"] == directory.name and len(index["hashes"]) == len(ROLES),
            "目录与交付清单不匹配")
    paths = [child(directory, f"{directory.name} - {role}") for role in ROLES]
    for path, expected in zip(paths, index["hashes"]):
        require(fingerprint(path) == expected, "交付文件已变化，需要重新核对版本")
    revision = digest(json.dumps(index, sort_keys=True, ensure_ascii=False).encode())[:12]
    require(revision == report["revision"] and index["url"] == data["source"],
            "成品对应的来源或版本变化")
    return {**report, "id": folder.name, "message": index["message"], "url": index["url"],
            "files": list(map(str, paths)), "hashes": index["hashes"], "archived": True}
