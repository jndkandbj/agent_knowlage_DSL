# 智枢安卓（全功能手机端）

原生 Kotlin + Jetpack Compose，包名 `com.zhishu.app`，应用名「智枢」，版本 1.3.1。
手机与电脑同一套心智模型：主页 对话/任务/审批 分段，左上列表页与电脑端侧边栏同名同序一级导航（新对话/Agent管理/知识库/工作流/消息渠道/远程控制/演示中心/设置），浅色松绿品牌（同电脑端 desk.css：主色 #12765B、薄荷 #E4F3EC、层叠 Logo、圆角方 Bot 头像）。
连接：OkHttp WebSocket、阶段状态+诊断日志（可复制脱敏）、配对失败不无限重连烧次数、断线指令排队。
经现有 Relay 与电脑端智枢端到端加密连接（设备签名 + 临时 P-256 ECDH + HKDF + AES-256-GCM，中继只转发密文）。

## 功能
- 扫码配对（CameraX + ML Kit）：兼容远程控制页二维码（手机控制台 URL + `#pair=`）、`JARVIS1.` 配对码粘贴、`zhishu://connect?u=&k=` 深链
- 多电脑配对：列表、切换、改名、删除；配对信息 EncryptedSharedPreferences 加密存储，设备私钥在 AndroidKeyStore
- 首页（审批优先）、对话（流式回复/工具进度/来源/智能体切换）、历史会话
- 任务（手机+电脑端、停止）、审批中心（批准/拒绝）、通知（审批/回复）
- 智能体列表置顶「智枢默认 · 可临时派子智能体」（系统默认智能体，可选中对话，派发状态可见）
- 知识库（文档浏览 + 跨库检索）、工作流（运行/历史/详情）
- 模型设置（查看/测试/设默认，密钥不下发手机）、演示中心（采购案例运行/审批）、任务回放
- 远程控制状态、已配对设备、MCP/Skills、渠道状态
- 断线自动重连（指数退避）

## 构建
需要 JDK 17 + Android SDK 34：
```bash
export JAVA_HOME=<jdk17> ANDROID_HOME=<sdk>
./gradlew assembleDebug
# 产物 app/build/outputs/apk/debug/app-debug.apk
```
`local.properties` 里的 sdk.dir 按本机修改。

## 安装测试
1. 把 APK 传到手机安装（允许未知来源）。
2. 电脑端智枢打开「远程控制」，点二维码显示。
3. 手机打开智枢 App → 扫码配对（2 分钟内）→ 显示已连接。
4. 依次测：对话发问、审批、任务、知识库检索、工作流运行、演示案例。
