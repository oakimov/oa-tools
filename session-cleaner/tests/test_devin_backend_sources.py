"""Tests for devin_backend.reconcile_acp_with_sources.

Builds a fully fake Devin IDE store (state.vscdb + acp-messages) alongside
fake native agent stores (Claude projects dir, Codex dir, OpenCode DB,
Devin CLI DB) in a tmp dir, with module constants patched to point at them.
Verifies orphans are swept, live entries kept, and unknown/absent stores
are skipped rather than deleted.
"""

import json
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import devin_backend as backend
from devin_backend import AcpSession

CLAUDE_LIVE = "11111111-1111-4111-8111-111111111111"
CLAUDE_ORPHAN = "22222222-2222-4222-8222-222222222222"
CLAUDE_GHOST_ORPHAN = "33333333-3333-4333-8333-333333333333"
CODEX_LIVE = "44444444-4444-4444-8444-444444444444"
CODEX_APP_ONLY_LIVE = "66666666-6666-4666-8666-666666666666"
CODEX_ORPHAN = "55555555-5555-4555-8555-555555555555"
OPENCODE_LIVE = "ses_live11111111111111111111"
OPENCODE_ORPHAN = "ses_dead22222222222222222222"
OPENCODE_ORPHAN_UUID = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
DEVIN_LIVE = "brave-mice"
DEVIN_ORPHAN = "ghost-slug-gone"
TRANSCRIPT_ORPHAN_UUID = "ffffffff-ffff-4fff-8fff-ffffffffffff"


def _sessioninfo(provider, sid, title="t"):
    return json.dumps({
        "providerId": provider,
        "info": {
            "sessionId": f"acp/{provider}/{sid}",
            "title": title,
            "updatedAt": "2026-09-05T00:00:00Z",
            "cwd": "/tmp/x",
        },
    })


class SourceReconcileTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.state_db = os.path.join(self.tmp, "state.vscdb")
        self.acp_msgs = os.path.join(self.tmp, "acp-messages")
        self.claude_dir = os.path.join(self.tmp, "claude-projects")
        self.desktop_dir = os.path.join(self.tmp, "no-desktop")  # absent
        self.codex_dir = os.path.join(self.tmp, "codex")
        self.opencode_db = os.path.join(self.tmp, "opencode.db")
        self.cli_db = os.path.join(self.tmp, "sessions.db")
        os.makedirs(self.acp_msgs)
        os.makedirs(os.path.join(self.claude_dir, "enc"))
        os.makedirs(os.path.join(self.codex_dir, "sessions"))

        self._saved = {}
        for name, value in [
            ("STATE_DB", self.state_db),
            ("ACP_MESSAGES_DIR", self.acp_msgs),
            ("CLAUDE_PROJECTS_DIR", self.claude_dir),
            ("CLAUDE_DESKTOP_SESSIONS_DIR", self.desktop_dir),
            ("CODEX_DIR", self.codex_dir),
            ("OPENCODE_DB_PATH", self.opencode_db),
            ("DB_PATH", self.cli_db),
        ]:
            self._saved[name] = getattr(backend, name)
            setattr(backend, name, value)

        self._build_native_stores()
        self._build_state_db()
        # Pretend all tools are installed unless a test says otherwise —
        # real PATH varies per machine and must not affect these tests.
        self._install_patcher = patch.object(
            backend, "_is_tool_installed", return_value=True)
        self._install_patcher.start()

    def tearDown(self):
        self._install_patcher.stop()
        for name, value in self._saved.items():
            setattr(backend, name, value)
        shutil.rmtree(self.tmp, ignore_errors=True)

    # -- fixtures ------------------------------------------------------

    def _build_native_stores(self):
        # Claude: only the live sid has a transcript file.
        with open(os.path.join(self.claude_dir, "enc", CLAUDE_LIVE + ".jsonl"), "w") as fh:
            fh.write("{}\n")
        # Codex: live sid in index + rollout file; app-only live sid only
        # in the app threads table.
        with open(os.path.join(self.codex_dir, "session_index.jsonl"), "w") as fh:
            fh.write(json.dumps({"id": CODEX_LIVE, "thread_name": "t"}) + "\n")
        with open(os.path.join(self.codex_dir, "sessions", CODEX_LIVE + ".jsonl"), "w") as fh:
            fh.write("{}\n")
        app_db = os.path.join(self.codex_dir, "state_6.sqlite")
        con = sqlite3.connect(app_db)
        con.execute("CREATE TABLE threads (id TEXT)")
        con.execute("INSERT INTO threads (id) VALUES (?)", (CODEX_APP_ONLY_LIVE,))
        con.commit()
        con.close()
        # OpenCode: only the live sid is in session.
        con = sqlite3.connect(self.opencode_db)
        con.execute("CREATE TABLE session (id TEXT PRIMARY KEY)")
        con.execute("INSERT INTO session (id) VALUES (?)", (OPENCODE_LIVE,))
        con.commit()
        con.close()
        # Devin CLI: only the live slug is in sessions.
        con = sqlite3.connect(self.cli_db)
        con.execute("CREATE TABLE sessions (id TEXT PRIMARY KEY)")
        con.execute("INSERT INTO sessions (id) VALUES (?)", (DEVIN_LIVE,))
        con.commit()
        con.close()
        # Transcript file for the opencode orphan (indexed, so owned by it).
        with open(os.path.join(self.acp_msgs, OPENCODE_ORPHAN_UUID + ".db"), "wb") as fh:
            fh.write(b"x" * 100)
        # Transcript orphan with no index entry — not ours to sweep.
        with open(os.path.join(self.acp_msgs, TRANSCRIPT_ORPHAN_UUID + ".db"), "wb") as fh:
            fh.write(b"y" * 10)

    def _build_state_db(self):
        con = sqlite3.connect(self.state_db)
        con.execute("CREATE TABLE ItemTable (key TEXT PRIMARY KEY, value TEXT)")
        rows = [
            ("windsurf.acp.sessioninfo.session.acp/claude-acp/" + CLAUDE_LIVE,
             _sessioninfo("claude-acp", CLAUDE_LIVE, "live claude")),
            ("windsurf.acp.sessioninfo.session.acp/claude-acp/" + CLAUDE_ORPHAN,
             _sessioninfo("claude-acp", CLAUDE_ORPHAN, "dead claude")),
            ("windsurf.acp.sessioninfo.session.acp/codex-acp/" + CODEX_LIVE,
             _sessioninfo("codex-acp", CODEX_LIVE, "live codex")),
            ("windsurf.acp.sessioninfo.session.acp/codex-acp/" + CODEX_APP_ONLY_LIVE,
             _sessioninfo("codex-acp", CODEX_APP_ONLY_LIVE, "app codex")),
            ("windsurf.acp.sessioninfo.session.acp/codex-acp/" + CODEX_ORPHAN,
             _sessioninfo("codex-acp", CODEX_ORPHAN, "dead codex")),
            ("windsurf.acp.sessioninfo.session.acp/opencode/" + OPENCODE_LIVE,
             _sessioninfo("opencode", OPENCODE_LIVE, "live opencode")),
            ("windsurf.acp.sessioninfo.session.acp/opencode/" + OPENCODE_ORPHAN,
             _sessioninfo("opencode", OPENCODE_ORPHAN, "dead opencode")),
            ("windsurf.acp.sessioninfo.session.acp/devin-cli/" + DEVIN_LIVE,
             _sessioninfo("devin-cli", DEVIN_LIVE, "live cli")),
            ("windsurf.acp.sessioninfo.session.acp/devin-cli/" + DEVIN_ORPHAN,
             _sessioninfo("devin-cli", DEVIN_ORPHAN, "dead cli")),
            ("windsurf.acp.sessioninfo.session.acp/deepseek-harness-acp/some-deepseek-sid",
             _sessioninfo("deepseek-harness-acp", "some-deepseek-sid", "deepseek")),
            ("windsurf.acp.sessioninfo.session.acp/summary-agent/sum-1",
             _sessioninfo("summary-agent", "sum-1", "summary")),
            # Registration keys: swept with their session, kept for live ones.
            ("windsurf.acp.session/userMessageCount/acp/claude-acp/" + CLAUDE_ORPHAN, "3"),
            ("windsurf.acp.session/userMessageCount/acp/claude-acp/" + CLAUDE_LIVE, "9"),
            # Ghost registration with no sessioninfo row (orphaned sid).
            ("windsurf.acp.session/session_start_time/acp/claude-acp/" + CLAUDE_GHOST_ORPHAN,
             "2026-09-05T00:00:00.000Z"),
            (backend._MESSAGE_STORE_KEY, json.dumps({
                "acp/opencode/" + OPENCODE_ORPHAN:
                    {"uuid": OPENCODE_ORPHAN_UUID, "lastUpdated": 1},
            })),
        ]
        con.executemany("INSERT INTO ItemTable (key, value) VALUES (?, ?)", rows)
        con.commit()
        con.close()

    def _sessioninfo_keys(self):
        con = sqlite3.connect(self.state_db)
        try:
            return {r[0] for r in
                    con.execute("SELECT key FROM ItemTable").fetchall()}
        finally:
            con.close()

    # -- tests ---------------------------------------------------------

    def test_removes_orphans_keeps_live(self):
        stats = backend.reconcile_acp_with_sources()
        self.assertFalse(stats["dry_run"])
        self.assertEqual(stats["removed"], 4)
        self.assertEqual(stats["by_provider"], {
            "claude-acp": 2,  # orphan + orphan ghost
            "codex-acp": 1,
            "opencode": 1,
        })
        self.assertIn("devin-cli", stats["skipped_providers"])
        self.assertIn("deepseek-harness-acp", stats["skipped_providers"])
        self.assertIn("summary-agent", stats["skipped_providers"])
        self.assertEqual(stats["errors"], [])

        keys = self._sessioninfo_keys()
        live_providers = {
            CLAUDE_LIVE: "claude-acp",
            CODEX_LIVE: "codex-acp",
            CODEX_APP_ONLY_LIVE: "codex-acp",
            OPENCODE_LIVE: "opencode",
            DEVIN_LIVE: "devin-cli",
        }
        for live, provider in live_providers.items():
            self.assertIn(
                f"windsurf.acp.sessioninfo.session.acp/{provider}/{live}", keys)
        # devin-cli is excluded: CLI absence proves nothing (the IDE owns
        # those sessions), so even the orphan is kept.
        self.assertIn(
            "windsurf.acp.sessioninfo.session.acp/devin-cli/" + DEVIN_ORPHAN,
            keys)
        for dead in (CLAUDE_ORPHAN, CODEX_ORPHAN, OPENCODE_ORPHAN):
            self.assertFalse(any(k.endswith("/" + dead) for k in keys), dead)
        # Ghost registration key swept; live registration key kept.
        self.assertNotIn(
            "windsurf.acp.session/session_start_time/acp/claude-acp/" + CLAUDE_GHOST_ORPHAN,
            keys)
        self.assertIn(
            "windsurf.acp.session/userMessageCount/acp/claude-acp/" + CLAUDE_LIVE,
            keys)
        self.assertNotIn(
            "windsurf.acp.session/userMessageCount/acp/claude-acp/" + CLAUDE_ORPHAN,
            keys)
        # Unknown providers untouched.
        self.assertIn(
            "windsurf.acp.sessioninfo.session.acp/deepseek-harness-acp/some-deepseek-sid",
            keys)
        # Orphan transcript file + index entry removed; unindexed orphan kept.
        self.assertFalse(os.path.exists(
            os.path.join(self.acp_msgs, OPENCODE_ORPHAN_UUID + ".db")))
        self.assertTrue(os.path.exists(
            os.path.join(self.acp_msgs, TRANSCRIPT_ORPHAN_UUID + ".db")))
        con = sqlite3.connect(self.state_db)
        try:
            index = json.loads(con.execute(
                "SELECT value FROM ItemTable WHERE key = ?",
                (backend._MESSAGE_STORE_KEY,)).fetchone()[0])
        finally:
            con.close()
        self.assertNotIn("acp/opencode/" + OPENCODE_ORPHAN, index)
        self.assertGreater(stats["bytes"], 0)

    def test_dry_run_deletes_nothing(self):
        stats = backend.reconcile_acp_with_sources(dry_run=True)
        self.assertTrue(stats["dry_run"])
        self.assertEqual(stats["removed"], 4)
        keys = self._sessioninfo_keys()
        self.assertIn(
            "windsurf.acp.sessioninfo.session.acp/claude-acp/" + CLAUDE_ORPHAN,
            keys)
        self.assertTrue(os.path.exists(
            os.path.join(self.acp_msgs, OPENCODE_ORPHAN_UUID + ".db")))

    def test_missing_native_store_skips_provider(self):
        setattr(backend, "CODEX_DIR", os.path.join(self.tmp, "no-codex"))
        stats = backend.reconcile_acp_with_sources()
        self.assertEqual(stats["removed"], 3)
        self.assertNotIn("codex-acp", stats["by_provider"])
        self.assertIn("codex-acp", stats["skipped_providers"])
        keys = self._sessioninfo_keys()
        self.assertIn(
            "windsurf.acp.sessioninfo.session.acp/codex-acp/" + CODEX_ORPHAN,
            keys)

    def test_empty_native_store_removes_all_for_provider(self):
        con = sqlite3.connect(self.opencode_db)
        con.execute("DELETE FROM session")
        con.commit()
        con.close()
        live = AcpSession(session_id="opencode/" + OPENCODE_LIVE,
                          provider="opencode", uuid="", db_path="",
                          directory="", title="")
        stats = backend.reconcile_acp_with_sources(known_sessions=[live])
        self.assertEqual(stats["removed"], 1)
        self.assertEqual(stats["removed_ids"], ["opencode/" + OPENCODE_LIVE])

    def test_tool_not_installed_skips_provider(self):
        with patch.object(backend, "_is_tool_installed", return_value=False):
            stats = backend.reconcile_acp_with_sources()
        self.assertEqual(stats["removed"], 0)
        self.assertEqual(stats["errors"], [])
        for provider in ("claude-acp", "codex-acp", "opencode"):
            self.assertIn(provider, stats["skipped_providers"])
        # Nothing touched — orphans and their files survive.
        keys = self._sessioninfo_keys()
        self.assertIn(
            "windsurf.acp.sessioninfo.session.acp/claude-acp/" + CLAUDE_ORPHAN,
            keys)
        self.assertTrue(os.path.exists(
            os.path.join(self.acp_msgs, OPENCODE_ORPHAN_UUID + ".db")))

    def test_is_tool_installed_mapping(self):
        # Bypass the setUp-wide installed=True stub to exercise the real helper.
        self._install_patcher.stop()
        try:
            with patch("shutil.which", return_value="/usr/bin/tool"):
                self.assertTrue(backend._is_tool_installed("claude-acp"))
                self.assertTrue(backend._is_tool_installed("codex-acp"))
                self.assertTrue(backend._is_tool_installed("opencode"))
                self.assertTrue(backend._is_tool_installed("opencode-acp"))
                self.assertFalse(backend._is_tool_installed("deepseek-harness-acp"))
                self.assertFalse(backend._is_tool_installed("bogus"))
            with patch("shutil.which", return_value=None):
                self.assertFalse(backend._is_tool_installed("claude-acp"))
                # ...unless a bundled executable exists (Codex in ChatGPT.app).
                bundle = os.path.join(self.tmp, "ChatGPT.app", "Contents", "Resources")
                os.makedirs(bundle)
                fake = os.path.join(bundle, "codex")
                with open(fake, "w") as fh:
                    fh.write("#!/bin/sh\n")
                os.chmod(fake, 0o755)
                with patch.dict(backend._TOOL_BUNDLED_PATHS, {"codex-acp": (fake,)}):
                    self.assertTrue(backend._is_tool_installed("codex-acp"))
                    self.assertFalse(backend._is_tool_installed("claude-acp"))
        finally:
            self._install_patcher.start()

    def test_projects_hide_transcriptless_sessions(self):
        live_db = os.path.join(self.tmp, "live.db")
        empty_db = os.path.join(self.tmp, "empty.db")
        for p in (live_db, empty_db):
            with open(p, "wb") as fh:
                fh.write(b"z")
        live = AcpSession(session_id="opencode/ses_live", provider="opencode",
                          uuid="live-uuid", db_path=live_db,
                          directory="/tmp/x", title="live",
                          message_count=3, total_size=10)
        cases = {
            "index-only husk": AcpSession(
                session_id="claude-acp/dead", provider="claude-acp",
                uuid="", db_path="", directory="/tmp/x", title="husk",
                message_count=0, total_size=0),
            "empty-db husk": AcpSession(
                session_id="opencode/ses_empty", provider="opencode",
                uuid="empty-uuid", db_path=empty_db,
                directory="/tmp/x", title="empty",
                message_count=0, total_size=5),
            "count-only ghost": AcpSession(
                session_id="codex-acp/ghost", provider="codex-acp",
                uuid="", db_path="", directory="", title="",
                message_count=2, total_size=0, ghost=True),
            "missing file": AcpSession(
                session_id="opencode/ses_gone", provider="opencode",
                uuid="gone-uuid",
                db_path=os.path.join(self.tmp, "no-such.db"),
                directory="/tmp/x", title="gone",
                message_count=5, total_size=0),
        }
        self.assertTrue(backend._has_viewable_transcript(live))
        for name, s in cases.items():
            self.assertFalse(backend._has_viewable_transcript(s), name)
        with patch.object(backend, "scan_acp_sessions",
                          return_value=[live, *cases.values()]):
            projects = backend.scan_acp_projects()
        visible = [s.session_id for p in projects for s in p.sessions]
        self.assertEqual(visible, ["opencode/ses_live"])


