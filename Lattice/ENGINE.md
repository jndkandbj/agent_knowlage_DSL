# 连接模型与本机工具

首次体验可以选择 **本地摘录**，至少绑定一个知识库。它展示命中片段及引用，不使用生成模型、角色指令或项目工具。若需要归纳资料、编写程序或调用工具，请添加对话模型，在 **Agent 管理** 中选用。每个 Agent 可以单独设置对话模型、知识库、检索方式、提示词和工具权限。

## 管理五类模型

进入 **设置 → 模型**，可在 **全部** 中按名称、模型 ID 或服务商搜索，也可按类别查看。分类沿用 WeKnora 的五种用途。只有对话类模型出现在 Agent 的 **回答模型** 列表中。

| 类别 | 怎样使用 | 服务收到的内容 |
| --- | --- | --- |
| 对话 | 可由多个 Agent 分别选用 | 提示词、提问、预算内的近期原文及早期摘要、相关知识片段和工具结果。浏览器对话还包含个人偏好 |
| 向量 | 全局启用一个，供 RAG 建立索引和语义检索 | 导入、补建或重建时的文档分块，以及查询已有匹配向量时的检索问题 |
| 重排序 | 全局启用一个，调整检索结果顺序 | 有至少两条候选时的问题和候选片段，可能包含 Wiki 和图谱内容 |
| 视觉 | 导入图片时逐个选用并确认 | 完整图片及提取文字的指令 |
| 语音识别 | 导入音频时逐个选用并确认 | 完整音频文件 |

1. 选择类别，再点 **添加模型**。先选择 **服务商预设** 或 **自定义服务**，再填写 **显示名称** 和 **模型 ID**。显示名称须唯一，模型 ID 填服务实际提供的标识。已有配置的类别固定，如需其他用途请另建一项。
2. 填写协议、服务地址和所需密钥，点 **测试连接**。测试会向所填服务发出真实请求，可能计费。程序使用内置的简短文本、样例图片或静音片段，无需上传工作区资料。测试不会保存或启用配置，成功仅表明本次请求得到了可解析的响应。
3. 保存后按上表选用。向量和重排序新增后各自处于未启用状态。点 **启用** 并确认可切换到该模型，点 **停用** 也需要确认。编辑正在使用的配置并保存会影响后续请求。删除前请先停用或解除 Agent 绑定。更改 Agent 或其对话模型的配置后，旧对话只读，需新建对话。

**向量和重排序对整个工作区生效**，包括知识库检索测试、使用本地摘录的 Agent、工作流和消息渠道。完全离线查资料时，请在 **设置 → 模型 → 知识库检索** 核对向量显示「本地词频向量与 BM25」、重排序显示「未启用」，并使用本地摘录和本机可直接读取的文件。识别图片和音频后产生的文字也遵循该库的索引设置。已有库重建向量和多库检索范围见[知识库说明](KNOWLEDGE.md)。

旧版配置会自动迁移。原有对话模型保留 Agent 绑定，旧版启用的向量配置会列在「向量」中并保持启用。更换电脑或 Windows 账户后，若无法解密请重新填写密钥。

## 对话接口

下表提供对话服务的基础地址示例，程序会补上请求路径。OpenAI 兼容服务也可填完整的 Chat Completions 路径。

| 协议 | 基础地址示例 | 调用方式 |
| --- | --- | --- |
| OpenAI 兼容 | https://api.openai.com/v1 | Chat Completions |
| OpenAI 兼容 | https://api.deepseek.com/v1 | Chat Completions |
| OpenAI 兼容 | https://dashscope.aliyuncs.com/compatible-mode/v1 | Chat Completions |
| OpenAI 兼容 | http://127.0.0.1:11434/v1 | 已运行的 Ollama 服务 |
| Anthropic | https://api.anthropic.com/v1 | Messages |
| Gemini | https://generativelanguage.googleapis.com/v1beta | streamGenerateContent |

对话模型的基础地址留空时使用对应协议的官方地址。若使用第三方网关，请填写网关的实际地址。

工具功能要求所选模型及其网关支持原生函数调用。只提供 Responses API 或不兼容的自定义协议时，需改用兼容端点。HTTP 401 可检查密钥，404 可核对模型标识及地址，400 可先关闭工具再测试问答。没有账号时可使用本地摘录验证资料引用及工作流。

### 上下文预算和用量

编辑对话模型时填写服务实际支持的 **上下文容量** 和 **单次输出上限**，默认分别为 32768 和 4096 token。输出上限须小于容量的一半。OpenAI 兼容服务可选择 `max_tokens` 或 `max_completion_tokens`，并按服务商支持情况启用 `include_usage`。不支持该选项的网关应关闭流式用量上报。

