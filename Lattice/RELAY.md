# Relay 渠道：手机网页指挥本机智枢

手机浏览器打开网页端，粘贴配对码后即可文字下指令、看任务进度、批准/拒绝
智枢的审批请求。链路：

```
手机网页 ──WSS /c/<routingToken>/jarvis──▶ alma-relay（公网）
                                              ▲ WSS /agent（电脑主动拨号）
                                        智枢 relay_channel.py
```

电脑只出站连接，不开入站端口，内网/NAT 后面也能用。手机与电脑端到端
加密（设备签名 + 临时 P-256 ECDH + HKDF + AES-256-GCM），Relay 只转发
密文。明文 HTTP 请求一律 403。协议与贾维斯 App/mock-agent 一致。

## 在 Windows 本机启用

1. 准备 Relay：用已部署的 alma-relay（或自部署，见 alma-relay 仓库）。
   拿到注册密钥 `RELAY_TOKEN_SECRET`（或 `RELAY_REGISTRATION_KEY`）。
2. 在启动智枢的终端里设置环境变量后照常启动：

```powershell
$env:LATTICE_RELAY_ENABLED = "1"
$env:LATTICE_RELAY_URL = "https://你的-relay-地址"
$env:RELAY_TOKEN_SECRET = "你的注册密钥"
$env:LATTICE_RELAY_AGENT = "资料助手"   # 可选，绑定 Agent 名称或 id
.\start.ps1
```

3. 终端会打印 `[Relay] 已注册` 和一串 `JARVIS1.…` 配对码（10 分钟有效，
   一次性）。手机打开网页端（`phone-web/index.html`，需放在 HTTPS 站点或
   本地文件；WebCrypto 要求安全上下文，`file://` 在多数浏览器可用，
   正式使用建议放 HTTPS），粘贴配对码点「配对并连接」。
4. 显示「已连接电脑 ✓」后即可发指令。之后同一浏览器打开网页自动重连，
   不用再配对。换浏览器/清缓存需重启智枢生成新配对码。

不设置 `LATTICE_RELAY_ENABLED` 时渠道完全关闭，智枢行为与原来一致。

## 配置项

| 环境变量 | 说明 |
| --- | --- |
| `LATTICE_RELAY_ENABLED` | `1` 开启，默认关 |
| `LATTICE_RELAY_URL` | Relay 地址，默认演示部署 |
| `RELAY_TOKEN_SECRET` | Relay 注册密钥（HS256 JWT），优先 |
| `RELAY_REGISTRATION_KEY` | 无 TOKEN_SECRET 时的注册 key |
| `LATTICE_RELAY_AGENT` | 绑定 Agent 名称/id，默认「资料助手」，找不到用第一个 |
| `LATTICE_RELAY_STATE` | 状态文件路径，默认数据目录 `relay-state.json` |
| `https_proxy` | 可选，电脑需经 HTTP 代理出网时自动走 CONNECT |

密钥只从环境变量读取，不写入代码、状态文件或日志。状态文件保存电脑
长期签名私钥与已配对设备公钥（权限 600），删除它等于撤销全部手机配对。

## 行为与边界

- 手机指令以外部渠道身份进入智枢（与微信/飞书渠道同级）：本机项目工具
  （读写文件、Shell、Git）默认关闭，知识库问答可用；对话记录与桌面隔离。
- 智枢触发审批时（工具调用等），审批请求推到手机，120 秒内批准才继续，
  拒绝或超时默认取消该操作。
- 任务状态实时推送：运行中 / 等审批 / 已完成，点开看进度日志。
- 单条指令上限 8000 字符。电脑休眠/关机/智枢退出时手机连不上。
- 加密为纯 Python 标准库实现（零新依赖），非常数时间；个人自用足够，
  企业高保密部署建议换 `cryptography` 库并私有化部署 Relay。
- 网页端设备密钥存浏览器 localStorage；手机丢失时删电脑端状态文件撤销。

## 测试

```powershell
python -m unittest tests.test_relay_channel -v
```

## 状态同步控制台（手机网页）

配对后手机先收到 `sync_snapshot` 全量快照，之后电脑端每 3 秒比对各状态分区，
只推送变化的分区（`state_update`）。同步内容（全部脱敏，不含密钥/token/本机路径/
工作流脚本/Agent 提示词）：

- 智能体列表与当前绑定（可切换）、会话列表（点开看历史消息，含外部渠道会话）
- 知识库列表（点开看文档清单）、工作流列表/运行历史/运行详情（不含脚本）
- 手机任务与电脑端桌面任务、审批队列（Relay 任务与桌面任务的审批都可在手机决定）
- 模型配置只读摘要（名称/类型/是否已配置密钥，不含地址与密钥）
- 渠道状态（微信/公众号/飞书/Relay 连接与事件）、MCP 与 Skills 列表

手机可操作：发文字指令、切换智能体、批准/拒绝审批、停止任务。
旧版手机网页仍可连接（只用任务与审批消息），新版控制台需更新 Pages 部署后生效。

## 流式回复与手机界面

手机网页与电脑端共用同一套界面语言（浅色、智枢绿、圆角卡片、用户气泡、
圆形发送键、底部导航对应电脑端侧边栏）。回复流式推送：电脑端 Desk 的
`delta` 事件分段合并后以 `assistant_delta` 推到手机（≥120ms 或 ≥240 字一帧，
含累计 `partial`），`tool` 事件以 `tool_event` 推送工具进度，`sources`
推送参考资料标题；最终全文仍以 `assistant_message` 兜底。本地摘录模型
一次返回全文时表现为一帧到达，在线模型为逐段渐进显示。

## 电脑端远程控制页

智枢侧边栏「远程控制」入口（`web/remote.js`）显示 Relay 连接状态、
手机控制台地址（可复制/打开）、当前配对码（大字显示、复制、倒计时、
刷新新码作废旧码）和已配对设备列表（在线状态、单个撤销）。未启用
Relay 时显示环境变量启用指引。数据来自本机 API `POST /api/relay`
（`status` / `refresh_code` / `revoke`），与其它本地 API 同一令牌鉴权、
只监听 127.0.0.1，不新增公网暴露；响应不含任何密钥。手机控制台地址
可用 `LATTICE_RELAY_PHONE_URL` 覆盖，默认已部署的 Pages 地址。
