"""Desktop integration against isolated local databases and a loopback model."""

import base64
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from desk import Desk, Job, MODES, TOOLS
from storage import secret

if __package__:
    from .test_engine import TOKEN, action, fake_model, final
else:
    from test_engine import TOKEN, action, fake_model, final


class DesktopIntegration(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, LATTICE_EMBED_BASE_URL="", LATTICE_EMBED_MODEL="", LATTICE_EMBED_API_KEY="")
        env.start()
        self.addCleanup(env.stop)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.desk = Desk(self.home / "data")
        self.addCleanup(lambda: self.desk.close())
        self.project = self.home / "project"
        self.project.mkdir()
        self.seed = self.desk.call("state", {})
        self.kb = self.seed["bases"][0]["id"]
        self.aid = next(a["id"] for a in self.seed["agents"] if a["name"] == "资料助手")

    def poll(self, job, respond=None):
        end = time.monotonic() + 25
        seen = set()
        while time.monotonic() < end:
            report = self.desk.call("poll", job)
            if report["state"] != "running":
                return report
            pending = report["approval"]
            if pending and pending["id"] not in seen:
                seen.add(pending["id"])
                accepted = respond(pending) if respond else False
                self.desk.call("respond", dict(job, request=pending["id"], accepted=accepted))
            time.sleep(0.015)
        self.desk.call("cancel", job)
        self.fail("任务未按时完成")

    def kb_op(self, op, *args):
        return self.desk.call("kb", {"fn": op, "args": list(args)})

    def other_base(self):
        other = self.kb_op("create_base", "乙项目")["id"]
        src = "# 星桥项目\n星桥项目计划于 12 月 25 日内测。\n星桥项目依赖紫色服务。\n"
        self.kb_op("import_file", other, "另一份.md", base64.b64encode(src.encode()).decode())
        return other

    def model_agent(self, config, **overrides):
        cfg = dict(config, name="回环服务", api_key=TOKEN if os.name == "nt" else "")
        model = self.desk.call("save_model", cfg)
        data = dict(name="模型助手", model_id=model["id"], kb_ids=[self.kb], modes=MODES,
                    tools=TOOLS, mcp=[{"name": "example", "command": "node.exe", "args": ["example.js"]}])
        data.update(overrides)
        return self.desk.call("save_agent", data)

    def test_shared_mcp_resolves_at_each_turn_and_preserves_custom_servers(self):
        shared = self.desk.call("save_mcp", dict(name="shared", command="node.exe", args=["a b.js"]))
        with fake_model(final(), final(), final()) as (cfg, records):
            agent = self.model_agent(cfg, tools=[], mcp_ids=[shared["id"]])
            self.assertEqual([s["name"] for s in agent["mcp"]], ["example"])
            self.assertEqual(self.desk.state()["mcp_servers"], [shared])
            with self.assertRaisesRegex(ValueError, "绑定"):
                self.desk.call("remove", dict(kind="mcp", id=shared["id"]))
            with self.assertRaisesRegex(ValueError, "重名"):
                self.desk.call("save_mcp", dict(shared, name="example"))
            with self.assertRaisesRegex(ValueError, "重复"):
                self.desk.call("save_agent", dict(agent, mcp=[dict(name="Shared", command="test")]))
            with self.assertRaises(ValueError):
                self.desk.call("save_agent", dict(agent, mcp_ids=["missing"]))
            question = dict(agent_id=agent["id"], project=str(self.project), question="可用服务")
            for name, enabled in [("shared", True), ("new", False), ("new", True)]:
                self.desk.call("save_mcp", dict(shared, name=name, enabled=enabled))
                self.desk.chat(question, Job())
                schema = records[-1][2]["tools"][0]["function"]["parameters"]
                self.assertEqual(schema["properties"]["server"]["enum"], ["example"] + ([name] if enabled else []))
            self.desk.call("save_agent", dict(agent, mcp_ids=[]))
            self.desk.call("remove", dict(kind="mcp", id=shared["id"]))
            self.assertEqual(self.desk.state()["mcp_servers"], [])

    def test_project_skill_toggle_and_edit_conflict(self):
        def skill(op, **kwargs):
            return self.desk.call("skills", dict(project=str(self.project), name="review", op=op, **kwargs))

        version = skill("save", content="# 审核\n")["version"]
        target = self.project / ".agents" / "skills" / "review" / "SKILL.md"
        self.assertEqual(skill("get")["content"], "# 审核\n")
        with self.assertRaisesRegex(ValueError, "已存在"):
            skill("save", content="duplicate")
        target.write_text("由外部编辑器修改", encoding="utf8")
        for op in ("save", "remove"):
            with self.assertRaisesRegex(ValueError, "已变更"):
                skill(op, content="stale", version=version)
        version = skill("get")["version"]
        next_version = skill("save", version=version, content="检查项目记录")["version"]
        guide = ("read_skill", {"name": "review"})
        with fake_model(action(("list_skills", {}), guide), final(), action(guide), final()) as (cfg, records):
            agent = self.model_agent(cfg, tools=["skills"])
            question = dict(agent_id=agent["id"], project=str(self.project), question="读取指南")
            skill("toggle", version=next_version, enabled=False)
            self.desk.close()
            self.desk = Desk(self.home / "data")
            self.assertFalse(skill("list")["items"][0]["enabled"])
            self.desk.chat(question, Job())
            results = [m["content"] for m in records[1][2]["messages"] if m["role"] == "tool"]
            self.assertNotIn("review", results[0])
            self.assertIn("未找到", results[1])
            skill("toggle", version=next_version, enabled=True)
            self.desk.chat(question, Job())
            self.assertIn("检查项目记录", records[3][2]["messages"][-1]["content"])
        sidecar = target.with_name("notes.md")
        sidecar.write_text("keep")
        skill("remove", version=next_version)
        self.assertFalse(target.exists())
        self.assertEqual(sidecar.read_text(), "keep")

    def test_agent_resources_bind_independently_and_run_bound_agents_and_flows(self):
        with fake_model(None) as (cfg, _):
            skill = self.desk.call("skills", {"op": "save", "name": "review", "content": "# 复核\n检查结论"})
            flow = self.desk.call("save_flow", {"name": "绑定流程", "script": "result = question.upper()"})
            model = self.desk.call("save_model", dict(cfg, name="Agent 资源测试模型", api_key=TOKEN if os.name == "nt" else ""))
            child = self.desk.call("save_agent", dict(
                name="子助手", model_id=model["id"], kb_ids=[self.kb], modes=MODES,
                tools=[], mcp=[], mcp_ids=[], skill_ids=[skill["id"]]))
            parent = self.desk.call("save_agent", dict(
                name="协调助手", model_id=model["id"], kb_ids=[self.kb], modes=MODES,
                tools=[], mcp=[], mcp_ids=[], skill_ids=[], child_agent_ids=[child["id"]],
                flow_ids=[flow["id"]]))

        with fake_model(action(("ask_agent", {"agent": child["id"], "prompt": "核对"})),
                        action(("read_skill", {"name": "review"})), final("子 Agent 已完成"),
                        action(("run_workflow", {"workflow": flow["id"], "question": "hello"})),
                        final("父 Agent 已完成")) as (runtime_cfg, records):
            model = self.desk.call("save_model", dict(runtime_cfg, id=model["id"], api_key=TOKEN if os.name == "nt" else "",
                                                       name="Agent 资源测试模型"))
            parent = self.desk.call("save_agent", dict(parent, model_id=model["id"]))
            self.assertEqual(parent["child_agent_ids"], [child["id"]])
            self.assertEqual(parent["flow_ids"], [flow["id"]])
            self.assertEqual(parent["mcp_ids"], [])
            self.assertEqual(parent["skill_ids"], [])
            self.assertEqual(child["skill_ids"], [skill["id"]])
            with self.assertRaisesRegex(ValueError, "绑定"):
                self.desk.call("remove", {"kind": "flow", "id": flow["id"]})
            with self.assertRaisesRegex(ValueError, "子 Agent"):
                self.desk.call("remove", {"kind": "agent", "id": child["id"]})

            job = Job()
            job.approve = lambda name, details: name == "run_workflow" and flow["id"] in details
            answer = self.desk.chat({"agent_id": parent["id"], "question": "请委派核对并整理"}, job)
            self.assertEqual(answer["answer"], "父 Agent 已完成")
            self.assertIn("检查结论", records[2][2]["messages"][-1]["content"])
            workflow_tool = next(tool["function"] for tool in records[3][2]["tools"]
                                 if tool["function"]["name"] == "run_workflow")
            self.assertEqual(workflow_tool["parameters"]["properties"]["workflow"]["enum"], [flow["id"]])
            self.assertEqual(self.desk.call("run_detail", {"id": job.id})["result"], "HELLO")

            # Binding data is validated against the current catalogs and cycles are rejected.
            with self.assertRaisesRegex(ValueError, "循环"):
                self.desk.call("save_agent", dict(child, child_agent_ids=[parent["id"]]))

    def test_bound_workflow_executes_after_approval_without_project(self):
        with fake_model(None) as (cfg, records):
            flow = self.desk.call("save_flow", {"name": "文本整理", "script": "result = question.upper()"})
            agent = self.model_agent(cfg, name="工作流助手", tools=[], mcp=[], mcp_ids=[], skill_ids=[],
                                     flow_ids=[flow["id"]])
        with fake_model(action(("run_workflow", {"workflow": flow["id"], "question": "hello"})),
                        final("流程已完成")) as (cfg, records):
            model = self.desk.call("save_model", dict(cfg, name="工作流调用模型", api_key=TOKEN if os.name == "nt" else ""))
            agent = self.desk.call("save_agent", dict(agent, model_id=model["id"]))
            job = Job()
            job.approve = lambda name, details: name == "run_workflow" and flow["id"] in details
            result = self.desk.chat({"agent_id": agent["id"], "question": "整理文本"}, job)
            self.assertEqual(result["answer"], "流程已完成")
            self.assertIn("HELLO", self.desk.call("run_detail", {"id": job.id})["result"])
            self.assertEqual(records[0][2]["tools"][0]["function"]["parameters"]["properties"]["workflow"]["enum"],
                             [flow["id"]])

    def test_skill_sources_and_project_boundaries(self):
        data = dict(project=str(self.project), op="save", name="安全检查", content="示例")
        for extra in [dict(name="../escape"), dict(name="."), dict(name=r"child\path"), dict(name="CON"),
                      dict(project="."), dict(source="other"), dict(name=".git"), dict(content=" ")]:
            with self.assertRaises(ValueError):
                self.desk.call("skills", dict(data, **extra))
        for source in (".agents/skills", "skills"):
            self.desk.call("skills", dict(data, source=source))
        items = self.desk.call("skills", dict(data, op="list"))["items"]
        self.assertEqual([i["shadowed"] for i in items], [False, True])
        self.desk.call("skills", dict(data, op="toggle", enabled=False, version=items[0]["version"]))
        self.assertFalse(self.desk.call("skills", dict(data, op="list"))["items"][1]["shadowed"])

    def test_skill_management_rejects_linked_directories(self):
        outside = self.home / "outside"
        outside.mkdir()
        guide = outside / "SKILL.md"
        guide.write_text("keep outside", encoding="utf-8")
        skills = self.project / ".agents" / "skills"
        skills.mkdir(parents=True)
        link = skills / "linked"
        try:
            link.symlink_to(outside, target_is_directory=True)
        except OSError:
            if os.name != "nt":
                self.skipTest("当前设备不允许创建符号链接")
            import _winapi
            _winapi.CreateJunction(str(outside), str(link))
        data = dict(project=str(self.project), name="linked")
        self.assertEqual(self.desk.call("skills", dict(data, op="list"))["items"], [])
        for op in ("get", "save", "remove", "toggle"):
            with self.subTest(op=op), self.assertRaisesRegex(ValueError, "链接"):
                self.desk.call("skills", dict(data, op=op, content="replace", enabled=False))
        self.assertEqual(guide.read_text(encoding="utf-8"), "keep outside")

    def test_binding_source_modes_rebind_and_reopen(self):
        other = self.other_base()
        agent = self.desk.call("save_agent", dict(name="发布顾问", model_id="local", kb_ids=[self.kb], modes=MODES))
        ask = dict(agent_id=agent["id"], question="星桥项目依赖什么，什么时候内测？")
        first = self.poll(self.desk.call("chat", ask))
        self.assertEqual(first["state"], "done", first["error"])
        self.assertIn("6 月 18 日", first["out"]["answer"])
        self.assertNotIn("12 月 25 日", first["out"]["answer"])
        thread = first["out"]["thread_id"]
        previous = self.desk.call("messages", {"id": thread})
        self.assertEqual([r["role"] for r in previous], ["user", "assistant"])
        self.assertTrue(all(r["kb_id"] == self.kb for r in previous[-1]["sources"]))
        self.assertEqual({r["mode"] for r in previous[-1]["sources"]}, set(MODES))
        self.desk.call("save_agent", dict(agent, kb_ids=[other], modes=["rag"]))
        with self.assertRaisesRegex(ValueError, "新建对话"):
            self.desk.chat(dict(ask, thread_id=thread), Job())
        with self.assertRaisesRegex(ValueError, "绑定"):
            self.kb_op("delete_base", other)
        self.desk.close()
        self.desk = Desk(self.home / "data")
        self.assertEqual(len(self.desk.state()["bases"]), 2)
        second = self.desk.chat(ask, Job())
        self.assertIn("12 月 25 日", second["answer"])
        self.assertNotIn("6 月 18 日", second["answer"])
        self.assertNotEqual(second["thread_id"], thread)

    def test_multi_turn_cloud_context_with_scoped_sources(self):
        self.other_base()
        with fake_model(final("首答 [1]"), final("追问答复 [1]")) as (cfg, records):
            agent = self.model_agent(cfg, tools=[], mcp=[])
            one = self.desk.chat({"agent_id": agent["id"], "question": "星桥项目何时内测？"}, Job())
            two = self.desk.chat({"agent_id": agent["id"], "thread_id": one["thread_id"],
                                  "question": "试用多久？"}, Job())
            self.assertEqual(two["thread_id"], one["thread_id"])
            self.assertEqual(len(records), 2)
            request = json.dumps(records[0][2], ensure_ascii=False)
            self.assertIn("6 月 18 日", request)
            self.assertNotIn("12 月 25 日", request)
            self.assertIn("首答 [1]", str(records[1][2]["messages"]))
            self.assertEqual([t['function']['name'] for t in records[1][2]['tools']], ['search_knowledge'])
            saved = self.desk.call("messages", {"id": one["thread_id"]})
            self.assertEqual(len(saved), 4)
            self.assertNotIn(TOKEN, repr(saved))
            if os.name == "nt":
                self.assertEqual(records[0][1]["Authorization"], "Bearer " + TOKEN)
            with self.assertRaisesRegex(ValueError, "使用"):
                self.desk.call("remove", dict(kind="model", id=agent["model_id"]))

    def test_new_chat_model_is_selected_once_and_pinned_to_thread(self):
        with fake_model(final("第一轮"), final("第二轮"), final("第三轮")) as (cfg, records):
            agent = self.model_agent(cfg, tools=[], mcp=[])
            alternate = self.desk.call("save_model", dict(cfg, name="备用对话模型", model="second-model", api_key=TOKEN if os.name == "nt" else ""))
            first = self.desk.chat({"agent_id": agent["id"], "model_id": alternate["id"],
                                    "question": "用备用模型开始"}, Job())
            self.assertEqual(self.desk.db.get("thread", first["thread_id"])["model_id"], alternate["id"])
            second = self.desk.chat({"agent_id": agent["id"], "model_id": agent["model_id"],
                                     "thread_id": first["thread_id"], "question": "继续原模型"}, Job())
            self.assertEqual(second["thread_id"], first["thread_id"])
            self.assertEqual([record[2]["model"] for record in records], ["second-model", "second-model"])
            self.desk.chat({"agent_id": agent["id"], "model_id": agent["model_id"],
                            "thread_id": first["thread_id"], "question": "请求切回 Agent 模型"}, Job())
            self.assertEqual([record[2]["model"] for record in records],
                             ["second-model", "second-model", "second-model"])

    @unittest.skipUnless(os.name == "nt", "DPAPI is a Windows feature")
    def test_embedding_settings_roundtrip_and_removal(self):
        config = dict(enabled=True, url="https://example.invalid/v1", model="demo-embed")
        with patch("knowledge.urllib.request.build_opener") as network:
            self.desk.call("save_embedding", dict(config, api_key=TOKEN))
            info = self.desk.state()
            self.assertTrue(info["embeddings"])
            self.assertTrue(info["embedding"]["has_key"])
            self.assertNotIn(TOKEN, repr(info))
            self.desk.call("save_embedding", config)
            with self.assertRaisesRegex(ValueError, "密钥"):
                self.desk.call("save_embedding", dict(config, url="https://changed.invalid"))
            self.desk.close()
            self.desk = Desk(self.home / "data")
            self.assertEqual(self.desk.kb._embedder.key, TOKEN)
            self.assertEqual(self.desk.kb._embedder.model, config["model"])
            self.desk.call("save_embedding", {"enabled": False})
            self.desk.close()
            with patch.dict(os.environ, LATTICE_EMBED_BASE_URL=config["url"], LATTICE_EMBED_MODEL="env"):
                self.desk = Desk(self.home / "data")
                self.assertFalse(self.desk.state()["embeddings"])
                self.assertNotIn("key", self.desk.db.get("meta", "embedding"))
            network.assert_not_called()

    @unittest.skipUnless(os.name == "nt", "DPAPI is a Windows feature")
    def test_dpapi_save_update_and_channel_binding(self):
        with fake_model() as (cfg, records):
            agent = self.model_agent(cfg)
            raw = self.desk.db.get("model", agent["model_id"])
            self.assertNotEqual(raw["key"], TOKEN)
            self.assertEqual(secret(raw["key"], True), TOKEN)
            state = self.desk.state()
            self.assertNotIn(TOKEN, repr(state))
            self.assertNotIn(raw["key"], repr(state))
            model = next(m for m in state["models"] if m["id"] == raw["id"])
            self.assertTrue(model["has_key"])
            self.desk.call("save_model", dict(model, name="改名"))
            with self.assertRaisesRegex(ValueError, "密钥"):
                self.desk.call("save_model", dict(model, url="https://example.invalid/v1"))
            self.assertFalse(records)
            self.desk.call("save_model", dict(model, clear_key=True))
            self.assertFalse(self.desk.db.get("model", model["id"])["key"])
            channel = dict(action="save", kind="wechat", agent_id=agent["id"], allowed=["subscriber"],
                           token=TOKEN, port=11328)
            reply = self.desk.call("channels", channel)
            self.assertNotIn(TOKEN, repr(reply))
            self.assertIn(agent["id"], self.desk.links.bound_ids())
            saved = self.desk.db.get("channel", "wechat")
            self.assertEqual(secret(saved["token"], True), TOKEN)
            self.assertNotIn(TOKEN, str(saved))
            with self.assertRaisesRegex(ValueError, "渠道"):
                self.desk.call("remove", {"kind": "agent", "id": agent["id"]})
            self.desk.call("channels", {"action": "clear", "kind": "wechat"})
            self.assertNotIn(agent["id"], self.desk.links.bound_ids())

    def test_channels_no_desktop_tools_or_mixed_context(self):
        with fake_model(final("用户甲答复"), final("用户乙答复"), final("继续甲")) as (cfg, records):
            agent = self.model_agent(cfg)
            aid = agent["id"]
            self.desk.call("channels", dict(action="save", kind="ilink", agent_id=aid, allowed=[]))
            self.assertIn(aid, self.desk.links.bound_ids())
            self.assertEqual(self.desk.external_ask(aid, "星桥用户甲", "ilink:001"), "用户甲答复")
            self.assertEqual(self.desk.external_ask(aid, "星桥用户乙", "ilink:002"), "用户乙答复")
            self.assertEqual(self.desk.external_ask(aid, "星桥后续问题", "ilink:001"), "继续甲")
            self.assertTrue(all([t['function']['name'] for t in r[2].get('tools', [])] == ['search_knowledge'] for r in records))
            self.assertNotIn("用户甲", repr(records[1][2]))
            self.assertNotIn("用户乙", repr(records[2][2]))
            self.assertIn("用户甲答复", repr(records[2][2]))
            self.assertEqual(self.desk.state()["threads"], [])
            threads = self.desk.db.all("thread")
            self.assertEqual(len(threads), 2)
            with self.assertRaisesRegex(ValueError, "外部渠道"):
                self.desk.call("messages", {"id": threads[0]["id"]})

    def test_workflow_metadata_legacy_defaults_partial_updates_and_reopen(self):
        old = self.seed["flows"][0]
        self.assertEqual(old["agent_refs"], ["资料助手", "验收专员"])
        self.assertEqual(old["created"], old["updated"])
        self.assertFalse(old["favorite"] or old["archived"] or old["tags"] or old["folder"])
        changed = self.desk.call("save_flow", dict(id=old["id"], folder="  项目复核 ", favorite=True,
            description="  复核工作  ", tags=["发布 ", "  内部", "发布"], created=-1))
        self.assertEqual(changed["script"], old["script"])
        self.assertEqual(changed["question"], old["question"])
        self.assertEqual(changed["created"], old["created"])
        self.assertEqual(changed["tags"], ["发布", "内部"])
        self.assertEqual(changed["description"], "复核工作")
        self.desk.call("save_flow", dict(id=old["id"], name="新名称", script="result=question"))
        self.desk.close()
        self.desk = Desk(self.home / "data")
        saved = self.desk.state()["flows"][0]
        self.assertEqual(saved["name"], "新名称")
        self.assertEqual(saved["agent_refs"], [])
        self.assertEqual(saved["folder"], "项目复核")
        self.assertTrue(saved["favorite"])
        self.assertEqual(saved["tags"], changed["tags"])
        self.assertEqual(saved["question"], old["question"])

    def test_workflow_metadata_validation(self):
        old = self.seed["flows"][0]
        for change in [dict(archived=1), dict(favorite="false"), dict(folder="a"*61),
                       dict(description="a"*1001), dict(tags="甲"), dict(tags=[None]),
                       dict(tags=[" "]), dict(tags=["甲"*33]), dict(tags=["甲"]*21),
                       dict(script="def "), dict(script=""), dict(name="")]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.desk.call("save_flow", dict(id=old["id"], **change))
        self.assertEqual(self.desk.state()["flows"], [old])

    def test_workflow_batch_organization_is_atomic_and_preserves_scripts(self):
        old = self.seed["flows"][0]
        new = self.desk.call("save_flow", dict(name="副本", script=old["script"], tags=["复核"]))
        ids = [old["id"], new["id"]]
        for invalid in [dict(ids=ids+["gone"], folder="待办"), dict(ids=ids, archived=1),
                        dict(ids=ids, script="result=''"), dict(ids=[], favorite=True)]:
            with self.assertRaises(ValueError):
                self.desk.call("organize_flows", invalid)
        self.assertEqual(self.desk.state()["flows"][1], old)
        count = self.desk.call("organize_flows", dict(ids=ids*2, folder=" 目标 ", archived=True,
                                                       favorite=True, script="ignored"))
        self.assertEqual(count, 2)
        current = {f["id"]: f for f in self.desk.state()["flows"]}
        for flow in (old, new):
            updated = current[flow["id"]]
            self.assertTrue(updated["archived"] and updated["favorite"])
            self.assertEqual(updated["folder"], "目标")
            for key in ("created", "question", "tags", "script"):
                self.assertEqual(updated[key], flow[key])
        self.desk.call("organize_flows", dict(ids=ids, archived=False, folder=""))
        for flow in self.desk.state()["flows"]:
            self.assertFalse(flow["archived"] or flow["folder"])
            self.assertTrue(flow["favorite"])

    def test_workflow_run_summary_counts_all_and_updates_after_removal(self):
        old = self.seed["flows"][0]
        other = self.desk.call("save_flow", dict(name="空白", script="result=question"))
        for n in range(41, -1, -1):
            self.desk.db.put("run", dict(flow_id=old["id"], id=str(n), status="done", started=n,
                                          ended=n+1, result="不可放入摘要"))
        flows = {f["id"]: f for f in self.desk.state()["flows"]}
        self.assertEqual(flows[other["id"]]["run_count"], 0)
        self.assertIsNone(flows[other["id"]]["last_run"])
        self.assertEqual(flows[old["id"]]["run_count"], 42)
        self.assertEqual(flows[old["id"]]["last_run"], dict(id="41", status="done", started=41, ended=42))
        self.assertEqual(self.desk.call("runs", old)[0]["id"], "41")
        self.desk.call("remove", dict(kind="run", id="41"))
        by_id = {f["id"]: f for f in self.desk.state()["flows"]}
        self.assertEqual(by_id[old["id"]]["run_count"], 41)
        self.assertEqual(by_id[old["id"]]["last_run"]["id"], "40")

    def test_demo_flow_requires_matching_script_and_records_both_steps(self):
        flow = self.seed["flows"][0]
        with self.assertRaisesRegex(ValueError, "脚本"):
            self.desk.run_flow(flow, Job())
        with self.assertRaisesRegex(ValueError, "脚本"):
            self.desk.run_flow(dict(flow, confirmed=True, script="result='不同'"), Job())
        self.assertFalse(self.desk.call("runs", flow))
        start = self.desk.call("run_flow", dict(flow, confirmed=True, channel="feishu"))
        summary = self.poll(start)
        self.assertEqual(summary["state"], "done", summary["error"])
        self.assertIn("验收核对", summary["out"]["result"])
        self.assertIn("90%", summary["out"]["result"])
        detail = self.desk.call("run_detail", start)
        self.assertEqual(detail["channel"], "")  # Desktop inputs cannot override the origin.
        self.assertEqual(detail["status"], "done")
        steps = [data for k, data in detail["events"] if k == "step"]
        self.assertEqual([r["agent"] for r in steps], ["资料助手", "验收专员"])
        self.assertIn(steps[0]["output"], steps[1]["input"])
        self.assertEqual(self.desk.call("runs", flow)[0]["id"], start["id"])
        self.desk.call("remove", {"kind": "flow", "id": flow["id"]})
        self.assertFalse(self.desk.call("runs", flow))
        with self.assertRaisesRegex(ValueError, "记录不存在"):
            self.desk.call("run_detail", start)

    def test_custom_flow_controls_and_cloud_tool_suppression(self):
        with fake_model(final("第一步"), final("第二步")) as (cfg, records):
            agent = self.model_agent(cfg)
            script = f'''a = ask("{agent["id"]}", question)
print(a)
result = ask("模型助手", a + "核查星桥项目")
'''
            flow = self.desk.call("save_flow", dict(name="核查示例", script=script, question="星桥项目"))
            job = self.desk.call("run_flow", dict(flow, confirmed=True))
            status = self.poll(job)
            self.assertEqual(status["state"], "done", status["error"])
            self.assertEqual(status["out"]["result"], "第二步")
            self.assertIn(("log", "第一步"), status["events"])
            self.assertIn("第一步核查星桥项目", repr(records[-1][2]))
            self.assertTrue(all([t['function']['name'] for t in r[2].get('tools', [])] == ['search_knowledge'] for r in records))
        failed = self.desk.call("save_flow", dict(name="故障", script="result=ask('不存在', 'hi')"))
        failed_job = self.desk.call("run_flow", dict(failed, confirmed=True))
        self.assertEqual(self.poll(failed_job)["state"], "error")
        self.assertIn("Agent", self.desk.call("run_detail", failed_job)["error"])

    def test_reopen_interrupted_run_never_reruns_script(self):
        flow = self.seed["flows"][0]
        self.desk.db.put("run", dict(id="aborted", flow_id=flow["id"], status="running"))
        self.desk.close()
        self.desk = Desk(self.home / "data")
        runs = self.desk.call("runs", flow)
        self.assertEqual(len(runs), 1)
        self.assertEqual(runs[0]["status"], "interrupted")
        self.assertFalse(self.desk.jobs)

    def test_desktop_approval_round_trip(self):
        write = action(("write_file", {"path": "answer.txt", "content": "只写在临时项目"}))
        with fake_model(write, final("拒绝完成"), write, final("写入完成")) as (cfg, records):
            agent = self.model_agent(cfg)
            chat = dict(agent_id=agent["id"], project=str(self.project), question="星桥项目")
            denied = self.poll(self.desk.call("chat", chat))
            self.assertEqual(denied["state"], "done", denied["error"])
            self.assertFalse((self.project / "answer.txt").exists())
            self.assertIn("拒绝", records[1][2]["messages"][-1]["content"])

            def approve(req):
                self.assertEqual(req["tool"], "write_file")
                self.assertIn("只写在临时项目", req["details"])
                return True

            accepted = self.poll(self.desk.call("chat", chat), respond=approve)
            self.assertEqual(accepted["state"], "done", accepted["error"])
            self.assertEqual((self.project / "answer.txt").read_text(encoding="utf-8"), "只写在临时项目")
            self.assertTrue(any(k == "tool" and v["status"] == "done" for k, v in accepted["events"]))
