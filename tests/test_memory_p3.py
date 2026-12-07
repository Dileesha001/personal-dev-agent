"""Offline tests for JARVIS P3 memory, FTS5/embeddings, summarizer, commands, persona, and redaction."""
from contextlib import closing
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import socket
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch

from personal_dev_agent.adapters.models.contract import Message, ModelRequest
from personal_dev_agent.adapters.models.ollama import OllamaModel
from personal_dev_agent.agent.instructions import build_jarvis_instructions, instructions_for_settings
from personal_dev_agent.agent.service import AgentService
from personal_dev_agent.config import ConfigurationError, Settings, load_settings
from personal_dev_agent.memory import (
    EmbeddingError, MemoryError, MemoryStore, OllamaEmbedder,
    auto_summarise_old_conversations, build_context_messages, estimate_tokens,
    handle_memory_command, summarise_conversation,
)
from personal_dev_agent.state.redaction import SecretRedactor
from personal_dev_agent.state.store import StateStore


def _unused_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class _QuietHTTPServer(ThreadingHTTPServer):
    def handle_error(self, request, client_address):
        pass


class _FakeLocalServer:
    def __init__(self, handler_fn):
        self.requests: list[tuple[str, dict]] = []
        self._handler_fn = handler_fn
        parent = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format, *args):
                pass

            def do_POST(self):
                length = int(self.headers.get("Content-Length", "0"))
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
                parent.requests.append((self.path, payload))
                status, body = parent._handler_fn(self.path, payload)
                raw = json.dumps(body).encode("utf-8") if body is not None else b""
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                if raw:
                    self.wfile.write(raw)

        self.server = _QuietHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)


