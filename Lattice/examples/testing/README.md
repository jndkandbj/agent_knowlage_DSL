# Lattice MCP 与 Skill 可观察效果示例

本目录提供可直接导入的 MCP、Skill 压缩包及其可读源文件。应用首次启动时会把两个示例注册到本机数据目录，设置页可以直接看到它们。测试时，Skill 会要求先读取包内的检查清单并按固定报告格式输出，MCP 会现场计算字数、标签、优先级和建议。报告中的两个专属标记可帮助确认它们确实参与了测试。

## 快速开始

1. 在 Lattice 打开“设置 → Skills”和“设置 → MCP”，确认已经存在 **MCP + Skill 可观察效果演示** 与 **可观察效果测试 MCP**。首次启动会自动注册它们，无需重复导入。
2. 创建或编辑 Agent，在 **Agent 可用资源** 中绑定上面两个资源。MCP 的启动命令应为 `python server.py`。如果系统找不到 `python`，可在设置里改成可用的 `python.exe` 绝对路径。
3. 保存 Agent，并在该 Agent 对话中发送：

   > 请按已绑定的演示 Skill，分析“登录失败，紧急报错：提交订单后一直转圈。”并给出验证报告。

4. 按应用提示授权 MCP 调用。

如果示例被删除或首次启动时缺失，可以按相同名称导入 `demo-skill.zip` 和 `demo-mcp.zip`。Skill 导入时需要填写名称，MCP 导入时请确认启动文件和参数。

## 预期结果

- Skill 应读取其 `references/verification-checklist.md`，并以“演示报告”固定格式回答，包含 `SKILL_DEMO_ACTIVE`。
- MCP 工具 `analyze_demo_text` 应返回 `MCP_DEMO_EXECUTED`、字符数、标签、优先级和建议。
- 上面的测试文本应命中 authentication、error、payment、urgent，优先级为“高”。字符数以服务返回值为准。
- 请检查对话中的 `read_skill` 和 `mcp_call` 工具记录以及最终报告。若没有看到标记、标签或工具调用结果，Agent 应报告未完成及具体原因，不能仅凭模型输出编造结果。

## 源文件与安全说明

- `demo-mcp.zip` 解压后包含 `server.py`，等同于 `mcp_test_server.py`。
- `demo-skill.zip` 包含 `SKILL.md` 和 `references/verification-checklist.md`。
- MCP 仅处理传入文本和静态演示记录，不联网、不读写文件、不执行系统命令，也不需要第三方 Python 依赖。
- 导入不会自动安装依赖或启动 MCP。应用内置示例会在首次启动时注册，服务会在获得授权后按需启动。请在 Lattice 中确认资源已启用并完成绑定后再测试。

