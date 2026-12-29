package com.zhishu.app

import android.Manifest
import android.app.NotificationChannel
import android.app.NotificationManager
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import android.os.Bundle
import android.widget.Toast
import androidx.activity.ComponentActivity
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.compose.setContent
import androidx.activity.result.contract.ActivityResultContracts
import androidx.camera.core.CameraSelector
import androidx.camera.core.ImageAnalysis
import androidx.camera.core.Preview
import androidx.camera.lifecycle.ProcessCameraProvider
import androidx.camera.view.PreviewView
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.*
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalLifecycleOwner
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.core.app.NotificationCompat
import androidx.core.content.ContextCompat
import com.google.mlkit.vision.barcode.BarcodeScanning
import com.google.mlkit.vision.barcode.common.Barcode
import com.google.mlkit.vision.common.InputImage
import org.json.JSONArray
import org.json.JSONObject
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicBoolean

// 智枢品牌色：与电脑端 web desk.css 同一套（--green/--ink/--line/--muted/--mint/--light）
val Green = Color(0xFF12765B)
val Accent = Color(0xFF12765B)
val LogoGreen = Color(0xFF117558)
val Bg = Color(0xFFF5F8F6)
val Surface = Color(0xFFFFFFFF)
val Surface2 = Color(0xFFE4F3EC)
val MintSoft = Color(0xFFEDF3F0)
val Line = Color(0xFFE4E9E7)
val TextMain = Color(0xFF192925)
val Muted = Color(0xFF71807B)
val Amber = Color(0xFFAD6B25)
val Red = Color(0xFFB23F30)

fun JSONArray?.objs(): List<JSONObject> =
    if (this == null) emptyList() else List(length()) { optJSONObject(it) ?: JSONObject() }
fun JSONObject.arr(key: String): List<JSONObject> = optJSONArray(key).objs()
/** 默认智能体置顶，其余保持服务端顺序。 */
fun List<JSONObject>.pinnedAgents(): List<JSONObject> =
    sortedByDescending { it.optString("id") == "system:default" }
fun JSONObject.isDefaultAgent(): Boolean = optString("id") == "system:default" || optBoolean("system")

@Composable
fun DefaultAgentBadge() {
    Box(Modifier.clip(RoundedCornerShape(50)).background(Surface2)
        .border(1.dp, Green.copy(alpha = 0.5f), RoundedCornerShape(50))
        .padding(horizontal = 8.dp, vertical = 3.dp)) {
        Text("智枢默认 · 可临时派子智能体", color = Color(0xFF10694F),
            fontSize = 11.sp, fontWeight = FontWeight.Bold)
    }
}
fun fmtTime(ms: Long): String =
    if (ms <= 0) "—" else SimpleDateFormat("MM-dd HH:mm", Locale.CHINA).format(Date(ms))

data class ChatMsg(
    val role: String, var text: String, val taskId: String = "",
    var sources: List<String> = emptyList(), var done: Boolean = false,
)

class AppState(private val context: Context) {
    val store = PairingStore(context)
    var pairings by mutableStateOf<List<Pairing>>(store.load())
    var activeId by mutableStateOf(store.activeId())
    var status by mutableStateOf("未配对")
    var connected by mutableStateOf(false)
    var state by mutableStateOf(JSONObject())
    var tasks by mutableStateOf<List<JSONObject>>(emptyList())
    var messages = mutableStateListOf<ChatMsg>()
    var toast by mutableStateOf<String?>(null)
    var lastError by mutableStateOf<String?>(null)
    val diag = mutableStateListOf<String>()
    private val pendingQueue = mutableListOf<JSONObject>()
    fun logDiag(msg: String) {
        val t = SimpleDateFormat("HH:mm:ss", Locale.CHINA).format(Date())
        diag.add("$t $msg")
        while (diag.size > 60) diag.removeAt(0)
    }
    var threadMessages by mutableStateOf<List<JSONObject>>(emptyList())
    var threadTitle by mutableStateOf("")
    var kbDocs by mutableStateOf<List<JSONObject>>(emptyList())
    var kbHits by mutableStateOf<List<JSONObject>>(emptyList())
    var flowRuns by mutableStateOf<List<JSONObject>>(emptyList())
    var runDetail by mutableStateOf<JSONObject?>(null)
    var caseStatus by mutableStateOf<JSONObject?>(null)
    var caseResult by mutableStateOf<String?>(null)
    var replayItems by mutableStateOf<List<JSONObject>>(emptyList())
    var replayDetail by mutableStateOf<JSONObject?>(null)
    var foreground = true
    private var conn: RelayConnection? = null

    val active: Pairing? get() = pairings.firstOrNull { it.id == activeId } ?: pairings.firstOrNull()
    val approvals: List<JSONObject> get() = state.arr("approvals")

    fun persist() = store.save(pairings, activeId)

    fun connect() {
        val p = active ?: run { status = "未配对：扫码连接智枢电脑"; lastError = null; return }
        activeId = p.id
        conn?.stop()
        conn = RelayConnection(p,
            onStatus = { s, ok, fatal -> runUi {
                status = s; connected = ok; logDiag(s)
                lastError = if (fatal) s else if (ok) null else lastError
                if (ok && pendingQueue.isNotEmpty()) {
                    val queued = pendingQueue.toList(); pendingQueue.clear()
                    queued.forEach { conn?.sendRpc(it) }
                    logDiag("断线排队 ${queued.size} 条已发出")
                }
            } },
            onRpc = { msg -> runUi { onRpc(msg) } },
            onPaired = { runUi { persist() } },
        ).also { it.start() }
    }

    fun addPairing(p: Pairing) {
        logDiag("扫码解析成功：中继 ${p.relay}，开始连接")
        // 同一台电脑（rt+agentPub 相同）重新配对时淘汰旧记录
        pairings = pairings.filterNot { it.rt == p.rt && it.agentPub == p.agentPub } + p
        activeId = p.id
        persist(); messages.clear(); state = JSONObject(); tasks = emptyList()
        connect()
    }

    fun switchPairing(p: Pairing) {
        activeId = p.id; persist()
        messages.clear(); state = JSONObject(); tasks = emptyList()
        connect()
    }

    fun removePairing(p: Pairing) {
        pairings = pairings.filterNot { it.id == p.id }
        if (activeId == p.id) { activeId = pairings.firstOrNull()?.id; conn?.stop() }
        persist()
        if (pairings.isNotEmpty()) connect() else { connected = false; status = "未配对" }
    }

    fun rpc(msg: JSONObject): Boolean {
        val ok = conn?.sendRpc(msg) == true
        if (!ok) {
            if (active != null && msg.optString("type") == "user_message") {
                pendingQueue.add(msg)
                toast = "还没连上，已排队，连上自动发出"
                logDiag("指令排队等待连接")
            } else toast = "还没连上电脑"
        }
        return ok
    }

    fun sendChat(text: String) {
        if (text.isBlank()) return
        messages.add(ChatMsg("user", text, done = true))
        rpc(JSONObject().put("type", "user_message").put("text", text))
    }

    private fun runUi(block: () -> Unit) {
        android.os.Handler(android.os.Looper.getMainLooper()).post(block)
    }

    private fun notify(title: String, body: String, id: Int) {
        if (Build.VERSION.SDK_INT >= 33 &&
            ContextCompat.checkSelfPermission(context, Manifest.permission.POST_NOTIFICATIONS)
            != PackageManager.PERMISSION_GRANTED) return
        val nm = context.getSystemService(NotificationManager::class.java)
        nm.createNotificationChannel(
            NotificationChannel("zhishu", "智枢", NotificationManager.IMPORTANCE_HIGH),
        )
        nm.notify(id, NotificationCompat.Builder(context, "zhishu")
            .setSmallIcon(android.R.drawable.ic_dialog_info)
            .setContentTitle(title).setContentText(body)
            .setStyle(NotificationCompat.BigTextStyle().bigText(body))
            .setAutoCancel(true).build())
    }

    private fun onRpc(msg: JSONObject) {
        when (msg.optString("type")) {
            "sync_snapshot" -> {
                state = msg.optJSONObject("state") ?: JSONObject()
                tasks = msg.arr("tasks")
            }
            "state_update" -> {
                val merged = JSONObject(state.toString())
                val upd = msg.optJSONObject("state") ?: JSONObject()
                upd.keys().forEach { merged.put(it, upd.get(it)) }
                state = merged
                if (msg.has("tasks")) tasks = msg.arr("tasks")
            }
            "task_update" -> {
                val t = msg.optJSONObject("task") ?: return
                tasks = (tasks.filterNot { it.optString("id") == t.optString("id") } + t)
                    .sortedByDescending { it.optLong("started") }
                if (t.optString("status") == "waiting_approval" && !foreground)
                    notify("智枢等审批", t.optString("title"), 2)
            }
            "assistant_delta" -> {
                val tid = msg.optString("taskId")
                val partial = msg.optString("partial")
                val existing = messages.lastOrNull { it.taskId == tid && it.role == "assistant" }
                if (existing == null) messages.add(ChatMsg("assistant", partial, tid))
                else { existing.text = partial; messages[messages.indexOf(existing)] = existing.copy() }
            }
            "tool_event" -> {
                val line = "· ${msg.optString("name")}：${msg.optString("summary")}"
                val tid = msg.optString("taskId")
                val existing = messages.lastOrNull { it.taskId == tid && it.role == "tool" }
                if (existing == null) messages.add(ChatMsg("tool", line, tid, done = true))
                else if (!existing.text.endsWith(line)) {
                    existing.text += "\n" + line
                    messages[messages.indexOf(existing)] = existing.copy()
                }
            }
            "sources" -> {
                val tid = msg.optString("taskId")
                val titles = msg.optJSONArray("titles")?.let { a ->
                    List(a.length()) { a.optString(it) }
                } ?: emptyList()
                messages.lastOrNull { it.taskId == tid && it.role == "assistant" }?.let {
                    it.sources = titles; messages[messages.indexOf(it)] = it.copy()
                }
            }
            "assistant_message" -> {
                val tid = msg.optString("taskId")
                val text = msg.optString("text")
                val existing = messages.lastOrNull { it.taskId == tid && it.role == "assistant" }
                if (existing == null) messages.add(ChatMsg("assistant", text, tid, done = true))
                else { existing.text = text; existing.done = true
                    messages[messages.indexOf(existing)] = existing.copy() }
                if (!foreground) notify("智枢已回复", text.take(120), 3)
            }
            "approval_request" -> {
                notify("电脑请求批准", msg.optString("summary"), 1)
                toast = "有新的审批请求"
                rpc(JSONObject().put("type", "sync"))
            }
            "thread_messages" -> threadMessages = msg.arr("messages")
            "kb_docs" -> kbDocs = msg.arr("docs")
            "kb_hits" -> kbHits = msg.arr("hits")
            "flow_runs" -> flowRuns = msg.arr("runs")
            "run_detail" -> runDetail = msg.optJSONObject("run")
            "case_status_result" -> caseStatus = msg.optJSONObject("result")
                ?: JSONObject().put("error", msg.optString("error"))
            "case_running" -> caseResult = "案例运行中（真实模型约 1-2 分钟）…"
            "case_result" -> caseResult = msg.optJSONObject("result")?.toString(2)
                ?: ("运行失败：" + msg.optString("error"))
            "case_approve_result" -> {
                toast = if (msg.has("error")) "审批失败：${msg.optString("error")}" else "已处理"
                rpc(JSONObject().put("type", "case_status"))
            }
            "replay_list_result" -> replayItems =
                msg.optJSONObject("result")?.arr("items") ?: emptyList()
            "replay_detail_result" -> replayDetail = msg.optJSONObject("result")
            "flow_started" -> toast = if (msg.has("error"))
                "工作流启动失败：${msg.optString("error")}" else "工作流已启动"
            "model_set_default_result", "test_model_result" -> {
                toast = msg.optString("error").ifEmpty {
                    msg.opt("result")?.toString() ?: "已完成"
                }
                rpc(JSONObject().put("type", "sync"))
            }
        }
    }
}

