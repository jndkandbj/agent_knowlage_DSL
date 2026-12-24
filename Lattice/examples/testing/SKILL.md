# MCP + Skill 可观察效果演示

这个 Skill 用固定的“演示报告”结构，让绑定效果一眼可见。导入时建议将 Skill 命名为“MCP + Skill 可观察效果演示”。它会要求先读取随包附带的检查清单，再实际调用名为“可观察效果测试 MCP”的 MCP 工具。所有数字、标签和优先级都必须来自工具返回。

## 执行流程

1. 调用 `list_skills`，确认当前 Agent 已绑定“MCP + Skill 可观察效果演示”。
2. 调用 `read_skill` 读取本 Skill 的 `references/verification-checklist.md`，并按清单核对。
3. 调用 `mcp_list` 查询“可观察效果测试 MCP”，确认提供 `analyze_demo_text`。
4. 通过 `mcp_call` 执行 `analyze_demo_text`，输入用户指定文本。没有指定时使用“登录失败，紧急报错：提交订单后一直转圈。”。
5. 只根据真实工具返回填写报告。未调用成功时，明确指出绑定、授权或运行问题，不能伪造成功标记。

## 固定报告格式

成功时按以下格式回答，并保留工具返回的原始字段值：

- Skill 标记：SKILL_DEMO_ACTIVE
- 检查清单：已读取 / 未读取
- MCP 标记：工具返回的 marker
- MCP 字符数：工具返回的 character_count
- 命中标签：工具返回的 matched_tags
- 优先级：工具返回的 priority
- 建议：工具返回的 recommendation
- 验证结论：根据调用结果说明成功或具体失败原因

Skill 的效果体现在先读取附属清单并约束输出格式。MCP 的效果体现在现场计算文本特征并返回独有的 MCP_DEMO_EXECUTED 标记。两者都应可在报告中单独验证。

## 安全范围

只分析用户给出的短文本和本地演示数据。不要访问外部服务、读取无关文件或把演示判断当作真实业务结论。MCP 调用按应用的授权提示操作。

