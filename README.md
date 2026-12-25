# 智枢智能工作台 · 0.4

智枢是运行在 Windows 本机、通过浏览器使用的单人智能工作台。你可以把本机资料整理成知识库，给智能体指定资料范围，再用 Python 工作流串联多个智能体。个人微信、微信公众号和飞书都可以分别绑定一个智能体或工作流。对话支持文件和图片附件，MCP 与 Skills 可独立管理并绑定到 Agent。

## 网页端运行

在 Windows 上安装 Python 3.12 或更高版本，在仓库根目录用 PowerShell 运行以下命令。依赖包含必需的 `openai-agents==0.30.0` 和 `pypdf==6.21.4`。

```powershell
cd Lattice
python -m pip install -r requirements.txt
python app.py
```

用本机浏览器打开终端输出的完整地址。选择「资料助手」，问「星桥项目何时开始内测？」即可用内置示例验证检索和引用。首次体验无需配置云端模型。结束时在终端按 Ctrl+C。

首次启动会在设置中提供可观察效果的 MCP 和 Skill 示例。进入「设置 → MCP」和「设置 → Skills」查看它们，再到 Agent 编辑器中绑定。详情见 [测试示例说明](Lattice/examples/testing/README.md)。

网页端无需桌面安装包、WebView2 或嵌入式 Python。终端关闭后服务会停止，重新启动时请使用新输出的完整地址。不要直接双击 `web/index.html`。

## 0.4 更新

- Agents SDK 接收真正的增量文本事件，同步工具在线程中执行，保持逐次审批和执行顺序。
- SDK 工具注册与当前授权范围一致，补充 SDK、取消、审批和多协议回归测试。
- SDK 为必需依赖，缺失时明确提示安装，移除旧执行链路的静默回退。
- 默认关闭 SDK tracing，调试时通过 `LATTICE_AGENTS_TRACING=1` 显式开启，并持续关闭 tracing 的敏感内容字段。
- 修复 Gateway 服务线程回收和测试 HTTP 服务关闭顺序，统一网页端启动提示与版本号。

SDK 和 `engine.py` 的职责、tracing 数据范围及测试命令见[应用说明](Lattice/README.md#agents-sdk-运行层)。应用版本为 0.4，SDK 依赖继续固定为 0.30.0。

## 使用指南

| 任务 | 说明 |
| --- | --- |
| [创建知识库](Lattice/KNOWLEDGE.md) | 自由组合 RAG、Wiki 和知识图谱，检查检索来源 |
| [配置模型、MCP 与 Skills](Lattice/ENGINE.md) | 设置模型服务、项目权限、Git、终端，管理独立的 Skills 和 MCP，并在 Agent 中选择绑定 |
| [编写工作流](Lattice/WORKFLOW.md) | 用 Python 调用多个智能体，管理脚本和运行历史 |
| [接入消息渠道](Lattice/CHANNELS.md) | 绑定智能体或工作流，配置允许名单和消息回调 |

知识库和运行历史保存在本机。启用云端模型后，模型服务会收到处理请求所需的内容。**Python 工作流以当前 Windows 用户权限运行**，请在允许消息自动触发前核对脚本和用户范围。

对话输入支持粘贴、拖放或选择文件和图片。附件分析需要已配置并支持相应内容的对话模型，单条消息最多 8 个附件，单个最多 8 MiB，合计最多 12 MiB。

## 可选桌面封装

仓库保留 `Lattice/build.ps1` 供需要 Windows 单文件程序时使用，所需构建材料见[可选桌面封装说明](Lattice/README.md#可选桌面封装)。日常网页端运行只需上面的 Python 命令。