class MainActivity : ComponentActivity() {
    private lateinit var app: AppState
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        app = AppState(this)
        handleDeepLink(intent)
        if (app.active != null) app.connect()
        setContent {
            MaterialTheme(colorScheme = lightColorScheme(primary = Green, onPrimary = Color.White, background = Bg, surface = Surface, onSurface = TextMain, onBackground = TextMain, outline = Line, secondaryContainer = Surface2, onSecondaryContainer = Color(0xFF10694F))) {
                ZhishuApp(app)
            }
        }
    }
    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent); handleDeepLink(intent)
    }
    private fun handleDeepLink(intent: Intent?) {
        val data = intent?.dataString ?: return
        if (data.startsWith("zhishu://")) {
            try { app.addPairing(parsePairingCode(data)) }
            catch (e: Exception) { Toast.makeText(this, e.message, Toast.LENGTH_LONG).show() }
        }
    }
    override fun onResume() { super.onResume(); if (::app.isInitialized) app.foreground = true }
    override fun onPause() { super.onPause(); if (::app.isInitialized) app.foreground = false }
}

enum class Tab(val label: String) { Home("首页"), Chat("对话"), Tasks("任务"), Approvals("审批"), More("更多") }
enum class Page { Main, Scan, Threads, ThreadDetail, Agents, Knowledge, KbDetail, Flows, FlowDetail,
    Models, Demo, Remote, Devices, Replay, ReplayDetail, McpSkills, Channels }

// ===== 智枢品牌组件：层叠 Logo / 圆角方 Bot 头像（同电脑端 .avatar）/ 胶囊分段 =====
// 电脑端 avatar 四色：松绿 / 湖蓝 / 浅紫 / 琥珀（浅底 + 深图标）
val AvatarPairs = listOf(
    Color(0xFFE0F4E9) to Color(0xFF148262),
    Color(0xFFE4EFFE) to Color(0xFF31629D),
    Color(0xFFEDE7FF) to Color(0xFF7252A7),
    Color(0xFFFFF0D7) to Color(0xFFAD6B25),
)

@Composable
fun AgentAvatar(name: String, size: Int = 40, seed: Int = name.hashCode()) {
    val (bg, fg) = AvatarPairs[((seed % AvatarPairs.size) + AvatarPairs.size) % AvatarPairs.size]
    Box(Modifier.size(size.dp).clip(RoundedCornerShape((size * 0.31f).dp)).background(bg),
        contentAlignment = Alignment.Center) {
        Icon(Icons.Filled.SmartToy, null, tint = fg, modifier = Modifier.size((size * 0.58f).dp))
    }
}

// 智枢 Logo：同电脑端 logo.svg（绿圆角方 + 白菱形 + 两层薄荷折线）
@Composable
fun ZhishuLogo(size: Int = 72) {
    androidx.compose.foundation.Canvas(
        Modifier.size(size.dp).clip(RoundedCornerShape((size * 0.27f).dp)).background(LogoGreen)
    ) {
        val w = this.size.width; val h = this.size.height
        fun x(v: Float) = w * v / 56f
        fun y(v: Float) = h * v / 56f
        val diamond = androidx.compose.ui.graphics.Path().apply {
            moveTo(x(12f), y(20f)); lineTo(x(28f), y(11f)); lineTo(x(44f), y(20f)); lineTo(x(28f), y(29f)); close()
        }
        drawPath(diamond, Color.White)
        val stroke = androidx.compose.ui.graphics.drawscope.Stroke(
            width = x(4f), cap = androidx.compose.ui.graphics.StrokeCap.Round,
            join = androidx.compose.ui.graphics.StrokeJoin.Round)
        val chev1 = androidx.compose.ui.graphics.Path().apply {
            moveTo(x(12f), y(27.5f)); lineTo(x(28f), y(36.5f)); lineTo(x(44f), y(27.5f))
        }
        val chev2 = androidx.compose.ui.graphics.Path().apply {
            moveTo(x(12f), y(35f)); lineTo(x(28f), y(44f)); lineTo(x(44f), y(35f))
        }
        drawPath(chev1, Color(0xFFACF1D5), style = stroke)
        drawPath(chev2, Color(0xFF8CE4BD), style = stroke)
    }
}

@Composable
fun MainAvatar(size: Int = 72, online: Boolean = false) {
    Box(contentAlignment = Alignment.BottomEnd) {
        ZhishuLogo(size)
        Box(Modifier.size(16.dp).clip(RoundedCornerShape(50))
            .background(if (online) Color(0xFF1FA97A) else Red).border(3.dp, Bg, RoundedCornerShape(50)))
    }
}

@Composable
fun CircleBtn(icon: androidx.compose.ui.graphics.vector.ImageVector, badge: Int = 0, onClick: () -> Unit) {
    BadgedBox(badge = { if (badge > 0) Badge { Text("$badge") } }) {
        Box(Modifier.size(52.dp).clip(RoundedCornerShape(50)).background(Surface)
            .border(1.dp, Line, RoundedCornerShape(50)).clickable { onClick() },
            contentAlignment = Alignment.Center) {
            Icon(icon, null, tint = TextMain, modifier = Modifier.size(24.dp))
        }
    }
}

@Composable
fun Segmented(options: List<String>, selected: Int, onSelect: (Int) -> Unit, modifier: Modifier = Modifier) {
    Row(modifier.clip(RoundedCornerShape(50)).background(Surface)
        .border(1.dp, Line, RoundedCornerShape(50)).padding(4.dp)) {
        options.forEachIndexed { i, label ->
            Box(Modifier.weight(1f).clip(RoundedCornerShape(50))
                .background(if (i == selected) Color(0xFFDFF0E8) else Color.Transparent)
                .clickable { onSelect(i) }.padding(vertical = 9.dp),
                contentAlignment = Alignment.Center) {
                Text(label, color = if (i == selected) Color(0xFF10694F) else Muted,
                    fontWeight = if (i == selected) FontWeight.Bold else FontWeight.Normal,
                    fontSize = 15.sp)
            }
        }
    }
}

fun relTime(ms: Long): String {
    if (ms <= 0) return ""
    val diff = System.currentTimeMillis() - ms
    return when {
        diff < 60_000 -> "刚刚"
        diff < 3600_000 -> "${diff / 60_000}分钟前"
        diff < 86400_000 -> "${diff / 3600_000}小时前"
        diff < 2 * 86400_000 -> "昨天"
        diff < 7 * 86400_000 -> "${diff / 86400_000}天前"
        else -> fmtTime(ms)
    }
}

