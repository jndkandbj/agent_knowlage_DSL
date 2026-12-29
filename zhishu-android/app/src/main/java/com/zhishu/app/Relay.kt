package com.zhishu.app

import android.content.Context
import android.content.SharedPreferences
import android.os.Build
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import androidx.security.crypto.EncryptedSharedPreferences
import androidx.security.crypto.MasterKey
import org.json.JSONArray
import org.json.JSONObject
import java.net.URLDecoder
import java.util.Base64
import java.util.concurrent.TimeUnit
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import java.nio.charset.StandardCharsets
import java.security.KeyFactory
import java.security.KeyPair
import java.security.KeyPairGenerator
import java.security.KeyStore
import java.security.PrivateKey
import java.security.PublicKey
import java.security.SecureRandom
import java.security.Signature
import java.security.interfaces.ECPublicKey
import java.security.spec.ECGenParameterSpec
import java.security.spec.ECParameterSpec
import java.security.spec.ECPoint
import java.security.spec.ECPublicKeySpec
import java.security.spec.X509EncodedKeySpec
import javax.crypto.Cipher
import javax.crypto.KeyAgreement
import javax.crypto.Mac
import javax.crypto.spec.GCMParameterSpec
import javax.crypto.spec.SecretKeySpec

/** 一台已配对电脑。enroll 为一次性配对凭证，握手成功后清除。 */
data class Pairing(
    val id: String,
    var name: String,
    val relay: String,
    val rt: String,
    var enroll: String?,
    val agentPub: String,
    val deviceId: String,
    val pairedAt: Long,
    var lastSeenAt: Long = 0,
) {
    fun toJson() = JSONObject()
        .put("id", id).put("name", name).put("relay", relay).put("rt", rt)
        .put("enroll", enroll ?: JSONObject.NULL).put("agentPub", agentPub)
        .put("deviceId", deviceId).put("pairedAt", pairedAt).put("lastSeenAt", lastSeenAt)

    companion object {
        fun fromJson(o: JSONObject) = Pairing(
            o.getString("id"), o.optString("name", "智枢电脑"), o.getString("relay"),
            o.getString("rt"), if (o.isNull("enroll")) null else o.optString("enroll").ifEmpty { null },
            o.getString("agentPub"), o.getString("deviceId"),
            o.optLong("pairedAt"), o.optLong("lastSeenAt"),
        )
    }
}


/** base64url 解码（服务端不带 padding，这里补齐）。 */
fun b64UrlDecode(text: String): ByteArray {
    val t = text.trim()
    val padded = t + "=".repeat((4 - t.length % 4) % 4)
    return Base64.getUrlDecoder().decode(padded)
}

/** 配对存储：EncryptedSharedPreferences（AES256，Keystore 主密钥）。 */
class PairingStore(context: Context) {
    private val prefs: SharedPreferences = try {
        val master = MasterKey.Builder(context)
            .setKeyScheme(MasterKey.KeyScheme.AES256_GCM).build()
        EncryptedSharedPreferences.create(
            context, "zhishu-pairings", master,
            EncryptedSharedPreferences.PrefKeyEncryptionScheme.AES256_SIV,
            EncryptedSharedPreferences.PrefValueEncryptionScheme.AES256_GCM,
        )
    } catch (e: Exception) {
        context.getSharedPreferences("zhishu-pairings-fallback", Context.MODE_PRIVATE)
    }

    fun load(): MutableList<Pairing> {
        val raw = prefs.getString("pairings", "[]") ?: "[]"
        val arr = JSONArray(raw)
        return MutableList(arr.length()) { Pairing.fromJson(arr.getJSONObject(it)) }
    }

    fun save(list: List<Pairing>, activeId: String?) {
        val arr = JSONArray()
        list.forEach { arr.put(it.toJson()) }
        prefs.edit().putString("pairings", arr.toString())
            .putString("active", activeId ?: "").apply()
    }

    fun activeId(): String? = prefs.getString("active", "")?.ifEmpty { null }
}

/**
 * 解析扫码/粘贴内容，兼容三种形式：
 * 1. JARVIS1.<base64url JSON>（智枢配对码本体）
 * 2. https://…/#pair=JARVIS1.…（当前远程控制页二维码：手机控制台 URL）
 * 3. zhishu://connect?u=<relay>&k=JARVIS1.…（Alma 式深链）
 */
