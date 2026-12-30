"""One synchronous request per local WAV. Never follow redirects or expose response bodies."""
import base64
import http.client
import json
import re
import secrets
from urllib.parse import urlsplit
from urllib.request import getproxies, proxy_bypass
from uuid import uuid4

from ..core import Problem, require
from . import APP_ID


SERVICES = {
    "doubao": dict(label="火山引擎 · 豆包", model="volc.bigasr.auc_turbo",
                   endpoint="https://openspeech.bytedance.com/api/v3/auc/bigmodel/recognize/flash",
                   hint="录音文件识别极速版，需开通对应资源。请使用豆包语音 API Key。"),
    "bailian": dict(label="阿里云百炼 · 千问", model="qwen3-asr-flash",
                    endpoint="https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions",
                    hint="默认北京公共地址。也可填写与 Key 同地域的百炼业务空间完整地址。"),
    "openai": dict(label="OpenAI", model="gpt-transcribe",
                   endpoint="https://api.openai.com/v1/audio/transcriptions",
                   hint="使用 OpenAI 的转写模型及 API Key。"),
    "compatible": dict(label="自定义 · OpenAI 兼容", model="", endpoint="",
                       hint="仅支持音频转写协议。填入可信的完整 HTTPS 接口地址和服务商提供的模型名。"),
    "review": dict(label="AI 审校 · Chat Completions", model="", endpoint="",
                   hint="只在全文审校时使用。请填写兼容 Chat Completions 的完整 HTTPS 地址和支持 JSON 的文本模型。"),
}


class Declined(Problem):
    """Known rejection. Other failures may have consumed quota."""


def validate(provider, endpoint, model):
    require(provider in SERVICES, "请选择服务商")
    require(isinstance(endpoint, str) and 0 < len(endpoint) <= 360 and
            re.fullmatch(r"https://[A-Za-z0-9.-]+(?::[1-9][0-9]{0,4})?(?:/[A-Za-z0-9._~-]+)+/?", endpoint),
            "请填写完整 HTTPS 接口地址，不含密钥、参数或账号")
    u = urlsplit(endpoint)
    host = u.hostname
    require(re.fullmatch(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}", host)
            and not set(u.path.split("/")) & {".", ".."}, "请检查服务域名与路径")
    try:
        _ = u.port
    except ValueError:
        raise Problem("端口号无效") from None
    if provider == "bailian":
        require(re.fullmatch(r"dashscope(?:-intl)?\.aliyuncs\.com|[a-z0-9-]+\.(?:cn-beijing|ap-southeast-1)\.maas\.aliyuncs\.com",
                             u.netloc) and u.path == "/compatible-mode/v1/chat/completions",
                "请填写百炼北京或新加坡的官方兼容接口地址")
        require(isinstance(model, str) and re.fullmatch(r"qwen3-asr-flash(?:-[0-9-]+)?", model),
                "此接口支持千问3-ASR-Flash 系列")
    elif provider not in ("compatible", "review"):
        require(endpoint == SERVICES[provider]["endpoint"], "服务商地址不匹配，请使用官方地址")
        if provider == "doubao":
            require(model == SERVICES[provider]["model"], "请使用极速版资源 ID")
    require(isinstance(model, str) and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9._:/-]{0,119}", model),
            "请核对模型名称")
    return u


def _connection(u, timeout):
    """Complete TLS before sending credentials. Respect the OS HTTPS proxy and exclusions."""
    client = None
    try:
        proxy = getproxies().get("https")
        if proxy and not proxy_bypass(u.hostname):
            p = urlsplit(proxy if "://" in proxy else "http://"+proxy)
            require(p.scheme == "http" and p.hostname and not p.username and not p.password,
                    "目前仅支持无需账号的 HTTP CONNECT 系统代理")
            client = http.client.HTTPSConnection(p.hostname, p.port or 80, timeout=min(12, timeout))
            client.set_tunnel(u.hostname, u.port or 443)
        else:
            client = http.client.HTTPSConnection(u.netloc, timeout=min(12, timeout))
        client.connect()
        client.sock.settimeout(timeout)
        return client
    except (OSError, ValueError, http.client.HTTPException):
        if client:
            client.close()
        raise Declined("连接失败，未发送内容。请检查地址、网络、系统代理和 HTTPS 证书") from None