@Composable
fun ZhishuApp(app: AppState) {
    var tab by remember { mutableStateOf(Tab.Chat) }
    var page by remember { mutableStateOf(Page.Main) }
    var detailArg by remember { mutableStateOf<JSONObject?>(null) }
    val context = LocalContext.current
    val notifLauncher = rememberLauncherForActivityResult(
        ActivityResultContracts.RequestPermission()) { }
    LaunchedEffect(Unit) {
        if (Build.VERSION.SDK_INT >= 33) notifLauncher.launch(Manifest.permission.POST_NOTIFICATIONS)
    }
    LaunchedEffect(app.toast) {
        app.toast?.let { Toast.makeText(context, it, Toast.LENGTH_LONG).show(); app.toast = null }
    }
    fun open(p: Page, arg: JSONObject? = null) { detailArg = arg; page = p }

    Box(Modifier.fillMaxSize().background(Bg)) {
        Column(Modifier.fillMaxSize().statusBarsPadding()) {
            if (page != Page.Main) {
                Row(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 10.dp),
                    verticalAlignment = Alignment.CenterVertically) {
                    CircleBtn(Icons.Filled.ArrowBack) { page = Page.Main }
                    Spacer(Modifier.width(12.dp))
                    Column(Modifier.weight(1f)) {
                        Text(app.active?.name ?: "智枢", fontWeight = FontWeight.Bold, fontSize = 17.sp)
                        Text(app.status, color = if (app.connected) Green else Muted, fontSize = 12.sp)
                    }
                    if (!app.connected && app.active != null)
                        TextButton(onClick = { app.connect() }) { Text("重连") }
                }
            }
            app.lastError?.let { err ->
                if (app.pairings.isNotEmpty()) Column(
                    Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 6.dp)
                        .clip(RoundedCornerShape(18.dp)).background(Color(0xFFFFF0EE))
                        .border(1.dp, Red.copy(alpha = 0.5f), RoundedCornerShape(18.dp))
                        .padding(14.dp)) {
                    Text("连接不上", color = Red, fontWeight = FontWeight.Bold)
                    Text(err, color = TextMain, fontSize = 13.sp,
                        modifier = Modifier.padding(vertical = 4.dp))
                    Row {
                        Button(onClick = { app.lastError = null; page = Page.Scan },
                            modifier = Modifier.weight(1f)) { Text("重新扫码") }
                        Spacer(Modifier.width(10.dp))
                        OutlinedButton(onClick = { app.lastError = null; app.connect() },
                            modifier = Modifier.weight(1f)) { Text("重试连接") }
                    }
                    Row(Modifier.padding(top = 8.dp)) {
                        val ctx = LocalContext.current
                        OutlinedButton(onClick = {
                            val cm = ctx.getSystemService(Context.CLIPBOARD_SERVICE)
                                as android.content.ClipboardManager
                            cm.setPrimaryClip(android.content.ClipData.newPlainText(
                                "智枢诊断", app.diag.joinToString("\n")))
                            app.toast = "诊断日志已复制（已脱敏）"
                        }, modifier = Modifier.weight(1f)) { Text("复制诊断日志") }
                    }
                }
            }
            Box(Modifier.weight(1f).fillMaxWidth()) {
                if (app.pairings.isEmpty() && page != Page.Scan) {
                    PairingEmpty(app) { page = Page.Scan }
                } else when (page) {
                    Page.Scan -> ScanScreen(app) { page = Page.Main }
                    Page.Threads -> ThreadsScreen(app) { open(Page.ThreadDetail, it) }
                    Page.ThreadDetail -> ThreadDetailScreen(app)
                    Page.Agents -> AgentsScreen(app)
                    Page.Knowledge -> KnowledgeScreen(app) { open(Page.KbDetail, it) }
                    Page.KbDetail -> KbDetailScreen(app, detailArg)
                    Page.Flows -> FlowsScreen(app) { open(Page.FlowDetail, it) }
                    Page.FlowDetail -> FlowDetailScreen(app, detailArg)
                    Page.Models -> ModelsScreen(app)
                    Page.Demo -> DemoScreen(app)
                    Page.Remote -> RemoteScreen(app) { page = Page.Scan }
                    Page.Devices -> DevicesScreen(app) { page = Page.Scan }
                    Page.Replay -> ReplayScreen(app) { open(Page.ReplayDetail, it) }
                    Page.ReplayDetail -> ReplayDetailScreen(app)
                    Page.McpSkills -> McpSkillsScreen(app)
                    Page.Channels -> ChannelsScreen(app)
                    Page.Main -> when (tab) {
                        Tab.Home -> HomeScreen(app,
                            goChat = { tab = Tab.Chat },
                            goTab = { tab = it }, open = { open(it) })
                        Tab.Chat -> ChatScreen(app,
                            openList = { tab = Tab.Home },
                            openTasks = { tab = Tab.Tasks },
                            openMore = { tab = Tab.More })
                        Tab.Tasks -> Column {
                            Row(Modifier.fillMaxWidth().padding(16.dp),
                                verticalAlignment = Alignment.CenterVertically) {
                                CircleBtn(Icons.Filled.ArrowBack) { tab = Tab.Chat }
                                Spacer(Modifier.width(12.dp))
                                Text("任务", fontSize = 20.sp, fontWeight = FontWeight.Bold)
                            }
                            TasksScreen(app)
                        }
                        Tab.Approvals -> Column {
                            Row(Modifier.fillMaxWidth().padding(16.dp),
                                verticalAlignment = Alignment.CenterVertically) {
                                CircleBtn(Icons.Filled.ArrowBack) { tab = Tab.Chat }
                                Spacer(Modifier.width(12.dp))
                                Text("审批", fontSize = 20.sp, fontWeight = FontWeight.Bold)
                            }
                            ApprovalsScreen(app)
                        }
                        Tab.More -> Column {
                            Row(Modifier.fillMaxWidth().padding(16.dp),
                                verticalAlignment = Alignment.CenterVertically) {
                                CircleBtn(Icons.Filled.ArrowBack) { tab = Tab.Chat }
                                Spacer(Modifier.width(12.dp))
                                Text("全部功能", fontSize = 20.sp, fontWeight = FontWeight.Bold)
                            }
                            MoreScreen(app) { open(it) }
                        }
                    }
                }
            }
        }
    }
}

@Composable
fun CardBox(content: @Composable ColumnScope.() -> Unit) {
    Column(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 5.dp)
        .clip(RoundedCornerShape(15.dp)).background(Surface)
        .border(1.dp, Line, RoundedCornerShape(15.dp)).padding(16.dp), content = content)
}

@Composable
fun SectionTitle(text: String) {
    Text(text, fontSize = 15.sp, fontWeight = FontWeight.Bold, color = Muted,
        modifier = Modifier.padding(start = 20.dp, top = 20.dp, bottom = 8.dp))
}

@Composable
fun PairingEmpty(app: AppState, onScan: () -> Unit) {
    var paste by remember { mutableStateOf("") }
    var error by remember { mutableStateOf<String?>(null) }
    val context = LocalContext.current
    Column(Modifier.fillMaxSize().padding(28.dp), horizontalAlignment = Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.Center) {
        MainAvatar(96, online = false)
        Spacer(Modifier.height(20.dp))
        Text("智枢 · 智能工作台", fontSize = 26.sp, fontWeight = FontWeight.Bold)
        Spacer(Modifier.height(8.dp))
        Text("扫码连接你的电脑，我就在手机上陪你干活。\n端到端加密，中继只转发密文。",
            color = Muted, textAlign = androidx.compose.ui.text.style.TextAlign.Center)
        Spacer(Modifier.height(28.dp))
        Button(onClick = onScan, modifier = Modifier.fillMaxWidth().height(58.dp),
            shape = RoundedCornerShape(50)) {
            Icon(Icons.Filled.QrCodeScanner, null); Spacer(Modifier.width(8.dp))
            Text("扫码配对", fontSize = 17.sp, fontWeight = FontWeight.Bold)
        }
        Text("电脑端智枢 → 远程控制 → 显示二维码（2 分钟内扫）",
            color = Muted, fontSize = 12.sp, modifier = Modifier.padding(top = 10.dp))
        Spacer(Modifier.height(24.dp))
        OutlinedTextField(paste, { paste = it }, label = { Text("或粘贴配对码 JARVIS1.…") },
            modifier = Modifier.fillMaxWidth(), minLines = 2, shape = RoundedCornerShape(18.dp))
        error?.let { Text(it, color = Red, fontSize = 13.sp,
            modifier = Modifier.padding(top = 8.dp)) }
        Spacer(Modifier.height(10.dp))
        OutlinedButton(onClick = {
            try { app.addPairing(parsePairingCode(paste)); error = null }
            catch (e: Exception) { error = e.message }
        }, modifier = Modifier.fillMaxWidth().height(50.dp), shape = RoundedCornerShape(50)) {
            Text("粘贴配对")
        }
    }
}

@Composable
fun ScanScreen(app: AppState, onDone: () -> Unit) {
    val context = LocalContext.current
    val lifecycleOwner = LocalLifecycleOwner.current
    var granted by remember {
        mutableStateOf(ContextCompat.checkSelfPermission(context, Manifest.permission.CAMERA)
            == PackageManager.PERMISSION_GRANTED)
    }
    val launcher = rememberLauncherForActivityResult(
        ActivityResultContracts.RequestPermission()) { granted = it }
    LaunchedEffect(Unit) { if (!granted) launcher.launch(Manifest.permission.CAMERA) }
    var paste by remember { mutableStateOf("") }
    Column(Modifier.fillMaxSize()) {
        if (granted) {
            Box(Modifier.fillMaxWidth().weight(1f).background(Color.Black)) {
                AndroidView(factory = { ctx ->
                    val previewView = PreviewView(ctx)
                    val future = ProcessCameraProvider.getInstance(ctx)
                    val done = AtomicBoolean(false)
                    future.addListener({
                        val provider = future.get()
                        val preview = Preview.Builder().build()
                            .also { it.setSurfaceProvider(previewView.surfaceProvider) }
                        val scanner = BarcodeScanning.getClient()
                        val analysis = ImageAnalysis.Builder()
                            .setBackpressureStrategy(ImageAnalysis.STRATEGY_KEEP_ONLY_LATEST)
                            .build()
                        analysis.setAnalyzer(Executors.newSingleThreadExecutor()) { proxy ->
                            val media = proxy.image
                            if (media != null && !done.get()) {
                                val image = InputImage.fromMediaImage(
                                    media, proxy.imageInfo.rotationDegrees)
                                scanner.process(image)
                                    .addOnSuccessListener { codes: List<Barcode> ->
                                        val raw = codes.firstOrNull()?.rawValue
                                        if (raw != null && done.compareAndSet(false, true)) {
                                            try {
                                                app.addPairing(parsePairingCode(raw))
                                                Toast.makeText(ctx, "配对成功，正在连接",
                                                    Toast.LENGTH_SHORT).show()
                                                onDone()
                                            } catch (e: Exception) {
                                                done.set(false)
                                                Toast.makeText(ctx, e.message,
                                                    Toast.LENGTH_LONG).show()
                                            }
                                        }
                                    }
                                    .addOnCompleteListener { proxy.close() }
                            } else proxy.close()
                        }
                        provider.unbindAll()
                        provider.bindToLifecycle(lifecycleOwner,
                            CameraSelector.DEFAULT_BACK_CAMERA, preview, analysis)
                    }, ContextCompat.getMainExecutor(ctx))
                    previewView
                }, modifier = Modifier.fillMaxSize())
                Box(Modifier.align(Alignment.Center).size(240.dp)
                    .border(2.dp, Color.White, RoundedCornerShape(24.dp)))
                Text("对准智枢远程控制页二维码", color = Color.White,
                    modifier = Modifier.align(Alignment.TopCenter).padding(top = 24.dp))
            }
        } else {
            Column(Modifier.weight(1f).padding(24.dp),
                verticalArrangement = Arrangement.Center) {
                Text("相机权限未开启", fontWeight = FontWeight.Bold, fontSize = 18.sp)
                Text("允许相机后扫码，或在下方粘贴配对码。", color = Muted)
                Spacer(Modifier.height(12.dp))
                Button(onClick = { launcher.launch(Manifest.permission.CAMERA) }) { Text("开启相机") }
            }
        }
        Column(Modifier.background(Surface).padding(16.dp)) {
            OutlinedTextField(paste, { paste = it },
                label = { Text("粘贴配对码 / 深链兜底") }, modifier = Modifier.fillMaxWidth())
            Spacer(Modifier.height(8.dp))
            Row {
                OutlinedButton(onClick = onDone, modifier = Modifier.weight(1f)) { Text("取消") }
                Spacer(Modifier.width(10.dp))
                Button(onClick = {
                    try { app.addPairing(parsePairingCode(paste)); onDone() }
                    catch (e: Exception) {
                        Toast.makeText(context, e.message, Toast.LENGTH_LONG).show()
                    }
                }, modifier = Modifier.weight(1f)) { Text("配对") }
            }
        }
    }
}