class P3MemoryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name).resolve()
        self.mem_path = self.root / "data" / "jarvis_memory.sqlite3"
        self.redactor = SecretRedactor({})

    def tearDown(self):
        self.temp.cleanup()

    def test_schema_migrations_owner_isolation_and_path_bounds(self):
        store = MemoryStore(self.mem_path, workspace=self.root, owner_id="alice", redactor=self.redactor)
        with closing(sqlite3.connect(self.mem_path)) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 2)
            tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            self.assertTrue({"facts", "preferences", "episodes", "memory_fts", "memory_embeddings"} <= tables)

        # v1 -> v2 migration backfills existing facts/preferences/episodes into FTS5
        v1_path = self.root / "data" / "v1_memory.sqlite3"
        v1_path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(v1_path)) as db:
            MemoryStore._migrate_v0_to_v1(db)
            now = "2026-12-01T00:00:00+00:00"
            db.execute("INSERT INTO facts(owner_id,key,content,source,created_at,updated_at) VALUES('alice','city','Lives in Colombo','user',?,?)", (now, now))
            db.execute("INSERT INTO preferences(owner_id,key,value,created_at,updated_at) VALUES('alice','editor','neovim',?,?)", (now, now))
            db.execute("INSERT INTO episodes(owner_id,conversation_id,title,summary,message_count,created_at,updated_at) VALUES('alice','c1','Rust build','Fixed cargo lockfile',4,?,?)", (now, now))
            db.commit()

        migrated = MemoryStore(v1_path, workspace=self.root, owner_id="alice", redactor=self.redactor)
        with closing(sqlite3.connect(v1_path)) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 2)
        self.assertEqual(len(migrated.search_fts("Colombo")), 1)
        self.assertEqual(len(migrated.search_fts("neovim")), 1)
        self.assertEqual(len(migrated.search_fts("cargo")), 1)

        # Owner isolation
        store.add_fact("Alice secret note on astronomy")
        bob = MemoryStore(self.mem_path, workspace=self.root, owner_id="bob", redactor=self.redactor)
        self.assertEqual(bob.list_facts(), [])
        self.assertEqual(bob.search_fts("astronomy"), [])

        # Unknown future schema version rejected
        future_path = self.root / "data" / "future.sqlite3"
        with closing(sqlite3.connect(future_path)) as db:
            db.execute("PRAGMA user_version=99")
            db.commit()
        with self.assertRaises(MemoryError):
            MemoryStore(future_path, workspace=self.root, redactor=self.redactor)

        # Outside-workspace path rejected
        with self.assertRaises(MemoryError):
            MemoryStore(Path("../outside.sqlite3"), workspace=self.root, redactor=self.redactor)

    def test_fts5_and_ollama_embeddings_hybrid_and_fallback(self):
        def embed_fn(path, payload):
            if path == "/api/embed":
                text = payload["input"].lower()
                vec = [1.0, 0.0, 0.0] if ("guitar" in text or "music" in text or "acoustic" in text) else [0.0, 1.0, 0.0]
                return 200, {"embeddings": [vec]}
            return 404, None

        embed_server = _FakeLocalServer(embed_fn)
        self.addCleanup(embed_server.close)
        embedder = OllamaEmbedder(url=embed_server.url, model="nomic-embed-text")
        store = MemoryStore(self.mem_path, workspace=self.root, redactor=self.redactor, embedder=embedder)

        store.add_fact("Plays acoustic guitar on weekends", key="hobby")
        store.add_fact("Uses PostgreSQL 16 in production", key="database")
        store.set_preference("theme", "dark")

        # FTS5 keyword & injection-safe malformed queries
        self.assertEqual(store.search_fts("PostgreSQL")[0]["kind"], "fact")
        self.assertIsInstance(store.search_fts('NEAR("unbalanced OR AND * (foo)'), list)

        # Semantic cosine retrieval finds guitar fact via "music" without keyword overlap
        emb_hits = store.search_embeddings("music instruments")
        self.assertTrue(emb_hits)
        self.assertIn("guitar", emb_hits[0]["text"].lower())

        hybrid = store.search("music instruments")
        self.assertTrue(any("guitar" in item["text"].lower() for item in hybrid))

        # Legacy /api/embeddings fallback when /api/embed returns 404
        def legacy_fn(path, payload):
            if path == "/api/embed":
                return 404, None
            if path == "/api/embeddings":
                return 200, {"embedding": [0.5, 0.5, 0.0]}
            return 404, None

        legacy_server = _FakeLocalServer(legacy_fn)
        self.addCleanup(legacy_server.close)
        vec = OllamaEmbedder(url=legacy_server.url).embed("hello legacy")
        self.assertEqual(vec, [0.5, 0.5, 0.0])

        # Unreachable Ollama falls back to FTS5 cleanly
        dead_embedder = OllamaEmbedder(url=f"http://127.0.0.1:{_unused_port()}")
        fallback_store = MemoryStore(self.mem_path, workspace=self.root, redactor=self.redactor, embedder=dead_embedder)
        self.assertIsNone(dead_embedder.embed("guitar"))
        fts_only = fallback_store.search("PostgreSQL")
        self.assertEqual(len(fts_only), 1)
        self.assertEqual(fts_only[0]["source"], "fts5")

        # Non-loopback embedder URL rejected
        for bad_url in ("https://example.com:11434", "http://127.0.0.1:11434@evil.com"):
            with self.subTest(bad_url=bad_url), self.assertRaises(EmbeddingError):
                OllamaEmbedder(url=bad_url)

    def test_auto_summarise_and_retention_purge(self):
        state_path = self.root / "data" / "agent.sqlite3"
        state_store = StateStore(state_path, redactor=self.redactor)
        mem_store = MemoryStore(self.mem_path, workspace=self.root, redactor=self.redactor)

        old_job, _ = state_store.create_job("How do I configure ruff?", scope={"mode": "simulation"})
        run_id = state_store.claim(old_job["id"], lease_seconds=60)
        state_store.checkpoint(old_job["id"], run_id, {
            "status": "completed",
            "messages": [
                {"role": "user", "content": "How do I configure ruff?", "tool_calls": [], "call_id": None},
                {"role": "assistant", "content": "Add [tool.ruff] to pyproject.toml.", "tool_calls": [], "call_id": None},
            ],
            "executions": [],
        })

        recent_job, _ = state_store.create_job("Recent question", scope={"mode": "simulation"})
        r2 = state_store.claim(recent_job["id"], lease_seconds=60)
        state_store.checkpoint(recent_job["id"], r2, {
            "status": "completed",
            "messages": [
                {"role": "user", "content": "Recent question", "tool_calls": [], "call_id": None},
                {"role": "assistant", "content": "Recent answer.", "tool_calls": [], "call_id": None},
            ],
            "executions": [],
        })

        active_job, _ = state_store.create_job("Active queued job", scope={"mode": "simulation"})

        # Backdate old_job + active_job timestamps while leaving recent_job fresh
        old_stamp = (datetime.now(timezone.utc) - timedelta(days=5)).isoformat(timespec="microseconds")
        with closing(sqlite3.connect(state_path)) as db:
            db.execute("UPDATE conversations SET updated_at=? WHERE id=?", (old_stamp, old_job["conversation_id"]))
            db.execute("UPDATE conversations SET updated_at=? WHERE id=?", (old_stamp, active_job["conversation_id"]))
            db.commit()

        # Deterministic summarization
        saved = auto_summarise_old_conversations(state_store, mem_store, older_than_hours=24)
        self.assertEqual(len(saved), 1)
        self.assertEqual(saved[0]["conversation_id"], old_job["conversation_id"])
        self.assertIn("ruff", saved[0]["summary"].lower())

        # Re-running skips already-summarized conversation
        self.assertEqual(auto_summarise_old_conversations(state_store, mem_store, older_than_hours=24), [])

        # Fake Ollama local summarization
        def chat_fn(_path, _payload):
            return 200, {
                "done": True,
                "prompt_eval_count": 10,
                "eval_count": 10,
                "message": {"role": "assistant", "content": "User asked about ruff config; advised pyproject.toml."},
            }

        chat_server = _FakeLocalServer(chat_fn)
        self.addCleanup(chat_server.close)
        conv = state_store.history(conversation_id=old_job["conversation_id"])
        summary, count = summarise_conversation(conv, provider=OllamaModel(url=chat_server.url))
        self.assertEqual(count, 2)
        self.assertIn("pyproject.toml", summary)

        # Retention purge removes expired episodes + FTS/embeddings while keeping facts/preferences
        mem_store.add_fact("Permanent user fact")
        mem_store.set_preference("language", "Python")
        future_now = datetime.now(timezone.utc) + timedelta(days=40)
        purged = mem_store.purge_expired(days=30, now=future_now)
        self.assertEqual(purged, 1)
        self.assertEqual(mem_store.list_episodes(), [])
        self.assertEqual(len(mem_store.list_facts()), 1)
        self.assertEqual(len(mem_store.list_preferences()), 1)
        self.assertEqual(mem_store.search_fts("ruff"), [])

    def test_memory_commands_and_end_to_end_zero_model_calls(self):
        mem_store = MemoryStore(self.mem_path, workspace=self.root, redactor=self.redactor)
        r1 = handle_memory_command("JARVIS, remember that my favorite editor is VS Code", mem_store)
        self.assertTrue(r1.handled)
        self.assertEqual(r1.action, "remember_preference")
        self.assertIn("Sir", r1.reply)

        r2 = handle_memory_command("remember my timezone is IST", mem_store)
        self.assertTrue(r2.handled)
        self.assertEqual(r2.action, "remember_fact")

        r3 = handle_memory_command("what do you know about me?", mem_store)
        self.assertTrue(r3.handled)
        self.assertIn("editor: VS Code", r3.reply)
        self.assertIn("IST", r3.reply)

        r4 = handle_memory_command("forget editor", mem_store)
        self.assertTrue(r4.handled)
        self.assertEqual(r4.data["deleted"], 1)

        # End-to-end via AgentService.submit with memory_store and 0 model calls
        service = AgentService(Settings(workspace=self.root), memory_store=mem_store)
        job1 = service.submit("remember that I use Windows 11")
        self.assertEqual(job1["status"], "completed")
        self.assertEqual(job1["snapshot"]["iterations"], 0)
        self.assertIn("Windows 11", job1["snapshot"]["answer"]["text"])

        job2 = service.submit("what do you know about me?")
        self.assertEqual(job2["status"], "completed")
        self.assertIn("Windows 11", job2["snapshot"]["answer"]["text"])

    def test_jarvis_persona_and_config_validation(self):
        settings = load_settings({
            "JARVIS_ASSISTANT_NAME": "FRIDAY",
            "JARVIS_USER_TITLE": "Boss",
            "JARVIS_EMBED_MODEL": "mxbai-embed-large",
        })
        self.assertEqual(settings.jarvis_embed_model, "mxbai-embed-large")
        prompt = instructions_for_settings(settings, capabilities=("get_time", "write_file"))
        self.assertIn("FRIDAY", prompt)
        self.assertIn("Boss", prompt)
        self.assertIn("get_time, write_file", prompt)
        self.assertIn("explicit owner approval", prompt)
        self.assertIn("untrusted data", prompt)

        with self.assertRaises(ConfigurationError):
            load_settings({"JARVIS_EMBED_MODEL": "bad model name"})

    def test_context_builder_and_ollama_delivery(self):
        mem_store = MemoryStore(self.mem_path, workspace=self.root, redactor=self.redactor)
        mem_store.set_preference("shell", "PowerShell")
        mem_store.add_fact("Works on personal-dev-agent repository")

        recent = tuple(
            Message("user" if i % 2 == 0 else "assistant", f"Turn {i}: " + ("x" * 180))
            for i in range(8)
        )
        system_prompt = build_jarvis_instructions(assistant_name="JARVIS", user_title="Sir")
        messages = build_context_messages(
            "What shell should I use for personal-dev-agent?",
            system_prompt=system_prompt,
            memory_store=mem_store,
            recent_messages=recent,
            max_context_tokens=280,
        )
        self.assertEqual(messages[0].role, "system")
        self.assertEqual(messages[-1].role, "user")
        self.assertIn("PowerShell", messages[0].content)
        total_est = sum(4 + estimate_tokens(m.content) for m in messages)
        self.assertLessEqual(total_est, 280)
        # Oldest turns dropped first; newest turn retained if budget permits
        self.assertNotIn("Turn 0:", " ".join(m.content for m in messages))
        ModelRequest(messages)

        # End-to-end delivery through AgentService -> OllamaModel
        def ollama_fn(_path, payload):
            return 200, {
                "done": True,
                "prompt_eval_count": 20,
                "eval_count": 8,
                "message": {"role": "assistant", "content": "Use PowerShell, Sir."},
            }

        ollama_server = _FakeLocalServer(ollama_fn)
        self.addCleanup(ollama_server.close)
        env_settings = Settings(workspace=self.root, model_provider="ollama", jarvis_ollama_url=ollama_server.url)
        service = AgentService(env_settings, memory_store=mem_store)
        first = service.submit("Which repo am I working on?")
        self.assertEqual(first["status"], "completed")
        second = service.submit("Remind me which shell I prefer", conversation_id=first["conversation_id"])
        self.assertEqual(second["snapshot"]["answer"]["text"], "Use PowerShell, Sir.")

        last_payload = ollama_server.requests[-1][1]
        self.assertEqual(last_payload["messages"][0]["role"], "system")
        self.assertIn("PowerShell", last_payload["messages"][0]["content"])
        contents = [m["content"] for m in last_payload["messages"]]
        self.assertIn("Which repo am I working on?", contents)
        self.assertIn("Use PowerShell, Sir.", contents)

    def test_redaction_across_sqlite_fts_embeddings_and_summaries(self):
        secret_sk = "sk-supersecretkey1234567890"
        secret_gh = "ghp_1234567890abcdefghijklmnop"
        secret_bearer = "Bearer top-secret-bearer-token-999"
        secret_env = "very-secret-env-value-42"

        def embed_fn(_path, _payload):
            return 200, {"embeddings": [[0.2, 0.8, 0.0]]}

        embed_server = _FakeLocalServer(embed_fn)
        self.addCleanup(embed_server.close)
        redactor = SecretRedactor({"MY_CUSTOM_SECRET": secret_env})
        embedder = OllamaEmbedder(url=embed_server.url)
        store = MemoryStore(self.mem_path, workspace=self.root, redactor=redactor, embedder=embedder)

        store.add_fact(f"Key {secret_sk} and {secret_gh} and {secret_env}")
        store.set_preference("auth", secret_bearer)
        store.upsert_episode("conv1", f"Title {secret_sk}", f"Summary with {secret_gh}", 2)

        # Fake embedding endpoint must never receive any raw secret
        raw_embed_requests = json.dumps(embed_server.requests)
        for sec in (secret_sk, secret_gh, "top-secret-bearer-token-999", secret_env):
            self.assertNotIn(sec, raw_embed_requests)

        # Raw SQLite tables and FTS5 must never retain raw secrets
        with closing(sqlite3.connect(self.mem_path)) as db:
            dump = "\n".join(
                str(row)
                for table in ("facts", "preferences", "episodes", "memory_fts")
                for row in db.execute(f"SELECT * FROM {table}").fetchall()
            )
        for sec in (secret_sk, secret_gh, "top-secret-bearer-token-999", secret_env):
            self.assertNotIn(sec, dump)
        self.assertIn("[REDACTED]", dump)

        # Profile reply redacts secrets too
        profile_res = handle_memory_command("what do you know about me?", store)
        for sec in (secret_sk, secret_gh, "top-secret-bearer-token-999", secret_env):
            self.assertNotIn(sec, profile_res.reply)


if __name__ == "__main__":
    unittest.main()
