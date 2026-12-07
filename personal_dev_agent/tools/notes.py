"""SQLite-backed local notes and todo tools with secret redaction."""
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
import sqlite3

from personal_dev_agent.state.redaction import SecretRedactor
from personal_dev_agent.tools.registry import ToolContext, ToolPolicyError, ToolRegistry, ToolSpec


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class NotesTodoStore:
    """Owner-local SQLite store for notes and todo items inside the workspace."""

    def __init__(self, db_path: Path, *, workspace: Path, redactor: SecretRedactor | None = None, data_dir: Path | None = None):
        try:
            root = Path(workspace).resolve(strict=True)
            if data_dir is not None:
                storage_root = Path(data_dir).resolve()
                if storage_root.is_file():
                    raise ValueError
            else:
                storage_root = root
            resolved = Path(db_path)
            if not resolved.is_absolute():
                resolved = (storage_root / resolved).resolve()
            else:
                resolved = resolved.resolve()
            if not resolved.is_relative_to(storage_root) or resolved.is_dir():
                raise ValueError
        except (OSError, ValueError, RuntimeError):
            raise ToolPolicyError("invalid_notes_db_path") from None
        self.path = resolved
        self.redactor = SecretRedactor() if redactor is None else redactor
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connection() as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version == 0:
                if db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchone():
                    raise ToolPolicyError("unsupported_notes_schema")
                db.execute(
                    "CREATE TABLE notes("
                    "id INTEGER PRIMARY KEY AUTOINCREMENT,"
                    "title TEXT NOT NULL,"
                    "content TEXT NOT NULL,"
                    "tags TEXT NOT NULL,"
                    "created_at TEXT NOT NULL)"
                )
                db.execute(
                    "CREATE TABLE todos("
                    "id INTEGER PRIMARY KEY AUTOINCREMENT,"
                    "title TEXT NOT NULL,"
                    "due TEXT,"
                    "done INTEGER NOT NULL DEFAULT 0,"
                    "created_at TEXT NOT NULL,"
                    "completed_at TEXT)"
                )
                db.execute("PRAGMA user_version=1")
            elif version != 1:
                raise ToolPolicyError("unsupported_notes_schema")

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
            raise ToolPolicyError("notes_storage_failed") from None
        finally:
            if db is not None:
                db.close()

    def add_note(self, title: str, content: str, tags: str = "") -> dict:
        clean_title = self.redactor.clean(title.strip())
        clean_content = self.redactor.clean(content.strip())
        clean_tags = self.redactor.clean(tags.strip())
        now = _now_iso()
        with self._connection() as db:
            cursor = db.execute(
                "INSERT INTO notes(title, content, tags, created_at) VALUES(?,?,?,?)",
                (clean_title, clean_content, clean_tags, now),
            )
            note_id = cursor.lastrowid
        return {"id": note_id, "title": clean_title, "content": clean_content, "tags": clean_tags, "created_at": now}

    def list_notes(self, query: str | None = None, limit: int = 20) -> list[dict]:
        with self._connection(write=False) as db:
            if query:
                like = f"%{query.strip()}%"
                rows = db.execute(
                    "SELECT * FROM notes WHERE title LIKE ? OR content LIKE ? OR tags LIKE ? "
                    "ORDER BY id DESC LIMIT ?",
                    (like, like, like, limit),
                ).fetchall()
            else:
                rows = db.execute("SELECT * FROM notes ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(row) for row in rows]

    def delete_note(self, note_id: int) -> bool:
        with self._connection() as db:
            cursor = db.execute("DELETE FROM notes WHERE id=?", (note_id,))
            return cursor.rowcount == 1

    def add_todo(self, title: str, due: str | None = None) -> dict:
        clean_title = self.redactor.clean(title.strip())
        clean_due = None if due is None else self.redactor.clean(due.strip())
        now = _now_iso()
        with self._connection() as db:
            cursor = db.execute(
                "INSERT INTO todos(title, due, done, created_at, completed_at) VALUES(?,?,0,?,NULL)",
                (clean_title, clean_due, now),
            )
            todo_id = cursor.lastrowid
        return {"id": todo_id, "title": clean_title, "due": clean_due, "done": False, "created_at": now, "completed_at": None}

    def list_todos(self, include_done: bool = False, limit: int = 50) -> list[dict]:
        with self._connection(write=False) as db:
            if include_done:
                rows = db.execute("SELECT * FROM todos ORDER BY done ASC, id DESC LIMIT ?", (limit,)).fetchall()
            else:
                rows = db.execute("SELECT * FROM todos WHERE done=0 ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["done"] = bool(item["done"])
            result.append(item)
        return result

    def complete_todo(self, todo_id: int) -> bool:
        now = _now_iso()
        with self._connection() as db:
            cursor = db.execute(
                "UPDATE todos SET done=1, completed_at=? WHERE id=?",
                (now, todo_id),
            )
            return cursor.rowcount == 1

    def delete_todo(self, todo_id: int) -> bool:
        with self._connection() as db:
            cursor = db.execute("DELETE FROM todos WHERE id=?", (todo_id,))
            return cursor.rowcount == 1


def _store(context: ToolContext) -> NotesTodoStore:
    assert context.notes_db_path is not None
    return NotesTodoStore(context.notes_db_path, workspace=context.workspace, redactor=context.redactor)


def _note_list(args: dict, context: ToolContext) -> dict:
    notes = _store(context).list_notes(query=args.get("query"), limit=args.get("limit", 20))
    lines = [f"#{n['id']} {n['title']}: {n['content'][:120]}" for n in notes]
    summary = "\n".join(lines) if lines else "No notes found."
    return {"ok": True, "notes": notes, "evidence": f"LOCAL: {len(notes)} notes\n{summary}"}


def _note_add(args: dict, context: ToolContext) -> dict:
    note = _store(context).add_note(args["title"], args["content"], tags=args.get("tags", ""))
    return {"ok": True, "note": note, "evidence": f"LOCAL [logged]: saved note #{note['id']} ({note['title']})"}


def _note_delete(args: dict, context: ToolContext) -> dict:
    deleted = _store(context).delete_note(args["note_id"])
    if not deleted:
        return {"ok": False, "evidence": f"LOCAL [logged]: note #{args['note_id']} not found"}
    return {"ok": True, "note_id": args["note_id"], "evidence": f"LOCAL [logged]: deleted note #{args['note_id']}"}


def _todo_list(args: dict, context: ToolContext) -> dict:
    todos = _store(context).list_todos(include_done=args.get("include_done", False), limit=args.get("limit", 50))
    lines = [f"#{t['id']} [{'x' if t['done'] else ' '}] {t['title']}" + (f" (due {t['due']})" if t["due"] else "") for t in todos]
    summary = "\n".join(lines) if lines else "No todos found."
    return {"ok": True, "todos": todos, "evidence": f"LOCAL: {len(todos)} todos\n{summary}"}


def _todo_add(args: dict, context: ToolContext) -> dict:
    todo = _store(context).add_todo(args["title"], due=args.get("due"))
    return {"ok": True, "todo": todo, "evidence": f"LOCAL [logged]: added todo #{todo['id']} ({todo['title']})"}


def _todo_complete(args: dict, context: ToolContext) -> dict:
    completed = _store(context).complete_todo(args["todo_id"])
    if not completed:
        return {"ok": False, "evidence": f"LOCAL [logged]: todo #{args['todo_id']} not found"}
    return {"ok": True, "todo_id": args["todo_id"], "evidence": f"LOCAL [logged]: completed todo #{args['todo_id']}"}


def _todo_delete(args: dict, context: ToolContext) -> dict:
    deleted = _store(context).delete_todo(args["todo_id"])
    if not deleted:
        return {"ok": False, "evidence": f"LOCAL [logged]: todo #{args['todo_id']} not found"}
    return {"ok": True, "todo_id": args["todo_id"], "evidence": f"LOCAL [logged]: deleted todo #{args['todo_id']}"}


def register_notes_tools(registry: ToolRegistry) -> None:
    registry.register(ToolSpec(
        name="note_list",
        description="List or search saved local notes.",
        parameters={
            "type": "object",
            "properties": {
                "query": {"type": "string", "minLength": 1, "maxLength": 100},
                "limit": {"type": "integer", "minimum": 1, "maximum": 50},
            },
            "required": [],
            "additionalProperties": False,
        },
        risk="read",
        approval_mode="auto",
        timeout=5.0,
        handler=_note_list,
    ))
    registry.register(ToolSpec(
        name="note_add",
        description="Save a local note in SQLite with automatic secret redaction.",
        parameters={
            "type": "object",
            "properties": {
                "title": {"type": "string", "minLength": 1, "maxLength": 120},
                "content": {"type": "string", "minLength": 1, "maxLength": 4000},
                "tags": {"type": "string", "minLength": 0, "maxLength": 120},
            },
            "required": ["title", "content"],
            "additionalProperties": False,
        },
        risk="low",
        approval_mode="auto_logged",
        timeout=5.0,
        handler=_note_add,
    ))
    registry.register(ToolSpec(
        name="note_delete",
        description="Delete a saved local note by numeric ID.",
        parameters={
            "type": "object",
            "properties": {
                "note_id": {"type": "integer", "minimum": 1, "maximum": 1_000_000_000},
            },
            "required": ["note_id"],
            "additionalProperties": False,
        },
        risk="low",
        approval_mode="auto_logged",
        timeout=5.0,
        handler=_note_delete,
    ))
    registry.register(ToolSpec(
        name="todo_list",
        description="List local todo items from SQLite.",
        parameters={
            "type": "object",
            "properties": {
                "include_done": {"type": "boolean"},
                "limit": {"type": "integer", "minimum": 1, "maximum": 50},
            },
            "required": [],
            "additionalProperties": False,
        },
        risk="read",
        approval_mode="auto",
        timeout=5.0,
        handler=_todo_list,
    ))
    registry.register(ToolSpec(
        name="todo_add",
        description="Add a local todo item with an optional due label.",
        parameters={
            "type": "object",
            "properties": {
                "title": {"type": "string", "minLength": 1, "maxLength": 200},
                "due": {"type": "string", "minLength": 1, "maxLength": 64},
            },
            "required": ["title"],
            "additionalProperties": False,
        },
        risk="low",
        approval_mode="auto_logged",
        timeout=5.0,
        handler=_todo_add,
    ))
    registry.register(ToolSpec(
        name="todo_complete",
        description="Mark a local todo item as completed by numeric ID.",
        parameters={
            "type": "object",
            "properties": {
                "todo_id": {"type": "integer", "minimum": 1, "maximum": 1_000_000_000},
            },
            "required": ["todo_id"],
            "additionalProperties": False,
        },
        risk="low",
        approval_mode="auto_logged",
        timeout=5.0,
        handler=_todo_complete,
    ))
    registry.register(ToolSpec(
        name="todo_delete",
        description="Delete a local todo item by numeric ID.",
        parameters={
            "type": "object",
            "properties": {
                "todo_id": {"type": "integer", "minimum": 1, "maximum": 1_000_000_000},
            },
            "required": ["todo_id"],
            "additionalProperties": False,
        },
        risk="low",
        approval_mode="auto_logged",
        timeout=5.0,
        handler=_todo_delete,
    ))