@Composable
fun NavRow(icon: androidx.compose.ui.graphics.vector.ImageVector, label: String,
           badge: String = "", active: Boolean = false, onClick: () -> Unit) {
    Row(Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 2.dp)
        .clip(RoundedCornerShape(12.dp))
        .background(if (active) Color(0xFFDFF0E8) else Color.Transparent)
        .clickable { onClick() }.padding(horizontal = 14.dp, vertical = 13.dp),
        verticalAlignment = Alignment.CenterVertically) {
        Icon(icon, null, tint = if (active) Color(0xFF10694F) else TextMain,
            modifier = Modifier.size(24.dp))
        Spacer(Modifier.width(16.dp))
        Text(label, fontSize = 18.sp, modifier = Modifier.weight(1f),
            color = if (active) Color(0xFF10694F) else TextMain,
            fontWeight = if (active) FontWeight.Bold else FontWeight.Normal)
        if (badge.isNotEmpty()) Text(badge, color = Muted, fontSize = 13.sp)
    }
}

@Composable
fun HomeScreen(app: AppState, goChat: () -> Unit, goTab: (Tab) -> Unit, open: (Page) -> Unit) {
    val agents = app.state.arr("agents").pinnedAgents()
    val selectedId = app.state.optString("selectedAgentId")
    val threads = app.state.arr("threads")
    Box(Modifier.fillMaxSize()) {
        LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(bottom = 110.dp)) {
            item {
                Row(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 12.dp),
                    verticalAlignment = Alignment.CenterVertically) {
                    CircleBtn(Icons.Filled.ArrowBack) { goChat() }
                    Spacer(Modifier.width(14.dp))
                    ZhishuLogo(36)
                    Spacer(Modifier.width(10.dp))
                    Column(Modifier.weight(1f)) {
                        Text("智枢", fontSize = 19.sp, fontWeight = FontWeight.Bold)
                        Text(app.active?.name ?: "本地工作区", color = Muted, fontSize = 12.sp)
                    }
                    Icon(Icons.Filled.Wifi, null, tint = Muted, modifier = Modifier.size(20.dp))
                    Spacer(Modifier.width(6.dp))
                    Box(Modifier.size(10.dp).clip(RoundedCornerShape(50))
                        .background(if (app.connected) Green else Red))
                }
                Text(app.status, color = if (app.connected) Green else Muted, fontSize = 12.sp,
                    modifier = Modifier.padding(start = 128.dp, bottom = 8.dp))
            }
            if (app.approvals.isNotEmpty()) item {
                Column(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 4.dp)
                    .clip(RoundedCornerShape(20.dp)).background(Color(0xFFFFFAF0))
                    .border(1.dp, Amber.copy(alpha = 0.6f), RoundedCornerShape(20.dp))
                    .clickable { goTab(Tab.Approvals) }.padding(16.dp)) {
                    Text("⚠ ${app.approvals.size} 个审批等你决定", color = Amber,
                        fontWeight = FontWeight.Bold, fontSize = 16.sp)
                    Text(app.approvals.first().optString("summary"), color = TextMain,
                        fontSize = 13.sp, modifier = Modifier.padding(top = 4.dp))
                }
            }
            // 与电脑端侧边栏同名同序，全部一级可见
            item {
                NavRow(Icons.Filled.Edit, "新对话") { app.messages.clear(); goChat() }
                NavRow(Icons.Filled.SmartToy, "Agent 管理", "${agents.size}") { open(Page.Agents) }
                NavRow(Icons.Filled.MenuBook, "知识库", "${app.state.arr("bases").size}") { open(Page.Knowledge) }
                NavRow(Icons.Filled.AccountTree, "工作流", "${app.state.arr("flows").size}") { open(Page.Flows) }
                NavRow(Icons.Filled.ChatBubbleOutline, "消息渠道") { open(Page.Channels) }
                NavRow(Icons.Filled.Monitor, "远程控制", if (app.connected) "已连接" else "未连接",
                    active = true) { open(Page.Remote) }
                NavRow(Icons.Filled.AutoAwesome, "演示中心") { open(Page.Demo) }
                NavRow(Icons.Filled.Settings, "设置") { open(Page.Models) }
                NavRow(Icons.Filled.Schedule, "任务") { goTab(Tab.Tasks) }
                NavRow(Icons.Filled.History, "任务回放") { open(Page.Replay) }
                NavRow(Icons.Filled.PhoneAndroid, "我的电脑", "${app.pairings.size}") { open(Page.Devices) }
                NavRow(Icons.Filled.Extension, "MCP 与 Skills") { open(Page.McpSkills) }
            }
            item { SectionTitle("智能体") }
            if (agents.isEmpty()) item {
                Text(if (app.connected) "电脑端还没有智能体" else "连接后这里会出现你的智能体",
                    color = Muted, modifier = Modifier.padding(horizontal = 20.dp))
            }
            items(agents) { a ->
                Row(Modifier.fillMaxWidth().clickable {
                    app.rpc(JSONObject().put("type", "select_agent")
                        .put("agentId", a.optString("id")))
                    goChat()
                }.padding(horizontal = 20.dp, vertical = 10.dp),
                    verticalAlignment = Alignment.CenterVertically) {
                    AgentAvatar(a.optString("name"), 44)
                    Spacer(Modifier.width(16.dp))
                    Column(Modifier.weight(1f)) {
                        Text(a.optString("name"), fontSize = 18.sp, fontWeight = FontWeight.Medium)
                        if (a.isDefaultAgent()) {
                            Spacer(Modifier.height(4.dp)); DefaultAgentBadge()
                        }
                    }
                    if (a.optString("id") == selectedId) {
                        Text("当前", color = Green, fontSize = 14.sp, fontWeight = FontWeight.Bold)
                    }
                }
            }
            item { SectionTitle("最近对话") }
            if (threads.isEmpty()) item {
                Text("暂无历史对话", color = Muted, modifier = Modifier.padding(horizontal = 20.dp))
            }
            items(threads.take(30)) { t ->
                Column(Modifier.fillMaxWidth().clickable {
                    app.threadTitle = t.optString("title")
                    app.threadMessages = emptyList()
                    app.rpc(JSONObject().put("type", "get_thread")
                        .put("threadId", t.optString("id")))
                    open(Page.ThreadDetail)
                }.padding(horizontal = 20.dp, vertical = 12.dp)) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Text(t.optString("title").ifEmpty { "未命名对话" },
                            fontSize = 17.sp, maxLines = 1, modifier = Modifier.weight(1f))
                        Icon(Icons.Filled.KeyboardArrowRight, null, tint = Muted)
                    }
                    Text("${t.optString("agent_name")} · ${relTime(t.optLong("updated"))}",
                        color = Muted, fontSize = 14.sp)
                }
                Box(Modifier.fillMaxWidth().padding(start = 20.dp).height(1.dp)
                    .background(Line.copy(alpha = 0.6f)))
            }
        }
        Row(Modifier.align(Alignment.BottomStart).padding(16.dp)
            .clip(RoundedCornerShape(50)).background(Surface)
            .border(1.dp, Line, RoundedCornerShape(50)).padding(horizontal = 10.dp, vertical = 6.dp),
            verticalAlignment = Alignment.CenterVertically) {
            BadgedBox(badge = {
                if (app.approvals.isNotEmpty()) Badge { Text("${app.approvals.size}") }
            }) {
                IconButton(onClick = { open(Page.Models) }) {
                    Icon(Icons.Filled.Settings, null, tint = TextMain)
                }
            }
            IconButton(onClick = { goTab(Tab.Tasks) }) {
                Icon(Icons.Filled.Schedule, null, tint = TextMain)
            }
        }
        Box(Modifier.align(Alignment.BottomEnd).padding(16.dp).size(62.dp)
            .clip(RoundedCornerShape(50)).background(Surface)
            .border(1.dp, Line, RoundedCornerShape(50))
            .clickable { app.messages.clear(); goChat() },
            contentAlignment = Alignment.Center) {
            Icon(Icons.Filled.Edit, null, tint = TextMain, modifier = Modifier.size(26.dp))
        }
    }
}