历史接近预算时，程序额外请求当前模型生成摘要，保留近期完整轮次和全部原始消息。对话顶部可编辑摘要和个人偏好。偏好只自动注入浏览器对话。摘要可能遗漏信息，图片摘要不能保留完整视觉细节，压缩请求也可能计费。

预算采用保守文本估算，每张图片预留 8192 token，服务商仍会实施实际限制。运行记录中的用量来自服务商响应，未报告的字段显示「未知」。包括工具结果在内的完整请求超预算时会停止该轮，当前不会自动压缩工具结果。

## 连接失败排查

模型请求统一发送应用标识 `User-Agent: Lattice/0.6`。连接测试失败时会展示经过密钥脱敏和长度限制的服务端错误代码及说明，不会显示完整网页、响应头或请求地址。

- 出现 `API_KEY_DISABLED` 表示服务商已停用密钥。请在对应服务商控制台启用密钥或更换可用密钥，修改模型 ID 无法解决此错误。
- 出现 `Cloudflare 1010` 表示服务拒绝客户端标识。请联系服务商检查访问防护规则。
- 服务返回网页或访问验证页面时，请核对 API 地址。浏览器能打开网站，只能说明网页访问可用。
- HTTP 404 可核对模型 ID 和接口路径。模型 ID 应以服务商实际提供的清单为准。
- HTTP 502 表示模型网关或其上游服务异常，503 表示模型服务暂时不可用，504 表示上游响应超时。可稍后重试，并向服务商反馈错误码。

## 检索和识别接口

四类服务都需要配置地址。以 `https://example.com/v1` 为例，向量请求会发到 `https://example.com/v1/embeddings`。**向量只填基础地址**，其余三类也接受以下表格中对应的完整接口路径。

| 类别 | POST 路径 | 兼容要求 |
| --- | --- | --- |
| 向量 | `/embeddings` | OpenAI 兼容，接收 `model`、`input` 文本数组和 `encoding_format="float"`，返回带 `index` 和 `embedding` 的 `data` 数组 |
| 重排序 | `/rerank` | 接收 `model`、`query`、`documents` 和 `top_n`，按相关度返回 `results[].index`，索引从 0 开始且不重复 |
| 视觉 | `/chat/completions` | 非流式 Chat Completions，用户消息包含文字和 `image_url` 格式的图片数据 URL，响应正文为识别文字 |
| 语音识别 | `/audio/transcriptions` | 接收 `multipart/form-data` 的 `model` 和 `file` 字段，返回含 `text` 的 JSON 对象 |

远程模型要求 HTTPS，回环地址允许 HTTP。请使用不含账号、查询参数或片段的最终地址，模型请求不跟随重定向。密钥由当前 Windows 账号通过 DPAPI 加密保存，用于对应服务的认证。编辑模型时，若已有密钥且地址和协议均未改动，密钥框留空会沿用原值。更换地址或协议时须重新填写密钥或明确清空。

## Agent 工具和资源

本机文件读写、Git 和 PowerShell 需要在对话中选择项目目录。未选择项目时，Agent 仍可以使用已经绑定的 MCP、Skill、子 Agent 和工作流。工作流脚本通过 `ask()` 调用 Agent，以及外部消息渠道，都不会开放这些工具。

| 授权 | 可执行的操作 | 审批 |
| --- | --- | --- |
| 文件读取 | 列目录、读 UTF-8 文本、按字面量搜索 | 选定项目后可自动读取 |
| 文件写入 | 创建或完整替换 UTF-8 文件 | 每次展示目标路径与完整内容 |
| Git | 查看所选目录状态、未暂存或暂存差异 | 每次展示命令 |
| 终端 | PowerShell 7 或 Windows PowerShell | 每次展示完整命令 |
| Skills | 列出已绑定的 Skill，读取指南及 UTF-8 附属资料 | 读取内容会发送给模型 |
| MCP | 查询工具清单、调用已绑定服务的指定工具 | 每次展示程序、参数和调用内容 |

文件读写上限为 1 MiB。自动文件工具会略过跳转目录、链接、常见私密路径和 SQLite 文件。除非你愿意把相关内容发给所选模型，否则不要授权读取含私密资料的项目。**终端、Git 与 MCP 以当前 Windows 账号运行，可以访问项目外资源。** 请核对每次审批的实际内容。拒绝审批不会执行对应操作。终止任务无法撤销已完成的写入或外部操作。

