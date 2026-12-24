"""Read an OpenAI-compatible catalog using an explicitly selected saved profile."""
from http import client
import json
from urllib.parse import urlsplit

import engine
from model_http import USER_AGENT, http_error

MAX_RESPONSE = 4 * 1024 * 1024
MAX_MODELS = 10000


def base_url(config):
    base = (config.get("url") or "https://api.openai.com/v1").rstrip("/")
    for suffix in ("/chat/completions", "/audio/transcriptions", "/embeddings", "/rerank", "/models"):
        if base.endswith(suffix):
            base = base[:-len(suffix)]
            break
    return base


def discover(config):
    if config.get("provider") != "openai":
        raise ValueError("模型发现目前支持 OpenAI 兼容协议，其他协议请手动添加模型")
    base = base_url(config)
    _, _, key, endpoint, _ = engine._endpoint(dict(config, url=base))
    parts = urlsplit(endpoint.removesuffix("/chat/completions") + "/models")
    headers = {"Accept": "application/json", "User-Agent": USER_AGENT}
    if key:
        headers["Authorization"] = "Bearer " + key
    transport = client.HTTPSConnection if parts.scheme == "https" else client.HTTPConnection
    connection = transport(parts.hostname, parts.port or (443 if parts.scheme == "https" else 80), timeout=30)
    try:
        # HTTPConnection does not follow redirects, so credentials stay at this origin.
        connection.request("GET", parts.path, headers=headers)
        with connection.getresponse() as response:
            if not 200 <= response.status < 300:
                try:
                    raw = response.read(8193)
                except (OSError, client.HTTPException):
                    raw = b""
                raise http_error(response.status, raw, key)
            raw = response.read(MAX_RESPONSE + 1)
    except (OSError, client.HTTPException, ValueError, OverflowError):
        raise RuntimeError("获取模型列表失败或超时，请检查服务地址、网络和证书") from None
    finally:
        connection.close()
    if len(raw) > MAX_RESPONSE:
        raise RuntimeError("模型列表过大，请手动添加所需模型")
    try:
        payload = json.loads(raw.decode("utf-8-sig"))
    except (ValueError, RecursionError):
        raise RuntimeError("服务未返回有效的模型列表，请确认支持 GET /models") from None
    rows = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(rows, list) or len(rows) > MAX_MODELS:
        raise RuntimeError("模型列表格式无效，请手动添加模型")
    models = {}
    for row in rows:
        ident = row.get("id") if isinstance(row, dict) else None
        if (not isinstance(ident, str) or not ident.strip() or ident != ident.strip()
                or len(ident) > 256 or not ident.isprintable() or (key and key in ident)):
            continue
        owner = row.get("owned_by", "")
        if not isinstance(owner, str) or (key and key in owner):
            owner = ""
        models[ident] = dict(id=ident, owned_by=owner[:100])
    if rows and not models:
        raise RuntimeError("服务没有返回有效的模型 ID，请手动添加模型")
    if payload.get("has_more") or payload.get("next_page"):
        raise RuntimeError("服务返回了分页列表，请手动添加模型，或使用可返回完整列表的兼容接口")
    return sorted(models.values(), key=lambda item: item["id"].casefold())
