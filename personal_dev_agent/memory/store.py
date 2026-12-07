"""Owner-scoped SQLite memory store with FTS5 and optional Ollama embeddings."""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re
import sqlite3

from personal_dev_agent.memory.embeddings import OllamaEmbedder, cosine_similarity
from personal_dev_agent.state.redaction import SecretRedactor

_FTS_TOKEN = re.compile(r"[A-Za-z0-9_]+")
_REF_RE = re.compile(r"^(fact|preference|episode):([0-9]{1,10})$", re.IGNORECASE)


class MemoryError(ValueError):
    """Memory storage or validation failure."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _stamp(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat(timespec="microseconds")


def _safe_fts_query(query: str) -> str:
    tokens = _FTS_TOKEN.findall(query or "")[:16]
    if not tokens:
        return ""
    return " OR ".join(f'"{token}"*' for token in tokens)


class MemoryStore:
    """Persistent long-term memory (facts, preferences, episodes) with FTS5 + vectors."""

    def __init__(
        self,
        path: Path,
        *,
        workspace: Path,
        owner_id: str = "local-owner",
        redactor: SecretRedactor | None = None,
        embedder: OllamaEmbedder | None = None,
        data_dir: Path | None = None,
    ):
        if not isinstance(owner_id, str) or not owner_id or len(owner_id) > 128:
            raise MemoryError("Invalid memory owner")
        try:
            root = Path(workspace).resolve(strict=True)
            if not root.is_dir():
                raise ValueError
            if data_dir is not None:
                storage_root = Path(data_dir).resolve()
                if storage_root.is_file():
                    raise ValueError
            else:
                storage_root = root
            target = Path(path)
            if not target.is_absolute():
                target = (storage_root / target).resolve()
            else:
                target = target.resolve()
            if not target.is_relative_to(storage_root) or target.is_dir():
                raise ValueError
        except (OSError, ValueError, RuntimeError):
            raise MemoryError("Memory database path must resolve to a file within the workspace") from None
        self.path = target
        self.workspace = root
        self.owner_id = owner_id
        self.redactor = SecretRedactor() if redactor is None else redactor
        self.embedder = embedder
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self._connection() as db:
                version = db.execute("PRAGMA user_version").fetchone()[0]
                if version == 0:
                    if db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchone():
                        raise MemoryError("Memory database has an unsupported schema")
                    self._migrate_v0_to_v1(db)
                    version = 1
                if version == 1:
                    self._migrate_v1_to_v2(db)
                    version = 2
                if version != 2:
                    raise MemoryError("Unsupported memory schema version")
        except MemoryError:
            raise
        except OSError:
            raise MemoryError("Memory storage is unavailable") from None

    @staticmethod
    def _migrate_v0_to_v1(db: sqlite3.Connection) -> None:
        db.execute(
            "CREATE TABLE facts("
            "id INTEGER PRIMARY KEY AUTOINCREMENT,"
            "owner_id TEXT NOT NULL,"
            "key TEXT,"
            "content TEXT NOT NULL,"
            "source TEXT NOT NULL DEFAULT 'user',"
            "created_at TEXT NOT NULL,"
            "updated_at TEXT NOT NULL)"
        )
        db.execute(
            "CREATE TABLE preferences("
            "id INTEGER PRIMARY KEY AUTOINCREMENT,"
            "owner_id TEXT NOT NULL,"
            "key TEXT NOT NULL,"
            "value TEXT NOT NULL,"
            "created_at TEXT NOT NULL,"
            "updated_at TEXT NOT NULL,"
            "UNIQUE(owner_id, key))"
        )
        db.execute(
            "CREATE TABLE episodes("
            "id INTEGER PRIMARY KEY AUTOINCREMENT,"
            "owner_id TEXT NOT NULL,"
            "conversation_id TEXT NOT NULL,"
            "title TEXT NOT NULL,"
            "summary TEXT NOT NULL,"
            "message_count INTEGER NOT NULL,"
            "created_at TEXT NOT NULL,"
            "updated_at TEXT NOT NULL,"
            "UNIQUE(owner_id, conversation_id))"
        )
        db.execute("PRAGMA user_version=1")

    @staticmethod
    def _migrate_v1_to_v2(db: sqlite3.Connection) -> None:
        db.execute(
            "CREATE VIRTUAL TABLE memory_fts USING fts5("
            "kind UNINDEXED, item_id UNINDEXED, owner_id UNINDEXED, body, tokenize='unicode61')"
        )
        db.execute(
            "CREATE TABLE memory_embeddings("
            "kind TEXT NOT NULL,"
            "item_id INTEGER NOT NULL,"
            "owner_id TEXT NOT NULL,"
            "model TEXT NOT NULL,"
            "vector_json TEXT NOT NULL,"
            "updated_at TEXT NOT NULL,"
            "PRIMARY KEY(kind, item_id, owner_id))"
        )
        for row in db.execute("SELECT id, owner_id, key, content FROM facts").fetchall():
            body = f"{row['key']} {row['content']}".strip() if row["key"] else row["content"]
            db.execute(
                "INSERT INTO memory_fts(kind, item_id, owner_id, body) VALUES('fact',?,?,?)",
                (row["id"], row["owner_id"], body),
            )
        for row in db.execute("SELECT id, owner_id, key, value FROM preferences").fetchall():
            db.execute(
                "INSERT INTO memory_fts(kind, item_id, owner_id, body) VALUES('preference',?,?,?)",
                (row["id"], row["owner_id"], f"{row['key']}: {row['value']}"),
            )
        for row in db.execute("SELECT id, owner_id, title, summary FROM episodes").fetchall():
            db.execute(
                "INSERT INTO memory_fts(kind, item_id, owner_id, body) VALUES('episode',?,?,?)",
                (row["id"], row["owner_id"], f"{row['title']}: {row['summary']}"),
            )
        db.execute("PRAGMA user_version=2")

    @contextmanager
    def _connection(self, *, write: bool = True):
        db = None
        try:
            db = sqlite3.connect(self.path, timeout=5)
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA secure_delete=ON")
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db
            db.commit()
        except sqlite3.Error:
            if db is not None:
                db.rollback()
            raise MemoryError("Memory storage operation failed") from None
        finally:
            if db is not None:
                db.close()

    def _upsert_index(self, db: sqlite3.Connection, kind: str, item_id: int, body: str, now: str) -> None:
        db.execute(
            "DELETE FROM memory_fts WHERE kind=? AND item_id=? AND owner_id=?",
            (kind, item_id, self.owner_id),
        )
        db.execute(
            "INSERT INTO memory_fts(kind, item_id, owner_id, body) VALUES(?,?,?,?)",
            (kind, item_id, self.owner_id, body),
        )
        if self.embedder is not None:
            vector = self.embedder.embed(body)
            if vector is not None:
                db.execute(
                    "INSERT INTO memory_embeddings(kind, item_id, owner_id, model, vector_json, updated_at) "
                    "VALUES(?,?,?,?,?,?) "
                    "ON CONFLICT(kind, item_id, owner_id) DO UPDATE SET "
                    "model=excluded.model, vector_json=excluded.vector_json, updated_at=excluded.updated_at",
                    (kind, item_id, self.owner_id, self.embedder.model, json.dumps(vector), now),
                )

    def add_fact(self, content: str, *, key: str | None = None, source: str = "user") -> dict:
        if not isinstance(content, str) or not content.strip() or len(content) > 2000:
            raise MemoryError("Fact content must be 1-2000 characters")
        clean_content = self.redactor.clean(content.strip())
        clean_key = None if key is None else self.redactor.clean(key.strip())[:120]
        clean_source = self.redactor.clean(source.strip())[:40] or "user"
        now = _stamp(_now())
        body = f"{clean_key} {clean_content}".strip() if clean_key else clean_content
        with self._connection() as db:
            cursor = db.execute(
                "INSERT INTO facts(owner_id, key, content, source, created_at, updated_at) VALUES(?,?,?,?,?,?)",
                (self.owner_id, clean_key, clean_content, clean_source, now, now),
            )
            item_id = int(cursor.lastrowid)
            self._upsert_index(db, "fact", item_id, body, now)
            row = db.execute("SELECT * FROM facts WHERE id=?", (item_id,)).fetchone()
            return dict(row)

    def set_preference(self, key: str, value: str) -> dict:
        if not isinstance(key, str) or not key.strip() or len(key) > 120:
            raise MemoryError("Preference key must be 1-120 characters")
        if not isinstance(value, str) or not value.strip() or len(value) > 1000:
            raise MemoryError("Preference value must be 1-1000 characters")
        clean_key = self.redactor.clean(key.strip().lower())
        clean_value = self.redactor.clean(value.strip())
        now = _stamp(_now())
        body = f"{clean_key}: {clean_value}"
        with self._connection() as db:
            db.execute(
                "INSERT INTO preferences(owner_id, key, value, created_at, updated_at) VALUES(?,?,?,?,?) "
                "ON CONFLICT(owner_id, key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
                (self.owner_id, clean_key, clean_value, now, now),
            )
            row = db.execute(
                "SELECT * FROM preferences WHERE owner_id=? AND key=?",
                (self.owner_id, clean_key),
            ).fetchone()
            self._upsert_index(db, "preference", int(row["id"]), body, now)
            return dict(row)

    def upsert_episode(self, conversation_id: str, title: str, summary: str, message_count: int) -> dict:
        if not isinstance(conversation_id, str) or not conversation_id.strip():
            raise MemoryError("Invalid conversation identifier")
        if not isinstance(title, str) or not title.strip() or not isinstance(summary, str) or not summary.strip():
            raise MemoryError("Episode title and summary must be non-empty")
        if type(message_count) is not int or message_count < 0:
            raise MemoryError("Invalid message count")
        clean_title = self.redactor.clean(title.strip())[:200]
        clean_summary = self.redactor.clean(summary.strip())[:2000]
        now = _stamp(_now())
        body = f"{clean_title}: {clean_summary}"
        with self._connection() as db:
            db.execute(
                "INSERT INTO episodes(owner_id, conversation_id, title, summary, message_count, created_at, updated_at) "
                "VALUES(?,?,?,?,?,?,?) "
                "ON CONFLICT(owner_id, conversation_id) DO UPDATE SET "
                "title=excluded.title, summary=excluded.summary, "
                "message_count=excluded.message_count, updated_at=excluded.updated_at",
                (self.owner_id, conversation_id.strip(), clean_title, clean_summary, message_count, now, now),
            )
            row = db.execute(
                "SELECT * FROM episodes WHERE owner_id=? AND conversation_id=?",
                (self.owner_id, conversation_id.strip()),
            ).fetchone()
            self._upsert_index(db, "episode", int(row["id"]), body, now)
            return dict(row)

    def list_facts(self, limit: int = 50) -> list[dict]:
        with self._connection(write=False) as db:
            rows = db.execute(
                "SELECT * FROM facts WHERE owner_id=? ORDER BY updated_at DESC, id DESC LIMIT ?",
                (self.owner_id, limit),
            ).fetchall()
        return [dict(row) for row in rows]

    def list_preferences(self, limit: int = 50) -> list[dict]:
        with self._connection(write=False) as db:
            rows = db.execute(
                "SELECT * FROM preferences WHERE owner_id=? ORDER BY key ASC LIMIT ?",
                (self.owner_id, limit),
            ).fetchall()
        return [dict(row) for row in rows]

    def list_episodes(self, limit: int = 50) -> list[dict]:
        with self._connection(write=False) as db:
            rows = db.execute(
                "SELECT * FROM episodes WHERE owner_id=? ORDER BY updated_at DESC, id DESC LIMIT ?",
                (self.owner_id, limit),
            ).fetchall()
        return [dict(row) for row in rows]

    def profile(self) -> dict:
        return {
            "facts": self.list_facts(),
            "preferences": self.list_preferences(),
            "episodes": self.list_episodes(),
        }

    def delete_item(self, kind: str, item_id: int) -> bool:
        table_map = {"fact": "facts", "preference": "preferences", "episode": "episodes"}
        if kind not in table_map or type(item_id) is not int or item_id < 1:
            raise MemoryError("Invalid memory item reference")
        table = table_map[kind]
        with self._connection() as db:
            cursor = db.execute(f"DELETE FROM {table} WHERE id=? AND owner_id=?", (item_id, self.owner_id))
            if cursor.rowcount != 1:
                return False
            db.execute("DELETE FROM memory_fts WHERE kind=? AND item_id=? AND owner_id=?", (kind, item_id, self.owner_id))
            db.execute("DELETE FROM memory_embeddings WHERE kind=? AND item_id=? AND owner_id=?", (kind, item_id, self.owner_id))
            return True

    def forget(self, query: str) -> dict:
        if not isinstance(query, str) or not query.strip():
            raise MemoryError("Forget query must be non-empty")
        cleaned = query.strip()
        ref = _REF_RE.fullmatch(cleaned)
        if ref:
            kind = ref.group(1).lower()
            item_id = int(ref.group(2))
            deleted = self.delete_item(kind, item_id)
            return {
                "deleted": 1 if deleted else 0,
                "items": [{"kind": kind, "id": item_id}] if deleted else [],
            }
        needle = cleaned.lower()
        removed: list[dict] = []
        with self._connection() as db:
            pref_exact = db.execute(
                "SELECT id, key FROM preferences WHERE owner_id=? AND lower(key)=?",
                (self.owner_id, needle),
            ).fetchall()
            for row in pref_exact:
                removed.append({"kind": "preference", "id": int(row["id"])})
            if not removed:
                for row in db.execute(
                    "SELECT id, key, content FROM facts WHERE owner_id=?",
                    (self.owner_id,),
                ).fetchall():
                    hay = f"{row['key'] or ''} {row['content']}".lower()
                    if needle in hay:
                        removed.append({"kind": "fact", "id": int(row["id"])})
                for row in db.execute(
                    "SELECT id, key, value FROM preferences WHERE owner_id=?",
                    (self.owner_id,),
                ).fetchall():
                    hay = f"{row['key']} {row['value']}".lower()
                    if needle in hay:
                        removed.append({"kind": "preference", "id": int(row["id"])})
                for row in db.execute(
                    "SELECT id, title, summary FROM episodes WHERE owner_id=?",
                    (self.owner_id,),
                ).fetchall():
                    hay = f"{row['title']} {row['summary']}".lower()
                    if needle in hay:
                        removed.append({"kind": "episode", "id": int(row["id"])})
            table_map = {"fact": "facts", "preference": "preferences", "episode": "episodes"}
            for item in removed:
                table = table_map[item["kind"]]
                db.execute(f"DELETE FROM {table} WHERE id=? AND owner_id=?", (item["id"], self.owner_id))
                db.execute(
                    "DELETE FROM memory_fts WHERE kind=? AND item_id=? AND owner_id=?",
                    (item["kind"], item["id"], self.owner_id),
                )
                db.execute(
                    "DELETE FROM memory_embeddings WHERE kind=? AND item_id=? AND owner_id=?",
                    (item["kind"], item["id"], self.owner_id),
                )
        return {"deleted": len(removed), "items": removed}

    def purge_expired(self, *, days: int = 30, now: datetime | None = None) -> int:
        if type(days) is not int or not 1 <= days <= 365:
            raise MemoryError("Invalid memory retention period")
        cutoff = _stamp((_now() if now is None else now) - timedelta(days=days))
        with self._connection() as db:
            rows = db.execute(
                "SELECT id FROM episodes WHERE owner_id=? AND updated_at<?",
                (self.owner_id, cutoff),
            ).fetchall()
            for row in rows:
                item_id = int(row["id"])
                db.execute("DELETE FROM episodes WHERE id=? AND owner_id=?", (item_id, self.owner_id))
                db.execute("DELETE FROM memory_fts WHERE kind='episode' AND item_id=? AND owner_id=?", (item_id, self.owner_id))
                db.execute("DELETE FROM memory_embeddings WHERE kind='episode' AND item_id=? AND owner_id=?", (item_id, self.owner_id))
            return len(rows)

    def _hydrate(self, db: sqlite3.Connection, kind: str, item_id: int) -> dict | None:
        if kind == "fact":
            row = db.execute("SELECT * FROM facts WHERE id=? AND owner_id=?", (item_id, self.owner_id)).fetchone()
            if row is None:
                return None
            text = f"{row['key']}: {row['content']}" if row["key"] else row["content"]
            return {"kind": "fact", "id": int(row["id"]), "text": text, "updated_at": row["updated_at"], "record": dict(row)}
        if kind == "preference":
            row = db.execute("SELECT * FROM preferences WHERE id=? AND owner_id=?", (item_id, self.owner_id)).fetchone()
            if row is None:
                return None
            return {"kind": "preference", "id": int(row["id"]), "text": f"{row['key']}: {row['value']}", "updated_at": row["updated_at"], "record": dict(row)}
        if kind == "episode":
            row = db.execute("SELECT * FROM episodes WHERE id=? AND owner_id=?", (item_id, self.owner_id)).fetchone()
            if row is None:
                return None
            return {"kind": "episode", "id": int(row["id"]), "text": f"{row['title']}: {row['summary']}", "updated_at": row["updated_at"], "record": dict(row)}
        return None

    def search_fts(self, query: str, *, limit: int = 8) -> list[dict]:
        fts_expr = _safe_fts_query(query)
        if not fts_expr or limit < 1:
            return []
        results: list[dict] = []
        with self._connection(write=False) as db:
            rows = db.execute(
                "SELECT kind, item_id, bm25(memory_fts) AS rank "
                "FROM memory_fts WHERE owner_id=? AND memory_fts MATCH ? "
                "ORDER BY rank ASC LIMIT ?",
                (self.owner_id, fts_expr, limit),
            ).fetchall()
            for index, row in enumerate(rows):
                item = self._hydrate(db, row["kind"], int(row["item_id"]))
                if item is None:
                    continue
                # bm25() is negative for better matches; map monotonically to (0, 1].
                rank_val = float(row["rank"])
                score = round(1.0 / (1.0 + max(0.0, 1.0 + rank_val)) if rank_val < 0 else 1.0 / (index + 2.0), 4)
                results.append({**item, "score": score, "source": "fts5"})
        return results

    def search_embeddings(self, query: str, *, limit: int = 8, min_score: float = 0.15) -> list[dict]:
        if self.embedder is None or not isinstance(query, str) or not query.strip() or limit < 1:
            return []
        cleaned_query = self.redactor.clean(query.strip())
        query_vec = self.embedder.embed(cleaned_query)
        if query_vec is None:
            return []
        scored: list[tuple[float, str, int]] = []
        with self._connection(write=False) as db:
            rows = db.execute(
                "SELECT kind, item_id, vector_json FROM memory_embeddings WHERE owner_id=? AND model=?",
                (self.owner_id, self.embedder.model),
            ).fetchall()
            for row in rows:
                try:
                    vec = json.loads(row["vector_json"])
                except ValueError:
                    continue
                sim = cosine_similarity(query_vec, vec)
                if sim >= min_score:
                    scored.append((sim, row["kind"], int(row["item_id"])))
            scored.sort(key=lambda entry: entry[0], reverse=True)
            results: list[dict] = []
            for sim, kind, item_id in scored[:limit]:
                item = self._hydrate(db, kind, item_id)
                if item is not None:
                    results.append({**item, "score": round(sim, 4), "source": "embedding"})
        return results

    def search(self, query: str, *, limit: int = 8) -> list[dict]:
        if not isinstance(query, str) or not query.strip() or limit < 1:
            return []
        fts_hits = self.search_fts(query, limit=limit)
        emb_hits = self.search_embeddings(query, limit=limit)
        fused: dict[tuple[str, int], dict] = {}
        for hit in fts_hits:
            key = (hit["kind"], hit["id"])
            fused[key] = {**hit}
        for hit in emb_hits:
            key = (hit["kind"], hit["id"])
            if key in fused:
                fused[key]["score"] = round(fused[key]["score"] + hit["score"], 4)
                fused[key]["source"] = "fts5+embedding"
            else:
                fused[key] = {**hit}
        ranked = sorted(fused.values(), key=lambda item: item["score"], reverse=True)
        return ranked[:limit]

    def reindex_embeddings(self) -> int:
        if self.embedder is None:
            return 0
        updated = 0
        now = _stamp(_now())
        with self._connection() as db:
            existing = {
                (row["kind"], int(row["item_id"]))
                for row in db.execute(
                    "SELECT kind, item_id FROM memory_embeddings WHERE owner_id=? AND model=?",
                    (self.owner_id, self.embedder.model),
                ).fetchall()
            }
            candidates: list[tuple[str, int, str]] = []
            for row in db.execute("SELECT id, key, content FROM facts WHERE owner_id=?", (self.owner_id,)).fetchall():
                key = ("fact", int(row["id"]))
                if key not in existing:
                    body = f"{row['key']} {row['content']}".strip() if row["key"] else row["content"]
                    candidates.append((*key, body))
            for row in db.execute("SELECT id, key, value FROM preferences WHERE owner_id=?", (self.owner_id,)).fetchall():
                key = ("preference", int(row["id"]))
                if key not in existing:
                    candidates.append((*key, f"{row['key']}: {row['value']}"))
            for row in db.execute("SELECT id, title, summary FROM episodes WHERE owner_id=?", (self.owner_id,)).fetchall():
                key = ("episode", int(row["id"]))
                if key not in existing:
                    candidates.append((*key, f"{row['title']}: {row['summary']}"))
            for kind, item_id, body in candidates:
                vector = self.embedder.embed(body)
                if vector is None:
                    break
                db.execute(
                    "INSERT INTO memory_embeddings(kind, item_id, owner_id, model, vector_json, updated_at) "
                    "VALUES(?,?,?,?,?,?) "
                    "ON CONFLICT(kind, item_id, owner_id) DO UPDATE SET "
                    "model=excluded.model, vector_json=excluded.vector_json, updated_at=excluded.updated_at",
                    (kind, item_id, self.owner_id, self.embedder.model, json.dumps(vector), now),
                )
                updated += 1
        return updated
