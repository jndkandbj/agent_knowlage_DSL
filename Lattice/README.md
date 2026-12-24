# Lattice 智能工作台 · Windows 预览版 0.3

在本机创建知识库，给每个 Agent 选定资料范围，再从对话、Python 工作流或消息渠道调用它。Lattice 独立运行，知识库设计参考了 WeKnora 的检索融合、Wiki 和图谱处理方式，采用适合单人使用的本地实现。

## 第一次打开

**从 0.1 或 0.2 升级时，请先退出旧版，备份下文列出的数据文件，再把新版解压到新目录。** 两个版本共用本机工作区，请勿同时运行。首次打开新版会沿用旧库的三种检索方式，把已有模型归入「对话」，把已启用的向量配置迁入「向量」并保持启用。升级后请在「设置 → 模型」核对服务地址和启用状态，并在「设置 → MCP」和「设置 → Skills」检查资源目录。

完整解压 `Lattice-Windows-x64.zip`，保留同目录下的运行库和文件夹。**在文件资源管理器双击新版目录里的 `Lattice.exe`**。压缩包内的目录名为 `Lattice-Windows`，并排构建的新版目录名为 `Lattice-Windows-v0.3`。如果浏览器地址栏以 `file:///` 开头并指向 `web/index.html`，请点击页面里的「复制程序路径」，将路径粘贴到文件资源管理器的地址栏，按回车。只有运行桌面程序才会启动本地服务。