在 Agent 编辑器的 **Agent 可用资源** 中分别勾选知识库、MCP 服务、Skill、子 Agent 和工作流。绑定 MCP 或 Skill 会自动提供对应工具，不需要再勾选旧版的项目工具开关。MCP 查询和调用会逐次确认，工作流运行也会确认。子 Agent 使用自己的模型、知识库和资源配置，系统会阻止循环绑定。

## 管理 Skills

进入 **设置 → Skills**，可搜索、新建、导入 Markdown 或 Skill ZIP、预览、编辑和逐项启停 Skill。每个 Skill 必须包含一个 UTF-8 编码的 `SKILL.md`，文件最多 1 MiB。Skill ZIP 可以同时携带 `references` 等附属文件，导入时会一起保留。Skill ZIP 和 MCP ZIP 的压缩包最多 12 MiB，解压总计最多 64 MiB，单个文件最多 16 MiB。

Skill 独立保存在 `%LOCALAPPDATA%\LatticeDesk\skills`。设置页负责资源管理，Agent 编辑器负责绑定使用者。新建或导入的 Skill 不会自动授予任何 Agent，绑定后对话模型才可以通过 `list_skills` 和 `read_skill` 读取它。Skill 指南会传给模型，Skill 本身没有额外执行权限。

删除前需要解除所有 Agent 绑定。停用 Skill 后，绑定的 Agent 不再读取它，文件会保留。外部编辑后请先刷新，保存和删除会检查文件版本。

## 配置 MCP

进入 **设置 → MCP** 可统一管理共享服务。点击 **添加服务**，填写名称并选择传输方式。

| 传输方式 | 配置与使用 |
| --- | --- |
| 本机 stdio | 填写可执行程序和启动参数，每行一个参数。需要本机已安装服务及依赖，不支持批处理文件。程序具有当前 Windows 用户权限。 |
| Streamable HTTP | 填写服务的最终 MCP 地址，可选 Bearer Token。远程地址要求 HTTPS，本机回环地址允许 HTTP。 |
| SSE | 填写服务的最终 SSE 地址，可选 Bearer Token。网络地址要求与 Streamable HTTP 相同。 |

本机服务也可导入 MCP ZIP。导入时会探测 `server.py`、`main.py`、`server.js`、`index.js` 或 `package.json` 的 `main`，请核对启动程序和参数。导入不会自动安装依赖或运行服务。可按名称、命令或 Agent 搜索，编辑、启停，或点击 **绑定 Agent** 打开 Agent 编辑器，保存后完成绑定。也可以在 Agent 编辑器的 **Agent 可用资源 → MCP 服务** 中勾选服务。

共享服务的修改与启停会从下一轮对话起应用到所有绑定的 Agent。服务下方列出使用者，点击 Agent 名称可调整或解除绑定。删除配置会保留本机程序和导入的目录，已绑定的服务需要先解除绑定。旧版 Agent 专用 JSON 配置会保留以兼容旧数据，新建服务应使用共享 MCP 管理。

保存后点击 **测试连接**，确认启动程序或连接远程地址，再读取工具清单。该测试会实际连接服务，测试结果保存在设置中。每轮 Agent 调用通过 SDK 建立并复用同一服务连接，结束或取消时关闭。每次查询工具清单和调用工具仍需单独审批。连接状态会显示在运行事件中，单次操作超时为 45 秒，工具结果最多 1 MiB。

出错后不会自动重连或重放工具调用，避免重复执行有副作用的操作。远程 MCP 不跟随重定向，并拒绝 SSE 跨来源地址。地址不得包含账号、查询参数或片段。Bearer Token 使用 Windows DPAPI 加密保存，编辑时留空沿用原值，变更地址或传输方式会清除旧 Token。启动参数以明文保存，请勿在其中填写密钥。

## 离线验证

在智枢源码目录运行以下命令。离线接口测试使用本机模拟服务或模拟响应，命令、Git 与 MCP 使用临时项目。设置页测试覆盖 MCP 共享绑定、ZIP 导入、启停、删除保护，以及 Skills 的导入、编辑、预览、启停和窄窗口布局。界面测试需要 Node.js、Playwright 和 Microsoft Edge。

~~~powershell
python -m unittest discover -s tests -p test_engine.py -v
python -m unittest discover -s tests -p test_desk.py -v
python -m unittest discover -s tests -p test_catalog.py -v
python -m unittest discover -s tests -p test_model_services.py -v
python -m unittest discover -s tests -p test_personal_features.py -v
python -m unittest discover -s tests -p test_mcp_runtime.py -v
node tests/personal.cjs
node tests/models.cjs --source
node tests/settings.cjs
~~~