def connect(config):
    u = validate(config["provider"], config["endpoint"], config["model"])
    _connection(u, 10).close()
    return {"message": "已连接到 "+u.netloc+"，证书正常。未发送密钥或音频，尚未验证模型权限和额度。"}


def review(config, instruction, packet):
    require(config["provider"] == "review", "请配置审校模型")
    u = validate("review", config["endpoint"], config["model"])
    headers = {"Content-Type": "application/json", "Authorization": "Bearer "+config["secret"]}
    payload = dict(model=config["model"], stream=False, response_format={"type": "json_object"},
                   messages=[dict(role="system", content=instruction),
                             dict(role="user", content=json.dumps(packet, ensure_ascii=False))])
    client = _connection(u, 180)
    try:
        client.request("POST", u.path, body=json.dumps(payload).encode(), headers=headers)
        response = client.getresponse()
        if response.status in (400, 401, 402, 403, 404, 413, 422, 429):
            raise Declined(f"模型拒绝审校（HTTP {response.status}），请检查密钥、模型和 JSON 支持")
        require(response.status == 200, "审校响应异常")
        result = json.loads(response.read(2_000_000))["choices"][0]
        value = result["message"]["content"]
        require(result.get("finish_reason") == "stop" and config["secret"] not in value, "审校结果不完整")
        return json.loads(value)
    finally:
        client.close()


def _payload(provider, model, key, data):
    headers = {"Content-Type": "application/json"}
    if provider == "doubao":
        headers.update({"X-Api-Key": key, "X-Api-Resource-Id": model,
                        "X-Api-Request-Id": str(uuid4()), "X-Api-Sequence": "-1"})
        body = {"user": {"uid": APP_ID}, "audio": {"data": base64.b64encode(data).decode("ascii")},
                "request": {"model_name": "bigmodel", "enable_itn": True, "enable_punc": True}}
    else:
        headers["Authorization"] = "Bearer "+key
        if provider == "bailian":
            audio = "data:audio/wav;base64,"+base64.b64encode(data).decode("ascii")
            content = [{"type": "input_audio", "input_audio": {"data": audio}}]
            body = {"model": model, "messages": [{"role": "user", "content": content}], "stream": False}
        else:
            mark = f"----{APP_ID}-{secrets.token_hex(20)}"
            headers["Content-Type"] = "multipart/form-data; boundary="+mark
            form = (f'--{mark}\r\nContent-Disposition: form-data; name="model"\r\n\r\n{model}\r\n'
                    f'--{mark}\r\nContent-Disposition: form-data; name="file"; filename="speech.wav"\r\n'
                    'Content-Type: audio/wav\r\n\r\n').encode() + data + f'\r\n--{mark}--\r\n'.encode()
            return headers, form
    return headers, json.dumps(body).encode()


def transcribe(data, config):
    provider, model, key = config["provider"], config["model"], config["secret"]
    require(provider != "review", "请选择语音模型")
    u = validate(provider, config["endpoint"], model)
    headers, body = _payload(provider, model, key, data)
    client = _connection(u, 180)
    try:
        client.request("POST", u.path, body=body, headers=headers)
        response = client.getresponse()
        status = response.status
        if status in (400, 401, 402, 403, 404, 405, 413, 415, 422, 429):
            raise Declined(f"接口拒绝请求（HTTP {status}），请核对地址、密钥、模型权限和额度")
        require(status == 200, "转写响应异常")
        if provider == "doubao":
            code = response.getheader("X-Api-Status-Code")
            if code in ("45000000", "45000001", "45000002"):
                raise Declined("豆包拒绝请求，请核对极速版资源权限、密钥和音频")
            require(code == "20000000", "豆包未确认成功")
        raw = response.read(4_000_001)
        require(len(raw) <= 4_000_000, "回执过大")
        result = json.loads(raw)
        if provider == "bailian":
            item = result["choices"][0]
            require(item.get("finish_reason") in (None, "stop"), "未收到完整转写")
            value = item["message"]["content"]
        elif provider == "doubao":
            value = result["result"]["text"]
        else:
            value = result["text"]
        require(isinstance(value, str) and key not in value and "\0" not in value
                and len(value) <= 6000, "转写文字无效")
        return " ".join(value.split())
    finally:
        client.close()
