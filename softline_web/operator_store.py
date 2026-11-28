"""Persistent, privacy-separated storage for operator handoffs and verified knowledge."""
from __future__ import annotations

from contextlib import contextmanager
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import time
import uuid


def _now():
    return int(time.time())


def _json(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _fold_search(text):
    return text.casefold().replace("ё", "е")


def hash_password(password: str, salt: bytes | None = None):
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 310_000)
    return salt.hex(), digest.hex()


class OperationsStore:
    def __init__(self, path: str | Path | None = None):
        configured = path or os.getenv("SOFTLINE_OPERATIONS_DB")
        self.path = Path(configured or Path(__file__).resolve().parent / "data" / "operations.sqlite3")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._init()

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=8, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA busy_timeout=8000")
        try:
            yield db
        finally:
            db.close()

    def _init(self):
        with self.connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS conversations (
                    id TEXT PRIMARY KEY, state TEXT NOT NULL DEFAULT 'AI_ACTIVE',
                    assigned_operator_id TEXT, version INTEGER NOT NULL DEFAULT 1,
                    created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL,
                    resolved_at INTEGER
                );
                CREATE TABLE IF NOT EXISTS llm_calls (
                    id INTEGER PRIMARY KEY, created_at INTEGER NOT NULL, conversation_id TEXT,
                    request_id TEXT, channel TEXT, measurement TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS llm_calls_dialogue ON llm_calls(conversation_id, id);
                CREATE TABLE IF NOT EXISTS purchase_state (
                    conversation_id TEXT PRIMARY KEY REFERENCES conversations(id) ON DELETE CASCADE,
                    payload TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS quote_documents (
                    token TEXT PRIMARY KEY, conversation_id TEXT NOT NULL REFERENCES conversations(id),
                    document BLOB NOT NULL
                );
                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
                    author_role TEXT NOT NULL CHECK(author_role IN ('user','assistant','operator','system')),
                    author_id TEXT, content TEXT NOT NULL, public_blocks_json TEXT,
                    created_at INTEGER NOT NULL, client_message_id TEXT,
                    UNIQUE(conversation_id, client_message_id)
                );
                CREATE INDEX IF NOT EXISTS messages_cursor ON messages(conversation_id, id);
                CREATE TABLE IF NOT EXISTS handoffs (
                    id TEXT PRIMARY KEY, conversation_id TEXT NOT NULL REFERENCES conversations(id),
                    reason_code TEXT NOT NULL, reason_text TEXT NOT NULL, status TEXT NOT NULL,
                    requested_at INTEGER NOT NULL, accepted_at INTEGER, closed_at INTEGER,
                    operator_id TEXT
                );
                CREATE INDEX IF NOT EXISTS handoffs_queue ON handoffs(status, requested_at);
                CREATE TABLE IF NOT EXISTS conversation_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    conversation_id TEXT NOT NULL REFERENCES conversations(id),
                    handoff_id TEXT, event_type TEXT NOT NULL, actor_id TEXT,
                    metadata_json TEXT NOT NULL DEFAULT '{}', created_at INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS search_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    conversation_id TEXT NOT NULL REFERENCES conversations(id),
                    turn_id TEXT NOT NULL, event_type TEXT NOT NULL, payload_json TEXT NOT NULL,
                    created_at INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS search_events_turn ON search_events(conversation_id, turn_id, id);
                CREATE TABLE IF NOT EXISTS copilot_threads (
                    id TEXT PRIMARY KEY, handoff_id TEXT NOT NULL REFERENCES handoffs(id),
                    operator_id TEXT NOT NULL, created_at INTEGER NOT NULL,
                    UNIQUE(handoff_id, operator_id)
                );
                CREATE TABLE IF NOT EXISTS handoff_summaries (
                    handoff_id TEXT PRIMARY KEY REFERENCES handoffs(id) ON DELETE CASCADE,
                    summary_json TEXT NOT NULL, created_at INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS copilot_messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    thread_id TEXT NOT NULL REFERENCES copilot_threads(id) ON DELETE CASCADE,
                    author_role TEXT NOT NULL CHECK(author_role IN ('user','assistant')),
                    content TEXT NOT NULL, citations_json TEXT NOT NULL DEFAULT '[]', created_at INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS knowledge_entries (
                    id TEXT PRIMARY KEY, question TEXT NOT NULL, answer TEXT NOT NULL,
                    scope TEXT NOT NULL, product_refs_json TEXT NOT NULL DEFAULT '[]',
                    source_refs_json TEXT NOT NULL DEFAULT '[]', author_id TEXT NOT NULL,
                    source_handoff_id TEXT NOT NULL REFERENCES handoffs(id), status TEXT NOT NULL DEFAULT 'active',
                    created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL, review_at INTEGER, version INTEGER NOT NULL DEFAULT 1
                );
                CREATE TABLE IF NOT EXISTS knowledge_suggestions (
                    handoff_id TEXT PRIMARY KEY REFERENCES handoffs(id) ON DELETE CASCADE,
                    status TEXT NOT NULL, payload TEXT, entry_id TEXT REFERENCES knowledge_entries(id)
                );
                CREATE VIRTUAL TABLE IF NOT EXISTS knowledge_fts USING fts5(
                    entry_id UNINDEXED, question, answer, scope, tokenize='unicode61'
                );
                CREATE TABLE IF NOT EXISTS operators (
                    id TEXT PRIMARY KEY, login TEXT NOT NULL UNIQUE, display_name TEXT NOT NULL,
                    role TEXT NOT NULL DEFAULT 'operator', active INTEGER NOT NULL DEFAULT 1,
                    password_salt TEXT NOT NULL, password_hash TEXT NOT NULL
                );
            """)
            columns = {row["name"] for row in db.execute("PRAGMA table_info(handoffs)")}
            if "last_public_id" not in columns:
                db.execute("ALTER TABLE handoffs ADD COLUMN last_public_id INTEGER")
            login, password = os.getenv("SOFTLINE_OPERATOR_LOGIN"), os.getenv("SOFTLINE_OPERATOR_PASSWORD")
            if login and password:
                salt, digest = hash_password(password)
                operator_id = hashlib.sha256(login.encode()).hexdigest()[:32]
                display_name = os.getenv("SOFTLINE_OPERATOR_NAME", "Специалист Softline")[:80]
                db.execute("""INSERT INTO operators(id,login,display_name,role,active,password_salt,password_hash)
                    VALUES(?,?,?,'operator',1,?,?) ON CONFLICT(login) DO UPDATE SET
                    display_name=excluded.display_name,active=1,password_salt=excluded.password_salt,
                    password_hash=excluded.password_hash""", (operator_id, login, display_name, salt, digest))

    def ensure_conversation(self, conversation_id):
        now = _now()
        with self.connect() as db:
            db.execute("INSERT OR IGNORE INTO conversations(id,created_at,updated_at) VALUES(?,?,?)",
                       (conversation_id, now, now))
            return dict(db.execute("SELECT * FROM conversations WHERE id=?", (conversation_id,)).fetchone())

    def conversation(self, conversation_id):
        with self.connect() as db:
            row = db.execute("SELECT * FROM conversations WHERE id=?", (conversation_id,)).fetchone()
            return dict(row) if row else None

    def log_model_call(self, record):
        with self.connect() as db:
            db.execute("INSERT INTO llm_calls(created_at, conversation_id, request_id, channel, measurement) VALUES(?,?,?,?,?)",
                       (_now(), record.get("conversation_id"), record.get("request_id"), record.get("channel"),
                        json.dumps(record, ensure_ascii=False)))

    def purchase_state(self, conversation_id):
        with self.connect() as db:
            row = db.execute("SELECT payload FROM purchase_state WHERE conversation_id=?", (conversation_id,)).fetchone()
        return json.loads(row[0]) if row else None

    def save_purchase_state(self, conversation_id, value):
        with self.connect() as db:
            db.execute("""INSERT INTO purchase_state(conversation_id, payload)
                          SELECT id, ? FROM conversations WHERE id=? AND state='AI_ACTIVE'
                          ON CONFLICT(conversation_id) DO UPDATE SET payload=excluded.payload""",
                       (json.dumps(value, ensure_ascii=False), conversation_id))

    def append_message(self, conversation_id, role, content, blocks=None, author_id=None, client_message_id=None, *, expected=None, operator_id=None, handoff_id=None):
        now = _now()
        with self.connect() as db:
            db.execute("INSERT OR IGNORE INTO conversations(id,created_at,updated_at) VALUES(?,?,?)",
                       (conversation_id, now, now))
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT state,version,assigned_operator_id FROM conversations WHERE id=?", (conversation_id,)).fetchone()
            if ((expected is not None and (row["state"], row["version"]) != ("AI_ACTIVE", expected))
                    or (operator_id and (row["state"], row["assigned_operator_id"]) != ("OPERATOR_ACTIVE", operator_id))
                    or (role == "user" and row["state"] == "RESOLVED")):
                return None
            if handoff_id and not db.execute(
                    "SELECT 1 FROM handoffs WHERE id=? AND conversation_id=? AND status='active' AND operator_id=?",
                    (handoff_id, conversation_id, operator_id)).fetchone():
                return None
            if client_message_id:
                existing = db.execute("SELECT id FROM messages WHERE conversation_id=? AND client_message_id=?",
                                      (conversation_id, client_message_id)).fetchone()
                if existing:
                    return 0
            cur = db.execute("""INSERT INTO messages(conversation_id,author_role,author_id,content,
                public_blocks_json,created_at,client_message_id) VALUES(?,?,?,?,?,?,?)""",
                (conversation_id, role, author_id, content, _json(blocks) if blocks is not None else None,
                 now, client_message_id))
            db.execute("UPDATE conversations SET updated_at=?,version=version+1 WHERE id=?", (now, conversation_id))
            db.execute("COMMIT")
            return cur.lastrowid

    def messages(self, conversation_id, after=0, limit=-1, through=None):
        with self.connect() as db:
            return [dict(row) for row in db.execute("""SELECT id,author_role,author_id,content,
                public_blocks_json,created_at,client_message_id FROM messages
                WHERE conversation_id=? AND id>? AND (? IS NULL OR id<=?) ORDER BY id LIMIT ?""",
                (conversation_id, after, through, through, limit))]

    def event(self, conversation_id, event_type, actor_id=None, handoff_id=None, metadata=None):
        with self.connect() as db:
            db.execute("""INSERT INTO conversation_events(conversation_id,handoff_id,event_type,actor_id,metadata_json,created_at)
                VALUES(?,?,?,?,?,?)""", (conversation_id, handoff_id, event_type, actor_id, _json(metadata or {}), _now()))

    def log_search(self, conversation_id, turn_id, event_type, payload):
        with self.connect() as db:
            db.execute("INSERT INTO search_events(conversation_id,turn_id,event_type,payload_json,created_at) VALUES(?,?,?,?,?)",
                       (conversation_id, turn_id, event_type, _json(payload), _now()))

    def create_handoff(self, conversation_id, reason_code, reason_text):
        now = _now()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            conv = db.execute("SELECT state FROM conversations WHERE id=?", (conversation_id,)).fetchone()
            if not conv:
                db.execute("INSERT INTO conversations(id,created_at,updated_at) VALUES(?,?,?)",
                           (conversation_id, now, now))
            if conv and conv["state"] == "RESOLVED":
                return None, False
            active = db.execute("SELECT * FROM handoffs WHERE conversation_id=? AND status IN ('waiting','active') ORDER BY requested_at DESC, rowid DESC LIMIT 1",
                                (conversation_id,)).fetchone()
            if active:
                db.execute("COMMIT")
                return dict(active), False
            handoff_id = uuid.uuid4().hex
            db.execute("INSERT INTO handoffs(id,conversation_id,reason_code,reason_text,status,requested_at) VALUES(?,?,?,?, 'waiting',?)",
                       (handoff_id, conversation_id, reason_code[:80], reason_text[:1200], now))
            db.execute("UPDATE conversations SET state='WAITING_OPERATOR',assigned_operator_id=NULL,updated_at=?,version=version+1 WHERE id=?",
                       (now, conversation_id))
            db.execute("INSERT INTO conversation_events(conversation_id,handoff_id,event_type,metadata_json,created_at) VALUES(?,?,'handoff_requested',?,?)",
                       (conversation_id, handoff_id, _json({"reason_code": reason_code}), now))
            db.execute("INSERT INTO messages(conversation_id,author_role,content,created_at) VALUES(?,'system',?,?)", (conversation_id, "Ожидаем подключения специалиста.", now))
            row = db.execute("SELECT * FROM handoffs WHERE id=?", (handoff_id,)).fetchone()
            db.execute("COMMIT")
            return dict(row), True

    def handoff(self, handoff_id):
        with self.connect() as db:
            row = db.execute("SELECT * FROM handoffs WHERE id=?", (handoff_id,)).fetchone()
            return dict(row) if row else None

    def current_handoff(self, conversation_id):
        with self.connect() as db:
            row = db.execute("SELECT * FROM handoffs WHERE conversation_id=? ORDER BY requested_at DESC, rowid DESC LIMIT 1",
                             (conversation_id,)).fetchone()
            return dict(row) if row else None

    def queue(self, operator_id, status=None, query=None, limit=80):
        clauses, params = [], []
        if status == "waiting":
            clauses.append("h.status='waiting'")
        elif status == "mine":
            clauses.append("h.operator_id=? AND h.status='active'"); params.append(operator_id)
        elif status == "resolved":
            clauses.append("h.status IN ('resolved','returned') AND h.operator_id=?"); params.append(operator_id)
        elif status == "search":
            clauses.append("(h.status='waiting' OR (h.operator_id=? AND h.status IN ('active','resolved','returned')))")
            params.append(operator_id)
        else:
            clauses.append("(h.status='waiting' OR (h.operator_id=? AND h.status='active'))"); params.append(operator_id)
        visible_message = "m.conversation_id=c.id AND (h.last_public_id IS NULL OR m.id<=h.last_public_id)"
        term = _fold_search((query or "").strip()[:100])
        if term:
            clauses.append(f"""(instr(fold_search(h.reason_text), ?) > 0
                OR instr(h.id, ?) > 0
                OR EXISTS (SELECT 1 FROM messages m WHERE {visible_message}
                    AND instr(fold_search(m.content), ?) > 0))""")
            params.extend([term, term.removeprefix("#") or term, term])
        sql = f"""SELECT h.*,c.state,coalesce(h.closed_at,c.updated_at) AS updated_at,c.assigned_operator_id,
            (SELECT content FROM messages m WHERE m.conversation_id=c.id AND m.author_role='user'
             AND m.created_at<=h.requested_at ORDER BY m.id DESC LIMIT 1) AS title,
            (SELECT content FROM messages m WHERE {visible_message} ORDER BY m.id DESC LIMIT 1) AS last_message,
            (SELECT author_role FROM messages m WHERE {visible_message} ORDER BY m.id DESC LIMIT 1) AS last_role
            FROM handoffs h JOIN conversations c ON c.id=h.conversation_id WHERE """ + " AND ".join(clauses) + " ORDER BY CASE h.status WHEN 'waiting' THEN 0 ELSE 1 END,h.requested_at DESC LIMIT ?"
        params.append(max(1, min(limit, 150)))
        with self.connect() as db:
            db.create_function("fold_search", 1, _fold_search, deterministic=True)
            return [dict(row) for row in db.execute(sql, params)]

    def accept(self, handoff_id, operator_id):
        now = _now()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM handoffs WHERE id=?", (handoff_id,)).fetchone()
            if not row or row["status"] != "waiting":
                db.execute("ROLLBACK")
                return None
            changed = db.execute("UPDATE handoffs SET status='active',operator_id=?,accepted_at=? WHERE id=? AND status='waiting'",
                                 (operator_id, now, handoff_id)).rowcount
            if changed != 1:
                db.execute("ROLLBACK")
                return None
            db.execute("UPDATE conversations SET state='OPERATOR_ACTIVE',assigned_operator_id=?,updated_at=?,version=version+1 WHERE id=?",
                       (operator_id, now, row["conversation_id"]))
            db.execute("INSERT INTO conversation_events(conversation_id,handoff_id,event_type,actor_id,created_at) VALUES(?,?,'handoff_accepted',?,?)",
                       (row["conversation_id"], handoff_id, operator_id, now))
            db.execute("INSERT INTO messages(conversation_id,author_role,content,created_at) VALUES(?,'system',?,?)", (row["conversation_id"], "Специалист подключился.", now))
            db.execute("COMMIT")
            return dict(db.execute("SELECT * FROM handoffs WHERE id=?", (handoff_id,)).fetchone())

    def cancel_handoff(self, handoff_id, conversation_id):
        now = _now()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM handoffs WHERE id=? AND conversation_id=?", (handoff_id, conversation_id)).fetchone()
            if not row or row["status"] != "waiting":
                db.execute("ROLLBACK"); return None
            db.execute("UPDATE handoffs SET status='cancelled',closed_at=? WHERE id=?", (now, handoff_id))
            db.execute("UPDATE conversations SET state='AI_ACTIVE',updated_at=?,version=version+1 WHERE id=?",
                       (now, conversation_id))
            db.execute("INSERT INTO conversation_events(conversation_id,handoff_id,event_type,metadata_json,created_at) VALUES(?,?,'handoff_cancelled','{}',?)",
                       (conversation_id, handoff_id, now))
            db.execute("INSERT INTO messages(conversation_id,author_role,content,created_at) VALUES(?,'system','Ожидание отменено.',?)",
                       (conversation_id, now))
            db.execute("COMMIT")
            return dict(db.execute("SELECT * FROM handoffs WHERE id=?", (handoff_id,)).fetchone())

    def transition_handoff(self, handoff_id, operator_id, status):
        now = _now()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM handoffs WHERE id=?", (handoff_id,)).fetchone()
            if not row or row["status"] != "active" or row["operator_id"] != operator_id:
                db.execute("ROLLBACK"); return None
            db.execute("UPDATE handoffs SET status=?,closed_at=? WHERE id=?", (status, now, handoff_id))
            state = "AI_ACTIVE" if status == "returned" else "RESOLVED"
            db.execute("UPDATE conversations SET state=?,assigned_operator_id=NULL,resolved_at=?,updated_at=?,version=version+1 WHERE id=?",
                       (state, now if status == "resolved" else None, now, row["conversation_id"]))
            event = "returned_to_ai" if status == "returned" else "resolved"
            db.execute("INSERT INTO conversation_events(conversation_id,handoff_id,event_type,actor_id,created_at) VALUES(?,?,?,?,?)",
                       (row["conversation_id"], handoff_id, event, operator_id, now))
            text = "Управление возвращено ИИ." if status == "returned" else "Обращение завершено."
            closing = db.execute("INSERT INTO messages(conversation_id,author_role,content,created_at) VALUES(?,'system',?,?)",
                                 (row["conversation_id"], text, now))
            db.execute("UPDATE handoffs SET last_public_id=? WHERE id=?", (closing.lastrowid, handoff_id))
            db.execute("INSERT OR IGNORE INTO knowledge_suggestions(handoff_id,status) VALUES(?,'pending')",
                       (handoff_id,))
            db.execute("COMMIT")
            return dict(db.execute("SELECT * FROM handoffs WHERE id=?", (handoff_id,)).fetchone())

    def record_operator(self, login, password):
        with self.connect() as db:
            row = db.execute("SELECT * FROM operators WHERE login=? AND active=1", (login,)).fetchone()
        if not row:
            # Perform equivalent work to make unknown users less distinguishable by timing.
            hash_password(password, b"softline-login-dummy-salt")
            return None
        digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(row["password_salt"]), 310_000).hex()
        return dict(row) if hmac.compare_digest(digest, row["password_hash"]) else None

    def operator(self, operator_id):
        with self.connect() as db:
            row = db.execute("SELECT id,login,display_name,role,active FROM operators WHERE id=? AND active=1", (operator_id,)).fetchone()
            return dict(row) if row else None

    def add_copilot_message(self, handoff_id, operator_id, role, content, citations=None):
        now = _now()
        with self.connect() as db:
            db.execute("INSERT OR IGNORE INTO copilot_threads(id,handoff_id,operator_id,created_at) VALUES(?,?,?,?)",
                       (f"{handoff_id}:{operator_id}", handoff_id, operator_id, now))
            thread_id = f"{handoff_id}:{operator_id}"
            cur = db.execute("INSERT INTO copilot_messages(thread_id,author_role,content,citations_json,created_at) VALUES(?,?,?,?,?)",
                             (thread_id, role, content[:12000], _json(citations or []), now))
            return cur.lastrowid

    def copilot_messages(self, handoff_id, operator_id):
        with self.connect() as db:
            thread_id = f"{handoff_id}:{operator_id}"
            return [dict(row) for row in db.execute("SELECT * FROM copilot_messages WHERE thread_id=? ORDER BY id", (thread_id,))]

    def save_handoff_summary(self, handoff_id, summary):
        with self.connect() as db:
            db.execute("INSERT INTO handoff_summaries(handoff_id,summary_json,created_at) VALUES(?,?,?) ON CONFLICT(handoff_id) DO UPDATE SET summary_json=excluded.summary_json,created_at=excluded.created_at",
                       (handoff_id, _json(summary), _now()))

    def handoff_summary(self, handoff_id):
        with self.connect() as db:
            row = db.execute("SELECT summary_json,created_at FROM handoff_summaries WHERE handoff_id=?", (handoff_id,)).fetchone()
            return {**json.loads(row["summary_json"]), "created_at": row["created_at"]} if row else None

    def knowledge_suggestion(self, hid):
        with self.connect() as db:
            row = db.execute("SELECT * FROM knowledge_suggestions WHERE handoff_id=?", (hid,)).fetchone()
            return {"status": row["status"], "draft": json.loads(row["payload"] or "null"),
                    "entry_id": row["entry_id"]} if row else None

    def request_knowledge_suggestion(self, hid, *, retry=False):
        with self.connect() as db:
            db.execute("""INSERT INTO knowledge_suggestions(handoff_id,status) VALUES(?,'pending')
                       ON CONFLICT(handoff_id) DO UPDATE SET status='pending',payload=NULL
                       WHERE ? AND knowledge_suggestions.status IN ('error','empty','dismissed')""", (hid, retry))

    def finish_knowledge_suggestion(self, hid, status, draft=None):
        with self.connect() as db:
            return bool(db.execute("""UPDATE knowledge_suggestions SET status=?,payload=?
                WHERE handoff_id=? AND status='pending'""", (status, _json(draft) if draft else None, hid)).rowcount)

    def dismiss_knowledge_suggestion(self, hid):
        with self.connect() as db:
            return bool(db.execute("""UPDATE knowledge_suggestions SET status='dismissed',payload=NULL
                WHERE handoff_id=? AND status='ready'""", (hid,)).rowcount)

    def save_knowledge(self, question, answer, scope, product_refs, source_refs, author_id, handoff_id,
                       review_at=None, *, db=None):
        if db is None:
            with self.connect() as connection:
                connection.execute("BEGIN IMMEDIATE")
                kid = self.save_knowledge(question, answer, scope, product_refs, source_refs, author_id,
                                          handoff_id, review_at, db=connection)
                connection.execute("COMMIT")
                return kid
        knowledge_id, now = uuid.uuid4().hex, _now()
        db.execute("""INSERT INTO knowledge_entries(id,question,answer,scope,product_refs_json,source_refs_json,author_id,source_handoff_id,status,created_at,updated_at,review_at)
            VALUES(?,?,?,?,?,?,?,?,'active',?,?,?)""", (knowledge_id, question, answer, scope, _json(product_refs),
            _json(source_refs), author_id, handoff_id, now, now, review_at))
        db.execute("INSERT INTO knowledge_fts(entry_id,question,answer,scope) VALUES(?,?,?,?)",
                   (knowledge_id, question, answer, scope))
        return knowledge_id

    def publish_knowledge_suggestion(self, hid, author_id, question, answer, scope, review_at):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            state = db.execute("""SELECT s.* FROM knowledge_suggestions s JOIN handoffs h ON h.id=s.handoff_id
                WHERE h.id=? AND h.operator_id=? AND h.status IN ('resolved','returned')""", (hid, author_id)).fetchone()
            if state and state["entry_id"]:
                return {"id": state["entry_id"]}
            if not state or state["status"] != "ready":
                return None
            draft = json.loads(state["payload"])
            products, sources = draft["product_refs"], draft["source_refs"]
            terms = _knowledge_terms(question)
            platforms = _knowledge_platforms(scope)
            for row in db.execute("SELECT id,question,scope,author_id,product_refs_json FROM knowledge_entries WHERE status='active'"):
                if set(json.loads(row["product_refs_json"])) != set(products):
                    continue
                other_platforms = _knowledge_platforms(row["scope"])
                if platforms and other_platforms and platforms.isdisjoint(other_platforms):
                    continue
                other = _knowledge_terms(row["question"])
                similar = len(terms & other) >= 3 and len(terms & other) / len(terms | other) >= .75
                if _fold_search(row["question"]) == _fold_search(question) or similar:
                    return {"duplicate": True, "existing_id": row["id"], "can_edit": row["author_id"] == author_id}
            kid = self.save_knowledge(question, answer, scope, products, sources, author_id, hid, review_at, db=db)
            db.execute("UPDATE knowledge_suggestions SET status='published',entry_id=?,payload=NULL WHERE handoff_id=?",
                       (kid, hid))
            db.execute("COMMIT")
            return {"id": kid}

    def search_knowledge(self, query, limit=4, product_lookup=None):
        terms = _knowledge_terms(query)
        if not terms:
            return []
        expression = " OR ".join('"' + term.replace('"', '') + '"*' for term in sorted(terms))
        try:
            with self.connect() as db:
                rows = db.execute("SELECT k.* FROM knowledge_fts f JOIN knowledge_entries k ON k.id=f.entry_id WHERE knowledge_fts MATCH ? AND k.status='active' AND (k.review_at IS NULL OR k.review_at>unixepoch()) ORDER BY bm25(knowledge_fts),k.created_at DESC LIMIT ?",
                                  (expression, 40)).fetchall()
        except sqlite3.OperationalError:
            return []
        result = []
        tokens = set(re.findall(r"[^\W_]+", query.casefold().replace("ё", "е")))
        normalized_query = _fold_search(query)
        requested_platforms = _knowledge_platforms(query)
        for row in rows:
            item = dict(row)
            item.update(product_refs=json.loads(item.pop("product_refs_json")), source_refs=json.loads(item.pop("source_refs_json")))
            aliases = []
            for ref in item["product_refs"]:
                aliases.append(ref)
                offer = product_lookup(ref) if product_lookup else None
                if offer:
                    aliases.extend(offer.get(key) for key in ("sku", "name") if offer.get(key))
            scoped_platforms = _knowledge_platforms(item["scope"])
            if requested_platforms and scoped_platforms and not requested_platforms <= scoped_platforms:
                continue
            if aliases and not any(re.search(r"(?<!\w)" + re.escape(_fold_search(alias)) + r"(?!\w)", normalized_query)
                                   for alias in aliases):
                continue
            title = (item["question"] + " " + item["scope"]).casefold().replace("ё", "е")
            words = re.findall(r"[^\W_]+", title)
            matches = sum(any(word.startswith(term) for word in words) for term in terms)
            if matches >= 2 or (len(tokens) == 1 and matches and not aliases):
                result.append(item)
        return result[:limit]

    def knowledge_entry(self, kid):
        with self.connect() as db:
            row = db.execute("SELECT * FROM knowledge_entries WHERE id=?", (kid,)).fetchone()
            return dict(row) if row else None

    def update_knowledge(self, knowledge_id, author_id, question, answer, scope, products, sources, review_at, *, expected_version=None):
        now = _now()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            changed = db.execute("""UPDATE knowledge_entries SET question=?,answer=?,scope=?,product_refs_json=?,
                source_refs_json=?,review_at=?,updated_at=?,version=version+1 WHERE id=? AND author_id=? AND status='active'
                AND (? IS NULL OR version=?)""",
                (question, answer, scope, _json(products), _json(sources), review_at, now, knowledge_id, author_id,
                 expected_version, expected_version))
            if not changed.rowcount:
                return False
            db.execute("DELETE FROM knowledge_fts WHERE entry_id=?", (knowledge_id,))
            db.execute("INSERT INTO knowledge_fts VALUES(?,?,?,?)", (knowledge_id, question, answer, scope))
            db.execute("COMMIT")
            return True

    def set_knowledge_status(self, knowledge_id, status, author_id=None):
        now = _now()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM knowledge_entries WHERE id=?", (knowledge_id,)).fetchone()
            if not row or (author_id and row["author_id"] != author_id):
                db.execute("ROLLBACK"); return None
            db.execute("UPDATE knowledge_entries SET status=?,updated_at=?,version=version+1 WHERE id=?", (status, now, knowledge_id))
            db.execute("DELETE FROM knowledge_fts WHERE entry_id=?", (knowledge_id,))
            if status == "active":
                db.execute("INSERT INTO knowledge_fts(entry_id,question,answer,scope) VALUES(?,?,?,?)",
                           (knowledge_id, row["question"], row["answer"], row["scope"]))
            db.execute("COMMIT")
            return {**dict(row), "status": status, "updated_at": now}

    def list_knowledge(self, limit=100, query=""):
        with self.connect() as db:
            db.create_function("fold_search", 1, _fold_search, deterministic=True)
            term = _fold_search(query.strip()[:120])
            return [dict(row) for row in db.execute("""SELECT id,question,answer,scope,product_refs_json,source_refs_json,
                author_id,status,created_at,updated_at,review_at,version FROM knowledge_entries
                WHERE instr(fold_search(id || ' ' || question || ' ' || scope || ' ' || answer), ?) > 0
                ORDER BY updated_at DESC LIMIT ?""", (term, max(1, min(limit, 200))))]


def _knowledge_terms(text):
    stop = {"для", "можно", "нужно", "как", "что", "если", "это", "где", "наш", "мне", "при",
            "подскажите", "пожалуйста", "каким", "образом"}
    text = _fold_search(text)
    words = re.findall(r"[^\W_]+", text)
    terms = {word[:5] for word in words[:40] if len(word) > 2 and word not in stop}
    if re.search(r"\b(?:хеш\w*|checksum|sha[- ]?256)\b", text):
        terms.add("контр")
    return terms


def _knowledge_platforms(text):
    value = _fold_search(text)
    return {platform for platform, spellings in {
        "macos": r"\b(?:macos|mac|os x|макос)\b",
        "windows": r"\b(?:windows|виндовс)\b",
        "linux": r"\b(?:linux|линукс)\b",
        "android": r"\b(?:android|андроид)\b",
        "ios": r"\b(?:ios|iphone|айфон)\b",
    }.items() if re.search(spellings, value)}


EMAIL = re.compile(r"\b[\w.+-]+@[\w.-]+\.[A-Za-zА-Яа-я]{2,}\b")
PHONE = re.compile(r"(?<!\w)(?:\+?7|8)[\s(.-]*\d{3}[\s).-]*\d{3}[\s.-]*\d{2}[\s.-]*\d{2}(?!\w)")
RESTRICTED = re.compile(r"(?i)(?:\b(?:инн|кпп|огрн|бик|заказ|счёт|счет)\s*(?:[:=#№]|номер)?\s*[A-ZА-Я0-9-]*\d{5,}\b|\d[\d ,.]*(?:₽|руб(?:ль|лей|ля|\.))|скидк\w*\s+\d+\s*%|\b[A-Z0-9]{5}(?:-[A-Z0-9]{5}){3,}\b)")
SECRET = re.compile(r"\b(?:пароль|password|ключ активации|activation key)\s*[:=]?\s*[A-Z0-9-]{8,}\b", re.I)


def contains_sensitive_data(text: str):
    return bool(EMAIL.search(text) or PHONE.search(text) or SECRET.search(text) or RESTRICTED.search(text))


# Common identifiers are blocked at publication, including after a manual edit.
KNOWLEDGE_PRIVATE = re.compile(
    r"(?i)(?:\b(?:телефон|паспорт|снилс|заказ|заявк[аи]|инн|кпп|огрн|бик|реквизит\w*)"
    r"\s*(?:[:=#№]|номер)?\s*[\w-]*\d{3,}\b|\b(?:пароль|лицензионный ключ|ключ активации)"
    r"\s*[:=]\s*\S+|\b(?:клиент|контакт|ответственн\w*|фио)\s*:\s*"
    r"[А-ЯЁ][а-яё]+\s+[А-ЯЁ][а-яё]+|\b(?:доставим|поставим|привезем|привезём)\s+"
    r"(?:через|до|к|в течение)\s+|\b(?:цена|стоимость|скидка)\s*[:=]\s*\d)", re.I
)
PERSONAL_NAME = re.compile(r"\b[А-ЯЁ][а-яё]{2,30}\s+[А-ЯЁ][а-яё]{2,30}\s+[А-ЯЁ][а-яё]{2,24}(?:ович|евич|овна|евна|ична)\b")
REDACTED = re.compile(r"\[(?:[^\]]*скрыт[^\]]*|данные удалены)\]", re.I)


def redact_knowledge_text(text):
    for pattern in (EMAIL, PHONE, SECRET, RESTRICTED, KNOWLEDGE_PRIVATE, PERSONAL_NAME):
        text = pattern.sub("[данные удалены]", text)
    return text


def validate_knowledge_text(*values):
    for value in values:
        if not value.strip():
            raise ValueError("Укажите вопрос, ответ и область применимости.")
        if contains_sensitive_data(value) or KNOWLEDGE_PRIVATE.search(value) or PERSONAL_NAME.search(value) or REDACTED.search(value):
            raise ValueError("Удалите из записи личные данные, идентификаторы и индивидуальные условия.")