fun parsePairingCode(raw: String): Pairing {
    val text = raw.trim()
    // 二维码是手机控制台 URL+#pair=JARVIS1.…，也兼容深链/裸配对码：
    // 直接找 JARVIS1. 本体，截断后面可能粘连的参数/空白。
    val start = text.indexOf("JARVIS1.")
    if (start < 0) throw IllegalArgumentException(
        "没识别到配对码：请扫智枢远程控制页的二维码（不是普通网址），或粘贴 JARVIS1. 开头的配对码")
    val code = text.substring(start).takeWhile { it.isLetterOrDigit() || it in "._-" }
    val json = try {
        String(b64UrlDecode(code.substring(8)), StandardCharsets.UTF_8)
    } catch (e: Exception) {
        throw IllegalArgumentException("配对码损坏（扫码不完整？）：请重新扫一次，或复制配对码粘贴")
    }
    val p = try { JSONObject(json) } catch (e: Exception) {
        throw IllegalArgumentException("配对码内容不对：请确认扫的是智枢远程控制页二维码")
    }
    val exp = p.optLong("exp", 0)
    if (exp in 1 until System.currentTimeMillis() - 5 * 60_000) throw IllegalArgumentException(
        "配对码已过期（2 分钟有效）：请在电脑端远程控制页刷新二维码，立即重新扫")
    val relay = p.optString("relay")
    if (!relay.startsWith("https://") && !relay.startsWith("http://"))
        throw IllegalArgumentException("配对码里中继地址无效：$relay")
    return Pairing(
        id = Crypto.randomB64Url(8),
        name = p.optString("name", "智枢电脑"),
        relay = relay,
        rt = p.getString("rt"),
        enroll = p.optString("enroll").ifEmpty { null },
        agentPub = p.getString("agentPub"),
        deviceId = "phone-" + Crypto.randomB64Url(6),
        pairedAt = System.currentTimeMillis(),
    )
}

/** 设备密钥（AndroidKeyStore）、ECDH 握手、HKDF、AES-256-GCM 会话帧。与智枢 relay_channel 协议一致。 */
object Crypto {
    private const val KEY_ALIAS = "zhishu-device-key"

    fun deviceKeyPair(): KeyPair {
        val ks = KeyStore.getInstance("AndroidKeyStore"); ks.load(null)
        if (!ks.containsAlias(KEY_ALIAS)) {
            fun spec(strongBox: Boolean) = KeyGenParameterSpec.Builder(
                KEY_ALIAS, KeyProperties.PURPOSE_SIGN or KeyProperties.PURPOSE_VERIFY,
            ).setAlgorithmParameterSpec(ECGenParameterSpec("secp256r1"))
                .setDigests(KeyProperties.DIGEST_SHA256)
                .setUserAuthenticationRequired(false)
                .apply { if (strongBox && android.os.Build.VERSION.SDK_INT >= 28)
                    setIsStrongBoxBacked(true) }
                .build()
            try {
                KeyPairGenerator.getInstance(KeyProperties.KEY_ALGORITHM_EC, "AndroidKeyStore")
                    .apply { initialize(spec(true)) }.generateKeyPair()
            } catch (e: Exception) {
                // StrongBox 不可用回退普通 KeyStore（签名仍是 DER 格式，与服务器一致）
                KeyPairGenerator.getInstance(KeyProperties.KEY_ALGORITHM_EC, "AndroidKeyStore")
                    .apply { initialize(spec(false)) }.generateKeyPair()
            }
        }
        val priv = ks.getKey(KEY_ALIAS, null) as PrivateKey
        val pub = ks.getCertificate(KEY_ALIAS).publicKey
        return KeyPair(pub, priv)
    }

    fun sign(priv: PrivateKey, transcript: String): String {
        val s = Signature.getInstance("SHA256withECDSA")
        s.initSign(priv); s.update(transcript.toByteArray(StandardCharsets.UTF_8))
        return Base64.getEncoder().encodeToString(s.sign())
    }

