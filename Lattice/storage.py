"""Local records. Only credential fields pass through Windows DPAPI."""
import base64
import ctypes
import json
import os
import sqlite3
import threading
import time
import uuid
from contextlib import closing


def uid():
    return uuid.uuid4().hex


def dump(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


class Blob(ctypes.Structure):
    _fields_ = [("size", ctypes.c_uint32), ("data", ctypes.c_void_p)]


def secret(value, decrypt=False):
    if not value:
        return ""
    if os.name != "nt":
        raise ValueError("凭据存储需要 Windows DPAPI")
    raw = base64.b64decode(value, validate=True) if decrypt else value.encode()
    buf = ctypes.create_string_buffer(raw)
    source = Blob(len(raw), ctypes.cast(buf, ctypes.c_void_p))
    out = Blob()
    crypt = ctypes.windll.crypt32
    fn = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    if not fn(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(out)):
        raise ValueError("Windows 无法读取或保存此凭据，请使用原 Windows 账号或重新配置")
    try:
        data = ctypes.string_at(out.data, out.size)
        return data.decode() if decrypt else base64.b64encode(data).decode()
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.c_void_p(out.data))


class Store:
    def __init__(self, path):
        self.path = str(path)
        self.lock = threading.RLock()
        with closing(self.connect()) as db:
            db.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS records(
              kind TEXT NOT NULL,id TEXT NOT NULL,body TEXT NOT NULL,
              modified INTEGER NOT NULL, PRIMARY KEY(kind,id)
            );
            CREATE TABLE IF NOT EXISTS messages(
              seq INTEGER PRIMARY KEY,thread_id TEXT NOT NULL,body TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS by_thread ON messages(thread_id,seq);
            CREATE INDEX IF NOT EXISTS by_flow_run ON records(
              json_extract(body,'$.flow_id'), json_extract(body,'$.started') DESC,
              modified DESC, id, json_extract(body,'$.status'), json_extract(body,'$.ended')
            ) WHERE kind='run';
            """)

    def connect(self):
        return sqlite3.connect(self.path, timeout=12)

    def get(self, kind, ident, missing=False):
        with closing(self.connect()) as db:
            row = db.execute("SELECT body FROM records WHERE kind=? AND id=?", (kind, ident)).fetchone()
            if row:
                return json.loads(row[0])
            if missing:
                return {}
            raise ValueError("记录不存在，请刷新后重试")

    def all(self, kind, limit=10000):
        with closing(self.connect()) as db:
            rows = db.execute("SELECT body FROM records WHERE kind=? ORDER BY modified DESC LIMIT ?",
                              (kind, limit))
            return [json.loads(row[0]) for row in rows]

    def put(self, kind, item):
        data = dict(item, id=item.get("id") or uid())
        data["updated"] = int(time.time() * 1000)
        with closing(self.connect()) as db, db:
            db.execute("INSERT OR REPLACE INTO records VALUES (?,?,?,?)",
                       (kind, data["id"], dump(data), time.time_ns()))
        return data

    def put_many(self, kind, items):
        now = time.time_ns()
        rows = [(kind, item["id"], dump(dict(item, updated=now // 1_000_000)), now + index)
                for index, item in enumerate(items)]
        with closing(self.connect()) as db, db:
            db.executemany("INSERT OR REPLACE INTO records VALUES (?,?,?,?)", rows)

    def flows(self):
        # +f.id removes TEXT affinity so both lookups can use the JSON expression index.
        with closing(self.connect()) as db:
            rows = db.execute("""
                SELECT f.body,
                    (SELECT count(*) FROM records WHERE kind='run' AND json_extract(body,'$.flow_id')=+f.id),
                    (SELECT json_object('id',id,'status',json_extract(body,'$.status'),
                                        'started',json_extract(body,'$.started'),'ended',json_extract(body,'$.ended'))
                     FROM records WHERE kind='run' AND json_extract(body,'$.flow_id')=+f.id
                     ORDER BY json_extract(body,'$.started') DESC, modified DESC LIMIT 1)
                FROM records AS f WHERE f.kind='flow' ORDER BY f.modified DESC
            """)
            return [dict(json.loads(body), run_count=count, last_run=json.loads(last) if last else None)
                    for body, count, last in rows]

    def organize_flows(self, ids, changes):
        # Update metadata only. A stale selection rolls back the whole batch.
        now = time.time_ns()
        patch = dump(dict(changes, updated=now // 1_000_000))
        with closing(self.connect()) as db, db:
            cursor = db.executemany("""
                UPDATE records SET body=json_patch(json_set(body,'$.created',
                    coalesce(json_extract(body,'$.created'),json_extract(body,'$.updated'))),?), modified=?
                WHERE kind='flow' AND id=?
            """, ((patch, now, ident) for ident in ids))
            if cursor.rowcount != len(ids):
                raise ValueError("所选工作流已变更，请刷新后重试")
            return cursor.rowcount

    def runs(self, flow_id):
        with closing(self.connect()) as db:
            db.row_factory = sqlite3.Row
            return [dict(row) for row in db.execute("""
                SELECT id, json_extract(body,'$.name') AS name, json_extract(body,'$.status') AS status,
                       json_extract(body,'$.question') AS question, json_extract(body,'$.started') AS started,
                       json_extract(body,'$.ended') AS ended, coalesce(json_extract(body,'$.channel'),'') AS channel
                FROM records WHERE kind='run' AND json_extract(body,'$.flow_id')=?
                ORDER BY json_extract(body,'$.started') DESC, modified DESC LIMIT 40
            """, (flow_id,))]

    def recover_runs(self):
        with closing(self.connect()) as db, db:
            db.execute("""
                UPDATE records SET body=json_set(body,'$.status','interrupted',
                       '$.error','上次退出时未完成，请检查已执行的操作后再决定是否重新运行。')
                WHERE kind IN ('run','chat_run') AND json_extract(body,'$.status')='running'
            """)

            pending = db.execute("SELECT thread_id,body FROM messages "
                                 "WHERE json_extract(body,'$.status')='running' "
                                 "AND json_extract(body,'$.role')='user'").fetchall()
            db.execute("UPDATE messages SET body=json_set(body,'$.status','interrupted') "
                       "WHERE json_extract(body,'$.status')='running'")
            for thread_id, body in pending:
                message = json.loads(body)
                run_id = message.get('run_id')
                if not run_id:
                    continue
                row = db.execute("SELECT body FROM records WHERE kind='chat_run' AND id=?", (run_id,)).fetchone()
                record = json.loads(row[0]) if row else dict(
                    id=run_id, thread_id=thread_id, status='interrupted', partial='', events=[],
                    started=message.get('at', int(time.time()*1000)),
                    error='上次退出时未完成，请检查已执行的操作后再决定是否重新运行。')
                if not row:
                    db.execute("INSERT INTO records VALUES ('chat_run',?,?,?)", (run_id, dump(record), time.time_ns()))
                exists = db.execute("SELECT 1 FROM messages WHERE thread_id=? "
                                    "AND json_extract(body,'$.run_id')=? AND json_extract(body,'$.role')='assistant'",
                                    (thread_id, run_id)).fetchone()
                if not exists:
                    reply = dict(role='assistant', text=record.get('partial', ''), run_id=run_id,
                                 status='interrupted', at=int(time.time()*1000), error=record.get('error', ''),
                                 sources=record.get('sources', []),
                                 tools=[v for k,v in record.get('events', []) if k=='tool'])
                    db.execute("INSERT INTO messages(thread_id,body) VALUES (?,?)", (thread_id, dump(reply)))

    def remove(self, kind, ident):
        with closing(self.connect()) as db, db:
            db.execute("DELETE FROM records WHERE kind=? AND id=?", (kind, ident))
            if kind == "thread":
                db.execute("DELETE FROM messages WHERE thread_id=?", (ident,))
                db.execute("DELETE FROM records WHERE kind='context' AND id=?", (ident,))
                db.execute("DELETE FROM records WHERE kind='chat_run' AND json_extract(body,'$.thread_id')=?", (ident,))
            if kind == "flow":
                db.execute("DELETE FROM records WHERE kind='run' AND json_extract(body,'$.flow_id')=?", (ident,))

    def append(self, thread, *messages):
        now = int(time.time() * 1000)
        with closing(self.connect()) as db, db:
            db.executemany("INSERT INTO messages(thread_id, body) VALUES (?,?)",
                           [(thread["id"], dump(dict(m, at=now))) for m in messages])
            db.execute("INSERT OR REPLACE INTO records VALUES ('thread',?,?,?)",
                       (thread["id"], dump(dict(thread, updated=now)), time.time_ns()))

    def finish_turn(self, thread, run_id, status, answer='', **details):
        """Replace the saved input state and append its reply atomically."""
        now = int(time.time() * 1000)
        with closing(self.connect()) as db, db:
            existing = db.execute("SELECT seq FROM messages WHERE thread_id=? "
                                  "AND json_extract(body,'$.run_id')=? AND json_extract(body,'$.role')='assistant'",
                                  (thread['id'], run_id)).fetchone()
            if existing:
                return
            db.execute("UPDATE messages SET body=json_set(body,'$.status',?) "
                       "WHERE thread_id=? AND json_extract(body,'$.run_id')=? AND json_extract(body,'$.role')='user'",
                       (status, thread['id'], run_id))
            db.execute("INSERT INTO messages(thread_id,body) VALUES (?,?)",
                       (thread['id'], dump(dict(role='assistant', text=answer, run_id=run_id, status=status, at=now, **details))))

    def messages(self, ident, limit=500):
        with closing(self.connect()) as db:
            rows = db.execute("SELECT body FROM messages WHERE thread_id=? ORDER BY seq DESC LIMIT ?",
                              (ident, limit))
            return [json.loads(r[0]) for r in rows][::-1]

    def context_messages(self, ident, after=0):
        """Original messages with stable sequence IDs, without a rolling count limit."""
        with closing(self.connect()) as db:
            return [dict(json.loads(body), seq=seq) for seq, body in db.execute(
                "SELECT seq,body FROM messages WHERE thread_id=? AND seq>? "
                "AND coalesce(json_extract(body,'$.status'),'done')='done' ORDER BY seq", (ident, after))]

    def chat_runs(self, thread_id):
        with closing(self.connect()) as db:
            return [json.loads(row[0]) for row in db.execute(
                "SELECT body FROM records WHERE kind='chat_run' AND json_extract(body,'$.thread_id')=? "
                "ORDER BY modified DESC LIMIT 40", (thread_id,))]
