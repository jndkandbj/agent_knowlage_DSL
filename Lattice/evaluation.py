"""Repeatable, local evaluation runner for the Lattice web agent.

The default mode starts a loopback-only model fixture and executes the same
Desk.chat path used by the web application. It never reads the normal
LatticeDesk directory. Pass --online --model-config when you want to run the
same dataset against a configured provider.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path, PureWindowsPath
import platform
import tempfile
import threading
import time

from desk import Desk, Job, MODES


ROOT = Path(__file__).resolve().parent
DEFAULT_DATASET = ROOT / "examples" / "evaluation" / "basic.jsonl"


def _json(value):
    return json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True)


def _read_dataset(path):
    rows = []
    raw_lines = []
    ids = set()
    for line_number, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        raw_lines.append(line)
        try:
            row = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"数据集第 {line_number} 行不是有效 JSON：{exc.msg}") from None
        if not isinstance(row, dict) or not isinstance(row.get("id"), str) or not isinstance(row.get("question"), str):
            raise ValueError(f"数据集第 {line_number} 行需要 id 和 question 字段")
        if not row['id'].strip() or row['id'] in ids:
            raise ValueError(f"数据集第 {line_number} 行的 id 为空或重复")
        ids.add(row['id'])
        allowed = row.get('allowed_tools', [])
        if not isinstance(allowed, list) or any(tool not in ('read', 'write') for tool in allowed):
            raise ValueError('评测仅允许显式启用 read 和 write 文件工具')
        if 'write' in allowed and row.get('approve_writes') is not True:
            raise ValueError('隔离项目写入评测需要 approve_writes=true')
        if not any(row.get(key) for key in ('must_contain', 'contains', 'must_not_contain',
                                          'source_titles', 'tools', 'require_usage', 'files_equal')):
            raise ValueError(f"任务 {row['id']} 至少需要一项结果检查")
        rows.append(row)
    if not rows:
        raise ValueError("数据集没有可执行的任务")
    return rows, hashlib.sha256(("\n".join(raw_lines) + "\n").encode("utf-8")).hexdigest()


class _OfflineModel:
    def __init__(self):
        self.requests = []
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True, name="lattice-eval-model")
        self.thread.start()

    def _handler(self):
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
                owner.requests.append(payload)
                messages = payload.get("messages", [])
                user = next((str(item.get("content", "")) for item in reversed(messages)
                             if item.get("role") == "user"), "")
                # The Desk prompt includes retrieved evidence before the actual
                # question.  Route the fixture from the question suffix so an
                # evidence mention cannot change the intended answer.
                question = user.rsplit("用户提问\n", 1)[-1]
                tool_call = None
                if 'EVAL_EDIT_FILE' in question:
                    if not any(item.get('role') == 'tool' for item in messages):
                        tool_call = dict(id='eval-edit', type='function', function=dict(name='edit_file',
                            arguments=json.dumps(dict(path='note.md', old_text='版本一', new_text='版本二'), ensure_ascii=False)))
                        answer = ''
                    else:
                        answer = '已将 note.md 更新为版本二。'
                elif "不存在" in question or "证据不足" in question or "没有记录" in question:
                    answer = "根据当前资料无法确定，证据不足。"
                elif "验收" in question:
                    answer = "检索服务验收要求是命中率至少 90%，95% 的查询在 800 毫秒内返回。[1]"
                elif "内测" in question:
                    answer = "星桥项目计划于 6 月 18 日开放内测。[1]"
                else:
                    answer = "已根据当前资料完成检查。"
                frames = [
                    {"choices": [{"index": 0, "delta": {"role": "assistant", "content": answer},
                                  "finish_reason": None}]},
                    {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]},
                    {"choices": [], "usage": {"prompt_tokens": 80, "completion_tokens": 20, "total_tokens": 100}},
                ]
                if tool_call:
                    frames[0]['choices'][0]['delta'] = {'role':'assistant', 'tool_calls':[dict(index=0, **tool_call)]}
                    frames[1]['choices'][0]['finish_reason'] = 'tool_calls'
                body = "".join("data: " + json.dumps(frame, ensure_ascii=False) + "\n\n" for frame in frames)
                body += "data: [DONE]\n\n"
                encoded = body.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Content-Length", str(len(encoded)))
                self.end_headers()
                self.wfile.write(encoded)

            def log_message(self, *_):
                return

        return Handler

    @property
    def url(self):
        return f"http://127.0.0.1:{self.server.server_port}"

    def close(self):
        self.server.shutdown()
        self.thread.join(timeout=5)
        self.server.server_close()


def _model_config(path, offline):
    if offline:
        fixture = _OfflineModel()
        return fixture, dict(name="评测离线模型", provider="openai", model="evaluation-fixture",
                             url=fixture.url, api_key="evaluation-key", context_tokens=32768, output_tokens=512)
    if not path:
        raise ValueError("在线评测需要 --model-config JSON 文件，避免误把真实模型当成离线测试")
    config = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(config, dict):
        raise ValueError("模型配置必须是 JSON 对象")
    if config.get("api_key_env"):
        config["api_key"] = os.environ.get(config["api_key_env"], "")
    config.setdefault("name", "评测模型")
    config.setdefault("context_tokens", 32768)
    config.setdefault("output_tokens", 1024)
    return None, config


def _project_path(project, value):
    if not isinstance(value, str) or not value or '\0' in value or PureWindowsPath(value).drive:
        raise ValueError('评测文件必须使用项目内相对路径')
    path = (project / value.replace('\\', '/')).resolve()
    if path == project or not path.is_relative_to(project):
        raise ValueError('评测文件必须位于临时项目内')
    return path


class EvaluationJob(Job):
    def __init__(self, approve_writes=False):
        super().__init__()
        self.approve_writes = approve_writes

    def approve(self, tool, details):
        # Only explicitly enabled file tools in this case's temporary project.
        return self.approve_writes and tool in ('write_file', 'edit_file', 'undo_file_change')


def _check_case(case, answer, sources, run, project):
    checks = []
    expected = case.get("must_contain", case.get("contains", []))
    if isinstance(expected, str):
        expected = [expected]
    for value in expected:
        checks.append({"check": "must_contain", "value": value, "passed": value in answer})
    forbidden = case.get("must_not_contain", [])
    if isinstance(forbidden, str):
        forbidden = [forbidden]
    for value in forbidden:
        checks.append({"check": "must_not_contain", "value": value, "passed": value not in answer})
    for value in case.get("source_titles", []):
        checks.append({"check": "source_title", "value": value,
                       "passed": any(value.casefold() in str(item.get("title", "")).casefold() for item in sources)})
    expected_tools = case.get("tools", [])
    actual_tools = [str(item.get("name", "")) for kind, item in (run.get("events", []) if run else [])
                    if kind == "tool" and isinstance(item, dict)]
    for value in expected_tools:
        checks.append({"check": "tool_called", "value": value, "passed": value in actual_tools})
    for name, expected in case.get('files_equal', {}).items():
        path = _project_path(project, name)
        actual = path.read_text(encoding='utf-8') if path.is_file() else None
        checks.append({'check':'file_content', 'value':name, 'passed':actual == expected})
    if case.get("require_usage"):
        checks.append({"check": "reported_usage", "value": "total_tokens",
                       "passed": any(kind == "usage" and item.get("total_tokens") is not None
                                      for kind, item in (run.get("events", []) if run else []))})
    return checks, all(item["passed"] for item in checks)


def evaluate(dataset, model_config, offline=True):
    rows, dataset_hash = _read_dataset(dataset)
    fixture, config = _model_config(model_config, offline)
    start = time.perf_counter()
    result = {
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "dataset": str(Path(dataset).resolve()),
        "dataset_sha256": dataset_hash,
        "mode": "offline-fixture" if offline else "configured-model",
        "model": {key: config[key] for key in ('name', 'provider', 'model', 'context_tokens',
                  'output_tokens', 'output_parameter', 'stream_usage') if key in config},
        "environment": {"python": platform.python_version(), "system": platform.platform(), "version": "0.6"},
        "cases": [], "passed": 0, "failed": 0,
    }
    try:
        with tempfile.TemporaryDirectory(prefix="lattice-evaluation-") as temp:
            desk = Desk(Path(temp) / "data", sample=True)
            try:
                saved_model = desk.call("save_model", dict(config, type="chat", api_key=config.get("api_key", "")))
                base = next(item for item in desk.kb.list_bases() if "星桥" in item["name"])
                for number, case in enumerate(rows):
                    case_start = time.perf_counter()
                    job = EvaluationJob(case.get('approve_writes') is True)
                    record = None
                    answer = ""
                    error = ""
                    try:
                        project = (Path(temp) / f'project-{number}').resolve()
                        project.mkdir()
                        for name, text in case.get('project_files', {}).items():
                            path = _project_path(project, name)
                            path.parent.mkdir(parents=True, exist_ok=True)
                            path.write_text(text, encoding='utf-8')
                        kb_ids = [base['id']]
                        if 'documents' in case:
                            kb_ids = []
                            if case['documents']:
                                custom = desk.kb.create_base(f'任务资料-{number}', ['rag'])
                                for document in case['documents']:
                                    desk.kb.add_document(custom['id'], document['title'], document['text'])
                                kb_ids = [custom['id']]
                        agent = desk.call('save_agent', dict(name=f'评测助手-{number}', model_id=saved_model['id'],
                            kb_ids=kb_ids, modes=MODES, follow_modes=False, tools=case.get('allowed_tools', []), mcp=[]))
                        output = desk.chat(dict(agent_id=agent["id"], question=case["question"], project=str(project)), job)
                        answer = output.get("answer", "")
                        record = desk.db.get("chat_run", job.id, True)
                        messages = desk.db.messages(output["thread_id"])
                        assistant = next((item for item in reversed(messages) if item.get("run_id") == job.id
                                          and item.get("role") == "assistant"), {})
                        sources = assistant.get("sources", [])
                        checks, passed = _check_case(case, answer, sources, record, project)
                    except Exception as exc:
                        error = str(exc)
                        checks, passed, sources = [], False, []
                        record = desk.db.get('chat_run', job.id, True)
                    item = {"id": case["id"], "question": case["question"], "answer": answer,
                            "sources": sources, "checks": checks, "passed": passed,
                            "error": error, "elapsed_ms": int((time.perf_counter() - case_start) * 1000),
                            "usage": [value for kind, value in (record.get("events", []) if record else [])
                                      if kind == "usage"],
                            "budget": record.get("budget", {}) if record else {}}
                    result["cases"].append(item)
                    result["passed"] += int(passed)
                    result["failed"] += int(not passed)
            finally:
                desk.close()
    finally:
        if fixture:
            fixture.close()
    result["elapsed_ms"] = int((time.perf_counter() - start) * 1000)
    result["pass_rate"] = result["passed"] / max(1, len(result["cases"]))
    result["finished_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    return result


def markdown_report(report):
    lines = ["# Lattice 评测报告", "", f"- 本次采用 {report['mode']} 模式。",
             f"- 数据集 SHA256 为 `{report['dataset_sha256']}`。",
             f"- 共 {len(report['cases'])} 项，通过 {report['passed']} 项，通过率 {report['pass_rate']:.0%}。",
             f"- 总耗时 {report['elapsed_ms']} ms。", "", "| 任务 | 结果 | 耗时 | 说明 |", "| --- | --- | ---: | --- |"]
    for case in report["cases"]:
        detail = case["error"] or ", ".join(f"{item['check']}={item['passed']}" for item in case["checks"])
        lines.append(f"| `{case['id']}` | {'通过' if case['passed'] else '失败'} | {case['elapsed_ms']} ms | {detail} |")
    lines += ["", "## 阅读方式", "", "通过率只说明数据集中的自动检查结果。来源检查会核对命中的来源标题，不能替代人工判断证据是否真的支持答案。未报告 token 时显示为空，不估算费用。", "", "## 扩充回归集", "", "复制 `examples/evaluation/basic.jsonl` 中的一行，改写 `id`、`question` 和 `must_contain`。工具任务可增加 `tools`，来源任务可增加 `source_titles`。先用离线模式确认流程，再用 `--online --model-config` 对选定模型复测。"]
    return "\n".join(lines) + "\n"


def main(argv=None):
    # Evaluation CLI never exports traces, even if the web service enables it.
    os.environ['LATTICE_AGENTS_TRACING'] = '0'
    parser = argparse.ArgumentParser(description="运行 Lattice 的可重复任务评测")
    parser.add_argument("--dataset", type=Path, default=DEFAULT_DATASET)
    parser.add_argument("--report", type=Path, help="JSON 报告路径，默认写入 reports/")
    parser.add_argument("--markdown", type=Path, help="Markdown 报告路径")
    parser.add_argument("--model-config", type=Path, help="在线模型 JSON 配置，需要同时提供 --online")
    parser.add_argument("--online", action="store_true", help="使用 --model-config 指定的模型")
    args = parser.parse_args(argv)
    if args.online and not args.model_config:
        parser.error("--online 必须同时提供 --model-config")
    try:
        report = evaluate(args.dataset, args.model_config, offline=not args.online)
    except Exception as exc:
        print(f"评测失败，{exc}", flush=True)
        return 1
    stamp = time.strftime("%Y%m%d-%H%M%S")
    report_path = args.report or ROOT / "reports" / f"evaluation-{stamp}.json"
    markdown_path = args.markdown or report_path.with_suffix(".md")
    report_path.parent.mkdir(parents=True, exist_ok=True)
    markdown_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(_json(report) + "\n", encoding="utf-8")
    markdown_path.write_text(markdown_report(report), encoding="utf-8")
    print(f"JSON 报告已保存到 {report_path}")
    print(f"Markdown 报告已保存到 {markdown_path}")
    print(f"通过 {report['passed']}/{len(report['cases'])} 项，通过率 {report['pass_rate']:.0%}")
    return 0 if report["failed"] == 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())