    fun verify(pubDerB64: String, transcript: String, sigB64: String): Boolean = try {
        val pub = KeyFactory.getInstance("EC").generatePublic(
            X509EncodedKeySpec(Base64.getDecoder().decode(pubDerB64)),
        )
        val s = Signature.getInstance("SHA256withECDSA")
        s.initVerify(pub); s.update(transcript.toByteArray(StandardCharsets.UTF_8))
        s.verify(Base64.getDecoder().decode(sigB64))
    } catch (e: Exception) { false }

    class Ephemeral {
        val pair: KeyPair
        val pubB64Url: String
        init {
            val gen = KeyPairGenerator.getInstance("EC")
            gen.initialize(ECGenParameterSpec("secp256r1"))
            pair = gen.generateKeyPair()
            val ec = pair.public as ECPublicKey
            val point = ByteArray(65); point[0] = 4
            copyPadded(ec.w.affineX.toByteArray(), point, 1)
            copyPadded(ec.w.affineY.toByteArray(), point, 33)
pubB64Url = Base64.getUrlEncoder().withoutPadding().encodeToString(point)
        }
        fun sharedSecret(peerPubB64Url: String): ByteArray {
            val point = b64UrlDecode(peerPubB64Url)
            val params: ECParameterSpec = (pair.public as ECPublicKey).params
            val x = java.math.BigInteger(1, point.copyOfRange(1, 33))
            val y = java.math.BigInteger(1, point.copyOfRange(33, 65))
            val peer: PublicKey = KeyFactory.getInstance("EC")
                .generatePublic(ECPublicKeySpec(ECPoint(x, y), params))
            val ka = KeyAgreement.getInstance("ECDH")
            ka.init(pair.private); ka.doPhase(peer, true)
            return ka.generateSecret()
        }
        private fun copyPadded(src: ByteArray, dst: ByteArray, off: Int) {
            val len = minOf(src.size, 32)
            System.arraycopy(src, src.size - len, dst, off + 32 - len, len)
        }
    }

    fun hkdf(ikm: ByteArray, salt: ByteArray, info: String): ByteArray {
        val mac = Mac.getInstance("HmacSHA256")
        mac.init(SecretKeySpec(salt, "HmacSHA256"))
        val prk = mac.doFinal(ikm)
        mac.init(SecretKeySpec(prk, "HmacSHA256"))
        mac.update(info.toByteArray(StandardCharsets.UTF_8)); mac.update(1.toByte())
        return mac.doFinal()
    }

    class Session(shared: ByteArray, myNonce: String, peerNonce: String) {
        private val kOut: ByteArray
        private val kIn: ByteArray
        private var counter = 0L
        private var highest = -1L
        private val seen = HashSet<Long>()
        init {
            val salt = "$myNonce|$peerNonce".toByteArray(StandardCharsets.UTF_8)
            kOut = hkdf(shared, salt, "jarvis-session/v1 phone->pc")
            kIn = hkdf(shared, salt, "jarvis-session/v1 pc->phone")
        }
        @Synchronized fun nextCounter() = counter++
        fun seal(n: Long, plaintext: String): String {
            val c = Cipher.getInstance("AES/GCM/NoPadding")
            c.init(Cipher.ENCRYPT_MODE, SecretKeySpec(kOut, "AES"), GCMParameterSpec(128, iv(n)))
return Base64.getEncoder().encodeToString(c.doFinal(plaintext.toByteArray(StandardCharsets.UTF_8)))
        }
        @Synchronized
        fun open(n: Long, ctB64: String): String? {
            if (seen.contains(n) || n <= highest - 128) return null
            val c = Cipher.getInstance("AES/GCM/NoPadding")
            c.init(Cipher.DECRYPT_MODE, SecretKeySpec(kIn, "AES"), GCMParameterSpec(128, iv(n)))
            val pt = String(c.doFinal(Base64.getDecoder().decode(ctB64)), StandardCharsets.UTF_8)
            seen.add(n); if (n > highest) highest = n
            return pt
        }
        private fun iv(n: Long): ByteArray {
            val iv = ByteArray(12)
            for (i in 0..7) iv[11 - i] = (n shr (8 * i)).toByte()
            return iv
        }
    }