@Composable
fun ChatScreen(app: AppState, openList: () -> Unit, openTasks: () -> Unit, openMore: () -> Unit) {
    var input by remember { mutableStateOf("") }
    var seg by remember { mutableStateOf(0) }
    var taskFilter by remember { mutableStateOf(0) }
    val agents = app.state.arr("agents").pinnedAgents()
    val selectedId = app.state.optString("selectedAgentId")
    val selected = agents.firstOrNull { it.optString("id") == selectedId }
    val listState = rememberLazyListState()
    LaunchedEffect(app.messages.size, app.messages.lastOrNull()?.text) {
        if (app.messages.isNotEmpty()) listState.animateScrollToItem(app.messages.size - 1)
    }
    Column(Modifier.fillMaxSize()) {
        // 顶部：左列表钮 / 头像居中 / 右时钟+更多
        Box(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 10.dp)) {
            CircleBtn(Icons.Filled.Forum, badge = app.approvals.size) { openList() }
            Column(Modifier.align(Alignment.Center), horizontalAlignment = Alignment.CenterHorizontally) {
                MainAvatar(68, online = app.connected)
                Text(selected?.optString("name") ?: "智枢", fontWeight = FontWeight.Bold,
                    fontSize = 15.sp, modifier = Modifier.padding(top = 4.dp))
                if (selected?.isDefaultAgent() == true) {
                    Spacer(Modifier.height(3.dp)); DefaultAgentBadge()
                }
                Text(if (app.connected) "在线" else app.status,
                    color = if (app.connected) Green else Muted, fontSize = 11.sp, maxLines = 1)
            }
            Row(Modifier.align(Alignment.CenterEnd)) {
                CircleBtn(Icons.Filled.Schedule) { openTasks() }
                Spacer(Modifier.width(10.dp))
                CircleBtn(Icons.Filled.MoreHoriz) { openMore() }
            }
        }
        Segmented(listOf("对话", "任务", "审批" + if (app.approvals.isNotEmpty()) " ${app.approvals.size}" else ""), seg, { seg = it },
            Modifier.fillMaxWidth().padding(horizontal = 52.dp, vertical = 6.dp))
        when (seg) {
            1 -> LazyColumn(Modifier.weight(1f).fillMaxWidth()) {
                item {
                    Row(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 8.dp)) {
                        listOf("今日", "运行中", "例行", "全部").forEachIndexed { i, label ->
                            Box(Modifier.padding(end = 8.dp).clip(RoundedCornerShape(50))
                                .background(if (taskFilter == i) Color(0xFFDFF0E8) else Surface)
                                .border(1.dp, Line, RoundedCornerShape(50))
                                .clickable { taskFilter = i }
                                .padding(horizontal = 16.dp, vertical = 8.dp)) {
                                Text(label, color = if (taskFilter == i) Color(0xFF10694F) else Muted,
                                    fontSize = 14.sp)
                            }
                        }
                    }
                    val running = app.tasks.count { it.optString("status") == "running" }
                    Text("$running 个任务运行中 · ${app.approvals.size} 个待审批",
                        color = Muted, fontSize = 13.sp,
                        modifier = Modifier.padding(start = 20.dp, bottom = 4.dp))
                }
                if (taskFilter == 2) {
                    item { SectionTitle("例行任务 · 工作流") }
                    val flows = app.state.arr("flows")
                    if (flows.isEmpty()) item { CardBox { Text("暂无工作流，在电脑端创建后这里可运行", color = Muted) } }
                    items(flows) { f ->
                        CardBox {
                            Row(verticalAlignment = Alignment.CenterVertically) {
                                Column(Modifier.weight(1f)) {
                                    Text(f.optString("name"), fontSize = 17.sp, fontWeight = FontWeight.Medium)
                                    Text("已运行 ${f.optInt("run_count")} 次", color = Muted, fontSize = 12.sp)
                                }
                                Button(onClick = {
                                    app.rpc(JSONObject().put("type", "run_flow")
                                        .put("flowId", f.optString("id"))
                                        .put("question", f.optString("question")))
                                    app.toast = "已启动「${f.optString("name")}」"
                                }, shape = RoundedCornerShape(50)) { Text("运行") }
                            }
                        }
                    }
                }
                item { SectionTitle("任务") }
                if (app.tasks.isEmpty()) item { CardBox { Text("今天还没有任务，去对话里派一个", color = Muted) } }
                items(app.tasks.filter {
                    when (taskFilter) {
                        1 -> it.optString("status") == "running"
                        2 -> false
                        0 -> it.optLong("started") > System.currentTimeMillis() - 86400_000
                        else -> true
                    }
                }.sortedByDescending { it.optLong("started") }) { TaskCard(app, it) }
                if (app.approvals.isNotEmpty()) {
                    item { SectionTitle("待审批") }
                    items(app.approvals) { a ->
                        CardBox {
                            Text(a.optString("toolName").ifEmpty { "操作审批" },
                                fontWeight = FontWeight.Bold, color = Amber)
                            Text(a.optString("summary"), modifier = Modifier.padding(vertical = 6.dp))
                            Row {
                                OutlinedButton(onClick = {
                                    app.rpc(JSONObject().put("type", "approval_decision")
                                        .put("id", a.optString("id")).put("decision", "rejected"))
                                }, modifier = Modifier.weight(1f)) { Text("拒绝") }
                                Spacer(Modifier.width(10.dp))
                                Button(onClick = {
                                    app.rpc(JSONObject().put("type", "approval_decision")
                                        .put("id", a.optString("id")).put("decision", "approved"))
                                }, modifier = Modifier.weight(1f)) { Text("批准") }
                            }
                        }
                    }
                }
                item { Spacer(Modifier.height(16.dp)) }
            }
            2 -> Box(Modifier.weight(1f).fillMaxWidth()) { ApprovalsScreen(app) }
            else -> LazyColumn(state = listState, modifier = Modifier.weight(1f).fillMaxWidth(),
                contentPadding = PaddingValues(horizontal = 16.dp, vertical = 10.dp)) {
                if (app.messages.isEmpty()) item {
                    Column(Modifier.fillMaxWidth().padding(top = 36.dp),
                        horizontalAlignment = Alignment.CenterHorizontally) {
                        MainAvatar(84, online = app.connected)
                        Spacer(Modifier.height(16.dp))
                        Text("有什么要我做的？", fontSize = 22.sp, fontWeight = FontWeight.Bold)
                        Text(if (app.connected) "指令会发到你的电脑上执行"
                            else "还没连上电脑，先看上方提示重新扫码",
                            color = Muted, modifier = Modifier.padding(top = 6.dp))
                        Spacer(Modifier.height(20.dp))
                        listOf(
                            "采购金额超过多少需要人工审批？星桥项目什么时候内测？",
                            "运行华桥制造采购案例",
                            "今天有什么任务在跑？",
                        ).forEach { q ->
                            Box(Modifier.fillMaxWidth().padding(vertical = 5.dp)
                                .clip(RoundedCornerShape(50)).background(Surface)
                                .border(1.dp, Line, RoundedCornerShape(50))
                                .clickable { app.sendChat(q) }
                                .padding(horizontal = 18.dp, vertical = 13.dp)) {
                                Text(q, fontSize = 15.sp)
                            }
                        }
                    }
                }
                items(app.messages) { m ->
                    when (m.role) {
                        "user" -> Row(Modifier.fillMaxWidth().padding(vertical = 5.dp),
                            horizontalArrangement = Arrangement.End) {
                            Box(Modifier.widthIn(max = 310.dp)
                                .clip(RoundedCornerShape(topStart = 16.dp, topEnd = 16.dp,
                                    bottomStart = 16.dp, bottomEnd = 4.dp)).background(MintSoft)
                                .padding(horizontal = 18.dp, vertical = 14.dp)) {
                                Text(m.text, fontSize = 16.sp, lineHeight = 23.sp)
                            }
                        }
                        "tool" -> Row(Modifier.fillMaxWidth().padding(vertical = 4.dp),
                            verticalAlignment = Alignment.Top) {
                            AgentAvatar("子", 30, seed = m.text.hashCode())
                            Spacer(Modifier.width(10.dp))
                            Column(Modifier.clip(RoundedCornerShape(18.dp)).background(Surface)
                                .border(1.dp, Line, RoundedCornerShape(18.dp))
                                .padding(horizontal = 14.dp, vertical = 10.dp)) {
                                Text("子智能体", color = Muted, fontSize = 11.sp)
                                Text(m.text.removePrefix("· "), fontSize = 13.sp, color = TextMain)
                            }
                        }
                        else -> Row(Modifier.fillMaxWidth().padding(vertical = 5.dp)) {
                            Box(Modifier.widthIn(max = 340.dp)
                                .clip(RoundedCornerShape(15.dp)).background(Surface)
                                .border(1.dp, Line, RoundedCornerShape(15.dp))
                                .padding(horizontal = 18.dp, vertical = 14.dp)) {
                                Column {
                                    Text(m.text.ifEmpty { "思考中…" }, fontSize = 16.sp,
                                        lineHeight = 24.sp)
                                    if (!m.done) Text("● ● ●", color = Green, fontSize = 12.sp,
                                        modifier = Modifier.padding(top = 6.dp))
                                    if (m.sources.isNotEmpty()) {
                                        Spacer(Modifier.height(8.dp))
                                        Text("来源：" + m.sources.joinToString("、"),
                                            color = Muted, fontSize = 12.sp)
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }
        if (agents.size > 1 && seg == 0) Row(
            Modifier.fillMaxWidth().horizontalScroll(rememberScrollState())
                .padding(horizontal = 16.dp, vertical = 4.dp),
        ) {
            agents.forEach { a ->
                val sel = a.optString("id") == selectedId
                Row(Modifier.padding(end = 8.dp).clip(RoundedCornerShape(50))
                    .background(if (sel) Surface2 else Surface)
                    .border(1.dp, if (sel) Green.copy(alpha = 0.6f) else Line, RoundedCornerShape(50))
                    .clickable {
                        app.rpc(JSONObject().put("type", "select_agent")
                            .put("agentId", a.optString("id")))
                    }.padding(horizontal = 10.dp, vertical = 5.dp),
                    verticalAlignment = Alignment.CenterVertically) {
                    AgentAvatar(a.optString("name"), 20)
                    Spacer(Modifier.width(6.dp))
                    Text(a.optString("name") + if (a.isDefaultAgent()) " · 临时派活" else "",
                        fontSize = 13.sp, color = if (sel) TextMain else Muted,
                        fontWeight = if (a.isDefaultAgent()) FontWeight.Bold else FontWeight.Normal)
                }
            }
        }
        // 底部胶囊输入框
        Row(Modifier.fillMaxWidth().padding(horizontal = 14.dp, vertical = 10.dp)
            .navigationBarsPadding().clip(RoundedCornerShape(50)).background(Surface)
            .border(1.dp, Line, RoundedCornerShape(50))
            .padding(horizontal = 8.dp, vertical = 6.dp),
            verticalAlignment = Alignment.CenterVertically) {
            IconButton(onClick = { app.toast = "附件/图片即将上线" }) {
                Icon(Icons.Filled.Add, null, tint = TextMain, modifier = Modifier.size(26.dp))
            }
            Box(Modifier.weight(1f)) {
                if (input.isEmpty()) Text("给智枢发消息", color = Muted, fontSize = 16.sp)
                androidx.compose.foundation.text.BasicTextField(
                    value = input, onValueChange = { input = it },
                    textStyle = androidx.compose.ui.text.TextStyle(color = TextMain, fontSize = 16.sp),
                    cursorBrush = androidx.compose.ui.graphics.SolidColor(Green),
                    maxLines = 4, modifier = Modifier.fillMaxWidth())
            }
            Box(Modifier.size(46.dp).clip(RoundedCornerShape(50)).background(Surface2)
                .clickable { app.toast = "语音输入即将上线，先打字发我" },
                contentAlignment = Alignment.Center) {
                Icon(Icons.Filled.Mic, null, tint = Green, modifier = Modifier.size(24.dp))
            }
            Spacer(Modifier.width(6.dp))
            val canSend = input.isNotBlank()
            Box(Modifier.size(46.dp).clip(RoundedCornerShape(50))
                .background(if (canSend) Green else Color(0xFFDCE4E0))
                .clickable(enabled = canSend) { app.sendChat(input.trim()); input = "" },
                contentAlignment = Alignment.Center) {
                Icon(Icons.Filled.ArrowUpward, null,
                    tint = if (canSend) Color.White else Muted, modifier = Modifier.size(24.dp))
            }
        }
    }
}

@Composable
fun TaskCard(app: AppState, t: JSONObject) {
    var expanded by remember(t.optString("id")) { mutableStateOf(false) }
    val status = t.optString("status")
    CardBox {
        Row(Modifier.fillMaxWidth().clickable { expanded = !expanded },
            verticalAlignment = Alignment.CenterVertically) {
            Column(Modifier.weight(1f)) {
                Text(t.optString("title"), fontWeight = FontWeight.Bold)
                Text("${t.optString("agentName")} · ${fmtTime(t.optLong("started"))}",
                    color = Muted, fontSize = 12.sp)
            }
            Text(when (status) {
                "running" -> "● 运行中"; "waiting_approval" -> "● 等审批"
                "done" -> "✓ 已完成"; else -> status
            }, color = when (status) {
                "running" -> Green; "waiting_approval" -> Amber; else -> Muted
            }, fontSize = 13.sp, fontWeight = FontWeight.Bold)
        }
        if (expanded) {
            t.optJSONArray("log")?.let { log ->
                for (i in 0 until log.length())
                    Text("· " + log.optString(i), color = Muted, fontSize = 13.sp,
                        modifier = Modifier.padding(top = 4.dp))
            }
            if (status == "running") {
                Spacer(Modifier.height(8.dp))
                OutlinedButton(onClick = {
                    app.rpc(JSONObject().put("type", "stop_task")
                        .put("taskId", t.optString("id")))
                }) { Text("停止任务") }
            }
        }
    }
}

@Composable
fun TasksScreen(app: AppState) {
    val desktop = app.state.arr("desktopJobs")
    LazyColumn(Modifier.fillMaxSize()) {
        item { SectionTitle("手机任务") }
        if (app.tasks.isEmpty()) item { CardBox { Text("暂无任务，去对话页发一条指令", color = Muted) } }
        items(app.tasks.sortedByDescending { it.optLong("started") }) { TaskCard(app, it) }
        item { SectionTitle("电脑端任务") }
        if (desktop.isEmpty()) item { CardBox { Text("电脑端暂无任务", color = Muted) } }
        items(desktop) { j ->
            CardBox {
                Text("${j.optString("kind")} · ${j.optString("state")}", fontWeight = FontWeight.Bold)
                Text(fmtTime(j.optLong("started")) +
                    if (j.optString("error").isNotEmpty()) " · ${j.optString("error")}" else "",
                    color = Muted, fontSize = 12.sp)
                if (j.optString("state") == "running")
                    OutlinedButton(onClick = {
                        app.rpc(JSONObject().put("type", "stop_task")
                            .put("taskId", j.optString("id")))
                    }) { Text("停止") }
            }
        }
        item { Spacer(Modifier.height(20.dp)) }
    }
}

@Composable
fun ApprovalsScreen(app: AppState) {
    LazyColumn(Modifier.fillMaxSize()) {
        item { SectionTitle("审批中心") }
        if (app.approvals.isEmpty())
            item { CardBox { Text("没有待审批事项 ✓", color = Green, fontWeight = FontWeight.Bold) } }
        items(app.approvals) { a ->
            CardBox {
                Text(a.optString("toolName").ifEmpty { "操作审批" },
                    fontWeight = FontWeight.Bold, fontSize = 17.sp)
                Text(a.optString("summary"), modifier = Modifier.padding(vertical = 6.dp))
                Text("来源：${if (a.optString("source") == "desktop") "电脑端任务" else "手机任务"}",
                    color = Muted, fontSize = 12.sp)
                Spacer(Modifier.height(10.dp))
                Row {
                    OutlinedButton(onClick = {
                        app.rpc(JSONObject().put("type", "approval_decision")
                            .put("id", a.optString("id")).put("decision", "rejected"))
                    }, modifier = Modifier.weight(1f)) { Text("拒绝") }
                    Spacer(Modifier.width(10.dp))
                    Button(onClick = {
                        app.rpc(JSONObject().put("type", "approval_decision")
                            .put("id", a.optString("id")).put("decision", "approved"))
                    }, modifier = Modifier.weight(1f)) { Text("批准") }
                }
            }
        }
        item { Spacer(Modifier.height(20.dp)) }
    }
}

@Composable
fun MoreScreen(app: AppState, open: (Page) -> Unit) {
    // 与电脑端左侧导航同名同序：Agent 管理/知识库/工作流/消息渠道/远程控制/演示中心/设置
    val entries = listOf(
        Triple("最近对话", "查看电脑端全部对话", Page.Threads),
        Triple("Agent 管理", "智能体列表与切换", Page.Agents),
        Triple("知识库", "浏览文档、检索问答", Page.Knowledge),
        Triple("工作流", "运行与查看运行历史", Page.Flows),
        Triple("消息渠道", "微信/飞书/Relay 等", Page.Channels),
        Triple("远程控制", "连接状态与已配对设备", Page.Remote),
        Triple("演示中心", "华桥制造采购案例", Page.Demo),
        Triple("设置", "模型查看、测试、设默认", Page.Models),
        Triple("任务回放", "近 3 天任务事件回放", Page.Replay),
        Triple("我的电脑", "多设备配对与切换", Page.Devices),
        Triple("MCP 与 Skills", "电脑端扩展状态", Page.McpSkills),
    )
    LazyColumn(Modifier.fillMaxSize()) {
        item { SectionTitle("全部功能") }
        items(entries) { (title, sub, page) ->
            CardBox {
                Row(Modifier.fillMaxWidth().clickable { open(page) },
                    verticalAlignment = Alignment.CenterVertically) {
                    Column(Modifier.weight(1f)) {
                        Text(title, fontWeight = FontWeight.Bold, fontSize = 16.sp)
                        Text(sub, color = Muted, fontSize = 12.sp)
                    }
                    Icon(Icons.Filled.KeyboardArrowRight, null, tint = Muted)
                }
            }
        }
        item { Spacer(Modifier.height(20.dp)) }
    }
}

@Composable
fun ThreadsScreen(app: AppState, open: (JSONObject) -> Unit) {
    val threads = app.state.arr("threads")
    LazyColumn(Modifier.fillMaxSize()) {
        item { SectionTitle("最近对话（${threads.size}）") }
        if (threads.isEmpty()) item { CardBox { Text("暂无会话", color = Muted) } }
        items(threads) { t ->
            CardBox {
                Row(Modifier.fillMaxWidth().clickable {
                    app.threadTitle = t.optString("title")
                    app.threadMessages = emptyList()
                    app.rpc(JSONObject().put("type", "get_thread")
                        .put("threadId", t.optString("id")))
                    open(t)
                }, verticalAlignment = Alignment.CenterVertically) {
                    Column(Modifier.weight(1f)) {
                        Text(t.optString("title").ifEmpty { "未命名会话" },
                            fontWeight = FontWeight.Bold)
                        Text("${t.optString("agent_name")} · ${fmtTime(t.optLong("updated"))}",
                            color = Muted, fontSize = 12.sp)
                    }
                    Icon(Icons.Filled.KeyboardArrowRight, null, tint = Muted)
                }
            }
        }
    }
}

@Composable
fun ThreadDetailScreen(app: AppState) {
    LazyColumn(Modifier.fillMaxSize(), contentPadding = PaddingValues(vertical = 8.dp)) {
        item { SectionTitle(app.threadTitle.ifEmpty { "会话" }) }
        if (app.threadMessages.isEmpty())
            item { CardBox { Text("加载中或暂无消息…", color = Muted) } }
        items(app.threadMessages) { m ->
            val mine = m.optString("role") == "user"
            Row(Modifier.fillMaxWidth().padding(horizontal = 14.dp, vertical = 4.dp),
                horizontalArrangement = if (mine) Arrangement.End else Arrangement.Start) {
                Box(Modifier.widthIn(max = 320.dp).clip(RoundedCornerShape(16.dp))
                    .background(if (mine) MintSoft else Surface).border(1.dp, Line, RoundedCornerShape(16.dp)).padding(12.dp)) {
                    Column {
                        Text(m.optString("text"), color = TextMain)
                        val src = m.arr("sources").map { it.optString("title") }
                        if (src.isNotEmpty()) Text("来源：" + src.joinToString("、"),
                            color = Muted, fontSize = 12.sp)
                    }
                }
            }
        }
    }
}

@Composable
fun AgentsScreen(app: AppState) {
    val agents = app.state.arr("agents").pinnedAgents()
    val selectedId = app.state.optString("selectedAgentId")
    LazyColumn(Modifier.fillMaxSize()) {
        item { SectionTitle("Agent 管理（${agents.size}）") }
        items(agents) { a ->
            val sel = a.optString("id") == selectedId
            CardBox {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Column(Modifier.weight(1f)) {
                        Text(a.optString("name"), fontWeight = FontWeight.Bold, fontSize = 16.sp)
                        if (a.isDefaultAgent()) {
                            Spacer(Modifier.height(4.dp)); DefaultAgentBadge()
                            Text("像 Codex 一样按任务现派临时子智能体，干完回收",
                                color = Muted, fontSize = 13.sp,
                                modifier = Modifier.padding(top = 4.dp))
                        }
                        if (a.optString("description").isNotEmpty())
                            Text(a.optString("description"), color = Muted, fontSize = 13.sp)
                        Text("模型 ${a.optString("model_id")} · 知识库 ${
                            a.optJSONArray("kb_ids")?.length() ?: 0} 个",
                            color = Muted, fontSize = 12.sp)
                    }
                    if (sel) Text("当前", color = Green, fontWeight = FontWeight.Bold)
                    else OutlinedButton(onClick = {
                        app.rpc(JSONObject().put("type", "select_agent")
                            .put("agentId", a.optString("id")))
                    }) { Text("切换") }
                }
            }
        }
    }
}

@Composable
fun KnowledgeScreen(app: AppState, open: (JSONObject) -> Unit) {
    val bases = app.state.arr("bases")
    var query by remember { mutableStateOf("") }
    LazyColumn(Modifier.fillMaxSize()) {
        item { SectionTitle("知识库检索") }
        item {
            CardBox {
                OutlinedTextField(query, { query = it },
                    placeholder = { Text("输入问题，跨全部知识库检索") },
                    modifier = Modifier.fillMaxWidth())
                Spacer(Modifier.height(8.dp))
                Button(onClick = {
                    app.kbHits = emptyList()
                    app.rpc(JSONObject().put("type", "kb_search")
                        .put("kbIds", JSONArray(bases.map { it.optString("id") }))
                        .put("query", query))
                }, enabled = query.isNotBlank(), modifier = Modifier.fillMaxWidth()) { Text("检索") }
            }
        }
        items(app.kbHits) { h ->
            CardBox {
                Text(h.optString("title").ifEmpty { "命中片段" }, fontWeight = FontWeight.Bold)
                Text(h.optString("text").ifEmpty { h.optString("snippet") },
                    color = Muted, fontSize = 13.sp)
            }
        }
        item { SectionTitle("知识库（${bases.size}）") }
        if (bases.isEmpty()) item { CardBox { Text("暂无知识库", color = Muted) } }
        items(bases) { b ->
            CardBox {
                Row(Modifier.fillMaxWidth().clickable {
                    app.kbDocs = emptyList()
                    app.rpc(JSONObject().put("type", "get_kb_docs")
                        .put("kbId", b.optString("id")))
                    open(b)
                }, verticalAlignment = Alignment.CenterVertically) {
                    Column(Modifier.weight(1f)) {
                        Text(b.optString("name"), fontWeight = FontWeight.Bold, fontSize = 16.sp)
                        Text("${b.optInt("documents")} 篇文档 · ${b.optInt("pages")} 页",
                            color = Muted, fontSize = 12.sp)
                    }
                    Icon(Icons.Filled.KeyboardArrowRight, null, tint = Muted)
                }
            }
        }
        item { Spacer(Modifier.height(20.dp)) }
    }
}

@Composable
fun KbDetailScreen(app: AppState, base: JSONObject?) {
    LazyColumn(Modifier.fillMaxSize()) {
        item { SectionTitle(base?.optString("name") ?: "知识库") }
        if (app.kbDocs.isEmpty()) item { CardBox { Text("加载中或暂无文档…", color = Muted) } }
        items(app.kbDocs) { d ->
            CardBox {
                Text(d.optString("title").ifEmpty { d.optString("name").ifEmpty { d.optString("id") } },
                    fontWeight = FontWeight.Bold)
                val meta = listOf("pages", "chunks", "updated")
                    .mapNotNull { k -> if (d.has(k)) "$k=${d.opt(k)}" else null }
                    .joinToString(" · ")
                if (meta.isNotEmpty()) Text(meta, color = Muted, fontSize = 12.sp)
            }
        }
    }
}

@Composable
fun FlowsScreen(app: AppState, open: (JSONObject) -> Unit) {
    val flows = app.state.arr("flows")
    LazyColumn(Modifier.fillMaxSize()) {
        item { SectionTitle("工作流（${flows.size}）") }
        if (flows.isEmpty()) item { CardBox { Text("暂无工作流", color = Muted) } }
        items(flows) { f ->
            CardBox {
                Row(Modifier.fillMaxWidth().clickable {
                    app.flowRuns = emptyList(); app.runDetail = null
                    app.rpc(JSONObject().put("type", "get_flow_runs")
                        .put("flowId", f.optString("id")))
                    open(f)
                }, verticalAlignment = Alignment.CenterVertically) {
                    Column(Modifier.weight(1f)) {
                        Text(f.optString("name"), fontWeight = FontWeight.Bold, fontSize = 16.sp)
                        if (f.optString("description").isNotEmpty())
                            Text(f.optString("description"), color = Muted, fontSize = 13.sp)
                        Text("已运行 ${f.optInt("run_count")} 次", color = Muted, fontSize = 12.sp)
                    }
                    Icon(Icons.Filled.KeyboardArrowRight, null, tint = Muted)
                }
            }
        }
    }
}

@Composable
fun FlowDetailScreen(app: AppState, flow: JSONObject?) {
    var question by remember(flow?.optString("id")) {
        mutableStateOf(flow?.optString("question") ?: "")
    }
    LazyColumn(Modifier.fillMaxSize()) {
        item {
            CardBox {
                Text(flow?.optString("name") ?: "工作流", fontWeight = FontWeight.Bold, fontSize = 18.sp)
                Spacer(Modifier.height(8.dp))
                OutlinedTextField(question, { question = it },
                    label = { Text("运行问题") }, modifier = Modifier.fillMaxWidth(), minLines = 2)
                Spacer(Modifier.height(8.dp))
                Button(onClick = {
                    app.rpc(JSONObject().put("type", "run_flow")
                        .put("flowId", flow?.optString("id")).put("question", question))
                }, modifier = Modifier.fillMaxWidth()) { Text("运行工作流") }
            }
        }
        item { SectionTitle("运行历史") }
        if (app.flowRuns.isEmpty()) item { CardBox { Text("暂无运行记录", color = Muted) } }
        items(app.flowRuns) { r ->
            CardBox {
                Row(Modifier.fillMaxWidth().clickable {
                    app.rpc(JSONObject().put("type", "get_run_detail")
                        .put("runId", r.optString("id")))
                }, verticalAlignment = Alignment.CenterVertically) {
                    Column(Modifier.weight(1f)) {
                        Text(r.optString("status").ifEmpty { "运行记录" },
                            fontWeight = FontWeight.Bold)
                        Text(fmtTime(r.optLong("started")), color = Muted, fontSize = 12.sp)
                    }
                    Icon(Icons.Filled.KeyboardArrowRight, null, tint = Muted)
                }
            }
        }
        app.runDetail?.let { d ->
            item {
                CardBox {
                    Text("运行详情 · ${d.optString("status")}", fontWeight = FontWeight.Bold)
                    if (d.optString("result").isNotEmpty())
                        Text(d.optString("result"), modifier = Modifier.padding(top = 6.dp))
                    if (d.optString("error").isNotEmpty())
                        Text("错误：${d.optString("error")}", color = Red)
                    d.optJSONArray("events")?.let { ev ->
                        for (i in 0 until ev.length()) {
                            val e = ev.optJSONArray(i)
                            if (e != null) Text("· ${e.optString(0)} ${e.optString(1)}",
                                color = Muted, fontSize = 12.sp,
                                modifier = Modifier.padding(top = 3.dp))
                        }
                    }
                }
            }
        }
        item { Spacer(Modifier.height(20.dp)) }
    }
}

@Composable
fun ModelsScreen(app: AppState) {
    val modelsObj = app.state.optJSONObject("models") ?: JSONObject()
    val models = modelsObj.arr("models")
    LazyColumn(Modifier.fillMaxSize()) {
        item {
            CardBox {
                Text("向量模型：${modelsObj.optString("embeddingModel").ifEmpty { "未配置" }}")
                Text("重排模型：${modelsObj.optString("reranker").ifEmpty { "未配置" }}")
                Text("密钥只在电脑端保存，手机端不显示、不传输。", color = Muted, fontSize = 12.sp)
            }
        }
        listOf("chat" to "对话模型", "embedding" to "向量模型", "rerank" to "重排模型")
            .forEach { (type, label) ->
                val group = models.filter { it.optString("type", "chat") == type }
                if (group.isNotEmpty()) {
                    item { SectionTitle(label) }
                    items(group) { m ->
                        CardBox {
                            Row(verticalAlignment = Alignment.CenterVertically) {
                                Column(Modifier.weight(1f)) {
                                    Text(m.optString("name") +
                                        if (m.optBoolean("is_default")) " · 默认" else "",
                                        fontWeight = FontWeight.Bold)
                                    Text("${m.optString("provider")} / ${m.optString("model")} · " +
                                        if (m.optBoolean("has_key")) "已配密钥" else "无密钥",
                                        color = Muted, fontSize = 12.sp)
                                }
                            }
                            Spacer(Modifier.height(6.dp))
                            Row {
                                OutlinedButton(onClick = {
                                    app.toast = "正在测试模型…"
                                    app.rpc(JSONObject().put("type", "test_model")
                                        .put("modelId", m.optString("id")))
                                }, modifier = Modifier.weight(1f)) { Text("测试") }
                                Spacer(Modifier.width(8.dp))
                                OutlinedButton(onClick = {
                                    app.rpc(JSONObject().put("type", "model_set_default")
                                        .put("modelType", type)
                                        .put("modelId", m.optString("id")))
                                }, enabled = !m.optBoolean("is_default"),
                                    modifier = Modifier.weight(1f)) { Text("设为默认") }
                            }
                        }
                    }
                }
            }
        item { Spacer(Modifier.height(20.dp)) }
    }
}

@Composable
fun DemoScreen(app: AppState) {
    LaunchedEffect(Unit) { app.rpc(JSONObject().put("type", "case_status")) }
    val cs = app.caseStatus
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState())) {
        SectionTitle("演示中心 · 华桥制造采购案例")
        CardBox {
            Text("测试问题：「华桥制造采购伺服电机10台，三家报价比价并判定是否需要审批。」")
            Spacer(Modifier.height(6.dp))
            Text(if (cs == null) "正在读取案例状态…"
                else "案例${if (cs.optBoolean("seeded")) "已就绪" else "未填充"} · " +
                    "默认模式 ${cs.optString("default_mode")} · 历史 ${cs.arr("cases").size} 单",
                color = Muted, fontSize = 13.sp)
            Spacer(Modifier.height(10.dp))
            Button(onClick = {
                app.caseResult = null
                app.rpc(JSONObject().put("type", "case_run").put("mode", "model"))
            }, modifier = Modifier.fillMaxWidth()) { Text("运行示例案例（专用智能体协同）") }
            Spacer(Modifier.height(8.dp))
            OutlinedButton(onClick = {
                app.rpc(JSONObject().put("type", "run_flow")
                    .put("flowId", "demo-procurement-flow").put("question", ""))
            }, modifier = Modifier.fillMaxWidth()) { Text("一键运行采购工作流（四步串联）") }
        }
        app.caseResult?.let { CardBox { Text(it, fontSize = 13.sp) } }
        cs?.arr("cases")?.takeIf { it.isNotEmpty() }?.let { cases ->
            SectionTitle("案例记录")
            cases.forEach { c ->
                CardBox {
                    Text("${c.optString("selected_supplier")} · ¥${c.opt("total")} · ${c.optString("status")}",
                        fontWeight = FontWeight.Bold)
                    if (c.optBoolean("needs_approval"))
                        Text("需要人工审批", color = Amber)
                    if (c.optString("status") == "waiting_approval") {
                        Spacer(Modifier.height(8.dp))
                        Row {
                            OutlinedButton(onClick = {
                                app.rpc(JSONObject().put("type", "case_approve")
                                    .put("id", c.optString("id")).put("approved", false))
                            }, modifier = Modifier.weight(1f)) { Text("拒绝") }
                            Spacer(Modifier.width(8.dp))
                            Button(onClick = {
                                app.rpc(JSONObject().put("type", "case_approve")
                                    .put("id", c.optString("id")).put("approved", true))
                            }, modifier = Modifier.weight(1f)) { Text("批准存档") }
                        }
                    }
                }
            }
        }
        Spacer(Modifier.height(20.dp))
    }
}

@Composable
fun RemoteScreen(app: AppState, onScan: () -> Unit) {
    val remote = app.state.optJSONObject("remote") ?: JSONObject()
    val devices = remote.arr("devices")
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState())) {
        SectionTitle("远程控制")
        CardBox {
            Text(if (app.connected) "● 已连接" else "○ 未连接",
                color = if (app.connected) Green else Red,
                fontWeight = FontWeight.Bold, fontSize = 17.sp)
            Text("电脑：${app.active?.name ?: "—"}", modifier = Modifier.padding(top = 6.dp))
            Text("中继：${remote.optString("relay_url").ifEmpty { app.active?.relay ?: "—" }}",
                color = Muted, fontSize = 13.sp)
            Text("加密：${remote.optString("encryption").ifEmpty { "E2E AES-256-GCM（始终开启）" }}",
                color = Muted, fontSize = 13.sp)
            Text("身份：本机管理员令牌鉴权，无账号体系", color = Muted, fontSize = 13.sp)
            Spacer(Modifier.height(10.dp))
            Row {
                OutlinedButton(onClick = { app.connect() }, modifier = Modifier.weight(1f)) {
                    Text("重新连接")
                }
                Spacer(Modifier.width(8.dp))
                Button(onClick = onScan, modifier = Modifier.weight(1f)) { Text("扫码添加电脑") }
            }
        }
        SectionTitle("已配对设备（电脑端记录）")
        if (devices.isEmpty()) CardBox { Text("暂无设备记录", color = Muted) }
        devices.forEach { d ->
            CardBox {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Column(Modifier.weight(1f)) {
                        Text(d.optString("name"), fontWeight = FontWeight.Bold)
                        Text("配对 ${fmtTime(d.optLong("paired_at"))} · 最近 ${
                            fmtTime(d.optLong("last_seen_at"))}",
                            color = Muted, fontSize = 12.sp)
                    }
                    Text(if (d.optBoolean("online")) "在线" else "离线",
                        color = if (d.optBoolean("online")) Green else Muted,
                        fontWeight = FontWeight.Bold)
                }
            }
        }
        Spacer(Modifier.height(20.dp))
    }
}

