"""Windows user vault. The endpoint, protocol and secret share one protected record."""
import json
import os
import re
from secrets import token_hex

from ..core import Problem, child, encoded, lock, require, save
from .identity import protect
from . import providers

AVAILABLE = os.name == "nt"


def public(row):
    return {k: row[k] for k in ("id", "name", "provider", "model", "endpoint", "revision")}


class Vault:
    def __init__(self, state):
        self.directory = child(state, "accounts")
        self.file = child(self.directory, "speech.dat")

    def _read(self):
        if not self.file.exists():
            return {"schema": 1, "default": "", "profiles": {}}
        try:
            require(not self.file.is_symlink() and self.file.stat().st_size <= 500_000, "文件异常")
            data = json.loads(protect(self.file.read_bytes(), True))
            rows = data["profiles"]
            require(data["schema"] == 1 and isinstance(rows, dict) and
                    (not data["default"] or data["default"] in rows
                     or data["default"].startswith("local-")), "配置异常")
            for uid, row in rows.items():
                require(uid == public(row)["id"] and row["secret"], "配置不完整")
                providers.validate(row["provider"], row["endpoint"], row["model"])
            return data
        except (KeyError, ValueError, TypeError, OSError, AttributeError):
            raise Problem("无法解密在线配置，请使用保存时的 Windows 账户。原文件已保留，本机功能仍可使用。") from None

    def _write(self, data):
        try:
            sealed = protect(encoded(data))
            require(sealed and protect(sealed, True) == encoded(data), "无法核对密文")
            save(self.file, sealed)
        except (ValueError, OSError, AttributeError):
            raise Problem("本机加密或写入失败，未保存。请检查 Windows 用户加密服务及目录权限。") from None

    def settings(self):
        out = {"services": providers.SERVICES, "profiles": [], "default": "", "error": ""}
        if not AVAILABLE:
            out["error"] = "在线配置需要 Windows 用户加密服务，仍可使用本机功能。"
            return out
        try:
            data = self._read()
            ordered = sorted(data["profiles"].values(), key=lambda r:r.get("order", 0))
            out.update(profiles=[public(x) for x in ordered], default=data["default"])
        except Problem as exc:
            out["error"] = str(exc)
        return out

    @staticmethod
    def _current(data, uid, revision):
        row = data["profiles"].get(uid)
        require(row and row["revision"] == revision, "配置已变更，请刷新后再试")
        return row

    def put(self, provider, name, endpoint, model, secret="", uid="", revision="", default=False):
        providers.validate(provider, endpoint, model)
        require(isinstance(name, str) and 1 <= len(name.strip()) <= 36 and
                not re.search(r"[\x00-\x1f<>]", name), "请填写 1 到 36 字的配置名称")
        name = name.strip()
        require(isinstance(secret, str) and isinstance(default, bool), "配置格式错误")
        with lock(self.directory):
            data = self._read()
            rows = data["profiles"]
            if uid:
                current = self._current(data, uid, revision)
                order = current.get("order", 0)
                require(provider == current["provider"], "更换服务商请新建配置")
                if not secret:
                    require((provider, endpoint) == (current["provider"], current["endpoint"]),
                            "更改服务商或地址需要重新填写密钥")
                    secret = current["secret"]
            else:
                require(len(rows) < 40, "最多保存 40 项配置")
                order = 1+max((r.get("order", 0) for r in rows.values()), default=0)
                uid = token_hex(10)
            require(12 <= len(secret) <= 512 and all(33 <= ord(c) <= 126 for c in secret),
                    "请检查 API Key 是否完整，不能含有空白字符")
            row = dict(id=uid, name=name, provider=provider, endpoint=endpoint, model=model,
                       secret=secret, revision=token_hex(12), order=order)
            for item in [*rows.values(), row]:
                require(all(item["secret"] not in s for s in (name, endpoint, model))
                        and all(secret not in item[k] for k in ("name", "endpoint", "model")),
                        "密钥只能填写在 API Key 栏")
                if item["id"] != uid:
                    require(item["name"].casefold() != name.casefold(), "该配置名已使用，请换一个便于区分的名称")
                    require((item["endpoint"], item["model"], item["secret"]) != (endpoint, model, secret),
                            "同地址、模型和密钥已保存，请直接使用原配置")
            rows[uid] = row
            if default and provider != "review":
                data["default"] = uid
            elif data["default"] == uid and provider == "review":
                data["default"] = ""
            self._write(data)
        return public(row)

    def change(self, uid, revision, action):
        with lock(self.directory):
            data = self._read()
            if action == "default":
                if not uid.startswith("local-"):
                    require(self._current(data, uid, revision)["provider"] != "review", "请选择语音模型")
                data["default"] = uid
            else:
                require(action == "remove", "操作无效")
                self._current(data, uid, revision)
                del data["profiles"][uid]
                if data["default"] == uid:
                    data["default"] = ""
            self._write(data)
        return {"default": data["default"]}

    def test(self, uid, revision):
        return providers.connect(public(self._current(self._read(), uid, revision)))

    def resolve(self, choice):
        return self._current(self._read(), choice["id"], choice["revision"])
