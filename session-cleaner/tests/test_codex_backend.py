"""Tests for Codex CLI + Codex/ChatGPT app dual-store scan/delete."""

import json
import os
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import codex_backend as backend


def _write_jsonl(path, rows):
    with open(path, "w") as f:
        for row in rows:
            f.write(json.dumps(row) + "\n")


def _init_state_db(path, threads):
    conn = sqlite3.connect(path)
    conn.execute(
        """
        CREATE TABLE threads (
            id TEXT PRIMARY KEY,
            rollout_path TEXT NOT NULL DEFAULT '',
            created_at INTEGER NOT NULL DEFAULT 0,
            updated_at INTEGER NOT NULL DEFAULT 0,
            source TEXT NOT NULL DEFAULT '',
            model_provider TEXT NOT NULL DEFAULT '',
            cwd TEXT NOT NULL DEFAULT '',
            title TEXT NOT NULL DEFAULT '',
            sandbox_policy TEXT NOT NULL DEFAULT '',
            approval_mode TEXT NOT NULL DEFAULT '',
            tokens_used INTEGER NOT NULL DEFAULT 0,
            has_user_event INTEGER NOT NULL DEFAULT 0,
            archived INTEGER NOT NULL DEFAULT 0,
            cli_version TEXT NOT NULL DEFAULT '',
            first_user_message TEXT NOT NULL DEFAULT '',
            memory_mode TEXT NOT NULL DEFAULT 'enabled',
            preview TEXT NOT NULL DEFAULT '',
            recency_at INTEGER NOT NULL DEFAULT 0,
            recency_at_ms INTEGER NOT NULL DEFAULT 0,
            history_mode TEXT NOT NULL DEFAULT 'legacy',
            is_pinned INTEGER NOT NULL DEFAULT 0,
            name TEXT,
            thread_source TEXT,
            created_at_ms INTEGER,
            updated_at_ms INTEGER
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE thread_dynamic_tools (
            thread_id TEXT NOT NULL,
            position INTEGER NOT NULL,
            name TEXT NOT NULL DEFAULT '',
            description TEXT NOT NULL DEFAULT '',
            input_schema TEXT NOT NULL DEFAULT '',
            PRIMARY KEY (thread_id, position)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE thread_spawn_edges (
            parent_thread_id TEXT NOT NULL,
            child_thread_id TEXT NOT NULL PRIMARY KEY,
            status TEXT NOT NULL DEFAULT ''
        )
        """
    )
    for t in threads:
        conn.execute(
            """
            INSERT INTO threads (
                id, title, cwd, source, thread_source, rollout_path,
                created_at, updated_at, created_at_ms, updated_at_ms, preview
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                t["id"],
                t.get("title", ""),
                t.get("cwd", ""),
                t.get("source", "cli"),
                t.get("thread_source", "user"),
                t.get("rollout_path", ""),
                t.get("created_at", 1_700_000_000),
                t.get("updated_at", 1_700_000_100),
                t.get("created_at_ms", 1_700_000_000_000),
                t.get("updated_at_ms", 1_700_000_100_000),
                t.get("preview", ""),
            ),
        )
    conn.commit()
    conn.close()


def _init_history_db(path, items):
    conn = sqlite3.connect(path)
    conn.execute(
        """
        CREATE TABLE thread_items (
            thread_id TEXT NOT NULL,
            turn_id TEXT NOT NULL,
            item_id TEXT NOT NULL,
            rollout_ordinal INTEGER NOT NULL,
            created_at_ms INTEGER NOT NULL,
            item_json TEXT NOT NULL,
            item_type TEXT NOT NULL DEFAULT '',
            updated_at_ordinal INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (thread_id, turn_id, item_id)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE thread_turns (
            thread_id TEXT NOT NULL,
            turn_id TEXT NOT NULL,
            rollout_ordinal INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT '',
            PRIMARY KEY (thread_id, turn_id)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE thread_realtime_items (
            thread_id TEXT NOT NULL,
            item_id TEXT NOT NULL,
            rollout_ordinal INTEGER NOT NULL,
            created_at_ms INTEGER NOT NULL,
            item_type TEXT NOT NULL,
            item_json TEXT NOT NULL,
            PRIMARY KEY (thread_id, item_id)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE thread_history_projection_state (
            thread_id TEXT PRIMARY KEY,
            next_rollout_byte_offset INTEGER NOT NULL,
            next_rollout_ordinal INTEGER NOT NULL
        )
        """
    )
    for i, item in enumerate(items):
        conn.execute(
            """
            INSERT INTO thread_items (
                thread_id, turn_id, item_id, rollout_ordinal,
                created_at_ms, item_json, item_type
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                item["thread_id"],
                item.get("turn_id", "t1"),
                item.get("item_id", f"i{i}"),
                i,
                item.get("created_at_ms", 1_700_000_000_000),
                json.dumps(item["item_json"]),
                item["item_type"],
            ),
        )
        conn.execute(
            """
            INSERT OR IGNORE INTO thread_turns (thread_id, turn_id, rollout_ordinal, status)
            VALUES (?, ?, ?, 'completed')
            """,
            (item["thread_id"], item.get("turn_id", "t1"), i),
        )
    conn.execute(
        """
        INSERT INTO thread_history_projection_state
        (thread_id, next_rollout_byte_offset, next_rollout_ordinal)
        VALUES (?, 0, 0)
        """,
        (items[0]["thread_id"],) if items else ("x",),
    )
    conn.commit()
    conn.close()


def _init_catalog_db(path, rows):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    conn = sqlite3.connect(path)
    conn.execute(
        """
        CREATE TABLE local_thread_catalog (
            host_id TEXT NOT NULL,
            thread_id TEXT NOT NULL,
            display_title TEXT NOT NULL,
            source_created_at REAL NOT NULL DEFAULT 0,
            source_updated_at REAL NOT NULL DEFAULT 0,
            cwd TEXT,
            source_kind TEXT NOT NULL,
            source_detail TEXT,
            model_provider TEXT,
            git_branch TEXT,
            observation_sequence INTEGER NOT NULL DEFAULT 0,
            missing_candidate INTEGER NOT NULL DEFAULT 0,
            thread_source TEXT,
            source_recency_at REAL NOT NULL DEFAULT 0,
            pending_observed_title INTEGER NOT NULL DEFAULT 0,
            project_id TEXT,
            conversation_origin TEXT,
            PRIMARY KEY (host_id, thread_id)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE thread_timeline_ledger (
            host_id TEXT NOT NULL,
            thread_id TEXT NOT NULL,
            sequence INTEGER NOT NULL,
            record_id TEXT NOT NULL,
            payload_json TEXT NOT NULL,
            PRIMARY KEY (host_id, thread_id, sequence)
        )
        """
    )
    conn.execute(
        "CREATE TABLE inbox_items (id TEXT PRIMARY KEY, thread_id TEXT)"
    )
    conn.execute(
        "CREATE TABLE automation_runs (thread_id TEXT PRIMARY KEY, automation_id TEXT NOT NULL DEFAULT '')"
    )
    for row in rows:
        conn.execute(
            """
            INSERT INTO local_thread_catalog (
                host_id, thread_id, display_title, cwd, source_kind,
                thread_source, source_created_at, source_updated_at, source_recency_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                row.get("host_id", "local"),
                row["thread_id"],
                row.get("display_title", ""),
                row.get("cwd"),
                row.get("source_kind", "cli"),
                row.get("thread_source", "user"),
                row.get("source_created_at", 1_700_000_000),
                row.get("source_updated_at", 1_700_000_100),
                row.get("source_recency_at", 1_700_000_100),
            ),
        )
    conn.commit()
    conn.close()


class TestCodexAppDualStore(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        self.sessions_dir = os.path.join(self.root, "sessions")
        os.makedirs(self.sessions_dir)
        os.makedirs(os.path.join(self.root, "sqlite"))

        self.state_db = os.path.join(self.root, "state_5.sqlite")
        self.hist_db = os.path.join(self.root, "thread_history_1.sqlite")
        self.catalog_db = os.path.join(self.root, "sqlite", "codex-dev.db")
        self.index = os.path.join(self.root, "session_index.jsonl")
        self.history = os.path.join(self.root, "history.jsonl")
        self.global_state = os.path.join(self.root, ".codex-global-state.json")

        self.patches = [
            patch.object(backend, "CODEX_DIR", self.root),
            patch.object(backend, "SESSION_INDEX", self.index),
            patch.object(backend, "HISTORY_FILE", self.history),
            patch.object(backend, "SESSIONS_DIR", self.sessions_dir),
            patch.object(backend, "GLOBAL_STATE_FILE", self.global_state),
            patch.object(backend, "VISUALIZATIONS_DIR", os.path.join(self.root, "visualizations")),
            patch.object(backend, "APP_CATALOG_DB", self.catalog_db),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()

    def test_scan_merges_app_only_threads(self):
        _write_jsonl(self.index, [
            {"id": "cli-1", "thread_name": "CLI session", "updated_at": "2026-01-01T00:00:00.000000Z"},
        ])
        _write_jsonl(self.history, [])
        _init_state_db(self.state_db, [
            {
                "id": "app-1",
                "title": "App only thread",
                "cwd": "/tmp/proj",
                "source": "vscode",
                "thread_source": "user",
            },
            {
                "id": "cli-1",
                "title": "CLI session (app copy)",
                "cwd": "/tmp/cli",
                "source": "cli",
                "thread_source": "user",
            },
        ])
        _init_catalog_db(self.catalog_db, [
            {"thread_id": "cloud-1", "display_title": "Cloud chat", "source_kind": "chatgpt",
             "thread_source": "chatgpt", "cwd": None},
        ])

        sessions = backend.scan_sessions()
        by_id = {s.session_id: s for s in sessions}
        self.assertEqual(set(by_id), {"cli-1", "app-1", "cloud-1"})

        self.assertTrue(by_id["app-1"].app_only)
        self.assertTrue(by_id["app-1"].in_app_db)
        self.assertEqual(by_id["app-1"].cwd, "/tmp/proj")
        self.assertEqual(by_id["app-1"].thread_name, "App only thread")

        self.assertFalse(by_id["cli-1"].app_only)
        self.assertTrue(by_id["cli-1"].in_app_db)

        self.assertTrue(by_id["cloud-1"].app_only)
        self.assertEqual(by_id["cloud-1"].source, "chatgpt")

        r = backend.reconcile_sessions()
        self.assertEqual(r["app_orphans"], 2)

    def test_delete_clears_cli_and_app(self):
        sid = "deadbeef-0000-0000-0000-000000000001"
        rollout = os.path.join(self.sessions_dir, "2026", "01", "01", f"rollout-2026-01-01T00-00-00-{sid}.jsonl")
        os.makedirs(os.path.dirname(rollout))
        with open(rollout, "w") as f:
            f.write(json.dumps({
                "type": "session_meta",
                "timestamp": "2026-01-01T00:00:00.000000Z",
                "payload": {"cwd": "/tmp/proj"},
            }) + "\n")

        _write_jsonl(self.index, [
            {"id": sid, "thread_name": "To delete", "updated_at": "2026-01-01T00:00:00.000000Z"},
        ])
        _write_jsonl(self.history, [
            {"session_id": sid, "text": "hello", "role": "user"},
        ])
        _init_state_db(self.state_db, [{
            "id": sid,
            "title": "To delete",
            "cwd": "/tmp/proj",
            "rollout_path": rollout,
        }])
        _init_history_db(self.hist_db, [{
            "thread_id": sid,
            "item_type": "userMessage",
            "item_json": {"type": "userMessage", "content": [{"type": "text", "text": "hello"}]},
        }])
        _init_catalog_db(self.catalog_db, [{
            "thread_id": sid,
            "display_title": "To delete",
            "cwd": "/tmp/proj",
            "source_kind": "cli",
        }])
        with open(self.global_state, "w") as f:
            json.dump({
                "thread-project-assignments": {sid: {"projectId": "p1"}},
                "thread-writable-roots": {sid: ["/tmp/proj"]},
                "sidebar-project-thread-orders": {"p1": {"threadIds": [sid, "other"]}},
                "projectless-thread-ids": [sid],
            }, f)

        stats = backend.delete_session(sid)
        self.assertEqual(stats["index"], 1)
        self.assertEqual(stats["history"], 1)
        self.assertGreater(stats["file"], 0)
        self.assertGreater(stats["app"], 0)

        self.assertFalse(os.path.isfile(rollout))
        self.assertEqual(backend._read_jsonl(self.index), [])
        self.assertEqual(backend._read_jsonl(self.history), [])

        conn = sqlite3.connect(self.state_db)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM threads").fetchone()[0], 0)
        conn.close()

        conn = sqlite3.connect(self.hist_db)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM thread_items").fetchone()[0], 0)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM thread_turns").fetchone()[0], 0)
        self.assertEqual(
            conn.execute("SELECT COUNT(*) FROM thread_history_projection_state").fetchone()[0], 0
        )
        conn.close()

        conn = sqlite3.connect(self.catalog_db)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM local_thread_catalog").fetchone()[0], 0)
        conn.close()

        with open(self.global_state) as f:
            gs = json.load(f)
        self.assertNotIn(sid, gs["thread-project-assignments"])
        self.assertNotIn(sid, gs["thread-writable-roots"])
        self.assertEqual(gs["sidebar-project-thread-orders"]["p1"]["threadIds"], ["other"])
        self.assertEqual(gs["projectless-thread-ids"], [])

        self.assertEqual(backend.scan_sessions(), [])

    def test_messages_fallback_to_app_history(self):
        sid = "hist-only-1"
        _write_jsonl(self.index, [])
        _write_jsonl(self.history, [])
        _init_state_db(self.state_db, [{
            "id": sid,
            "title": "History only",
            "cwd": "/tmp/x",
        }])
        _init_history_db(self.hist_db, [
            {
                "thread_id": sid,
                "item_type": "userMessage",
                "item_json": {
                    "type": "userMessage",
                    "content": [{"type": "text", "text": "hi there"}],
                },
            },
            {
                "thread_id": sid,
                "item_type": "agentMessage",
                "item_json": {"type": "agentMessage", "text": "hello back"},
            },
        ])
        _init_catalog_db(self.catalog_db, [])

        sessions = backend.scan_sessions()
        self.assertEqual(len(sessions), 1)
        msgs = backend.get_session_messages(sessions[0])
        self.assertEqual([m["role"] for m in msgs], ["USER", "ASSISTANT"])
        self.assertIn("hi there", msgs[0]["text"])
        self.assertIn("hello back", msgs[1]["text"])


if __name__ == "__main__":
    unittest.main()
