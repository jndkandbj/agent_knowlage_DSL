# Lattice MCP 与 Skill 可观察效果示例

本目录提供可直接导入的 MCP、Skill 压缩包及其可读源文件。测试时，Skill 会要求先读取包内的检查清单并按固定报告格式输出，MCP 会现场计算字数、标签、优先级和建议。报告中的两个专属标记可帮助确认它们确实参与了测试。

## 快速开始

1. 在 Lattice 打开“设置 → Skills”，导入 `demo-skill.zip`。导入对话框中的名称建议填写 **MCP + Skill 可观察效果演示**，这样 Skill 中的测试指令可以按名称定位它。
2. 在“设置 → MCP”导入 `demo-mcp.zip`。导入对话框中的名称建议填写 **可观察效果测试 MCP**。界面应识别 `server.py`，并建议使用 Python 启动，参数为 `server.py`。
3. 创建或编辑 Agent，同时绑定上面两个资源，保存。资源的管理在设置页完成，是否使用由 Agent 绑定关系决定。
4. 在该 Agent 对话中发送：

   > 请按已绑定的演示 Skill，分析“登录失败，紧急报错：提交订单后一直转圈。”并给出验证报告。

5. 按应用提示授权 MCP 调用。

## 预期结果

- Skill 读取其 `references/verification-checklist.md`，并以“演示报告”固定格式回答，包含 `SKILL_DEMO_ACTIVE`。
- MCP 工具 `analyze_demo_text` 返回 `MCP_DEMO_EXECUTED`、字符数、标签、优先级和建议。
- 上面的测试文本应命中 authentication、error、payment、urgent，优先级为“高”。字符数以服务返回值为准。
- 若没有看到标记、标签或工具调用结果，Agent 应报告未完成及具体原因，不能编造结果。

## 源文件与安全说明

- `demo-mcp.zip` 解压后包含 `server.py`，等同于 `mcp_test_server.py`。
- `demo-skill.zip` 包含 `SKILL.md` 和 `references/verification-checklist.md`。
- MCP 仅处理传入文本和静态演示记录，不联网、不读写文件、不执行系统命令，也不需要第三方 Python 依赖。
- 导入不会自动安装依赖或启动 MCP。请在 Lattice 中导入、绑定后再测试。

