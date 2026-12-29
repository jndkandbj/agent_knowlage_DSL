"""Relay 渠道：手机贾维斯 App 经 alma-relay 指挥本机智枢。

协议与今晚已测通的 mock-agent/agent.mjs 完全一致，App 无需改动：
电脑出站 WSS 连 Relay 注册（/agent?th=<routing token 哈希>），手机连
/c/<routingToken>/jarvis；一次性配对码登记设备公钥；日常连接设备签名 +
临时 P-256 ECDH + HKDF-SHA256 派生双向密钥，AES-256-GCM 加密 RPC，
64 位计数器 IV + 重放窗口。Relay 只转发密文。明文 HTTP 一律 403。

零新依赖：Python 标准库没有 WebSocket 客户端、AES-GCM 与 P-256，
这里用 socket/ssl/hashlib/hmac 加纯 Python 实现（AES 仅加密方向，
GCM 解密复用加密计数器模式）。纯 Python 密码学不是常数时间实现，
适合个人自用；企业高保密部署应换 cryptography 库，见 RELAY.md。

配置走环境变量，默认关闭：
  LATTICE_RELAY_ENABLED=1          开启渠道（默认关）
  LATTICE_RELAY_URL                Relay 地址（默认官方演示值见下）
  RELAY_TOKEN_SECRET               Relay 注册密钥（HS256 JWT 签名）
  RELAY_REGISTRATION_KEY           无 TOKEN_SECRET 时的注册 key
  LATTICE_RELAY_AGENT              绑定 Agent 的名称或 id（默认“演示助手”，
                                   找不到则用第一个 Agent）
  LATTICE_RELAY_STATE              状态文件路径（默认数据目录 relay-state.json）
密钥只从环境读取，不写入代码、状态文件或日志。
"""
import base64
import hashlib
import hmac
import json
import os
import secrets
import socket
import ssl
import struct
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit

DEFAULT_RELAY = "https://alma-relay.vanhyningjodoin.workers.dev"
DEFAULT_PHONE_URL = "https://jarvis-phone-01v.pages.dev/"
APPROVAL_TIMEOUT = 120  # 秒，与 App 约定一致，超时默认拒绝
PAIR_TTL_MS = 2 * 60 * 1000  # 配对码一次性，2 分钟过期
PAIR_MAX_ATTEMPTS = 5  # 配对失败限次，超限作废


