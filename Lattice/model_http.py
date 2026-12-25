"""Bounded, credential-redacted diagnostics shared by model transports."""

import json
import re
import unicodedata


USER_AGENT = "Lattice/0.6"
MAX_ERROR_BYTES = 8192
_MAX_ERROR_TEXT = 900
_HINTS = {
    400: "请检查模型、上下文长度及接口兼容性",
    401: "请检查 API 密钥",
    403: "访问被拒绝，请检查服务权限",
    404: "请检查基础地址及模型 ID",
    429: "请检查额度或稍后重试",
    502: "模型网关或其上游服务异常，请稍后重试或联系服务商",
    503: "模型服务暂时不可用，请稍后重试或联系服务商",
    504: "模型上游响应超时，请稍后重试或联系服务商",
}


def _clean(value, key):
    text = value.replace(key, "[密钥已隐藏]") if key else value
    text = re.sub(r"(?i)\bBearer\s+[^\s,;\"'<>]+", "Bearer [密钥已隐藏]", text)
    text = re.sub(r"(?i)\b(?:api[-_ ]?key|access[-_ ]?token|authorization|password|secret)"
                  r"\s*[\"']?\s*[:=]\s*(?:[\"'][^\"']*[\"']|[^\s,;<>]+)",
                  "凭据=[密钥已隐藏]", text)
    text = re.sub(r"\bsk-[A-Za-z0-9_-]{12,}", "[密钥已隐藏]", text)
    # Error messages sometimes repeat URLs with userinfo or query credentials.
    text = re.sub(r"(?i)https?://[^\s<>\"']+", "[地址已隐藏]", text)
    text = "".join(" " if unicodedata.category(char).startswith("C") else char for char in text)
    return " ".join(text.split())


def http_error(status, raw, key=""):
    """Return a safe error from at most 8 KiB of an untrusted HTTP body.

    Transports must bound the read itself. No response headers, arbitrary JSON
    fields, HTML pages, or redirect bodies are returned to callers.
    """
    prefix = f"模型服务 HTTP {status}，"
    if 300 <= status < 400:
        return RuntimeError(prefix + "不允许重定向，请填写最终地址")
    hint = _HINTS.get(status, "请检查服务配置")
    if isinstance(raw, bytes):
        raw = raw[:MAX_ERROR_BYTES].decode("utf-8-sig", "replace")
    elif isinstance(raw, str):
        raw = raw[:MAX_ERROR_BYTES]
    else:
        raw = ""
    stripped = raw.lstrip("\ufeff \t\r\n")
    if stripped.startswith("<"):
        return RuntimeError(prefix + hint + "，服务返回了网页或访问验证页面")
    try:
        payload = json.loads(stripped)
    except (ValueError, RecursionError):
        return RuntimeError(prefix + hint)
    if not isinstance(payload, dict):
        return RuntimeError(prefix + hint)
    nested = payload.get("error")
    nested = nested if isinstance(nested, dict) else {}
    codes = [source.get(field) for source, fields in (
        (nested, ("code", "type")),
        (payload, ("code", "error_code", "error_name")),
    ) for field in fields]
    if any(code == "API_KEY_DISABLED" for code in codes):
        return RuntimeError(prefix + "API 密钥已停用，请在服务商控制台启用或更换密钥（API_KEY_DISABLED）")
    if any(code in (1010, "1010", "browser_signature_banned") for code in codes
           if isinstance(code, (str, int))):
        return RuntimeError(prefix + "客户端标识被服务拒绝，请联系服务商检查访问防护规则（Cloudflare 1010）")
    details = []
    for value in codes:
        if isinstance(value, (str, int)) and not isinstance(value, bool):
            safe = _clean(str(value), key)[:128]
            if safe and safe not in details:
                details.append(safe)
    for source, fields in ((nested, ("message",)), (payload, ("message", "detail", "title"))):
        for field in fields:
            value = source.get(field)
            if isinstance(value, str):
                safe = _clean(value, key)[:500]
                if safe and safe not in details:
                    details.append(safe)
    message = prefix + hint
    if details:
        message += "。服务返回 " + " · ".join(details)
    return RuntimeError(message[:_MAX_ERROR_TEXT])