class CascadeSessionTest(unittest.TestCase):
    """Native Cascade sessions: sessioninfo key without the acp/ infix,
    AES-256-GCM encrypted .pb transcript, cascade-{uuid} Space ref."""

    CASCADE_UUID = "2a32c6f6-1edb-453b-80bd-e2f9254b2d74"

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.state_db = os.path.join(self.tmp, "state.vscdb")
        self.cascade_dir = os.path.join(self.tmp, "cascade")
        self.acp_msgs = os.path.join(self.tmp, "acp-messages")
        os.makedirs(self.cascade_dir)
        os.makedirs(self.acp_msgs)

        self._saved = {}
        for name, value in [
            ("STATE_DB", self.state_db),
            ("ACP_MESSAGES_DIR", self.acp_msgs),
            ("_CASCADE_DIR", self.cascade_dir),
        ]:
            self._saved[name] = getattr(backend, name)
            setattr(backend, name, value)

        # Encrypted fixture: decrypt the live cascade .pb if present,
        # else synthesize the same layout (nonce || AES-GCM ciphertext).
        try:
            from cryptography.hazmat.primitives.ciphers.aead import AESGCM
            plain = open(os.path.expanduser(
                "~/.codeium/windsurf/cascade/" + self.CASCADE_UUID + ".pb"),
                "rb").read()
            pt = AESGCM(backend._CASCADE_KEY).decrypt(plain[:12], plain[12:], None)
            nonce = os.urandom(12)
            raw = nonce + AESGCM(backend._CASCADE_KEY).encrypt(nonce, pt, None)
        except Exception:
            self.skipTest("no live cascade transcript and no AESGCM")
        with open(os.path.join(self.cascade_dir, self.CASCADE_UUID + ".pb"), "wb") as fh:
            fh.write(raw)
        with open(os.path.join(self.cascade_dir, self.CASCADE_UUID + ".pb.archived"), "w") as fh:
            fh.write("x")

        con = sqlite3.connect(self.state_db)
        con.execute("CREATE TABLE ItemTable (key TEXT PRIMARY KEY, value TEXT)")
        con.execute(
            "INSERT INTO ItemTable (key, value) VALUES (?, ?)",
            ("windsurf.acp.sessioninfo.session." + self.CASCADE_UUID, json.dumps({
                "providerId": "cascade",
                "info": {
                    "sessionId": self.CASCADE_UUID,
                    "title": "Cascade Tesr",
                    "updatedAt": "2026-08-26T21:55:17.946Z",
                    "cwd": "/tmp/cascade-proj",
                    "_meta": {"cognition.ai/createdAt": "2026-08-26T21:55:17.907Z"},
                },
            })),
        )
        con.execute(
            "INSERT INTO ItemTable (key, value) VALUES (?, ?)",
            ("windsurfSpace.resourceToSpace", json.dumps({
                "sp1": ["vscode-cascade-editor:///cascade-" + self.CASCADE_UUID],
            })),
        )
        con.execute(
            "INSERT INTO ItemTable (key, value) VALUES (?, ?)",
            ("windsurfSpace.metadata", json.dumps({"sp1": {"lastAccessed": 1}})),
        )
        con.commit()
        con.close()

    def tearDown(self):
        for name, value in self._saved.items():
            setattr(backend, name, value)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_scan_renders_and_deletes(self):
        sessions = backend.scan_acp_sessions()
        self.assertEqual(len(sessions), 1)
        s = sessions[0]
        self.assertEqual(s.session_id, "cascade/" + self.CASCADE_UUID)
        self.assertEqual(s.provider, "cascade")
        self.assertEqual(s.title, "Cascade Tesr")
        self.assertEqual(s.directory, "/tmp/cascade-proj")
        self.assertGreater(s.message_count, 0)
        self.assertTrue(backend._has_viewable_transcript(s))

        messages = backend.get_acp_messages(s)
        self.assertEqual(len(messages), s.message_count)
        self.assertEqual(messages[0]["role"], "USER")
        self.assertIn("Hi", messages[0]["text"])

        projects = backend.scan_acp_projects()
        self.assertEqual(len(projects), 1)
        self.assertIn("/tmp/cascade-proj", projects[0].display_name)

        spaces = backend.scan_acp_spaces()
        self.assertEqual(len(spaces), 0)  # sp1 is an untitled singleton

        r = backend.delete_acp_session(s)
        self.assertEqual(r["files_removed"], 2)
        self.assertEqual(r["sessioninfo"], 1)
        self.assertEqual(r.get("space_ref_removed"), 1)
        self.assertFalse(os.path.exists(
            os.path.join(self.cascade_dir, self.CASCADE_UUID + ".pb")))
        con = sqlite3.connect(self.state_db)
        try:
            n = con.execute(
                "SELECT count(*) FROM ItemTable WHERE key LIKE ?",
                (backend._CASCADE_SESSIONINFO_PREFIX + "%",)).fetchone()[0]
            self.assertEqual(n, 0)
            res = json.loads(con.execute(
                "SELECT value FROM ItemTable WHERE key = ?",
                (backend._SPACE_RES_KEY,)).fetchone()[0])
            self.assertEqual(res, {})
        finally:
            con.close()


if __name__ == "__main__":
    unittest.main()
