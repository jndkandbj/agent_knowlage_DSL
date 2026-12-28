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