支持 Windows 10/11 x64，需要 .NET Framework 4.8 和 [Microsoft Edge WebView2 Runtime](https://developer.microsoft.com/microsoft-edge/webview2/)。内置 Python 3.13，无需安装 Codex、Node.js 或另配 Python。此预览版尚未做数字签名。

## 0.3 更新概览

- 对话区支持上传 PNG、JPG、GIF、WebP、文本、PDF、DOCX、PPTX 和 XLSX。每条消息最多 8 个附件，单个最多 8 MiB，合计最多 12 MiB。图片会作为图片材料发送，文档会提取文字后发送。单个附件最多提取 240000 字符，每条消息累计最多提取 600000 字符。
- MCP 和 Skills 在设置中分别管理。可以新建、搜索、编辑、启停和导入 ZIP。Skill ZIP 必须包含一个 `SKILL.md`，MCP ZIP 会保留压缩包内的启动文件和附属文件。
- 新建或编辑 Agent 时，可以选择知识库、MCP、Skill、子 Agent 和工作流。资源管理与 Agent 绑定分开，绑定关系会显示在设置列表中。
- 应用内置一组可观察效果示例。首次启动后可在「设置 → MCP」和「设置 → Skills」看到演示资源，详见 [`examples/testing/README.md`](examples/testing/README.md)。
- 对话输入不再设置前端 32768 字符上限。附件仍受文件大小和文字提取上限约束，服务商的上下文限制也仍然有效。

## 从一份资料开始

1. 在首页选 **资料助手**，点 **星桥项目何时开始内测？**。离线即可看到示例手册中的 **6 月 18 日**。展开 **检索来源**，点一条引用核对原文。
2. 在 **知识库 → 新建知识库** 中建一个自己的库。RAG、Wiki 和知识图谱默认全选，至少选一种，共有七种组合。点 **粘贴文本**，输入文档名称和“检索服务的值班分机为 513200。”，保存后到 **检索测试** 搜“值班分机”。
3. 在该库点 **创建并绑定 Agent**，给它取名“技术前台”。将 **回答模型** 设为 **本地摘录**，保留 **跟随知识库设置**，检查已勾选的知识库并保存。新建对话选 **技术前台**，问“检索服务的值班分机是多少？”下次选它时无需再选库。
4. 进入 **工作流**，在 **资料查询与验收核对** 这一行点击 **运行**，检查输入和脚本后确认。展开第二步查看第一步传来的内容和本步引用。点击左上角的 **工作流** 返回列表，点亮星标就能在 **收藏** 中找到它。

~~~python
facts = ask("资料助手", question)
result = ask("验收专员", f"请根据验收标准核对以下资料。\n{facts}")
~~~

## 按需配置

| 目标 | 操作 |
| --- | --- |
| 生成回答和使用项目工具 | **本地摘录** 只展示命中片段和出处。到 **设置 → 模型 → 对话 → 添加模型** 配置 OpenAI 兼容、Anthropic 或 Gemini 服务。在 **Agent 管理** 选用该模型，按需设置角色指令和本地项目工具。模型支持工具调用时，可在对话中选择项目。详见[模型、Git、终端、Skills 和 MCP](ENGINE.md)。 |
| 管理知识库和 Agent 的检索范围 | 打开库的 **检索方式** 可随时切换。关闭某种方式会保留历史，重新开启时补建缺失的索引。Agent 默认跟随各库，也能手动勾选可用方式。每个库只用双方都选中的方式。**变更库的检索方式、Agent 配置或其对话模型后，受影响的旧对话只读，请新建对话继续。** 详见[知识库和引用](KNOWLEDGE.md)。 |
| 导入文件 | 在 **知识库 → 文档 → 导入文件** 选择 TXT、Markdown、文字版 PDF、DOCX、PPTX、XLSX 或常见源码，每个文件最多 16 MiB。图片、录音须先配置视觉或语音识别模型，导入时逐个选择模型并确认发送。 |
| 在对话中发送附件 | 在输入框点击 **添加文件**，也可以粘贴或拖放文件和图片。支持 PNG、JPG、GIF、WebP、文本、PDF、DOCX、PPTX 和 XLSX。附件分析需要已配置且支持相应内容的对话模型。本地摘录不能分析附件。 |
| 使用向量和重排序 | 在 **设置 → 模型 → 向量 → 添加模型** 填写服务信息，测试连接并保存，再点 **启用** 并确认。已有库可在 **文档** 页点 **重建向量**。重排序在 **设置 → 模型 → 重排序** 单独启用。每类同时最多启用一个，停用也需确认。 |
| 管理工作流 | 按项目分文件夹，用标签标注用途。可搜索 Agent、筛选最近运行状态，批量移动、归档或恢复。点击工作流名称编辑，点击状态查看历史。 |
| 管理 MCP | 在 **设置 → MCP** 添加、搜索、编辑和启停本机 stdio 服务，也可以导入 MCP ZIP。点击 **绑定 Agent** 或在 Agent 编辑器中勾选服务。共享配置会从下一轮对话起生效，仍在使用的服务需要先解除绑定才能删除。 |
| 管理 Skills | 在 **设置 → Skills** 新建、导入 Markdown 或 Skill ZIP、预览、编辑和启停 `SKILL.md`。在 Agent 编辑器中勾选要绑定的 Skill。Skill 独立保存在本机 Lattice 数据目录，删除前需先解除所有 Agent 绑定。 |
| 管理 Agent 资源 | Agent 编辑器可以同时选择知识库、MCP、Skills、子 Agent 和工作流。子 Agent 使用自己的模型和资源配置，系统会阻止循环绑定。 |
| 编写工作流 | 新建时可选两个 Agent 生成脚本，也可从空白脚本开始。用 `question` 接受输入，`ask()` 按名称或 ID 调用 Agent，`print()` 写入日志，`result` 保存结果。每次最多 100 步、10 分钟。详见[工作流管理和脚本示例](WORKFLOW.md)。 |
| 接入微信或飞书 | 在 **消息渠道** 选择 Agent 或 Python 工作流、设置允许名单、查看脚本并确认后保存，再手动启动。工作流会把消息放入 `question`，把 `result` 回复到渠道，脚本变更后必须重新确认。个人微信需要 iLink Bot 资格。飞书自建应用和微信公众号需要公网 HTTPS 回调，目前仅支持未额外加密的事件体。首版只处理私聊文字，退出程序即停止。详见[渠道配置](CHANNELS.md)。 |

## 数据、权限和备份

- 程序在本机回环地址运行。退出后，在资源管理器中打开 `%LOCALAPPDATA%\LatticeDesk`，一起备份 `desk.sqlite3`、`knowledge.sqlite3`、`skills`、`mcp_packages` 以及同名附属文件。恢复前先退出程序并备份现有数据。资料、对话、工作流和运行历史以明文存储。模型密钥及渠道凭据使用 Windows DPAPI 加密，迁移电脑或 Windows 账号后可能需要重新配置。
- **向量和重排序是全局设置。** 启用后，知识库检索测试、本地摘录、生成式对话、工作流和消息渠道都会按需调用。向量服务会收到 RAG 分块和检索问题，重排序服务会收到问题和候选片段。若要在本机离线查资料，请使用本地摘录，停用向量和重排序，并使用本机可直接读取的文档。
- 对话服务会收到提示词、问题、相关资料、近期对话和工具结果。工作流显式传给下一位 Agent 的内容也会进入它的请求。视觉和语音识别服务会收到经确认的完整文件。请按资料的分享范围设置模型、绑定和渠道允许名单。服务商可能按用量计费，包含测试连接。
- 本机对话授权读取后，文件与技能指南可自动读取。写文件、终端、Git 和 MCP 逐次审批。工作流和消息渠道调用 Agent 时不开放项目工具。**Python 脚本、终端命令和 MCP 服务均以当前 Windows 账号权限运行，可以访问本机文件和网络，没有安全沙箱。** 只运行已经审阅并信任的内容。停止任务无法撤销已完成的操作。

## 从源码构建与验证

在含 `Lattice` 源码目录的项目根目录下准备以下依赖。使用 Windows 自带的 Framework64 C# 编译器。第三方组件的许可证随程序分发。

- [CPython 3.13.12 Windows embeddable x64](https://www.python.org/ftp/python/3.13.12/python-3.13.12-embed-amd64.zip) 解压到 `.work\python`。
- [Microsoft.Web.WebView2 1.0.3537.50](https://www.nuget.org/packages/Microsoft.Web.WebView2/1.0.3537.50) 的 NuGet 包解压到 `.work\webview`。
- 准备安装了 `pypdf==6.21.4` 的目录，传给 `-SitePackages`。下例使用本地目标目录。

~~~powershell
python -m pip install --target .\.work\site-packages pypdf==6.21.4
powershell.exe -NoProfile -File .\Lattice\build.ps1 -Zip -SitePackages .\.work\site-packages
.\Lattice-Windows\runtime\python.exe -B -X utf8 -m unittest discover -s Lattice\tests -v
~~~

给构建命令加上 `-SideBySide` 可将本机新版输出到 `Lattice-Windows-v0.3`，验证时同步调整上方运行库路径。可选的界面测试需要 Node.js、Playwright 和 Microsoft Edge。默认构建后依次执行下列命令。测试使用临时数据目录和本机模拟服务，无需真实密钥或消息账号。

~~~powershell
node Lattice/tests/desktop.cjs
node Lattice/tests/flows.cjs
node Lattice/tests/channel_flows.cjs
node Lattice/tests/launcher.cjs
node Lattice/tests/knowledge.cjs
node Lattice/tests/base_modes.cjs
node Lattice/tests/models.cjs
node Lattice/tests/approval.cjs
~~~
