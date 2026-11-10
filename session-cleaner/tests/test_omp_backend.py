"""Tests for Oh My Pi (omp) session scan/delete including sidecars + history.db."""

import json
import os
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import omp_backend as backend


class TestOmpDelete(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        self.sessions = os.path.join(self.root, "sessions")
        self.hist_db = os.path.join(self.root, "history.db")
        os.makedirs(self.sessions)
        self.patches = [
            patch.object(backend, "OMP_AGENT_DIR", self.root),
            patch.object(backend, "SESSIONS_DIR", self.sessions),
            patch.object(backend, "HISTORY_DB", self.hist_db),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()

    def _init_history(self, sid):
        conn = sqlite3.connect(self.hist_db)
        conn.execute(
            "CREATE TABLE session_titles (session_id TEXT PRIMARY KEY, title TEXT NOT NULL, updated_at INTEGER NOT NULL DEFAULT 0)"
        )
        conn.execute(
            "CREATE TABLE history (id INTEGER PRIMARY KEY AUTOINCREMENT, prompt TEXT NOT NULL UNIQUE, created_at INTEGER NOT NULL DEFAULT 0, cwd TEXT, session_id TEXT)"
        )
        conn.execute("INSERT INTO session_titles (session_id, title) VALUES (?, ?)", (sid, "T"))
        conn.execute("INSERT INTO history (prompt, session_id) VALUES (?, ?)", ("hi", sid))
        conn.commit()
        conn.close()

    def test_delete_removes_jsonl_sidecar_and_history(self):
        sid = "01a05c60-057c-74c8-aa1d-1af043bf1856"
        proj = os.path.join(self.sessions, "-Projects-demo")
        os.makedirs(proj)
        base = f"2026-09-01T09-49-51-868Z_{sid}"
        jsonl = os.path.join(proj, base + ".jsonl")
        sidecar = os.path.join(proj, base)
        os.makedirs(sidecar)
        with open(os.path.join(sidecar, "0.bash.log"), "w") as f:
            f.write("log")
        with open(jsonl, "w") as f:
            f.write(json.dumps({
                "type": "session", "version": 3, "id": sid,
                "cwd": "/Users/mitra/Projects/demo", "title": "Demo",
                "timestamp": "2026-09-01T09:49:51.868Z",
            }) + "\n")
            f.write(json.dumps({
                "type": "message", "timestamp": "2026-09-01T09:50:00Z",
                "message": {"role": "user", "content": [{"type": "text", "text": "hello"}]},
            }) + "\n")
        self._init_history(sid)

        projects = backend.scan_projects()
        self.assertEqual(len(projects), 1)
        sess = projects[0].sessions[0]
        self.assertEqual(sess.session_id, sid)
        self.assertEqual(sess.title, "Demo")
        self.assertTrue(sess.sidecar_path)
        self.assertGreater(sess.file_size, 0)

        stats = backend.delete_session(sess)
        self.assertGreater(stats["file"], 0)
        self.assertGreater(stats["sidecar"], 0)
        self.assertGreaterEqual(stats["history"], 1)
        self.assertFalse(os.path.exists(jsonl))
        self.assertFalse(os.path.isdir(sidecar))
        self.assertFalse(os.path.isdir(proj))  # emptied parent removed

        conn = sqlite3.connect(self.hist_db)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM session_titles").fetchone()[0], 0)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM history").fetchone()[0], 0)
        conn.close()

    def test_encode_cwd_home_relative(self):
        home = os.path.expanduser("~")
        self.assertEqual(backend._encode_cwd(os.path.join(home, "Projects", "x")), "-Projects-x")


if __name__ == "__main__":
    unittest.main()
