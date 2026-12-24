# Lattice 智能工作台 · 0.3

Lattice 是面向 Windows 的单人桌面应用。你可以把本机资料整理成知识库，给智能体指定资料范围，再用 Python 工作流串联多个智能体。个人微信、微信公众号和飞书都可以分别绑定一个智能体或工作流。0.3 支持在对话中上传文件和图片，分别管理 MCP 与 Skills，并在 Agent 中选择知识库、MCP、Skill、子 Agent 和工作流。

## 从源码体验

在 Windows 上安装 Python 3.13，在仓库根目录用 PowerShell 运行以下命令。

```powershell
python -m pip install pypdf==6.21.4
python -X utf8 .\Lattice\app.py
```

用本机浏览器打开终端输出的完整地址。选择「资料助手」，问「星桥项目何时开始内测？」即可用内置示例验证检索和引用。首次体验无需配置云端模型。结束时在终端按 Ctrl+C。

首次启动会在设置中提供可观察效果的 MCP 和 Skill 示例。进入「设置 → MCP」和「设置 → Skills」查看它们，再到 Agent 编辑器中绑定。详情见 [测试示例说明](Lattice/examples/testing/README.md)。

如需 Windows 桌面程序，请按[构建和验证说明](Lattice/README.md#从源码构建与验证)准备嵌入式 Python 和 WebView2 依赖，运行 `Lattice/build.ps1`。

## 使用指南

| 任务 | 说明 |
| --- | --- |
| [创建知识库](Lattice/KNOWLEDGE.md) | 自由组合 RAG、Wiki 和知识图谱，检查检索来源 |
| [配置模型、MCP 与 Skills](Lattice/ENGINE.md) | 设置模型服务、项目权限、Git、终端，管理独立的 Skills 和 MCP，并在 Agent 中选择绑定 |
| [编写工作流](Lattice/WORKFLOW.md) | 用 Python 调用多个智能体，管理脚本和运行历史 |
| [接入消息渠道](Lattice/CHANNELS.md) | 绑定智能体或工作流，配置允许名单和消息回调 |

知识库和运行历史保存在本机。启用云端模型后，模型服务会收到处理请求所需的内容。**Python 工作流以当前 Windows 用户权限运行**，请在允许消息自动触发前核对脚本和用户范围。

对话输入支持粘贴、拖放或选择文件和图片。附件分析需要已配置并支持相应内容的对话模型，单条消息最多 8 个附件，单个最多 8 MiB，合计最多 12 MiB。