    /** 连接前自检：设备签名(DER)/ECDH/AES-GCM 本地闭环，失败原因直接报。 */
    fun selfTest(): String {
        val dev = deviceKeyPair()
        val sig = sign(dev.private, "zhishu-selftest")
        check(verify(Base64.getEncoder().encodeToString(dev.public.encoded),
            "zhishu-selftest", sig)) { "设备签名自检失败" }
        val a = Ephemeral(); val b = Ephemeral()
        val shared = a.sharedSecret(b.pubB64Url)
        check(shared.contentEquals(b.sharedSecret(a.pubB64Url))) { "ECDH 自检失败" }
        val key = hkdf(shared, "n1|n2".toByteArray(StandardCharsets.UTF_8), "selftest")
        val enc = Cipher.getInstance("AES/GCM/NoPadding")
        enc.init(Cipher.ENCRYPT_MODE, SecretKeySpec(key, "AES"),
            GCMParameterSpec(128, ByteArray(12)))
        val ct = enc.doFinal("ping".toByteArray(StandardCharsets.UTF_8))
        val dec = Cipher.getInstance("AES/GCM/NoPadding")
        dec.init(Cipher.DECRYPT_MODE, SecretKeySpec(key, "AES"),
            GCMParameterSpec(128, ByteArray(12)))
        check(String(dec.doFinal(ct), StandardCharsets.UTF_8) == "ping") { "AES-GCM 自检失败" }
        return "自检通过：签名DER/ECDH/AES-GCM"
    }

    fun randomB64Url(bytes: Int): String {
        val b = ByteArray(bytes); SecureRandom().nextBytes(b)
        return Base64.getUrlEncoder().withoutPadding().encodeToString(b)
    }
}

/** WebSocket 客户端（OkHttp：正规 TLS/SNI/握手头/心跳，替代手写 socket）。 */
class WsClient(private val url: String, private val listener: Listener) {
    interface Listener {
        fun onOpen()
        fun onText(text: String)
        fun onClose(reason: String)
    }
    @Volatile private var closed = false
    private var ws: WebSocket? = null
    private val client = OkHttpClient.Builder()
        .connectTimeout(15, TimeUnit.SECONDS)
        .readTimeout(0, TimeUnit.MILLISECONDS)
        .pingInterval(20, TimeUnit.SECONDS)
        .retryOnConnectionFailure(true)
        .build()

    fun connect() {
        val req = Request.Builder().url(url)
            .header("Origin", "https://jarvis-phone-01v.pages.dev")
            .header("User-Agent", "ZhishuAndroid/1.1")
            .build()
        ws = client.newWebSocket(req, object : WebSocketListener() {
            override fun onOpen(webSocket: WebSocket, response: Response) = listener.onOpen()
            override fun onMessage(webSocket: WebSocket, text: String) = listener.onText(text)
            override fun onClosing(webSocket: WebSocket, code: Int, reason: String) {
                webSocket.close(1000, null)
                if (!closed) listener.onClose("中继关闭连接（$code ${reason.ifEmpty { "无原因" }}）")
            }
            override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
                if (!closed) listener.onClose(
                    "连不上中继：${t.javaClass.simpleName} ${t.message ?: ""}" +
                        (response?.let { "（HTTP ${it.code}）" } ?: "") +
                        "。检查手机网络/代理，或稍后重连")
            }
        })
    }

    fun sendText(text: String) {
        if (ws?.send(text) != true && !closed) listener.onClose("发送失败：连接已断开")
    }

    fun close() {
        closed = true
        try { ws?.close(1000, "bye") } catch (e: Exception) { }
        client.dispatcher.executorService.shutdown()
    }
}

