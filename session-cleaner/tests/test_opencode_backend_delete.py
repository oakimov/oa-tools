"""Tests for opencode_backend.delete_session event-log + children handling.

Official `Session.remove` (packages/opencode/src/session/session.ts in
opencode-research) publishes Deleted and then removes the aggregate's event
log (packages/core/src/event.ts `remove`). Deleting only the projection
tables leaves session.created/message events behind, and a later
sync/replay re-projects the session row — the delete "doesn't stick".
These tests use a scratch DB file (never the live opencode.db) to verify
the event log and forked children go with the session.
"""

import os
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import opencode_backend as backend

SCHEMA = """
CREATE TABLE session (id TEXT PRIMARY KEY, parent_id TEXT,
    directory TEXT DEFAULT '', title TEXT DEFAULT '',
    time_created INTEGER DEFAULT 0, time_updated INTEGER DEFAULT 0);
CREATE TABLE message (id TEXT PRIMARY KEY, session_id TEXT NOT NULL,
    time_created INTEGER DEFAULT 0, time_updated INTEGER DEFAULT 0, data TEXT DEFAULT '{}');
CREATE TABLE part (id TEXT PRIMARY KEY, message_id TEXT, session_id TEXT NOT NULL,
    time_created INTEGER DEFAULT 0, time_updated INTEGER DEFAULT 0, data TEXT DEFAULT '{}');
CREATE TABLE todo (session_id TEXT NOT NULL, content TEXT DEFAULT '', status TEXT DEFAULT '',
    position INTEGER NOT NULL, time_created INTEGER DEFAULT 0, time_updated INTEGER DEFAULT 0,
    PRIMARY KEY (session_id, position));
CREATE TABLE session_input (id TEXT PRIMARY KEY, session_id TEXT NOT NULL,
    prompt TEXT DEFAULT '', delivery TEXT DEFAULT '', admitted_seq INTEGER DEFAULT 0,
    time_created INTEGER DEFAULT 0);
CREATE TABLE session_context_epoch (session_id TEXT PRIMARY KEY,
    baseline TEXT DEFAULT '', snapshot TEXT DEFAULT '', baseline_seq INTEGER DEFAULT 0);
CREATE TABLE session_message (id TEXT PRIMARY KEY, session_id TEXT NOT NULL,
    type TEXT DEFAULT '', seq INTEGER DEFAULT 0,
    time_created INTEGER DEFAULT 0, time_updated INTEGER DEFAULT 0, data TEXT DEFAULT '{}');
CREATE TABLE session_share (session_id TEXT PRIMARY KEY, id TEXT DEFAULT '',
    secret TEXT DEFAULT '', url TEXT DEFAULT '',
    time_created INTEGER DEFAULT 0, time_updated INTEGER DEFAULT 0);
CREATE TABLE event_sequence (aggregate_id TEXT PRIMARY KEY, seq INTEGER NOT NULL);
CREATE TABLE event (id TEXT PRIMARY KEY, aggregate_id TEXT NOT NULL,
    seq INTEGER NOT NULL, type TEXT NOT NULL, data TEXT NOT NULL);
"""

PARENT = "ses_parent00000000000000000001"
CHILD = "ses_child000000000000000000002"
UNRELATED = "ses_unrelated00000000000000003"


def _seed(con):
    con.executescript(SCHEMA)
    con.execute("INSERT INTO session (id, parent_id) VALUES (?, NULL)", (PARENT,))
    con.execute("INSERT INTO session (id, parent_id) VALUES (?, ?)", (CHILD, PARENT))
    con.execute("INSERT INTO session (id, parent_id) VALUES (?, NULL)", (UNRELATED,))
    for sid in (PARENT, CHILD, UNRELATED):
        con.execute(
            "INSERT INTO message (id, session_id) VALUES (?, ?)", (f"msg_{sid}", sid))
        con.execute(
            "INSERT INTO part (id, message_id, session_id) VALUES (?, ?, ?)",
            (f"prt_{sid}", f"msg_{sid}", sid))
        con.execute(
            "INSERT INTO todo (session_id, content, status, position) VALUES (?, '', '', 0)",
            (sid,))
        con.execute(
            "INSERT INTO session_input (id, session_id) VALUES (?, ?)",
            (f"inp_{sid}", sid))
        con.execute(
            "INSERT INTO session_context_epoch (session_id) VALUES (?)", (sid,))
        con.execute(
            "INSERT INTO session_message (id, session_id) VALUES (?, ?)",
            (f"sm_{sid}", sid))
        con.execute(
            "INSERT INTO session_share (session_id) VALUES (?)", (sid,))
        con.execute(
            "INSERT INTO event_sequence (aggregate_id, seq) VALUES (?, 3)", (sid,))
        for n, typ in enumerate(("session.created.1", "message.updated.1",
                                 "message.part.updated.1", "session.updated.1")):
            con.execute(
                "INSERT INTO event (id, aggregate_id, seq, type, data) VALUES (?, ?, ?, ?, '{}')",
                (f"evt_{sid}_{n}", sid, n, typ))
    con.commit()


class DeleteSessionTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.db_path = os.path.join(self.tmp, "opencode.db")
        con = sqlite3.connect(self.db_path)
        _seed(con)
        con.close()
        self._saved_db = backend.DB_PATH
        self._saved_diff = backend.SESSION_DIFF_DIR
        self._saved_conn = backend._conn
        backend.DB_PATH = self.db_path
        backend.SESSION_DIFF_DIR = os.path.join(self.tmp, "diffs")
        os.makedirs(backend.SESSION_DIFF_DIR)
        backend._conn = None
        # A diff sidecar for the parent, like storage/session_diff/{id}.json.
        with open(os.path.join(backend.SESSION_DIFF_DIR, PARENT + ".json"), "w") as fh:
            fh.write("{}")

    def tearDown(self):
        try:
            if backend._conn is not None:
                backend._conn.close()
        except Exception:
            pass
        backend.DB_PATH = self._saved_db
        backend.SESSION_DIFF_DIR = self._saved_diff
        backend._conn = self._saved_conn
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _remaining(self, table, key):
        con = sqlite3.connect(self.db_path)
        try:
            return {r[0] for r in
                    con.execute(f"SELECT {key} FROM {table}").fetchall()}
        finally:
            con.close()

    def test_delete_removes_session_children_and_event_log(self):
        stats = backend.delete_session(PARENT)
        self.assertEqual(stats["session"], 2)  # parent + forked child
        self.assertEqual(stats["child_sessions"], 1)
        self.assertGreater(stats["message"], 0)
        self.assertGreater(stats["part"], 0)
        self.assertGreater(stats["events"], 0)
        self.assertEqual(stats["event_sequences"], 2)
        self.assertFalse(os.path.exists(
            os.path.join(backend.SESSION_DIFF_DIR, PARENT + ".json")))

        self.assertEqual(self._remaining("session", "id"), {UNRELATED})
        for table, key in [("message", "session_id"), ("part", "session_id"),
                           ("todo", "session_id"), ("session_input", "session_id"),
                           ("session_context_epoch", "session_id"),
                           ("session_message", "session_id"),
                           ("session_share", "session_id")]:
            self.assertEqual(self._remaining(table, key), {UNRELATED}, table)
        # No event residue that could re-project the deleted sessions.
        self.assertEqual(self._remaining("event", "aggregate_id"), {UNRELATED})
        self.assertEqual(self._remaining("event_sequence", "aggregate_id"),
                         {UNRELATED})

    def test_delete_sessions_aggregate(self):
        total = backend.delete_sessions([UNRELATED])
        self.assertEqual(total["sessions"], 1)
        self.assertGreater(total["messages"], 0)
        self.assertGreater(total["parts"], 0)
        self.assertGreater(total["events"], 0)
        remaining = self._remaining("session", "id")
        self.assertEqual(remaining, {PARENT, CHILD})

    def test_delete_tolerates_missing_event_tables(self):
        con = sqlite3.connect(self.db_path)
        con.execute("DROP TABLE event")
        con.execute("DROP TABLE event_sequence")
        con.commit()
        con.close()
        stats = backend.delete_session(UNRELATED)
        self.assertEqual(stats["session"], 1)
        self.assertEqual(stats["events"], 0)
        self.assertEqual(stats["event_sequences"], 0)


if __name__ == "__main__":
    unittest.main()
