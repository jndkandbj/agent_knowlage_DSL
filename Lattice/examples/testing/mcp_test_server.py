"""Read-only MCP demo whose tool results make invocation easy to verify."""
import json
import sys

if hasattr(sys.stdout, 'reconfigure'):
    sys.stdout.reconfigure(encoding='utf-8')

ITEMS = {
    "alpha": {"id": "alpha", "name": "示例条目 Alpha", "status": "可用", "score": 92},
    "beta": {"id": "beta", "name": "示例条目 Beta", "status": "待检查", "score": 76},
    "gamma": {"id": "gamma", "name": "示例条目 Gamma", "status": "已完成", "score": 100},
}

TOOLS = [
    {
        "name": "analyze_demo_text",
        "description": "分析一段中文测试文本，返回字符数、命中标签、优先级和建议。结果含 MCP_DEMO_EXECUTED 标记，可确认本地 MCP 工具已实际运行。",
        "inputSchema": {
            "type": "object",
            "properties": {"text": {"type": "string", "minLength": 1, "maxLength": 2000}},
            "required": ["text"],
            "additionalProperties": False,
        },
    },
    {
        "name": "list_demo_items",
        "description": "列出 MCP 测试服务中的静态演示条目。无需参数。",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "lookup_demo_item",
        "description": "按 alpha、beta 或 gamma 查询一条静态演示记录。",
        "inputSchema": {
            "type": "object",
            "properties": {"item_id": {"type": "string", "enum": list(ITEMS)}},
            "required": ["item_id"],
            "additionalProperties": False,
        },
    },
]


def text_result(value, structured=None, is_error=False):
    result = {"content": [{"type": "text", "text": json.dumps(value, ensure_ascii=False)}]}
    if structured is not None:
        result["structuredContent"] = structured
    if is_error:
        result["isError"] = True
    return result


def analyze_demo_text(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 2000:
        return text_result({"error": "text 需要是 1 到 2000 个字符的非空字符串。"}, is_error=True)
    groups = {
        "authentication": ("登录", "账号", "密码", "认证"),
        "error": ("错误", "报错", "失败", "异常", "崩溃"),
        "payment": ("支付", "付款", "订单", "退款"),
        "urgent": ("紧急", "马上", "阻塞", "无法使用"),
    }
    tags = [tag for tag, words in groups.items() if any(word in value for word in words)]
    if "urgent" in tags:
        priority, recommendation = "高", "优先复现并检查最近一次变更。"
    elif "error" in tags:
        priority, recommendation = "中", "记录复现步骤并检查相关错误日志。"
    else:
        priority, recommendation = "低", "补充预期结果和复现步骤。"
    result = {
        "marker": "MCP_DEMO_EXECUTED",
        "source": "本地测试 MCP",
        "character_count": len(value),
        "non_whitespace_count": sum(not char.isspace() for char in value),
        "matched_tags": tags,
        "priority": priority,
        "recommendation": recommendation,
        "analyzed_text": value,
    }
    return text_result(result, result)


def handle(message):
    if not isinstance(message, dict) or message.get("jsonrpc") != "2.0":
        return None
    method = message.get("method")
    params = message.get("params") or {}
    if method == "notifications/initialized":
        return None
    if method == "initialize":
        return {
            "protocolVersion": "2025-06-18",
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "lattice-visible-demo-mcp", "version": "1.1.0"},
            "instructions": "只处理本地输入并返回演示结果，不访问网络、文件或系统命令。",
        }
    if method == "ping":
        return {}
    if method == "tools/list":
        return {"tools": TOOLS}
    if method == "tools/call":
        name = params.get("name")
        args = params.get("arguments") or {}
        if name == "analyze_demo_text":
            return analyze_demo_text(args.get("text"))
        if name == "list_demo_items":
            items = list(ITEMS.values())
            return text_result({"marker": "MCP_DEMO_EXECUTED", "items": items}, {"items": items})
        if name == "lookup_demo_item":
            item = ITEMS.get(args.get("item_id"))
            if item is None:
                return text_result({"error": "未知条目，请选择 alpha、beta 或 gamma。"}, is_error=True)
            return text_result({"marker": "MCP_DEMO_EXECUTED", **item}, {"item": item})
        return text_result({"error": f"未知工具：{name}"}, is_error=True)
    return None


def reply(request_id, result=None, error=None):
    message = {"jsonrpc": "2.0", "id": request_id}
    message["error" if error else "result"] = error if error else result
    sys.stdout.write(json.dumps(message, ensure_ascii=False, separators=(",", ":")) + "\n")
    sys.stdout.flush()


def main():
    for raw_line in sys.stdin.buffer:
        message = None
        try:
            message = json.loads(raw_line.decode("utf-8"))
            result = handle(message)
            if isinstance(message, dict) and "id" in message and result is not None:
                reply(message["id"], result=result)
        except (UnicodeDecodeError, json.JSONDecodeError):
            reply(None, error={"code": -32700, "message": "Parse error"})
        except Exception as exc:
            request_id = message.get("id") if isinstance(message, dict) else None
            reply(request_id, error={"code": -32603, "message": str(exc)})


if __name__ == "__main__":
    main()