def _b64u(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _b64u_dec(text):
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


# ---------------------------------------------------------------- P-256
_P = 0xFFFFFFFF00000001000000000000000000000000FFFFFFFFFFFFFFFFFFFFFFFF
_A = _P - 3
_B = 0x5AC635D8AA3A93E7B3EBBD55769886BC651D06B0CC53B0F63BCE3C3E27D2604B
_G = (0x6B17D1F2E12C4247F8BCE6E563A440F277037D812DEB33A0F4A13945D898C296,
      0x4FE342E2FE1A7F9B8EE7EB4A7C0F9E162BCE33576B315ECECBB6406837BF51F5)
_N = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551


def _add(p, q):
    if p is None:
        return q
    if q is None:
        return p
    x1, y1 = p
    x2, y2 = q
    if x1 == x2 and (y1 + y2) % _P == 0:
        return None
    if p == q:
        m = (3 * x1 * x1 + _A) * pow(2 * y1, -1, _P) % _P
    else:
        m = (y2 - y1) * pow(x2 - x1, -1, _P) % _P
    x3 = (m * m - x1 - x2) % _P
    return x3, (m * (x1 - x3) - y1) % _P


def _mul(k, point=_G):
    result = None
    addend = point
    while k:
        if k & 1:
            result = _add(result, addend)
        addend = _add(addend, addend)
        k >>= 1
    return result


def _point_bytes(point):
    return b"\x04" + point[0].to_bytes(32, "big") + point[1].to_bytes(32, "big")


def _parse_point(raw):
    if len(raw) != 65 or raw[0] != 4:
        raise ValueError("公钥格式错误")
    x = int.from_bytes(raw[1:33], "big")
    y = int.from_bytes(raw[33:], "big")
    if (y * y - x * x * x - _A * x - _B) % _P != 0:
        raise ValueError("公钥不在曲线上")
    return x, y


_SPKI_PREFIX = bytes.fromhex(
    "3059301306072a8648ce3d020106082a8648ce3d030107034200")


def spki_b64(point):
    return base64.b64encode(_SPKI_PREFIX + _point_bytes(point)).decode()


def parse_spki_b64(text):
    raw = base64.b64decode(text)
    return _parse_point(raw[-65:])


def _der_int(value):
    raw = value.to_bytes(max(1, (value.bit_length() + 7) // 8), "big")
    if raw[0] & 0x80:
        raw = b"\x00" + raw
    return b"\x02" + bytes([len(raw)]) + raw


def ecdsa_sign(priv, message):
    digest = int.from_bytes(hashlib.sha256(message).digest(), "big")
    while True:
        k = secrets.randbelow(_N - 1) + 1
        r = _mul(k)[0] % _N
        if not r:
            continue
        s = pow(k, -1, _N) * (digest + r * priv) % _N
        if s:
            body = _der_int(r) + _der_int(s)
            return b"\x30" + bytes([len(body)]) + body


def ecdsa_verify(point, message, signature):
    try:
        if signature[0] != 0x30 or signature[1] != len(signature) - 2:
            return False
        pos = 2
        values = []
        for _ in range(2):
            if signature[pos] != 0x02:
                return False
            size = signature[pos + 1]
            values.append(int.from_bytes(signature[pos + 2:pos + 2 + size], "big"))
            pos += 2 + size
        r, s = values
        if not (1 <= r < _N and 1 <= s < _N):
            return False
        digest = int.from_bytes(hashlib.sha256(message).digest(), "big")
        w = pow(s, -1, _N)
        point_sum = _add(_mul(digest * w % _N), _mul(r * w % _N, point))
        return point_sum is not None and point_sum[0] % _N == r
    except (IndexError, ValueError):
        return False


# ---------------------------------------------------------------- AES-256-GCM（纯 Python）
def _gf_mul(a, b):
    result = 0
    for _ in range(8):
        if b & 1:
            result ^= a
        a = ((a << 1) ^ 0x1B) & 0xFF if a & 0x80 else a << 1
        b >>= 1
    return result


def _sbox():
    box = []
    for i in range(256):
        inv = 0 if i == 0 else pow(i, 254, 0x11B) if False else None
        if i:
            # GF(2^8) 逆元：穷举乘法逆
            inv = next(j for j in range(1, 256) if _gf_mul(i, j) == 1)
        s = inv
        for shift in (1, 2, 3, 4):
            s ^= ((inv << shift) | (inv >> (8 - shift))) & 0xFF
        box.append((s ^ 0x63) & 0xFF)
    return box


_SBOX = _sbox()
_RCON = [0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40]


def _aes256_round_keys(key):
    words = [list(key[i:i + 4]) for i in range(0, 32, 4)]
    for i in range(8, 60):
        temp = list(words[i - 1])
        if i % 8 == 0:
            temp = [_SBOX[temp[1]] ^ _RCON[i // 8 - 1], _SBOX[temp[2]],
                    _SBOX[temp[3]], _SBOX[temp[0]]]
        elif i % 8 == 4:
            temp = [_SBOX[b] for b in temp]
        words.append([words[i - 8][j] ^ temp[j] for j in range(4)])
    return [[words[4 * r + c][row] for c in range(4) for row in range(4)]
            for r in range(15)]


def _aes256_encrypt_block(round_keys, block):
    state = [block[i] ^ round_keys[0][i] for i in range(16)]
    for rnd in range(1, 15):
        state = [_SBOX[b] for b in state]
        # ShiftRows：state 按列主序 index = row + 4*col
        state = [state[row + 4 * ((col + row) % 4)]
                 for col in range(4) for row in range(4)]
        if rnd < 14:
            mixed = []
            for col in range(4):
                a = state[4 * col:4 * col + 4]
                mixed += [
                    _gf_mul(a[0], 2) ^ _gf_mul(a[1], 3) ^ a[2] ^ a[3],
                    a[0] ^ _gf_mul(a[1], 2) ^ _gf_mul(a[2], 3) ^ a[3],
                    a[0] ^ a[1] ^ _gf_mul(a[2], 2) ^ _gf_mul(a[3], 3),
                    _gf_mul(a[0], 3) ^ a[1] ^ a[2] ^ _gf_mul(a[3], 2),
                ]
            state = mixed
        state = [state[i] ^ round_keys[rnd][i] for i in range(16)]
    return bytes(state)


def _ghash(h, data):
    def mul(x, y):
        z = 0
        v = y
        for i in range(128):
            if (x >> (127 - i)) & 1:
                z ^= v
            v = (v >> 1) ^ (0xE1000000000000000000000000000000 if v & 1 else 0)
        return z
    h_int = int.from_bytes(h, "big")
    y = 0
    for i in range(0, len(data), 16):
        block = data[i:i + 16].ljust(16, b"\x00")
        y = mul(y ^ int.from_bytes(block, "big"), h_int)
    return y


def aes_gcm_encrypt(key, iv, plaintext):
    """返回 ciphertext + 16 字节 tag（与 Node/App 的拼接方式一致）。"""
    round_keys = _aes256_round_keys(key)
    h = _aes256_encrypt_block(round_keys, b"\x00" * 16)
    j0 = iv + b"\x00\x00\x00\x01"
    ciphertext = bytearray()
    counter = 1
    for i in range(0, len(plaintext), 16):
        counter += 1
        keystream = _aes256_encrypt_block(
            round_keys, iv + counter.to_bytes(4, "big"))
        chunk = plaintext[i:i + 16]
        ciphertext += bytes(a ^ b for a, b in zip(chunk, keystream))
    lengths = (0).to_bytes(8, "big") + (len(plaintext) * 8).to_bytes(8, "big")
    s = _ghash(h, bytes(ciphertext) + b"\x00" * (-len(ciphertext) % 16) + lengths)
    tag = bytes(a ^ b for a, b in zip(
        s.to_bytes(16, "big"), _aes256_encrypt_block(round_keys, j0)))
    return bytes(ciphertext) + tag


def aes_gcm_decrypt(key, iv, data):
    if len(data) < 16:
        raise ValueError("密文过短")
    ciphertext, tag = data[:-16], data[-16:]
    round_keys = _aes256_round_keys(key)
    h = _aes256_encrypt_block(round_keys, b"\x00" * 16)
    j0 = iv + b"\x00\x00\x00\x01"
    lengths = (0).to_bytes(8, "big") + (len(ciphertext) * 8).to_bytes(8, "big")
    s = _ghash(h, ciphertext + b"\x00" * (-len(ciphertext) % 16) + lengths)
    expected = bytes(a ^ b for a, b in zip(
        s.to_bytes(16, "big"), _aes256_encrypt_block(round_keys, j0)))
    if not hmac.compare_digest(expected, tag):
        raise ValueError("GCM 标签验证失败")
    plaintext = bytearray()
    counter = 1
    for i in range(0, len(ciphertext), 16):
        counter += 1
        keystream = _aes256_encrypt_block(
            round_keys, iv + counter.to_bytes(4, "big"))
        chunk = ciphertext[i:i + 16]
        plaintext += bytes(a ^ b for a, b in zip(chunk, keystream))
    return bytes(plaintext)


def hkdf(ikm, salt, info, length=32):
    prk = hmac.new(salt, ikm, hashlib.sha256).digest()
    out, block, counter = b"", b"", 1
    while len(out) < length:
        block = hmac.new(prk, block + info + bytes([counter]),
                         hashlib.sha256).digest()
        out += block
        counter += 1
    return out[:length]


# ---------------------------------------------------------------- WebSocket 客户端（出站）
class WebSocket:
    """最小 RFC6455 客户端：文本帧、ping/pong、分片重组。"""

    def __init__(self, url, timeout=15):
        parts = urlsplit(url)
        self.host = parts.hostname
        self.port = parts.port or (443 if parts.scheme in ("wss", "https") else 80)
        path = parts.path or "/"
        if parts.query:
            path += "?" + parts.query
        raw = self._dial(timeout)
        if parts.scheme in ("wss", "https"):
            raw = ssl.create_default_context().wrap_socket(
                raw, server_hostname=self.host)
        self.sock = raw
        self.buffer = b""
        key = base64.b64encode(secrets.token_bytes(16)).decode()
        request = (
            f"GET {path} HTTP/1.1\r\nHost: {self.host}\r\n"
            "Upgrade: websocket\r\nConnection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n")
        self.sock.sendall(request.encode())
        head = self._read_until(b"\r\n\r\n")
        if b" 101 " not in head.split(b"\r\n", 1)[0]:
            raise ConnectionError("WebSocket 握手失败：" +
                                  head.split(b"\r\n", 1)[0].decode("latin1"))
        self.sock.settimeout(None)  # 长连接：握手后不再用连接超时掐断空闲连接
        self.send_lock = threading.Lock()

    def _dial(self, timeout):
        """直连，或经 https_proxy 环境变量的 HTTP CONNECT 代理出网。"""
        proxy = os.environ.get("https_proxy") or os.environ.get("HTTPS_PROXY")
        no_proxy = os.environ.get("no_proxy", "")
        if not proxy or self.host in no_proxy.split(","):
            return socket.create_connection((self.host, self.port),
                                            timeout=timeout)
        parts = urlsplit(proxy)
        sock = socket.create_connection(
            (parts.hostname, parts.port or 3128), timeout=timeout)
        request = f"CONNECT {self.host}:{self.port} HTTP/1.1\r\n" \
                  f"Host: {self.host}:{self.port}\r\n"
        if parts.username:
            import urllib.parse
            cred = f"{urllib.parse.unquote(parts.username)}:" \
                   f"{urllib.parse.unquote(parts.password or '')}"
            request += "Proxy-Authorization: Basic " + \
                base64.b64encode(cred.encode()).decode() + "\r\n"
        sock.sendall((request + "\r\n").encode())
        head = b""
        while b"\r\n\r\n" not in head:
            chunk = sock.recv(4096)
            if not chunk:
                raise ConnectionError("代理连接已关闭")
            head += chunk
        if b" 200" not in head.split(b"\r\n", 1)[0]:
            raise ConnectionError("代理 CONNECT 失败")
        return sock

    def _read_until(self, marker):
        while marker not in self.buffer:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise ConnectionError("连接已关闭")
            self.buffer += chunk
        head, self.buffer = self.buffer.split(marker, 1)
        return head

    def _read_exact(self, count):
        while len(self.buffer) < count:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise ConnectionError("连接已关闭")
            self.buffer += chunk
        out, self.buffer = self.buffer[:count], self.buffer[count:]
        return out

    def send_text(self, text):
        payload = text.encode()
        mask = secrets.token_bytes(4)
        header = bytearray([0x81])
        if len(payload) < 126:
            header.append(0x80 | len(payload))
        elif len(payload) < 65536:
            header.append(0x80 | 126)
            header += struct.pack(">H", len(payload))
        else:
            header.append(0x80 | 127)
            header += struct.pack(">Q", len(payload))
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        with self.send_lock:
            self.sock.sendall(bytes(header) + mask + masked)

    def _send_control(self, opcode, payload=b""):
        mask = secrets.token_bytes(4)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        with self.send_lock:
            self.sock.sendall(bytes([0x80 | opcode, 0x80 | len(payload)])
                              + mask + masked)

    def recv_text(self):
        """阻塞读一条完整文本消息；连接关闭返回 None。"""
        fragments = []
        while True:
            first, second = self._read_exact(2)
            fin, opcode = first & 0x80, first & 0x0F
            length = second & 0x7F
            if length == 126:
                length = struct.unpack(">H", self._read_exact(2))[0]
            elif length == 127:
                length = struct.unpack(">Q", self._read_exact(8))[0]
            mask = self._read_exact(4) if second & 0x80 else None
            payload = self._read_exact(length) if length else b""
            if mask:
                payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
            if opcode == 0x8:
                return None
            if opcode == 0x9:
                self._send_control(0xA, payload)
                continue
            if opcode in (0x1, 0x2, 0x0):
                fragments.append(payload)
                if fin:
                    return b"".join(fragments).decode("utf-8", "replace")

    def close(self):
        try:
            self._send_control(0x8)
        except OSError:
            pass
        try:
            self.sock.close()
        except OSError:
            pass


# ---------------------------------------------------------------- E2E 会话
class Session:
    def __init__(self, send_raw):
        self.send_raw = send_raw
        self.counter = 0
        self.replay = set()
        self.highest = -1
        self.ready = False
        self.k_in = self.k_out = None
        self.device_id = ""
        self.lock = threading.Lock()

    def seal(self, obj):
        with self.lock:
            nonce = self.counter
            self.counter += 1
        iv = nonce.to_bytes(12, "big")
        ct = aes_gcm_encrypt(self.k_out, iv,
                             json.dumps(obj, ensure_ascii=False).encode())
        self.send_raw({"t": "enc", "n": nonce,
                       "ct": base64.b64encode(ct).decode()})

    def open(self, frame):
        nonce = frame.get("n")
        if not isinstance(nonce, int) or nonce in self.replay \
                or nonce <= self.highest - 128:
            return None
        plaintext = aes_gcm_decrypt(
            self.k_in, nonce.to_bytes(12, "big"),
            base64.b64decode(frame["ct"]))
        self.replay.add(nonce)
        self.highest = max(self.highest, nonce)
        return json.loads(plaintext.decode())


# ---------------------------------------------------------------- 渠道主体
class RelayChannel:
    """把手机指令接到 Desk.chat，审批经 Job.approve 推回手机。

    desk 只需提供 chat(d, job, sender) 与 db.all('agent')；
    job_factory(channel, task) 生成带审批桥的 Job（见 desk.RelayJob）。
    """

    def __init__(self, desk, job_factory, *, log=print):
        self.desk = desk
        self.job_factory = job_factory
        self.log = log
        self.relay = os.environ.get("LATTICE_RELAY_URL", DEFAULT_RELAY).rstrip("/")
        self.phone_url = os.environ.get(
            "LATTICE_RELAY_PHONE_URL", DEFAULT_PHONE_URL)
        self.connected = False
        self.agent_ref = os.environ.get("LATTICE_RELAY_AGENT", "演示助手")
        state_path = os.environ.get("LATTICE_RELAY_STATE")
        self.state_file = Path(state_path) if state_path else \
            Path(desk.home) / "relay-state.json"
        self.state = self._load_state()
        if self.state.get("relayUrl"):
            self.relay = str(self.state["relayUrl"]).rstrip("/")
        self.disabled = bool(self.state.get("disabled"))
        self.routing_token = _b64u(hmac.new(
            self.state["connectCode"].encode(), b"jarvis-routing/v1",
            hashlib.sha256).digest())
        self.token_hash = hashlib.sha256(self.routing_token.encode()).hexdigest()
        self.enroll = None
        self.sessions = set()
        self.tasks = {}
        self.task_seq = 0
        self.pending_approvals = {}
        self.selected_agent_id = ""
        self._section_hashes = {}
        self.lock = threading.Lock()
        self.ws = None
        self.stopped = threading.Event()
        self.thread = None
        self.registered = threading.Event()

    # ---- 状态与配对 ----
    def _load_state(self):
        try:
            state = json.loads(self.state_file.read_text(encoding="utf-8"))
            if state.get("connectCode") and state.get("agentPriv"):
                return state
        except (OSError, ValueError):
            pass
        priv = secrets.randbelow(_N - 1) + 1
        state = {
            "connectCode": _b64u(secrets.token_bytes(32)),
            "agentPriv": format(priv, "x"),
            "devices": {},
        }
        self.state = state
        self._save_state()
        return state

    def _save_state(self):
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        self.state_file.write_text(
            json.dumps(self.state, ensure_ascii=False, indent=2),
            encoding="utf-8")
        try:
            os.chmod(self.state_file, 0o600)
        except OSError:
            pass

    @property
    def agent_priv(self):
        return int(self.state["agentPriv"], 16)

    def _audit(self, event, detail=""):
        log = self.state.setdefault("audit", [])
        log.append({"at": int(time.time() * 1000), "event": event,
                    "detail": str(detail)[:120]})
        del log[:-100]
        self._save_state()

    def set_disabled(self, disabled):
        with self.lock:
            self.disabled = bool(disabled)
            self.state["disabled"] = self.disabled
            self._audit("relay_disabled" if disabled else "relay_enabled")
            if disabled:
                self.enroll = None
                self.connected = False
                for session in list(self.sessions):
                    session.ready = False
                self.sessions.clear()
                if self.ws:
                    self.ws.close()
            elif not self.thread or not self.thread.is_alive():
                self.stopped.clear()
                self.start()
            else:
                self.stopped.clear()
        return self.status()

    @staticmethod
    def validate_relay_url(url):
        if not isinstance(url, str) or len(url) > 500:
            raise ValueError("中继地址无效")
        parts = urlsplit(url.strip())
        if parts.scheme not in ("https", "wss") or not parts.netloc:
            raise ValueError("自建中继只允许 https:// 或 wss:// 地址")
        return "https://" + parts.netloc + parts.path.rstrip("/")

    def config_test(self, url):
        relay = self.validate_relay_url(url)
        ws_url = relay.replace("https", "wss", 1) + "/agent?th=" + self.token_hash
        probe = WebSocket(ws_url, timeout=8)
        probe.close()
        self._audit("relay_config_test", relay)
        return {"ok": True, "relay_url": relay}

    def config_save(self, url):
        relay = self.validate_relay_url(url)
        self.config_test(relay)
        with self.lock:
            changed = relay != self.relay
            self.relay = relay
            self.state["relayUrl"] = relay
            if changed:  # 切换中继后旧设备必须重新配对
                self.state["devices"] = {}
                self.enroll = None
                for session in list(self.sessions):
                    session.ready = False
                self.sessions.clear()
            self._audit("relay_config_saved", relay)
            if self.ws:
                self.ws.close()  # 连接循环按新地址重连
        return self.status()

    def new_pairing_code(self):
        # 重连时复用未过期、未使用的配对码，避免已发出的码被新码作废
        if not self.enroll or self.enroll.get("used") \
                or time.time() * 1000 > self.enroll.get("exp", 0):
            self.enroll = {"secret": _b64u(secrets.token_bytes(24)),
                           "exp": int(time.time() * 1000) + PAIR_TTL_MS,
                           "used": False, "attempts": 0}
        payload = {"v": 1, "relay": self.relay, "rt": self.routing_token,
                   "enroll": self.enroll["secret"], "exp": self.enroll["exp"],
                   "agentPub": spki_b64(_mul(self.agent_priv))}
        return "JARVIS1." + _b64u(json.dumps(payload).encode())

    def refresh_pairing_code(self):
        """作废旧配对码并生成新码（电脑端远程控制页调用）。"""
        with self.lock:
            self.enroll = None
            code = self.new_pairing_code()
            self._audit("pair_created")
            return {"code": code, "expires_at": self.enroll["exp"]}

    def revoke_device(self, device_id):
        """撤销单个已配对设备并断开其在线会话。"""
        with self.lock:
            existed = self.state.get("devices", {}).pop(device_id, None)
            if existed is not None:
                self._save_state()
            for session in list(self.sessions):
                if session.device_id == device_id:
                    session.ready = False
                    self.sessions.discard(session)
        if existed is not None:
            self._audit("device_revoked", device_id)
            self.log(f"[Relay] 已撤销设备：{device_id}")
        return existed is not None

    def status(self):
        """电脑端远程控制页状态（不含任何密钥）。"""
        online = {s.device_id for s in self.sessions if s.ready}
        pairing = None
        if self.connected and not self.disabled:
            code = self.new_pairing_code()
            pairing = {"code": code, "expires_at": self.enroll["exp"]}
        devices = [{"id": device_id,
                    "name": info.get("name") or "手机",
                    "paired_at": info.get("pairedAt", 0),
                    "last_seen_at": info.get("lastSeenAt", info.get("pairedAt", 0)),
                    "online": device_id in online}
                   for device_id, info in
                   sorted(self.state.get("devices", {}).items(),
                          key=lambda item: item[1].get("pairedAt", 0))]
        from channel_qr import qr_svg
        qr = None
        if pairing:
            try:
                qr = qr_svg(self.phone_url.rstrip("/") + "/#pair=" + pairing["code"])
            except ValueError:
                qr = None
        return {"enabled": True, "disabled": self.disabled,
                "connected": self.connected and not self.disabled,
                "relay_url": self.relay, "phone_url": self.phone_url,
                "agent": self.agent_ref, "pairing": pairing, "pairing_qr": qr,
                "devices": devices,
                "encryption": {"enabled": True, "mode": "E2E AES-256-GCM",
                               "note": "端到端加密始终开启，中继只转发密文，不可关闭"},
                "identity": {"admin_token_configured": bool(
                    os.environ.get("LATTICE_ADMIN_TOKEN")),
                    "note": "本机管理员令牌鉴权，无账号体系"},
                "audit": list(reversed(self.state.get("audit", [])[-20:]))}

    def _registration_key(self):
        secret = os.environ.get("RELAY_TOKEN_SECRET")
        if secret:
            head = _b64u(json.dumps({"alg": "HS256", "typ": "JWT"}).encode())
            body = _b64u(json.dumps({
                "aud": "alma-relay", "sub": "lattice-pc",
                "exp": int(time.time()) + 30 * 86400}).encode())
            sig = _b64u(hmac.new(secret.encode(), f"{head}.{body}".encode(),
                                 hashlib.sha256).digest())
            return f"{head}.{body}.{sig}"
        return os.environ.get("RELAY_REGISTRATION_KEY") or None

    # ---- 生命周期 ----
    def start(self):
        self.thread = threading.Thread(target=self._run, daemon=True,
                                       name="relay-channel")
        self.thread.start()
        threading.Thread(target=self._watch_state, daemon=True,
                         name="relay-state-watch").start()
        return self

    def stop(self):
        self.stopped.set()
        if self.ws:
            self.ws.close()

    def _run(self):
        backoff = 1
        while not self.stopped.is_set():
            if self.disabled:
                self.connected = False
                if self.stopped.wait(1):
                    return
                continue
            try:
                self._connect_once()
                backoff = 1
            except Exception as exc:  # 网络/握手失败：退避重连，不刷屏密钥
                self.log(f"[Relay] 连接失败（{type(exc).__name__}），"
                         f"{backoff}s 后重连")
            if self.stopped.wait(backoff):
                return
            backoff = min(backoff * 2, 30)

    def _connect_once(self):
        try:
            self._connect_loop()
        finally:
            self.connected = False
            self.registered.clear()
            self.sessions.clear()

    def _connect_loop(self):
        url = self.relay.replace("http", "ws", 1) + "/agent?th=" + self.token_hash
        self.ws = WebSocket(url)
        bridged = {}
        register = {"t": "register", "tokenHash": self.token_hash,
                    "name": "lattice-pc", "ver": "0.8", "proto": 1, "resume": []}
        key = self._registration_key()
        if key:
            register["key"] = key
        self.ws.send_text(json.dumps(register))
        while not self.stopped.is_set():
            raw = self.ws.recv_text()
            if raw is None:
                return
            try:
                frame = json.loads(raw)
            except ValueError:
                continue
            kind = frame.get("t")
            if kind == "registered":
                self.connected = True
                self.registered.set()
                self.log("[Relay] 已注册，等待手机连接…")
                self.log("========== 手机配对码（2 分钟内有效）==========")
                self.log(self.new_pairing_code())
                self.log("================================================")
            elif kind == "error":
                self.log("[Relay] 注册被拒：" + str(frame.get("message", ""))[:200])
                return
            elif kind == "wopen":
                if frame.get("path") != "/jarvis":
                    self._send({"t": "werr", "id": frame["id"],
                                "message": "not found"})
                    continue
                session = Session(lambda obj, wid=frame["id"]: self._send(
                    {"t": "wmsg", "id": wid, "s": json.dumps(obj, ensure_ascii=False)}))
                bridged[frame["id"]] = session
                self._send({"t": "wopened", "id": frame["id"]})
            elif kind == "wmsg":
                session = bridged.get(frame.get("id"))
                if session:
                    self._on_phone_frame(session, frame)
            elif kind == "wclose":
                session = bridged.pop(frame.get("id"), None)
                if session:
                    self.sessions.discard(session)
            elif kind == "hreq":
                self._send({"t": "hres", "id": frame["id"], "status": 403,
                            "headers": {"content-type": "text/plain"}})
                self._send({"t": "hchunk", "id": frame["id"],
                            "b": base64.b64encode(b"forbidden").decode()})
                self._send({"t": "hend", "id": frame["id"]})

    def _send(self, frame):
        if self.ws:
            self.ws.send_text(json.dumps(frame, ensure_ascii=False))

    # ---- 手机帧处理 ----
    def _on_phone_frame(self, session, frame):
        try:
            inner = json.loads(frame["s"])
        except (KeyError, ValueError):
            return
        try:
            if inner.get("t") == "hello":
                if not self._handle_hello(session, inner):
                    self._send({"t": "wclose", "id": frame["id"],
                                "code": 4403, "reason": "handshake failed"})
            elif inner.get("t") == "enc" and session.ready:
                message = session.open(inner)
                if message:
                    self._handle_rpc(session, message)
        except Exception as exc:
            self.log(f"[Relay] 会话处理失败：{type(exc).__name__}")

    def _handle_hello(self, session, frame):
        if self.disabled:
            session.send_raw({"t": "error", "message": "远程连接已停用"})
            return False
        device_id = str(frame.get("deviceId", ""))
        known = self.state["devices"].get(device_id)
        if not known:
            enroll = self.enroll or {}
            if frame.get("enroll") != enroll.get("secret") or enroll.get("used") \
                    or time.time() * 1000 > enroll.get("exp", 0):
                if self.enroll:
                    self.enroll["attempts"] = self.enroll.get("attempts", 0) + 1
                    if self.enroll["attempts"] >= PAIR_MAX_ATTEMPTS:
                        self.enroll = None
                self._audit("pair_failed", device_id)
                session.send_raw({"t": "error",
                                  "message": "配对码无效或已过期，请在电脑端重新生成"})
                return False
        device_point = parse_spki_b64(known["pub"] if known else frame["devicePub"])
        transcript = "|".join(["jarvis-hello/v1", device_id,
                               frame["ephPub"], frame["nonce"]]).encode()
        if not ecdsa_verify(device_point, transcript,
                            base64.b64decode(frame["sig"])):
            session.send_raw({"t": "error", "message": "设备签名验证失败"})
            return False
        if not known:
            self.enroll["used"] = True
            self.state["devices"][device_id] = {
                "pub": frame["devicePub"],
                "name": frame.get("deviceName") or "手机",
                "pairedAt": int(time.time() * 1000),
                "lastSeenAt": int(time.time() * 1000)}
            self._audit("pair_success", device_id)
            self._save_state()
            self.log(f"[Relay] 新设备已登记：{device_id}")
        eph_priv = secrets.randbelow(_N - 1) + 1
        phone_eph = _parse_point(_b64u_dec(frame["ephPub"]))
        shared = _mul(eph_priv, phone_eph)[0].to_bytes(32, "big")
        my_nonce = _b64u(secrets.token_bytes(16))
        salt = (frame["nonce"] + "|" + my_nonce).encode()
        session.k_in = hkdf(shared, salt, b"jarvis-session/v1 phone->pc")
        session.k_out = hkdf(shared, salt, b"jarvis-session/v1 pc->phone")
        eph_pub = _b64u(_point_bytes(_mul(eph_priv)))
        ack = "|".join(["jarvis-hello-ack/v1", device_id,
                        eph_pub, my_nonce]).encode()
        if device_id in self.state["devices"]:
            self.state["devices"][device_id]["lastSeenAt"] = int(time.time() * 1000)
            self._save_state()
        session.device_id = device_id
        session.ready = True
        self.sessions.add(session)
        session.send_raw({"t": "hello_ack", "ephPub": eph_pub,
                          "nonce": my_nonce,
                          "sig": base64.b64encode(
                              ecdsa_sign(self.agent_priv, ack)).decode()})
        self.log(f"[Relay] 手机已通过 E2E 握手：{device_id}")
        return True

    # ---- RPC 与任务 ----
    def broadcast(self, obj):
        for session in list(self.sessions):
            if session.ready:
                try:
                    session.seal(obj)
                except Exception:
                    self.sessions.discard(session)

    def _push_task(self, task):
        self.broadcast({"type": "task_update", "task": {
            "id": task["id"], "title": task["title"],
            "status": task["status"], "log": task["log"][-20:],
            "agentName": task.get("agent_name", ""),
            "started": task.get("started", 0)}})

    def on_job_event(self, task, kind, data):
        """Desk 流式事件 → 手机增量推送（与电脑端同一事件源）。

        delta 分段合并（≥120ms 或 ≥240 字发一帧，避免逐 token 加密开销）；
        tool/sources 转成任务日志与来源标题。最终全文仍由
        assistant_message 兜底，旧版手机网页忽略未知类型即可。
        """
        try:
            if kind == "delta" and isinstance(data, str) and data:
                task["_delta_buf"] = task.get("_delta_buf", "") + data
                now = time.monotonic()
                if now - task.get("_delta_at", 0) >= 0.12 \
                        or len(task["_delta_buf"]) >= 240:
                    self._flush_delta(task)
            elif kind == "tool" and isinstance(data, dict):
                name = str(data.get("name", "工具"))[:80]
                summary = str(data.get("summary", ""))[:200]
                status = str(data.get("status", ""))
                line = f"{name}：{summary}" if summary else name
                if not task["log"] or task["log"][-1] != line:
                    task["log"].append(line)
                self.broadcast({"type": "tool_event", "taskId": task["id"],
                                "name": name, "status": status,
                                "summary": summary})
                self._push_task(task)
            elif kind in ("delegation_start", "delegation_end") and isinstance(data, dict):
                name = str(data.get("task_name") or data.get("child_name") or "子任务")[:60]
                temp = bool(data.get("temporary"))
                label = f"临时子智能体「{name}」" if temp else f"子智能体「{name}」"
                status = str(data.get("status", ""))
                summary = "派发中…" if kind == "delegation_start" else {
                    "done": "已完成", "error": "失败", "timeout": "超时"}.get(status, status or "已结束")
                line = f"{label}：{summary}"
                if not task["log"] or task["log"][-1] != line:
                    task["log"].append(line)
                self.broadcast({"type": "tool_event", "taskId": task["id"],
                                "name": label, "status": status or "running",
                                "summary": summary, "temporary": temp,
                                "taskName": name})
                self._push_task(task)
            elif kind == "sources" and isinstance(data, (list, tuple)):
                titles = [self._clip(s.get("title"), 200)
                          for s in data[:10] if isinstance(s, dict)]
                if titles:
                    task["sources"] = titles
                    self.broadcast({"type": "sources", "taskId": task["id"],
                                    "titles": titles})
        except Exception:
            pass  # 推送失败不影响任务本身

    def _flush_delta(self, task):
        buf = task.pop("_delta_buf", "")
        task["_delta_at"] = time.monotonic()
        if buf:
            task["partial"] = task.get("partial", "") + buf
            self.broadcast({"type": "assistant_delta", "taskId": task["id"],
                            "text": buf, "partial": task["partial"][-8000:]})


    # ---- 状态同步（快照 + 增量，全部脱敏）----
    @staticmethod
    def _clip(value, limit=500):
        text = "" if value is None else str(value)
        return text[:limit]

    def _public_tasks(self):
        return [{"id": t["id"], "title": t["title"], "status": t["status"],
                 "log": t["log"][-20:], "agentId": t.get("agent_id", ""),
                 "agentName": t.get("agent_name", ""),
                 "started": t.get("started", 0)}
                for t in self.tasks.values()]

    def _snapshot(self):
        desk, db = self.desk, getattr(self.desk, "db", None)
        def safe(fn, fallback):
            try:
                return fn()
            except Exception:
                return fallback
        agents = []
        # 系统默认智能体是虚拟记录不在 Store，快照置顶补入，手机端可见可选
        default = safe(lambda: desk.default_agent(), None) if hasattr(desk, "default_agent") else None
        if default:
            agents.append({
                "id": default["id"], "name": "智枢默认",
                "description": "系统默认 · 可临时派子智能体",
                "model_id": default.get("model_id"), "kb_ids": default.get("kb_ids", []),
                "modes": default.get("modes", []), "tools": [], "color": "green",
                "system": True, "can_spawn": bool(default.get("can_spawn")),
                "badge": "智枢默认 · 可临时派子智能体",
                "example_questions": default.get("example_questions", [])})
        for a in safe(lambda: db.all("agent"), []) if db else []:
            agents.append({k: a.get(k) for k in
                           ("id", "name", "description", "model_id", "kb_ids", "modes",
                            "tools", "color", "updated")})
        selected = self._resolve_agent()
        threads = []
        for t in safe(lambda: db.all("thread"), []) if db else []:
            threads.append({k: t.get(k) for k in
                            ("id", "title", "agent_id", "agent_name",
                             "model_id", "external", "updated")})
        bases = safe(lambda: desk.kb.list_bases(), []) if hasattr(desk, "kb") else []
        flows = []
        for f in safe(lambda: db.flows(), []) if db else []:
            flows.append({k: f.get(k) for k in
                          ("id", "name", "description", "tags", "folder",
                           "favorite", "archived", "question", "run_count",
                           "last_run", "created", "updated")})
        models = {"models": [], "embeddings": False, "reranker": ""}
        if hasattr(desk, "catalog"):
            raw = safe(lambda: desk.catalog.state(), {})
            models = {
                "models": [{k: m.get(k) for k in
                            ("id", "name", "provider", "model", "type",
                             "has_key", "key_source", "is_default",
                             "usage_7d", "context_tokens", "output_tokens")}
                           for m in raw.get("models", [])],
                "embeddings": bool(raw.get("embeddings")),
                "embeddingModel": (raw.get("embedding") or {}).get("model", ""),
                "reranker": raw.get("reranker", ""),
            }
        channels = {"relay": {"running": self.registered.is_set(),
                              "devices": len(self.state.get("devices", {})),
                              "sessions": len(self.sessions)}}
        if hasattr(desk, "links"):
            raw = safe(lambda: desk.links._state(), {})
            for kind, item in (raw.get("items") or {}).items():
                channels[kind] = {k: item.get(k) for k in
                                  ("saved", "running", "target_type",
                                   "agent_id", "flow_id", "needs_review",
                                   "has_secret", "has_token", "authorized")}
            channels["events"] = [
                {"kind": e.get("kind"), "message": self._clip(e.get("message"), 200),
                 "at": e.get("at")} for e in (raw.get("events") or [])[:20]]
        desktop_jobs, desktop_approvals = [], []
        for job in list(getattr(desk, "jobs", {}).values()):
            desktop_jobs.append({"id": job.id, "kind": getattr(job, "kind", ""),
                                 "state": job.state,
                                 "threadId": getattr(job, "thread_id", ""),
                                 "started": getattr(job, "started", 0),
                                 "error": self._clip(getattr(job, "error", ""), 300)})
            pending = getattr(job, "pending", None)
            if pending:
                desktop_approvals.append({
                    "id": pending.get("id"), "toolName": pending.get("tool"),
                    "summary": self._clip(pending.get("details"), 500),
                    "source": "desktop"})
        approvals = [{"id": aid, "toolName": p.get("toolName"),
                      "summary": p.get("summary"), "taskId": p.get("taskId"),
                      "expiresAt": p.get("expiresAt"), "source": "relay"}
                     for aid, p in self.pending_approvals.items()]
        mcp = []
        for m in safe(lambda: db.all("mcp"), []) if db else []:
            mcp.append({k: m.get(k) for k in ("id", "name", "transport", "enabled")}
                       | {"has_token": bool(m.get("token"))})
        skills = [{k: sk.get(k) for k in ("id", "name", "enabled", "version", "description")}
                  for sk in (safe(lambda: db.all("skill"), []) if db else [])]
        return {
            "agents": agents,
            "selectedAgentId": selected["id"] if selected else "",
            "threads": threads[:100],
            "bases": bases,
            "flows": flows,
            "models": models,
            "channels": channels,
            "desktopJobs": desktop_jobs,
            "approvals": approvals + desktop_approvals,
            "mcp": mcp,
            "skills": skills,
            "remote": {"connected": self.connected and not self.disabled,
                       "disabled": self.disabled, "relay_url": self.relay,
                       "phone_url": self.phone_url,
                       "encryption": "E2E AES-256-GCM（始终开启）",
                       "devices": [{"id": did, "name": info.get("name") or "手机",
                                    "paired_at": info.get("pairedAt", 0),
                                    "last_seen_at": info.get("lastSeenAt", 0),
                                    "online": did in {x.device_id for x in self.sessions if x.ready}}
                                   for did, info in self.state.get("devices", {}).items()]},
            "activeThreads": list(getattr(desk, "active_threads", [])),
            "runningFlows": dict(getattr(desk, "running_flows", {})),
        }

    def _push_state(self, force=False):
        if not self.sessions:
            return
        state = self._snapshot()
        changed = {}
        for section, value in state.items():
            digest = hashlib.sha256(json.dumps(
                value, ensure_ascii=False, sort_keys=True,
                default=str).encode()).hexdigest()
            if force or self._section_hashes.get(section) != digest:
                changed[section] = value
                self._section_hashes[section] = digest
        if changed:
            self.broadcast({"type": "state_update", "state": changed,
                            "tasks": self._public_tasks()})

    def _watch_state(self):
        while not self.stopped.wait(3):
            try:
                self._push_state()
            except Exception:
                pass

    def _handle_rpc(self, session, message):
        kind = message.get("type")
        if kind == "sync":
            state = self._snapshot()
            self._section_hashes = {
                k: hashlib.sha256(json.dumps(v, ensure_ascii=False,
                    sort_keys=True, default=str).encode()).hexdigest()
                for k, v in state.items()}
            session.seal({"type": "sync_snapshot",
                          "tasks": self._public_tasks(), "state": state})
        elif kind == "user_message":
            text = str(message.get("text", "")).strip()[:8000]
            if text:
                threading.Thread(target=self._run_task,
                                 args=(session.device_id, text),
                                 daemon=True).start()
        elif kind == "approval_decision":
            with self.lock:
                pending = self.pending_approvals.pop(message.get("id"), None)
            if pending:
                pending["decision"] = message.get("decision") == "approved"
                pending["event"].set()
            else:  # 桌面端任务的审批（Job.pending）
                for job in list(getattr(self.desk, "jobs", {}).values()):
                    try:
                        job.respond(message.get("id"),
                                    message.get("decision") == "approved")
                        break
                    except Exception:
                        continue
            self._push_state()
        elif kind == "select_agent":
            agent_id = str(message.get("agentId", ""))
            if agent_id == "system:default" or any(a["id"] == agent_id for a in self.desk.db.all("agent")):
                self.selected_agent_id = agent_id
                self.agent_ref = agent_id
            self._push_state(force=True)
        elif kind == "stop_task":
            task = self.tasks.get(str(message.get("taskId", "")))
            job = task.get("job") if task else None
            if job is not None:
                job.cancel()
                task["log"].append("手机请求停止任务…")
                self._push_task(task)
            else:
                for desk_job in list(getattr(self.desk, "jobs", {}).values()):
                    if desk_job.id == message.get("taskId"):
                        desk_job.cancel()
                        break
            self._push_state()
        elif kind == "get_thread":
            thread_id = str(message.get("threadId", ""))
            messages = []
            try:
                for m in self.desk.db.messages(thread_id, 200):
                    messages.append({
                        "role": m.get("role"), "text": self._clip(m.get("text"), 8000),
                        "at": m.get("at"), "status": m.get("status", "done"),
                        "error": self._clip(m.get("error"), 500),
                        "sources": [{"title": self._clip(src.get("title"), 200)}
                                    for src in (m.get("sources") or [])[:10]
                                    if isinstance(src, dict)]})
            except Exception as exc:
                messages = [{"role": "system", "text": "读取失败：" + str(exc)[:200]}]
            session.seal({"type": "thread_messages", "threadId": thread_id,
                          "messages": messages})
        elif kind == "get_flow_runs":
            flow_id = str(message.get("flowId", ""))
            runs = []
            try:
                runs = self.desk.db.runs(flow_id)
            except Exception:
                pass
            session.seal({"type": "flow_runs", "flowId": flow_id, "runs": runs})
        elif kind == "get_run_detail":
            detail = {}
            try:
                run = self.desk.db.get("run", str(message.get("runId", "")))
                detail = {k: run.get(k) for k in
                          ("id", "name", "status", "question", "started",
                           "ended", "channel")}
                detail["result"] = self._clip(run.get("result"), 8000)
                detail["error"] = self._clip(run.get("error"), 1000)
                detail["events"] = [[k, self._clip(v, 500)]
                                    for k, v in (run.get("events") or [])[-50:]]
            except Exception as exc:
                detail = {"error": str(exc)[:200]}
            session.seal({"type": "run_detail", "run": detail})
        elif kind == "get_kb_docs":
            kb_id = str(message.get("kbId", ""))
            docs = []
            try:
                docs = [{k: d.get(k) for k in d if k not in ("text",)}
                        for d in self.desk.kb.documents(kb_id)]
            except Exception:
                pass
            session.seal({"type": "kb_docs", "kbId": kb_id, "docs": docs})
        elif kind == "kb_search":
            kb_ids = [str(x) for x in (message.get("kbIds") or [])][:20]
            query = str(message.get("query", ""))[:500]
            hits = []
            try:
                hits = self.desk.catalog.search(kb_ids, query, None, 8)
                hits = [{k: (self._clip(v, 800) if isinstance(v, str) else v)
                         for k, v in h.items() if k in
                         ("title", "text", "snippet", "score", "kb_id", "doc_id")}
                        for h in hits if isinstance(h, dict)]
            except Exception as exc:
                hits = [{"title": "检索失败", "text": str(exc)[:200]}]
            session.seal({"type": "kb_hits", "query": query, "hits": hits})
        elif kind == "run_flow":
            flow_id = str(message.get("flowId", ""))
            question = str(message.get("question", ""))[:8000]
            def _run():
                try:
                    flow = self.desk.db.get("flow", flow_id)
                    started = self.desk.start(
                        lambda job: self.desk.run_flow(
                            {"id": flow_id, "question": question or flow.get("question", ""),
                             "script": flow["script"], "confirmed": True},
                            job, channel="relay"),
                        kind="run_flow")
                    self.broadcast({"type": "flow_started", "flowId": flow_id,
                                    "jobId": started.get("id", "")})
                except Exception as exc:
                    self.broadcast({"type": "flow_started", "flowId": flow_id,
                                    "error": str(exc)[:300]})
                self._push_state()
            threading.Thread(target=_run, daemon=True).start()
        elif kind in ("case_status", "replay_list", "replay_detail",
                      "model_set_default", "test_model"):
            # 全功能手机端：演示案例/回放/模型操作，白名单转发 Desk 公开方法
            fn = {"case_status": lambda: self.desk.case_status(),
                  "replay_list": lambda: self.desk.replay_list(
                      {"kind": str(message.get("kind", "")), "page": 1, "page_size": 50}),
                  "replay_detail": lambda: self.desk.replay_detail(
                      {"kind": str(message.get("kind", "")),
                       "id": str(message.get("id", "")), "page": 1, "page_size": 100}),
                  "model_set_default": lambda: self.desk.catalog.set_default(
                      {"type": str(message.get("modelType", "chat")),
                       "id": str(message.get("modelId", ""))}),
                  "test_model": lambda: self.desk.catalog.test(
                      {"id": str(message.get("modelId", ""))})}[kind]
            def _call():
                try:
                    result = fn()
                    self.broadcast({"type": kind + "_result", "result": result})
                except Exception as exc:
                    self.broadcast({"type": kind + "_result",
                                    "error": str(exc)[:300]})
                self._push_state()
            threading.Thread(target=_call, daemon=True).start()
        elif kind == "case_run":
            def _case():
                try:
                    self.broadcast({"type": "case_running"})
                    result = self.desk.case_run(
                        {"mode": "model", "confirm": True}
                        if message.get("mode") == "model" else {})
                    self.broadcast({"type": "case_result", "result": result})
                except Exception as exc:
                    self.broadcast({"type": "case_result",
                                    "error": str(exc)[:300]})
                self._push_state()
            threading.Thread(target=_case, daemon=True).start()
        elif kind == "case_approve":
            def _approve():
                try:
                    result = self.desk.case_approve(
                        {"id": str(message.get("id", "")),
                         "approved": message.get("approved") is True})
                    self.broadcast({"type": "case_approve_result", "result": result})
                except Exception as exc:
                    self.broadcast({"type": "case_approve_result",
                                    "error": str(exc)[:300]})
                self._push_state()
            threading.Thread(target=_approve, daemon=True).start()

    def request_approval(self, task, tool_name, details):
        """Job.approve 桥：推到手机等决策，超时/无手机在线默认拒绝。"""
        approval_id = "appr-" + secrets.token_hex(8)
        pending = {"event": threading.Event(), "decision": False,
                   "toolName": str(tool_name), "summary": str(details)[:500],
                   "taskId": task["id"],
                   "expiresAt": int(time.time() * 1000) + APPROVAL_TIMEOUT * 1000}
        with self.lock:
            self.pending_approvals[approval_id] = pending
        task["status"] = "waiting_approval"
        self._push_task(task)
        self.broadcast({
            "type": "approval_request", "id": approval_id,
            "taskId": task["id"], "toolName": str(tool_name),
            "risk": "high", "summary": str(details)[:500],
            "expiresAt": pending["expiresAt"]})
        self._push_state()
        approved = pending["event"].wait(APPROVAL_TIMEOUT) and pending["decision"]
        with self.lock:
            self.pending_approvals.pop(approval_id, None)
        task["status"] = "running"
        task["log"].append("已批准，继续执行…" if approved
                           else "审批未通过（拒绝或超时），该操作已取消。")
        self._push_task(task)
        return approved

    def _resolve_agent(self):
        if self.agent_ref in ("system:default", "默认智能体", "智枢默认") \
                and hasattr(self.desk, "default_agent"):
            return self.desk.default_agent()
        agents = self.desk.db.all("agent")
        for agent in agents:
            if self.agent_ref in (agent["id"], agent["name"]):
                return agent
        return agents[0] if agents else None

    def _run_task(self, device_id, text):
        with self.lock:
            self.task_seq += 1
            task = {"id": f"task-{self.task_seq}", "title": text[:60],
                    "status": "running", "log": ["已收到指令，智枢处理中…"],
                    "started": int(time.time() * 1000), "job": None,
                    "agent_id": "", "agent_name": ""}
            self.tasks[task["id"]] = task
        self._push_task(task)
        try:
            agent = self._resolve_agent()
            if not agent:
                raise ValueError("智枢里还没有可用的 Agent")
            task["agent_id"], task["agent_name"] = agent["id"], agent["name"]
            job = self.job_factory(self, task)
            task["job"] = job
            self._push_task(task)
            self._push_state()
            result = self.desk.chat(
                {"agent_id": agent["id"], "question": text},
                job, sender=f"relay:{device_id}")
            answer = str(result.get("answer", "")).strip() or "（无文字回复）"
            self._flush_delta(task)
            task["status"] = "done"
            task["result"] = answer[:8000]
            task["log"].append(answer[:500])
            self._push_task(task)
            self.broadcast({"type": "assistant_message",
                            "taskId": task["id"], "text": answer})
        except Exception as exc:
            self._flush_delta(task)
            task["status"] = "done"
            task["log"].append("执行失败：" + str(exc)[:300])
            self._push_task(task)
            self.broadcast({"type": "assistant_message", "taskId": task["id"],
                            "text": "执行失败：" + str(exc)[:300]})
        finally:
            self._push_state()


def maybe_start(desk, job_factory, log=print):
    """环境开关开启时启动渠道，否则返回 None（默认关闭）。"""
    if os.environ.get("LATTICE_RELAY_ENABLED") not in ("1", "true", "yes"):
        return None
    return RelayChannel(desk, job_factory, log=log).start()