@Composable
fun DevicesScreen(app: AppState, onScan: () -> Unit) {
    var renaming by remember { mutableStateOf<Pairing?>(null) }
    var nameInput by remember { mutableStateOf("") }
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState())) {
        SectionTitle("我的电脑（${app.pairings.size}）")
        app.pairings.forEach { p ->
            val isActive = p.id == app.active?.id
            CardBox {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Column(Modifier.weight(1f)) {
                        Text(p.name + if (isActive) " · 当前" else "",
                            fontWeight = FontWeight.Bold, fontSize = 16.sp)
                        Text("配对 ${fmtTime(p.pairedAt)} · 最近连接 ${fmtTime(p.lastSeenAt)}",
                            color = Muted, fontSize = 12.sp)
                        Text(p.relay, color = Muted, fontSize = 12.sp)
                    }
                    if (isActive && app.connected)
                        Text("在线", color = Green, fontWeight = FontWeight.Bold)
                }
                Spacer(Modifier.height(8.dp))
                Row {
                    if (!isActive) OutlinedButton(onClick = { app.switchPairing(p) },
                        modifier = Modifier.weight(1f)) { Text("切换") }
                    Spacer(Modifier.width(8.dp))
                    OutlinedButton(onClick = { renaming = p; nameInput = p.name },
                        modifier = Modifier.weight(1f)) { Text("改名") }
                    Spacer(Modifier.width(8.dp))
                    OutlinedButton(onClick = { app.removePairing(p) },
                        modifier = Modifier.weight(1f)) { Text("删除") }
                }
            }
        }
        CardBox {
            Button(onClick = onScan, modifier = Modifier.fillMaxWidth()) {
                Icon(Icons.Filled.QrCodeScanner, null); Spacer(Modifier.width(8.dp))
                Text("扫码添加另一台电脑")
            }
            Text("配对信息加密存储在本机；删除后需重新扫码配对。",
                color = Muted, fontSize = 12.sp, modifier = Modifier.padding(top = 6.dp))
        }
        Spacer(Modifier.height(20.dp))
    }
    renaming?.let { p ->
        AlertDialog(onDismissRequest = { renaming = null },
            title = { Text("设备改名") },
            text = { OutlinedTextField(nameInput, { nameInput = it }) },
            confirmButton = {
                Button(onClick = {
                    p.name = nameInput.ifBlank { p.name }
                    app.pairings = app.pairings.toList(); app.persist(); renaming = null
                }) { Text("保存") }
            },
            dismissButton = { TextButton(onClick = { renaming = null }) { Text("取消") } })
    }
}