/** Relay 连接：握手、加密 RPC、断线重连。回调在后台线程，UI 层自行切主线程。 */
class RelayConnection(
    private val pairing: Pairing,
    private val onStatus: (String, Boolean, Boolean) -> Unit,
    private val onRpc: (JSONObject) -> Unit,
    private val onPaired: () -> Unit,
) {
    @Volatile var connected = false; private set
    @Volatile private var stopped = false
    private var ws: WsClient? = null
    private var session: Crypto.Session? = null
    private var ephemeral: Crypto.Ephemeral? = null
    private var myNonce = ""
    private var backoffMs = 1000L
    private var retries = 0
    private val handler = android.os.Handler(android.os.Looper.getMainLooper())

    fun start() { stopped = false; retries = 0; backoffMs = 1000; connect() }
    fun stop() { stopped = true; connected = false; ws?.close() }

    private fun connect() {
        if (stopped) return
        connected = false; session = null
        onStatus("正在连接中继…", false, false)
        val url = pairing.relay.replaceFirst("^http".toRegex(), "ws") +
            "/c/" + pairing.rt + "/jarvis"
        ws = WsClient(url, object : WsClient.Listener {
            override fun onOpen() = sendHello()
            override fun onText(text: String) = onFrame(text)
            override fun onClose(reason: String) {
                connected = false
                if (stopped) return
                retries++
                if (retries > 5) {
                    // 不无限重连：配对码尝试次数有限，烧完就再也配不上
                    onStatus("连接失败：$reason", false, true)
                } else {
                    onStatus("已断开：$reason（${backoffMs / 1000}s 后第 $retries 次重连）", false, false)
                    handler.postDelayed({ connect() }, backoffMs + (0..500).random())
                    backoffMs = minOf(backoffMs * 2, 30_000)
                }
            }
        })
        ws?.connect()
    }

    private fun sendHello() {
        try {
            onStatus(Crypto.selfTest(), false, false)
            val dev = Crypto.deviceKeyPair()
            ephemeral = Crypto.Ephemeral()
            myNonce = Crypto.randomB64Url(16)
            val transcript = "jarvis-hello/v1|${pairing.deviceId}|${ephemeral!!.pubB64Url}|$myNonce"
            val hello = JSONObject()
                .put("t", "hello").put("deviceId", pairing.deviceId)
                .put("devicePub", Base64.getEncoder().encodeToString(dev.public.encoded))
                .put("deviceName", Build.MODEL + "（智枢安卓）")
                .put("ephPub", ephemeral!!.pubB64Url).put("nonce", myNonce)
                .put("sig", Crypto.sign(dev.private, transcript))
            pairing.enroll?.let { hello.put("enroll", it) }
            onStatus("已连上中继，正在与电脑握手…", false, false)
            ws?.sendText(hello.toString())
        } catch (e: Exception) {
            onStatus("握手失败：${e.javaClass.simpleName} ${e.message}。请重新扫码配对", false, true)
            stop()
        }
    }

    private fun onFrame(text: String) {
        try {
            val f = JSONObject(text)
            when (f.optString("t")) {
                "hello_ack" -> {
                    val transcript = "jarvis-hello-ack/v1|${pairing.deviceId}|" +
                        "${f.getString("ephPub")}|${f.getString("nonce")}"
                    if (!Crypto.verify(pairing.agentPub, transcript, f.getString("sig"))) {
                        onStatus("电脑身份验证失败：二维码可能不是这台电脑的，请重新扫码", false, true); stop(); return
                    }
                    val shared = ephemeral!!.sharedSecret(f.getString("ephPub"))
                    session = Crypto.Session(shared, myNonce, f.getString("nonce"))
                    connected = true; backoffMs = 1000; retries = 0
                    pairing.enroll = null
                    pairing.lastSeenAt = System.currentTimeMillis()
                    onPaired()
                    onStatus("已连接 ${pairing.name} ✓", true, false)
                    sendRpc(JSONObject().put("type", "sync"))
                }
                "enc" -> session?.let {
                    it.open(f.getLong("n"), f.getString("ct"))?.let { pt -> onRpc(JSONObject(pt)) }
                }
                "error" -> { onStatus("电脑拒绝连接：${f.optString("message")}。请在电脑端刷新二维码重新扫码", false, true); stop() }
            }
        } catch (e: Exception) {
            onStatus("消息处理异常：${e.javaClass.simpleName} ${e.message}", connected, false)
        }
    }

    fun sendRpc(msg: JSONObject): Boolean {
        val s = session ?: return false
        if (!connected) return false
        return try {
            val n = s.nextCounter()
            ws?.sendText(
                JSONObject().put("t", "enc").put("n", n)
                    .put("ct", s.seal(n, msg.toString())).toString(),
            )
            true
        } catch (e: Exception) { false }
    }
}
