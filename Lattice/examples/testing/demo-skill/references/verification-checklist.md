# 演示检查清单

- 确认 Agent 的资源绑定中同时启用了“MCP + Skill 可观察效果演示”和“可观察效果测试 MCP”。
- 确认 Skill 正文和本附属文件都能读取。
- 确认 MCP 工具列表中有 `analyze_demo_text`。
- 用“登录失败，紧急报错：提交订单后一直转圈。”测试时，预期标签包含 authentication、error、payment、urgent，优先级为高。
- 检查结果包含 `MCP_DEMO_EXECUTED` 和与输入相符的字符数。
- 若报告缺少任意实际调用标记或数值，说明测试尚未完成。