@Composable
fun ReplayScreen(app: AppState, open: (JSONObject) -> Unit) {
    LaunchedEffect(Unit) { app.rpc(JSONObject().put("type", "replay_list")) }
    LazyColumn(Modifier.fillMaxSize()) {
        item { SectionTitle("任务回放（保留 3 天）") }
        if (app.replayItems.isEmpty()) item { CardBox { Text("暂无回放记录", color = Muted) } }
        items(app.replayItems) { r ->
            CardBox {
                Row(Modifier.fillMaxWidth().clickable {
                    app.replayDetail = null
                    app.rpc(JSONObject().put("type", "replay_detail")
                        .put("kind", r.optString("kind")).put("id", r.optString("id")))
                    open(r)
                }, verticalAlignment = Alignment.CenterVertically) {
                    Column(Modifier.weight(1f)) {
                        Text(r.optString("question").ifEmpty { r.optString("name") }
                            .ifEmpty { "任务" }, fontWeight = FontWeight.Bold)
                        Text("${r.optString("kind")} · ${r.optString("status")} · ${
                            fmtTime(r.optLong("started"))} · ${
                            (r.optLong("elapsed_ms") / 1000)}s",
                            color = Muted, fontSize = 12.sp)
                    }
                    Icon(Icons.Filled.KeyboardArrowRight, null, tint = Muted)
                }
            }
        }
    }
}

