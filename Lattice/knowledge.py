"""SQLite knowledge store. The three views share a document ID and source offsets.

Importing this module needs no third-party libraries. External embeddings require
explicit endpoint and model configuration. All other operations are local.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import sqlite3
import threading
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import uuid
from array import array
from collections import Counter
from contextlib import contextmanager
from pathlib import Path
from http.client import HTTPException

from model_http import USER_AGENT, http_error


# These values are persisted. An indexed bit means the document was processed
# once, including when extraction found no edges or a user removed all of them.
_RAG, _WIKI, _GRAPH = 1, 2, 4
_MODES = {"rag": _RAG, "wiki": _WIKI, "graph": _GRAPH}
_ALL = _RAG | _WIKI | _GRAPH

_SCHEMA = """
CREATE TABLE IF NOT EXISTS bases (
    id TEXT PRIMARY KEY, name TEXT NOT NULL, name_key TEXT NOT NULL UNIQUE,
    modes INTEGER NOT NULL DEFAULT 7
);
CREATE TABLE IF NOT EXISTS documents (
    id TEXT PRIMARY KEY, kb_id TEXT NOT NULL REFERENCES bases ON DELETE CASCADE,
    title TEXT NOT NULL, text TEXT NOT NULL, created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    indexed_modes INTEGER NOT NULL DEFAULT 7
);
CREATE INDEX IF NOT EXISTS doc_base ON documents(kb_id);
CREATE TABLE IF NOT EXISTS pages (
    id TEXT PRIMARY KEY, doc_id TEXT NOT NULL REFERENCES documents ON DELETE CASCADE,
    title TEXT NOT NULL, heading_path TEXT NOT NULL, start INTEGER, end INTEGER,
    version INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS page_doc ON pages(doc_id);
CREATE TABLE IF NOT EXISTS revisions (
    page_id TEXT NOT NULL REFERENCES pages ON DELETE CASCADE,
    version INTEGER NOT NULL, text TEXT NOT NULL, origin TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (page_id, version)
);
CREATE TABLE IF NOT EXISTS chunks (
    id TEXT PRIMARY KEY, doc_id TEXT NOT NULL REFERENCES documents ON DELETE CASCADE,
    section TEXT NOT NULL, start INTEGER NOT NULL, end INTEGER NOT NULL,
    chunk_index INTEGER NOT NULL, embedding_id TEXT, embedding BLOB
);
CREATE INDEX IF NOT EXISTS chunk_doc ON chunks(doc_id);
CREATE TABLE IF NOT EXISTS edges (
    id TEXT PRIMARY KEY, doc_id TEXT NOT NULL REFERENCES documents ON DELETE CASCADE,
    source TEXT NOT NULL, relation TEXT NOT NULL, target TEXT NOT NULL, evidence TEXT NOT NULL,
    start INTEGER NOT NULL, end INTEGER NOT NULL, origin TEXT NOT NULL,
    UNIQUE(doc_id,source,relation,target,start,end)
);
CREATE INDEX IF NOT EXISTS edge_doc ON edges(doc_id);
"""


def _id():
    return uuid.uuid4().hex


def _clean(value, label, size=255):
    if not isinstance(value, str) or not value.strip() or "\0" in value:
        raise ValueError(f"{label}不能为空或包含空字符")
    value = value.strip()
    if size is not None and len(value) > size:
        raise ValueError(f"{label}最多允许 {size} 个字符")
    return value


def _check_text(text):
    if not isinstance(text, str) or not text.strip() or "\0" in text:
        raise ValueError("正文不能为空或包含空字符")
    return text


def _key(s):
    return unicodedata.normalize("NFKC", s).casefold()


def _need(db, sql, args, label):
    row = db.execute(sql, args).fetchone()
    if row is None:
        raise KeyError(f"未找到{label}")
    return dict(row)


def _mode_mask(modes):
    if not isinstance(modes, (list, tuple)) or not modes or any(
            not isinstance(mode, str) or mode not in _MODES for mode in modes):
        raise ValueError("请至少选择一种有效的知识库方式（rag、wiki、graph）")
    if len(set(modes)) != len(modes):
        raise ValueError("知识库方式不能重复")
    return sum(_MODES[mode] for mode in modes)


def _base_modes(db, kb_id, required=None):
    modes = _need(db, "SELECT modes FROM bases WHERE id=?", (kb_id,), "知识库")["modes"]
    if required and not modes & required:
        label = {_RAG: "RAG", _WIKI: "Wiki", _GRAPH: "知识图谱"}[required]
        raise ValueError(f"此知识库未启用 {label}")
    return modes


def _base_info(row):
    return dict(row, modes=[k for k, bit in _MODES.items() if row["modes"] & bit])


def _lines(text):
    """Locations of ordinary Markdown lines. Exclude fenced code and its delimiters."""
    pos = 0
    fence = None
    for line in text.splitlines(keepends=True):
        marker = re.match(r"^ {0,3}(`{3,}|~{3,})(.*)", line)
        if fence:
            if (marker and marker[1].startswith(fence) and not marker[2].strip()):
                fence = None
        elif marker:
            fence = marker[1]
        else:
            yield pos, line
        pos += len(line)


def _sections(title, text):
    """Each heading gets an editable page and records its original hierarchy."""
    active = {}
    heading, path, start = title, title, 0
    for pos, line in _lines(text):
        match = re.match(r"^ {0,3}(#{1,6})[ \t]+(.+?)\s*$", line)
        if not match:
            continue
        if text[start:pos].strip():
            yield heading, path, start, pos
        level = len(match[1])
        heading = re.sub(r"\s+#+$", "", match[2]).strip()[:255] or title
        active = {n: name for n, name in active.items() if n < level}
        active[level] = heading
        path = " / ".join(active.values())
        start = pos
    if text[start:].strip():
        yield heading, path, start, len(text)


def _chunks(text, start, end, size=520, overlap=72):
    """Split near sentence or paragraph boundaries without losing source offsets."""
    while start < end:
        stop = min(end, start + size)
        if stop < end:
            window_start = start + size // 2
            boundary = max(text.rfind(c, window_start, stop) for c in "\n。！？.!?")
            if boundary >= 0:
                stop = boundary + 1
        if text[start:stop].strip():
            yield start, stop
        if stop == end:
            break
        start = stop - overlap


_RELATIONS = re.compile(
    r"依赖于|依赖|属于|包含|负责(?!人)|使用|连接到|连接|基于|调用|位于|采用|隶属于|隶属|"
    r"提供|管理|组成|支持|部署于|部署在|维护|引用|关联|运行于|集成|存储于|存储在|"
    r"\b(?:depends on|uses|calls|contains|belongs to|managed by|connects to|requires)\b",
    re.I,
)
_ARROW = re.compile(r"\s*(?:-+>|→|=>|⟶)\s*")


def _triple(statement):
    s = re.sub(r"^(?:[-*+]\s+|\d+[.)、]\s*)", "", statement)
    s = s.replace("[[", "").replace("]]", "").replace("**", "").strip()
    parts = _ARROW.split(s)
    if len(parts) < 3:
        arrow = re.fullmatch(r"(.{1,80}?)\s*--\s*(.{1,40}?)\s*--?>\s*(.{1,80})", s)
        if arrow:
            parts = arrow.groups()
        elif len(parts) == 1:
            match = _RELATIONS.search(s)
            if not match:
                return
            parts = s[:match.start()], match[0], s[match.end():]
            if re.search(r"(?:不|未|无须|无需|禁止|没有|尚未|不再|可以|可能|不能|不会|不需要|不应)\s*$", parts[0]):
                return
            if _RELATIONS.search(parts[2]) or re.search(r"[?？]", s):
                return
    if len(parts) != 3:
        return
    source, relation, target = (p.strip(" \t`[]“”\"：:") for p in parts)
    if (0 < len(source) <= 80 and 0 < len(target) <= 80 and 0 < len(relation) <= 40
            and source != target):
        return source, relation, target


def _statements(text):
    for pos, line in _lines(text):
        if line.lstrip().startswith("#"):
            continue
        for match in re.finditer(r"[^。！？!；;，,\r\n]+[！？]?", line):
            fragment = match[0]
            evidence = fragment.strip().rstrip(".")
            if not evidence or len(evidence) > 240:
                continue
            triple = _triple(evidence)
            if triple:
                start = pos + match.start() + fragment.index(evidence)
                yield (*triple, evidence, start, start + len(evidence))


_CJK = r"\u3400-\u9fff\uf900-\ufaff\u3040-\u30ff\uac00-\ud7af"
_WORDS = re.compile(rf"[{_CJK}]+|[^\W_{_CJK}]+")


def _terms(s, query=False):
    """CJK bigrams preserve technical terms without an external dictionary."""
    for word in _WORDS.findall(_key(s)):
        if "\u3040" <= word[0] <= "\ufaff":
            if not query or len(word) == 1:
                yield from word
            for i in range(len(word) - 1):
                yield word[i:i + 2]
        else:
            yield word


def _unit(vector):
    if not isinstance(vector, list) or not 0 < len(vector) <= 65536:
        raise ValueError("向量维度无效")
    if not all(type(x) in (float, int) and math.isfinite(x) for x in vector):
        raise ValueError("向量包含非数值或非有限值")
    norm = math.hypot(*vector)
    if not norm or not math.isfinite(norm):
        raise ValueError("无法归一化向量")
    return array("f", (x / norm for x in vector))


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None  # Never forward document text or API credentials to another endpoint.


class _Embedder:
    """Optional OpenAI-compatible endpoint. Different models have distinct indexes."""

    def __init__(self, config=None):
        # An explicit configuration, including local-only {}, never inherits
        # a model, endpoint or credential from the process environment.
        if config is None:
            config = {
                "url": os.getenv("LATTICE_EMBED_BASE_URL", ""),
                "model": os.getenv("LATTICE_EMBED_MODEL", ""),
                "api_key": os.getenv("LATTICE_EMBED_API_KEY", ""),
            }
        if not isinstance(config, dict) or not all(
                isinstance(config.get(k, ""), str) for k in ("url", "model", "api_key")):
            raise ValueError("向量配置中的地址、模型和密钥应为字符串")
        base = config.get("url", "").strip().rstrip("/")
        self.model = config.get("model", "").strip()
        self.key = config.get("api_key", "").strip()
        self.identity = None
        if not (base or self.model):
            return
        url = urllib.parse.urlsplit(base)
        if (not self.model or not url.hostname or url.username or url.password
                or url.query or url.fragment or not (url.scheme == "https" or
                (url.scheme == "http" and url.hostname in ("localhost", "127.0.0.1", "::1")))):
            raise ValueError("请同时配置向量模型和 HTTPS 服务地址。本机服务可使用 HTTP")
        self.url = base + "/embeddings"
        self.identity = hashlib.sha256(f"{base}\n{self.model}".encode()).hexdigest()

    def encode(self, texts):
        if not self.identity:
            return [None] * len(texts)
        vectors = []
        headers = {"Content-Type": "application/json", "User-Agent": USER_AGENT}
        if self.key:
            headers["Authorization"] = "Bearer " + self.key
        opener = urllib.request.build_opener(_NoRedirect())
        try:
            for first in range(0, len(texts), 16):
                batch = texts[first:first + 16]
                payload = {"model": self.model, "input": batch, "encoding_format": "float"}
                request = urllib.request.Request(self.url, json.dumps(payload).encode(), headers)
                with opener.open(request, timeout=20) as response:
                    items = json.loads(response.read(32 * 1024 * 1024))["data"]
                indexed = {item["index"]: item["embedding"] for item in items}
                if len(indexed) != len(items) or set(indexed) != set(range(len(batch))):
                    raise ValueError("缺少向量")
                vectors.extend(_unit(indexed[i]) for i in range(len(batch)))
            if len({len(v) for v in vectors}) > 1:
                raise ValueError("维度不一致")
        except urllib.error.HTTPError as exc:
            try:
                raw = exc.read(8193)
            except (OSError, HTTPException, ValueError):
                raw = b""
            finally:
                exc.close()
            raise ValueError(str(http_error(exc.code, raw, self.key))) from None
        except (OSError, KeyError, TypeError, ValueError, OverflowError) as exc:
            raise ValueError("向量服务调用失败，请检查模型、接口地址、密钥或响应格式") from exc
        return vectors


_BASE_SUMMARY = """
    SELECT b.id,b.name,b.modes,
        (SELECT COUNT(*) FROM documents d WHERE d.kb_id=b.id) AS documents,
        (SELECT COUNT(*) FROM pages p JOIN documents d ON p.doc_id=d.id
            WHERE d.kb_id=b.id) AS pages,
        (SELECT COUNT(*) FROM edges e JOIN documents d ON e.doc_id=d.id
            WHERE d.kb_id=b.id) AS relations
    FROM bases b
"""
_DOC_SUMMARY = """
    SELECT d.id,d.kb_id,d.title,d.created_at,length(d.text) AS chars,
        (SELECT COUNT(*) FROM chunks c WHERE c.doc_id=d.id) AS chunks,
        (SELECT COUNT(*) FROM pages p WHERE p.doc_id=d.id) AS pages,
        (SELECT COUNT(*) FROM edges e WHERE e.doc_id=d.id) AS relations
    FROM documents d WHERE d.kb_id=?
"""
_CURRENT_PAGES = """
    SELECT d.kb_id,d.title AS source_title,p.*,r.text,r.origin,r.created_at
    FROM pages p JOIN documents d ON d.id=p.doc_id
    JOIN revisions r ON r.page_id=p.id AND r.version=p.version
"""


class Knowledge:
    """Every transaction uses a private connection, including from worker threads."""

    def __init__(self, db_path, embedding=None):
        self.path = str(db_path)
        self._memory = None
        self._lock = threading.RLock()
        self._embedder = _Embedder(embedding)
        if self.path == ":memory:":
            self._memory = sqlite3.connect(self.path, check_same_thread=False)
        else:
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        with self._db() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(_SCHEMA)
            # Legacy installations indexed all three views. Do not rebuild them
            # or issue embedding requests when opening an existing database.
            db.execute("BEGIN IMMEDIATE")
            for table, column in (("bases", "modes"), ("documents", "indexed_modes")):
                if column not in {r["name"] for r in db.execute(f"PRAGMA table_info({table})")}:
                    db.execute(f"ALTER TABLE {table} ADD COLUMN {column} INTEGER NOT NULL DEFAULT {_ALL}")

    def set_embedder(self, embedder):
        """Publish a complete configuration. In-flight operations keep the old instance."""
        if not isinstance(embedder, _Embedder):
            raise TypeError("请传入已初始化的向量服务")
        self._embedder = embedder

    @contextmanager
    def _db(self, write=False):
        if self._memory is not None:
            self._lock.acquire()
        db = self._memory or sqlite3.connect(self.path, timeout=10)
        try:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            with db:
                if write:
                    db.execute("BEGIN IMMEDIATE")
                yield db
        except sqlite3.IntegrityError as exc:
            raise ValueError("条目已存在或关联文档已删除") from exc
        finally:
            if self._memory is not None:
                self._lock.release()
            else:
                db.close()

    def close(self):
        if self._memory is not None:
            with self._lock:
                self._memory.close()

    def list_bases(self):
        with self._db() as db:
            return [_base_info(row) for row in db.execute(_BASE_SUMMARY + " ORDER BY b.rowid")]

    def create_base(self, name, modes=None):
        name = _clean(name, "知识库名称")
        mask = _ALL if modes is None else _mode_mask(modes)
        kb_id = _id()
        with self._db(True) as db:
            if db.execute("SELECT 1 FROM bases WHERE name_key=?", (_key(name),)).fetchone():
                raise ValueError("知识库名称已存在")
            db.execute("INSERT INTO bases(id,name,name_key,modes) VALUES(?,?,?,?)",
                       (kb_id, name, _key(name), mask))
        return _base_info(dict(id=kb_id, name=name, modes=mask, documents=0, pages=0, relations=0))

    def set_modes(self, kb_id, modes):
        """Publish the new selection and all missing indexes in one transaction."""
        embedder = self._embedder
        mask = _mode_mask(modes)
        # Never wait for a remote service while holding a database write lock.
        # Only unprocessed RAG documents need to leave the write transaction.
        prepared = {}
        with self._db() as db:
            db.execute("BEGIN")
            before = _base_modes(db, kb_id)
            if mask & _RAG and not before & _RAG and embedder.identity:
                pending = db.execute("""
                    SELECT id,title,text FROM documents WHERE kb_id=? AND (indexed_modes & ?)=0
                """, (kb_id, _RAG)).fetchall()
            else:
                pending = []
        for row in pending:
            prepared[row["id"]] = self._rag_rows(row["title"], row["text"], embedder)
        with self._db(True) as db:
            if _base_modes(db, kb_id) != before:
                raise ValueError("知识库方式已变更，请刷新后重试")
            rows = db.execute("""
                SELECT id,title,text,indexed_modes FROM documents
                WHERE kb_id=? AND (indexed_modes & ?)<>? ORDER BY rowid
            """, (kb_id, mask, mask)).fetchall()
            for row in rows:
                missing = mask & ~row["indexed_modes"]
                rag = prepared.get(row["id"])
                if missing & _RAG and rag is None:
                    if embedder.identity:
                        raise ValueError("知识库正在导入文档，请在导入完成后重试")
                    rag = self._rag_rows(row["title"], row["text"], embedder)
                self._index(db, row["id"], row["title"], row["text"], missing, rag)
            db.execute("UPDATE bases SET modes=? WHERE id=?", (mask, kb_id))
            return _base_info(_need(db, _BASE_SUMMARY + " WHERE b.id=?", (kb_id,), "知识库"))

    def delete_base(self, kb_id):
        with self._db(True) as db:
            if not db.execute("DELETE FROM bases WHERE id=?", (kb_id,)).rowcount:
                raise KeyError("未找到知识库")
        return {"id": kb_id}

    def documents(self, kb_id):
        with self._db() as db:
            return [dict(row) for row in db.execute(_DOC_SUMMARY + " ORDER BY d.rowid", (kb_id,))]

    def document(self, kb_id, doc_id):
        with self._db() as db:
            return _need(db, "SELECT id,kb_id,title,text,created_at FROM documents WHERE kb_id=? AND id=?",
                         (kb_id, doc_id), "文档")

    @staticmethod
    def _rag_rows(title, text, embedder):
        chunks = [(path, a, b) for _, path, first, last in _sections(title, text)
                  for a, b in _chunks(text, first, last)]
        vectors = (embedder.encode([text[a:b] for _, a, b in chunks])
                   if embedder.identity else [None] * len(chunks))
        return [(path, a, b, i, embedder.identity, vectors[i].tobytes() if vectors[i] is not None else None)
                for i, (path, a, b) in enumerate(chunks)]

    def _index(self, db, doc_id, title, text, missing, rag):
        if missing & _WIKI:
            for name, path, start, end in _sections(title, text):
                page_id = _id()
                db.execute("""INSERT INTO pages(id,doc_id,title,heading_path,start,end)
                              VALUES(?,?,?,?,?,?)""", (page_id, doc_id, name, path, start, end))
                self._revision(db, page_id, 1, text[start:end].strip(), "import")
        if missing & _RAG:
            db.executemany("""INSERT INTO chunks
                (id,doc_id,section,start,end,chunk_index,embedding_id,embedding)
                VALUES(?,?,?,?,?,?,?,?)""", ((_id(), doc_id, *row) for row in rag))
        if missing & _GRAPH:
            db.executemany("INSERT INTO edges VALUES(?,?,?,?,?,?,?,?,'rule')",
                           ((_id(), doc_id, *stmt) for stmt in _statements(text)))
        db.execute("UPDATE documents SET indexed_modes=indexed_modes | ? WHERE id=?", (missing, doc_id))

    def add_document(self, kb_id, title, text):
        embedder = self._embedder
        title = _clean(title, "文档标题")
        _check_text(text)
        with self._db() as db:
            mask = _base_modes(db, kb_id)
        doc_id = _id()
        rag = self._rag_rows(title, text, embedder) if mask & _RAG else None
        with self._db(True) as db:
            if _base_modes(db, kb_id) != mask:
                raise ValueError("导入期间知识库方式已变更，请重新导入")
            db.execute("INSERT INTO documents(id,kb_id,title,text,indexed_modes) VALUES(?,?,?,?,0)",
                       (doc_id, kb_id, title, text))
            self._index(db, doc_id, title, text, mask, rag)
            return _need(db, _DOC_SUMMARY + " AND d.id=?", (kb_id, doc_id), "文档")

    def delete_document(self, kb_id, doc_id):
        with self._db(True) as db:
            if not db.execute("DELETE FROM documents WHERE kb_id=? AND id=?",
                              (kb_id, doc_id)).rowcount:
                raise KeyError("未找到文档")
        return {"id": doc_id}

    def reindex_embeddings(self, kb_id):
        """Embed the selected library after changing models, preserving all source IDs."""
        embedder = self._embedder
        with self._db() as db:
            db.execute("BEGIN")
            _base_modes(db, kb_id, _RAG)
            if not embedder.identity:
                raise ValueError("请先配置向量模型和服务地址")
            rows = db.execute("""
                SELECT c.id,substr(d.text,c.start+1,c.end-c.start) AS text
                FROM chunks c JOIN documents d ON d.id=c.doc_id
                WHERE d.kb_id=? ORDER BY c.rowid
            """, (kb_id,)).fetchall()
        vectors = embedder.encode([row["text"] for row in rows])
        with self._db(True) as db:
            _base_modes(db, kb_id, _RAG)
            cursor = db.executemany("UPDATE chunks SET embedding_id=?,embedding=? WHERE id=?",
                                    ((embedder.identity, v.tobytes(), row["id"])
                                     for v, row in zip(vectors, rows)))
            return {"id": kb_id, "chunks": cursor.rowcount}

    def pages(self, kb_id):
        with self._db() as db:
            return [dict(row) for row in db.execute("""
                SELECT p.*,d.title AS source_title,d.kb_id FROM pages p
                JOIN documents d ON p.doc_id=d.id JOIN bases b ON b.id=d.kb_id
                WHERE d.kb_id=? AND b.modes & ? ORDER BY d.rowid,p.start""", (kb_id, _WIKI))]

    @staticmethod
    def _page(db, kb_id, page_id):
        page = _need(db, _CURRENT_PAGES + " WHERE d.kb_id=? AND p.id=?",
                     (kb_id, page_id), "Wiki 页面")
        # Derive links from the current revision and live pages. This includes
        # backlinks and automatically resolves titles imported after this page.
        links = []
        body, name = _key(page["text"]), _key(page["title"])
        for row in db.execute(_CURRENT_PAGES + " WHERE d.kb_id=? AND p.id<>?",
                              (kb_id, page_id)):
            other = _key(row["title"])
            if (f"[[{other}]]" in body or f"[[{name}]]" in _key(row["text"])
                    or (len(other) > 1 and other in body)
                    or (row["doc_id"] == page["doc_id"] and
                        (row["heading_path"].startswith(page["heading_path"] + " / ")
                         or page["heading_path"].startswith(row["heading_path"] + " / ")))):
                links.append({"id": row["id"], "title": row["title"]})
        page["links"] = links
        return page

    def page(self, kb_id, page_id):
        with self._db() as db:
            db.execute("BEGIN")
            return self._page(db, kb_id, page_id)

    @staticmethod
    def _revision(db, page_id, version, text, origin):
        db.execute("INSERT INTO revisions(page_id,version,text,origin) VALUES(?,?,?,?)",
                   (page_id, version, text, origin))

    def _update_page(self, kb_id, page_id, text=None, restore=None, expected_version=None):
        with self._db(True) as db:
            _base_modes(db, kb_id, _WIKI)
            current = _need(db, _CURRENT_PAGES + " WHERE d.kb_id=? AND p.id=?",
                            (kb_id, page_id), "Wiki 页面")
            if expected_version is not None and (type(expected_version) is not int
                                                 or expected_version != current["version"]):
                raise ValueError("此页面已有新版本，请先复制尚未保存的内容，再重新打开页面")
            if restore is not None:
                text = _need(db, "SELECT text FROM revisions WHERE page_id=? AND version=?",
                             (page_id, restore), "Wiki 历史版本")["text"]
            if current["text"] != text:
                version = current["version"] + 1
                db.execute("UPDATE pages SET version=? WHERE id=?", (version, page_id))
                self._revision(db, page_id, version, text, "restore" if restore else "edit")
            return self._page(db, kb_id, page_id)

    def edit_page(self, kb_id, page_id, text, expected_version=None):
        return self._update_page(kb_id, page_id, text=_check_text(text),
                                 expected_version=expected_version)

    def restore_page(self, kb_id, page_id, version, expected_version=None):
        if type(version) is not int or version < 1:
            raise ValueError("版本号必须为正整数")
        return self._update_page(kb_id, page_id, restore=version, expected_version=expected_version)

    def history(self, kb_id, page_id):
        with self._db() as db:
            return [dict(row) for row in db.execute("""
                SELECT r.* FROM revisions r JOIN pages p ON p.id=r.page_id
                JOIN documents d ON d.id=p.doc_id
                WHERE d.kb_id=? AND p.id=? ORDER BY r.version DESC""", (kb_id, page_id))]

    def graph(self, kb_id, query="", hops=1):
        if type(hops) is not int or not 1 <= hops <= 5:
            raise ValueError("邻居查询深度应为 1 到 5")
        with self._db() as db:
            edges = [dict(row) for row in db.execute("""
                SELECT e.*,d.title AS source_title FROM edges e
                JOIN documents d ON d.id=e.doc_id JOIN bases b ON b.id=d.kb_id
                WHERE d.kb_id=? AND b.modes & ? ORDER BY e.rowid""", (kb_id, _GRAPH))]
        nodes = sorted({e[k] for e in edges for k in ("source", "target")})
        if query:
            query = _key(_clean(query, "实体"))
            selected = {name for name in nodes if query in _key(name)}
            for _ in range(hops):
                matches = [e for e in edges if e["source"] in selected or e["target"] in selected]
                selected.update(e[k] for e in matches for k in ("source", "target"))
            edges = matches
            nodes = sorted(selected)
        return {"nodes": nodes, "edges": edges}

    def add_edge(self, kb_id, source, relation, target, doc_id, evidence=""):
        source = _clean(source, "起点实体")
        target = _clean(target, "终点实体")
        relation = _clean(relation, "关系", 80)
        if not isinstance(evidence, str):
            raise ValueError("证据必须是文本")
        with self._db(True) as db:
            _base_modes(db, kb_id, _GRAPH)
            text = _need(db, "SELECT text FROM documents WHERE kb_id=? AND id=?",
                         (kb_id, doc_id), "文档")["text"]
            if evidence.strip():
                evidence = _clean(evidence, "证据", 2000)
                start = text.find(evidence)
                if start < 0:
                    raise ValueError("证据须摘自所选原文")
            else:
                at = max(text.find(source), text.find(target))
                if at < 0:
                    raise ValueError("原文未找到对应实体，请选择文档中的证据文字")
                start = max(0, at - 120)
                evidence = text[start:at + 256]
            edge = dict(id=_id(), doc_id=doc_id, source=source, relation=relation, target=target,
                        evidence=evidence, start=start, end=start + len(evidence), origin="manual")
            db.execute("""INSERT INTO edges VALUES(:id,:doc_id,:source,:relation,:target,
                          :evidence,:start,:end,:origin)""", edge)
            return edge

    def delete_edge(self, kb_id, edge_id):
        with self._db(True) as db:
            _base_modes(db, kb_id, _GRAPH)
            if not db.execute("""DELETE FROM edges WHERE id=? AND doc_id IN
                               (SELECT id FROM documents WHERE kb_id=?)""",
                              (edge_id, kb_id)).rowcount:
                raise KeyError("未找到关系")
        return {"id": edge_id}

    def search(self, kb_ids, query, modes=None, limit=8):
        """Always limit candidates and their scoring statistics to the bound bases."""
        embedder = self._embedder
        if modes is None:
            modes = ["rag", "wiki", "graph"]
        if not isinstance(kb_ids, (list, tuple)) or not all(isinstance(k, str) for k in kb_ids):
            raise ValueError("知识库 ID 应为字符串列表")
        if not isinstance(modes, (list, tuple)) or any(
                mode not in ("rag", "wiki", "graph") for mode in modes):
            raise ValueError("检索方式应为 rag、wiki、graph")
        if not kb_ids or not modes:
            return []
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("检索结果数应为 1 到 100")
        query = _clean(query, "查询", None)
        terms = set(_terms(query, query=True))
        if not terms:
            return []
        ids = tuple(dict.fromkeys(kb_ids))
        scope = " JOIN bases b ON b.id=d.kb_id WHERE b.modes & ? AND d.kb_id IN (" + ",".join("?" for _ in ids) + ")"
        candidates = []
        with self._db() as db:
            db.execute("BEGIN")
            if "rag" in modes:
                rows = db.execute("""
                    SELECT d.kb_id,c.doc_id,d.title,d.title AS source_title,c.section,
                    c.id AS chunk_id,c.chunk_index,c.start,c.end,c.embedding_id,c.embedding,
                    substr(d.text,c.start+1,c.end-c.start) AS text
                    FROM chunks c JOIN documents d ON d.id=c.doc_id
                """ + scope + " ORDER BY c.rowid", (_RAG, *ids))
                for r in rows:
                    candidates.append(dict(r, mode="rag"))
            if "wiki" in modes:
                for row in db.execute(_CURRENT_PAGES + scope + " ORDER BY p.rowid", (_WIKI, *ids)):
                    page = dict(row, mode="wiki")
                    page["page_id"] = page.pop("id")
                    # Return the best part of the revision with a link to the full page.
                    if len(page["text"]) > 720:
                        body = page["text"]
                        a, b = max(_chunks(body, 0, len(body), size=720),
                                   key=lambda span: len(terms.intersection(
                                       _terms(body[span[0]:span[1]]))))
                        page["text"] = body[a:b]
                        page["excerpt_start"] = a
                    candidates.append(page)
            if "graph" in modes:
                rows = db.execute("""
                    SELECT d.kb_id,e.doc_id,d.title,d.title AS source_title,e.id AS edge_id,
                    e.source,e.relation,e.target,e.evidence,e.start,e.end,e.origin
                    FROM edges e JOIN documents d ON d.id=e.doc_id
                """ + scope + " ORDER BY e.rowid", (_GRAPH, *ids))
                for edge in rows:
                    triple = f"{edge['source']} → {edge['relation']} → {edge['target']}"
                    candidates.append(dict(edge, mode="graph", text=triple + "\n" + edge["evidence"]))
        model = embedder.identity
        vector = None
        if model and any(c.get("embedding_id") == model for c in candidates):
            vector = embedder.encode([query])[0]
        return _rank(candidates, terms, query, vector, model, limit)


def _rank(candidates, terms, query, vector, model, limit):
    """BM25 and cosine similarity over sparse terms or optional dense embeddings."""
    if not candidates:
        return []
    # Store only frequencies of query terms. Norms include all terms so that
    # irrelevant paragraphs do not get a perfect cosine score.
    stats = []
    df = Counter()
    size = 0
    for row in candidates:
        title = row["title"]
        if row.get("section") and row["section"] != title:
            title += " " + row["section"]
        counts = Counter(_terms(row["text"]))
        counts.update(_terms(title))
        length = counts.total()
        norm = math.sqrt(sum(v * v for v in counts.values()))
        matches = {t: counts[t] for t in terms.intersection(counts)}
        df.update(matches.keys())
        stats.append((length, norm, matches))
        size += length
    avg = max(1, size / len(candidates))
    idf = {t: math.log(1 + (len(candidates) - n + .5) / (n + .5)) for t, n in df.items()}
    scores = []
    normalized_query = _key(query)
    for row, (length, norm, matches) in zip(candidates, stats):
        k = 1.2 * (.25 + .75 * length / avg)
        bm25 = sum(idf[t] * 2.2 * n / (n + k) for t, n in matches.items())
        cosine = sum(matches.values()) / (max(norm, 1) * math.sqrt(len(terms)))
        embedding = row.pop("embedding", None)
        index = row.pop("embedding_id", None)
        semantic = None
        if vector and embedding and index == model:
            dense = array("f", embedding)
            if len(dense) == len(vector):
                semantic = max(0.0, min(1.0, sum(x * y for x, y in zip(vector, dense))))
        if not matches and (semantic is None or semantic < .35):
            continue
        score = .65 * bm25 / (1 + bm25) + .25 * cosine
        if normalized_query in _key(row["text"]):
            score += .1
        if semantic is not None:
            score = .60 * score + .40 * semantic
        row.update(score=round(score, 6), bm25=round(bm25, 6), cosine=round(cosine, 6))
        if semantic is not None:
            row["semantic"] = round(semantic, 6)
        scores.append(row)
    scores.sort(key=lambda r: -r["score"])
    # Reserve one place per matching mode when the result limit permits it.
    if len(scores) > limit:
        top = {}
        for i, row in enumerate(scores):
            top.setdefault(row["mode"], i)
        if len(top) > limit:
            return scores[:limit]
        keep = set(top.values())
        for i in range(len(scores)):
            if len(keep) == limit:
                break
            keep.add(i)
        return [scores[i] for i in sorted(keep)]
    return scores[:limit]