@Composable
fun ReplayDetailScreen(app: AppState) {
    val d = app.replayDetail
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState())) {
        SectionTitle("回放详情")
        if (d == null) CardBox { Text("加载中…", color = Muted) }
        else {
            CardBox {
                val detail = d.optJSONObject("detail") ?: JSONObject()
                Text(detail.optString("question").ifEmpty { detail.optString("name") },
                    fontWeight = FontWeight.Bold)
                Text("状态 ${detail.optString("status")} · 事件 ${d.optInt("events_total")} 条",
                    color = Muted, fontSize = 12.sp)
                if (detail.optString("result").isNotEmpty())
                    Text(detail.optString("result"), modifier = Modifier.padding(top = 6.dp))
            }
            d.optJSONArray("events")?.let { ev ->
                for (i in 0 until ev.length()) {
                    val e = ev.optJSONArray(i)
                    if (e != null) CardBox {
                        Text(e.optString(0), fontWeight = FontWeight.Bold, fontSize = 13.sp)
                        Text(e.optString(1), color = Muted, fontSize = 12.sp)
                    }
                }
            }
        }
        Spacer(Modifier.height(20.dp))
    }
}

@Composable
fun McpSkillsScreen(app: AppState) {
    val mcp = app.state.arr("mcp")
    val skills = app.state.arr("skills")
    LazyColumn(Modifier.fillMaxSize()) {
        item { SectionTitle("MCP 服务（${mcp.size}）") }
        if (mcp.isEmpty()) item { CardBox { Text("暂无 MCP 服务", color = Muted) } }
        items(mcp) { m ->
            CardBox {
                Text(m.optString("name"), fontWeight = FontWeight.Bold)
                Text("${m.optString("transport")} · ${
                    if (m.optBoolean("enabled")) "已启用" else "已停用"}",
                    color = Muted, fontSize = 12.sp)
            }
        }
        item { SectionTitle("Skills（${skills.size}）") }
        if (skills.isEmpty()) item { CardBox { Text("暂无 Skills", color = Muted) } }
        items(skills) { s ->
            CardBox {
                Text(s.optString("name"), fontWeight = FontWeight.Bold)
                if (s.optString("description").isNotEmpty())
                    Text(s.optString("description"), color = Muted, fontSize = 13.sp)
                Text(if (s.optBoolean("enabled")) "已启用" else "已停用",
                    color = Muted, fontSize = 12.sp)
            }
        }
        item { Spacer(Modifier.height(20.dp)) }
    }
}

@Composable
fun ChannelsScreen(app: AppState) {
    val channels = app.state.optJSONObject("channels") ?: JSONObject()
    Column(Modifier.fillMaxSize().verticalScroll(rememberScrollState())) {
        SectionTitle("渠道状态")
        channels.keys().forEach { key ->
            if (key == "events") return@forEach
            val item = channels.optJSONObject(key) ?: return@forEach
            CardBox {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(key, fontWeight = FontWeight.Bold, modifier = Modifier.weight(1f))
                    val running = item.optBoolean("running")
                    Text(if (running) "● 运行中" else "○ 未运行",
                        color = if (running) Green else Muted, fontWeight = FontWeight.Bold)
                }
            }
        }
        val events = channels.arr("events")
        if (events.isNotEmpty()) {
            SectionTitle("最近事件")
            events.forEach { e ->
                CardBox {
                    Text("${e.optString("kind")} · ${e.optString("message")}", fontSize = 13.sp)
                }
            }
        }
        Spacer(Modifier.height(20.dp))
    }
}
