"""Devin CLI (Cognition) session data model, scanning, and deletion logic.

The Devin CLI keeps everything in one SQLite database,
~/.local/share/devin/cli/sessions.db. The `sessions` table carries the
working directory, title, model, and timestamps directly (unix seconds).
Transcripts live in `message_nodes` — not a flat message list but a
*forest*: every turn re-parents onto a fresh copy of the context prefix
(system prompts get duplicated per branch), so the readable transcript is
the single root-to-tip chain picked by `sessions.main_chain_id` — walk
`parent_node_id` up from that node id. Each node's `chat_message` is a JSON
blob ({role, content, tool_calls?, tool_call_id?, thinking?, metadata}).

Session-scoped side tables (`tool_call_state`, `prompt_history`,
`rendered_commits`) key off session_id, as do two files on disk: the
`session_locks/{id}.lock` marker and a `~/.local/share/devin/summaries/
{id}.md` summary when one was generated.

The Devin IDE app additionally acts as an **ACP hub**: sessions from other
agents it hosts (deepseek-harness, claude-acp, codex-acp, opencode, and a
mirror of devin-cli itself) live in per-session SQLite transcripts at
~/Library/Application Support/Devin/User/acp-messages/{uuid}.db. The index
mapping agent/session-id -> uuid (plus title/cwd/timestamps) is in the
IDE's globalStorage state.vscdb ItemTable: `windsurf.acp.sessioninfo.*`
keys and the `windsurf.acp.messageStore.index` blob. Deleting an ACP
session removes the transcript file, its sessioninfo row, its
messageStore.index entry, and any summaryState key.

Native **Cascade** sessions (providerId "cascade", shown as
`cascade/{uuid}`) share the sessioninfo table under a key WITHOUT the acp/
infix, with AES-256-GCM encrypted protobuf transcripts at
~/.codeium/windsurf/cascade/{uuid}.pb — scanned, rendered, and deleted
alongside the ACP sessions above.

Each cached ACP session_id is "{provider}/{sid}" where {sid} is the id in
the agent's own native store (Claude ~/.claude/projects, Codex ~/.codex,
OpenCode opencode.db) — when {sid} is deleted out-of-band the Devin row
is left behind, so reconcile_acp_with_sources() sweeps cache entries
whose native session is gone — but only for tools that are installed, and
only against readable native stores (anything else is skipped, never
swept; devin-cli is excluded — the IDE owns those sessions, the CLI
sessions.db is not authoritative for them).
"""

import json
import os
import re
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import List, Optional

from common import format_tool_call, format_tool_result

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

DEVIN_DIR = os.path.expanduser("~/.local/share/devin")
DB_PATH = os.path.join(DEVIN_DIR, "cli", "sessions.db")
LOCK_DIR = os.path.join(DEVIN_DIR, "cli", "session_locks")
SUMMARIES_DIR = os.path.join(DEVIN_DIR, "cli", "summaries")
TRANSCRIPTS_DIR = os.path.join(DEVIN_DIR, "cli", "transcripts")
LOGS_DIR = os.path.join(DEVIN_DIR, "cli", "logs")

DEVIN_APP_DIR = os.path.expanduser("~/Library/Application Support/Devin")
ACP_MESSAGES_DIR = os.path.join(DEVIN_APP_DIR, "User", "acp-messages")
STATE_DB = os.path.join(DEVIN_APP_DIR, "User", "globalStorage", "state.vscdb")

# Native per-agent session stores. A Devin ACP session_id is
# "{provider}/{sid}" where {sid} is the session's id in its own agent's
# native store, so a cached entry whose sid is absent from the native
# store is an orphan left behind by an out-of-band delete (e.g. via that
# agent's own cleaner) and safe to sweep.
CLAUDE_PROJECTS_DIR = os.path.expanduser("~/.claude/projects")
CLAUDE_DESKTOP_SESSIONS_DIR = os.path.expanduser(
    "~/Library/Application Support/Claude/claude-code-sessions"
)
CODEX_DIR = os.path.expanduser("~/.codex")
OPENCODE_DB_PATH = os.path.expanduser("~/.local/share/opencode/opencode.db")

UNKNOWN_PROJECT = "(unknown)"

# Session-scoped child tables, deleted child-before-parent.
_CHILD_TABLES = ("message_nodes", "tool_call_state", "prompt_history", "rendered_commits")

# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------


@dataclass
class DevinSession:
    session_id: str
    directory: str
    title: str
    model: str = ""
    agent_mode: str = ""
    time_created: int = 0  # unix seconds
    time_updated: int = 0  # unix seconds
    hidden: bool = False
    message_count: int = 0  # nodes on the active chain
    total_size: int = 0


@dataclass
class DevinProject:
    display_name: str
    sessions: List[DevinSession] = field(default_factory=list)
    total_size: int = 0

# ---------------------------------------------------------------------------
# DB helpers
# ---------------------------------------------------------------------------

_conn = None


def _get_db() -> sqlite3.Connection:
    global _conn
    if _conn is None:
        if not os.path.isfile(DB_PATH):
            raise SystemExit(f"Devin database not found at {DB_PATH}")
        _conn = sqlite3.connect(DB_PATH)
        _conn.row_factory = sqlite3.Row
    return _conn


def _chain_tip(db: sqlite3.Connection, row) -> int:
    """Pick the transcript tip for a session row: main_chain_id when it
    actually points at one of the session's nodes, else the highest node."""
    tip = row["main_chain_id"]
    valid = db.execute(
        "SELECT 1 FROM message_nodes WHERE session_id = ? AND node_id = ?",
        (row["id"], tip),
    ).fetchone()
    if valid:
        return tip
    fallback = db.execute(
        "SELECT MAX(node_id) FROM message_nodes WHERE session_id = ?", (row["id"],)
    ).fetchone()[0]
    return fallback


def _walk_chain(db: sqlite3.Connection, session_id: str, tip: int) -> List[sqlite3.Row]:
    """Return the root→tip chain of message_nodes rows for a session."""
    rows = db.execute(
        "SELECT node_id, parent_node_id, chat_message FROM message_nodes "
        "WHERE session_id = ?",
        (session_id,),
    ).fetchall()
    by_id = {r["node_id"]: r for r in rows}
    chain = []
    node = by_id.get(tip)
    seen = set()
    while node is not None and node["node_id"] not in seen:
        seen.add(node["node_id"])
        chain.append(node)
        parent = node["parent_node_id"]
        node = by_id.get(parent) if parent is not None else None
    chain.reverse()
    return chain

# ---------------------------------------------------------------------------
# Scanning
# ---------------------------------------------------------------------------


def scan_sessions() -> List[DevinSession]:
    db = _get_db()
    try:
        rows = db.execute(
            """
            SELECT s.id, s.working_directory, s.title, s.model, s.agent_mode,
                   s.created_at, s.last_activity_at, s.hidden, s.main_chain_id,
                   (SELECT COALESCE(SUM(LENGTH(m.chat_message)), 0)
                    FROM message_nodes m WHERE m.session_id = s.id) AS bytes
            FROM sessions s
            ORDER BY s.last_activity_at DESC
            """
        ).fetchall()
    except sqlite3.OperationalError:
        return []

    sessions = []
    for row in rows:
        tip = _chain_tip(db, row)
        chain_len = len(_walk_chain(db, row["id"], tip))
        sessions.append(DevinSession(
            session_id=row["id"],
            directory=row["working_directory"] or "",
            title=row["title"] or "",
            model=row["model"] or "",
            agent_mode=row["agent_mode"] or "",
            time_created=row["created_at"] or 0,
            time_updated=row["last_activity_at"] or row["created_at"] or 0,
            hidden=bool(row["hidden"]),
            message_count=chain_len,
            total_size=row["bytes"] or 0,
        ))
    return sessions


def scan_projects() -> List[DevinProject]:
    """Group sessions by working directory, mirroring the other tools'
    project-list view."""
    sessions = scan_sessions()
    by_dir = {}
    home = os.path.expanduser("~")
    for s in sessions:
        by_dir.setdefault(s.directory or UNKNOWN_PROJECT, []).append(s)

    projects = []
    for directory, sess in by_dir.items():
        display = directory
        if display != UNKNOWN_PROJECT and display.startswith(home):
            display = "~" + display[len(home):]
        sess.sort(key=lambda s: s.time_updated or 0, reverse=True)
        projects.append(DevinProject(
            display_name=display,
            sessions=sess,
            total_size=sum(s.total_size for s in sess),
        ))

    projects.sort(key=lambda p: p.total_size, reverse=True)
    return projects


def get_session_messages(session: DevinSession) -> List[dict]:
    """Return the user/assistant turns (with inline tool calls/results) for a
    session's active chain, oldest first."""
    db = _get_db()
    row = db.execute(
        "SELECT id, main_chain_id FROM sessions WHERE id = ?", (session.session_id,)
    ).fetchone()
    if not row:
        return []
    tip = _chain_tip(db, row)
    messages = []
    seen_ids = set()
    for node in _walk_chain(db, session.session_id, tip):
        try:
            msg = json.loads(node["chat_message"])
        except (json.JSONDecodeError, TypeError):
            continue
        role = msg.get("role", "?")
        meta = msg.get("metadata") or {}
        ts = meta.get("created_at", "")

        # Compaction/branching re-parents copies of earlier context nodes onto
        # the active chain — the same message_id can appear several times.
        # Render each real message once, at its first appearance.
        mid = msg.get("message_id")
        if mid:
            if mid in seen_ids:
                continue
            seen_ids.add(mid)

        if role == "user":
            text = msg.get("content", "")
            if isinstance(text, str) and text.strip():
                messages.append({"role": "USER", "text": text, "timestamp": ts})
            continue

        if role == "assistant":
            texts = []
            thinking = msg.get("thinking") or {}
            thought = thinking.get("thinking", "") if isinstance(thinking, dict) else ""
            content = msg.get("content", "")
            if isinstance(content, str) and content.strip():
                texts.append(content)
            for tc in msg.get("tool_calls") or []:
                if isinstance(tc, dict):
                    texts.append(format_tool_call(tc.get("name", "?"), tc.get("arguments", {})))
            if not texts:
                continue
            entry = {"role": "ASSISTANT", "text": "\n\n".join(texts), "timestamp": ts}
            if thought:
                entry["thinking"] = thought
            messages.append(entry)
            continue

        if role == "tool":
            text = format_tool_result(str(msg.get("content", "")))
            name = _tool_name_for_call(session, msg.get("tool_call_id"))
            header = f"[tool result] {name}\n" if name else ""
            body = text.split("\n", 1)[1] if "\n" in text else ""
            messages.append({"role": "TOOL", "text": (header + body) if body else "", "timestamp": ts})
            continue

        # system / other roles are skipped
    return messages


def _tool_name_for_call(session: DevinSession, call_id) -> str:
    """Recover a tool name from tool_call_state for a role=tool message."""
    if not call_id:
        return ""
    try:
        row = _get_db().execute(
            "SELECT tool_call_json FROM tool_call_state WHERE session_id = ? AND tool_call_id = ?",
            (session.session_id, call_id),
        ).fetchone()
    except sqlite3.OperationalError:
        return ""
    if not row or not row[0]:
        return ""
    try:
        return json.loads(row[0]).get("name", "")
    except (json.JSONDecodeError, AttributeError):
        return ""

# ---------------------------------------------------------------------------
# Deletion
# ---------------------------------------------------------------------------


def delete_session(session_id: str) -> dict:
    """Delete a session and every artifact scoped to it. Returns stats."""
    db = _get_db()
    stats = {table: 0 for table in _CHILD_TABLES}
    stats["session"] = 0
    stats["bytes"] = 0

    cur = db.execute("SELECT COALESCE(SUM(LENGTH(chat_message)), 0) FROM message_nodes WHERE session_id = ?", (session_id,))
    stats["bytes"] = cur.fetchone()[0] or 0

    for table in _CHILD_TABLES:
        cur = db.execute(f"DELETE FROM {table} WHERE session_id = ?", (session_id,))
        stats[table] = cur.rowcount

    cur = db.execute("DELETE FROM sessions WHERE id = ?", (session_id,))
    stats["session"] = cur.rowcount
    db.commit()

    lock_path = os.path.join(LOCK_DIR, session_id + ".lock")
    if os.path.isfile(lock_path):
        stats.setdefault("lock_file", 0)
        stats["lock_file"] = os.path.getsize(lock_path)
        try:
            os.remove(lock_path)
        except OSError:
            pass

    summary_path = os.path.join(SUMMARIES_DIR, session_id + ".md")
    if os.path.isfile(summary_path):
        stats.setdefault("summary_file", 0)
        stats["summary_file"] = os.path.getsize(summary_path)
        try:
            os.remove(summary_path)
        except OSError:
            pass
    transcript_path = os.path.join(TRANSCRIPTS_DIR, session_id + ".json")
    if os.path.isfile(transcript_path):
        stats.setdefault("transcript_file", 0)
        stats["transcript_file"] = os.path.getsize(transcript_path)
        try:
            os.remove(transcript_path)
        except OSError:
            pass

    return stats


def delete_sessions(session_ids: List[str]) -> dict:
    """Delete multiple sessions. Returns aggregate stats."""
    total = {"sessions": 0, "nodes": 0, "bytes": 0}
    for sid in session_ids:
        r = delete_session(sid)
        total["sessions"] += r["session"]
        total["nodes"] += r["message_nodes"]
        total["bytes"] += r["bytes"]
        total["bytes"] += r.get("lock_file", 0) + r.get("summary_file", 0) + r.get("transcript_file", 0)
    return total

# ---------------------------------------------------------------------------
# ACP agent sessions (Devin IDE as ACP hub)
# ---------------------------------------------------------------------------

_SESSIONINFO_PREFIX = "windsurf.acp.sessioninfo.session.acp/"
# Native Cascade sessions share the same sessioninfo table but WITHOUT the
# acp/ infix: `windsurf.acp.sessioninfo.session.{uuid}` with providerId
# "cascade". Transcripts are AES-256-GCM encrypted protobuf (CortexTrajectory)
# at ~/.codeium/windsurf/cascade/{uuid}.pb; Space refs are
# `vscode-cascade-editor:///cascade-{uuid}` (single dash).
_CASCADE_SESSIONINFO_PREFIX = "windsurf.acp.sessioninfo.session."
_CASCADE_DIR = os.path.expanduser("~/.codeium/windsurf/cascade")
_CASCADE_KEY = b"safeCodeiumworldKeYsecretBalloon"
_MESSAGE_STORE_KEY = "windsurf.acp.messageStore.index"

# Spaces (conversation folders in the Devin IDE sidebar)
_SPACE_META_KEY = "windsurfSpace.metadata"        # spaceId -> {title?, isGrouped?, isExplicit?, lastAccessed}
_SPACE_RES_KEY = "windsurfSpace.resourceToSpace"  # spaceId -> ["vscode-cascade-editor:///cascade-acp/{provider}/{sid}", ...]
_SPACE_REF_PREFIX = "vscode-cascade-editor:///cascade-acp/"
_CASCADE_SPACE_REF_PREFIX = "vscode-cascade-editor:///cascade-"

# Per-session ACP-store keys: windsurf.acp.session/{kind}/acp/{provider}/{sid}
_ACP_SESSION_KEYS_PREFIX = "windsurf.acp.session/"
_SPACE_WORKSPACE_PREFIX = "windsurfSpace.sessionWorkspace/acp/"


@dataclass
class AcpSession:
    session_id: str  # "{provider}/{sid}" — unique within the ACP store
    provider: str    # e.g. "deepseek-harness-acp", "claude-acp", "devin-cli"
    uuid: str        # names acp-messages/{uuid}.db, or cascade/{uuid}.pb
                     # for provider "cascade" ("" when no transcript)
    db_path: str
    directory: str
    title: str
    time_created: int = 0  # unix seconds
    time_updated: int = 0  # unix seconds
    message_count: int = 0
    total_size: int = 0
    ghost: bool = False  # registration keys with no sessioninfo row — Devin
                         # shows these as "ACP Session"/"Untitled session"
    is_archived: bool = False  # _meta["cognition.ai/isArchived"] in state.vscdb


@dataclass
class AcpProject:
    display_name: str
    sessions: List[AcpSession] = field(default_factory=list)
    total_size: int = 0


def _iso_to_epoch(ts: str) -> int:
    if not ts:
        return 0
    try:
        return int(datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp())
    except ValueError:
        return 0


def _get_state_db() -> Optional[sqlite3.Connection]:
    if not os.path.isfile(STATE_DB):
        return None
    con = sqlite3.connect(f"file:{STATE_DB}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    return con


def _acp_db_size(uuid: str) -> int:
    total = 0
    for suffix in (".db", ".db-wal", ".db-shm"):
        p = os.path.join(ACP_MESSAGES_DIR, uuid + suffix)
        if os.path.isfile(p):
            try:
                total += os.path.getsize(p)
            except OSError:
                pass
    return total


def _acp_message_count(uuid: str) -> int:
    """Row count from the transcript's own meta table (cheap), falling back
    to a COUNT(*) when the key is absent."""
    path = os.path.join(ACP_MESSAGES_DIR, uuid + ".db")
    if not os.path.isfile(path):
        return 0
    try:
        con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            tables = [r[0] for r in con.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")]
            if "meta" in tables:
                row = con.execute(
                    "SELECT value FROM meta WHERE key='message_count'").fetchone()
                if row:
                    try:
                        return int(row[0])
                    except (TypeError, ValueError):
                        pass
            if "messages" in tables:
                return con.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
        finally:
            con.close()
    except sqlite3.Error:
        pass
    return 0


# ---------------------------------------------------------------------------
# Native Cascade sessions (provider "cascade")
#
# Windsurf/Devin Cascade conversations are NOT ACP sessions: their sessioninfo
# key omits the acp/ infix (`windsurf.acp.sessioninfo.session.{uuid}`,
# providerId "cascade"), transcripts are AES-256-GCM encrypted protobuf
# (CortexTrajectory) at ~/.codeium/windsurf/cascade/{uuid}.pb, and Space refs
# are `vscode-cascade-editor:///cascade-{uuid}`. The key is hardcoded in the
# shipped language_server binary (verified via strings on
# extensions/windsurf/bin/language_server_macos_arm) and shared across all
# users — no keychain/secret is involved. Layout per file: 12-byte nonce ||
# ciphertext+tag, whole-file rewrite.
# ---------------------------------------------------------------------------

def _cascade_pb_path(uuid: str) -> str:
    return os.path.join(_CASCADE_DIR, uuid + ".pb")


def _cascade_decrypt(uuid: str) -> Optional[bytes]:
    """Decrypt a cascade .pb transcript. None when missing/unreadable (or the
    `cryptography` package is absent) — callers treat that as no transcript."""
    path = _cascade_pb_path(uuid)
    if not os.path.isfile(path):
        return None
    try:
        with open(path, "rb") as fh:
            raw = fh.read()
    except OSError:
        return None
    if len(raw) <= 12:
        return None
    try:
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    except ImportError:
        return None
    try:
        return AESGCM(_CASCADE_KEY).decrypt(raw[:12], raw[12:], None)
    except Exception:
        return None


def _pb_read_varint(buf: bytes, pos: int):
    result = 0
    shift = 0
    while True:
        b = buf[pos]
        pos += 1
        result |= (b & 0x7F) << shift
        if not b & 0x80:
            break
        shift += 7
    return result, pos


def _pb_parse(buf: bytes):
    """Minimal protobuf wire parser -> [(field, kind, value)]. kind is 'v'
    (varint), 'b' (bytes), '64' or '32'. Never raises on truncated input."""
    fields = []
    pos = 0
    n = len(buf)
    try:
        while pos < n:
            tag, pos = _pb_read_varint(buf, pos)
            field, wire = tag >> 3, tag & 7
            if wire == 0:
                v, pos = _pb_read_varint(buf, pos)
                fields.append((field, "v", v))
            elif wire == 1:
                fields.append((field, "64", buf[pos:pos + 8]))
                pos += 8
            elif wire == 2:
                ln, pos = _pb_read_varint(buf, pos)
                fields.append((field, "b", buf[pos:pos + ln]))
                pos += ln
            elif wire == 5:
                fields.append((field, "32", buf[pos:pos + 4]))
                pos += 4
            else:
                break
    except IndexError:
        pass
    return fields


def _cascade_step_time(step_meta: bytes) -> int:
    """Unix seconds from a step's f5 metadata (f1 = {f1: seconds, f2: nanos}).
    0 when absent/unparseable."""
    try:
        for sf, kind, sv in _pb_parse(step_meta):
            if sf == 1 and kind == "b":
                for q, w, e in _pb_parse(sv):
                    if q == 1 and w == "v":
                        return int(e)
    except Exception:
        pass
    return 0


def _cascade_parse_steps(plaintext: bytes) -> List[dict]:
    """Extract conversation turns from a decrypted CortexTrajectory.

    Step shape (field numbers verified against a live cascade .pb):
    top-level f2 = step; step f1 = step type, f5 = metadata/timestamps;
    f19 = user message (f2 = text), f20 = assistant (f1/f8 = text),
    f30 = system/error (f4 = text). Non-conversational steps (file context,
    checkpoints, planner metadata) carry none of f19/f20/f30 and are skipped.
    Tool calls in richer transcripts surface under the same f20/f30 payloads,
    so unknown subfields fall back to the longest printable string."""
    turns = []
    try:
        top = _pb_parse(plaintext)
    except Exception:
        return turns
    for field, kind, value in top:
        if field != 2 or kind != "b":
            continue
        try:
            step = {sf: (k, sv) for sf, k, sv in _pb_parse(value)}
        except Exception:
            continue
        t = step.get(1)
        step_type = t[1] if t and t[0] == "v" else 0
        meta = step.get(5)
        ts = ""
        if meta and meta[0] == "b":
            sec = _cascade_step_time(meta[1])
            if sec:
                try:
                    ts = datetime.fromtimestamp(sec, tz=timezone.utc).isoformat()
                except (ValueError, OverflowError):
                    pass
        role, text = "", ""
        if 19 in step and step[19][0] == "b":  # user message
            for q, w, e in _pb_parse(step[19][1]):
                if q == 2 and w == "b":
                    try:
                        text = e.decode("utf-8")
                    except UnicodeDecodeError:
                        continue
                    if text.strip():
                        role = "USER"
                        break
        elif 20 in step and step[20][0] == "b":  # assistant message
            best = ""
            for q, w, e in _pb_parse(step[20][1]):
                if w == "b":
                    try:
                        s = e.decode("utf-8")
                    except UnicodeDecodeError:
                        continue
                    if len(s) > len(best):
                        best = s
            if best.strip():
                role, text = "ASSISTANT", best
        elif 30 in step and step[30][0] == "b":  # system/error notice
            best = ""
            for q, w, e in _pb_parse(step[30][1]):
                if w == "b":
                    try:
                        s = e.decode("utf-8")
                    except UnicodeDecodeError:
                        continue
                    if len(s) > len(best):
                        best = s
            if best.strip():
                role, text = "TOOL", best
        if role and text.strip():
            turns.append({"role": role, "text": text, "timestamp": ts,
                          "_type": step_type})
    return turns


def _cascade_meta(plaintext: bytes) -> dict:
    """Top-level trajectory metadata: title (f10), cwd (first file:/// in
    f7.f1), cascade uuid (f6). All best-effort."""
    meta = {"title": "", "directory": "", "uuid": ""}
    try:
        top = _pb_parse(plaintext)
    except Exception:
        return meta
    for field, kind, value in top:
        if kind != "b":
            continue
        if field == 10:
            try:
                meta["title"] = value.decode("utf-8")
            except UnicodeDecodeError:
                pass
        elif field == 6:
            try:
                meta["uuid"] = value.decode("utf-8")
            except UnicodeDecodeError:
                pass
        elif field == 7 and not meta["directory"]:
            for q, w, e in _pb_parse(value):
                if q == 1 and w == "b":
                    try:
                        s = e.decode("utf-8", errors="replace")
                    except Exception:
                        continue
                    m = re.search(r"file:///([^\"\\]+)", s)
                    if m:
                        meta["directory"] = m.group(1)
                        break
    return meta


def _cascade_size(uuid: str) -> int:
    total = 0
    for suffix in (".pb", ".pb.archived"):
        p = os.path.join(_CASCADE_DIR, uuid + suffix)
        if os.path.isfile(p):
            try:
                total += os.path.getsize(p)
            except OSError:
                pass
    return total


def _cascade_message_count(uuid: str) -> int:
    pt = _cascade_decrypt(uuid)
    if pt is None:
        # Undecryptable (no cryptography lib?) — file exists, so count the
        # raw presence as 1 step rather than hiding the session entirely.
        return 1 if os.path.isfile(_cascade_pb_path(uuid)) else 0
    try:
        return len(_cascade_parse_steps(pt))
    except Exception:
        return 0


def get_cascade_messages(uuid: str) -> List[dict]:
    """Decrypted conversation turns for a cascade session, oldest first."""
    pt = _cascade_decrypt(uuid)
    if pt is None:
        return []
    try:
        return [{k: t[k] for k in ("role", "text", "timestamp")}
                for t in _cascade_parse_steps(pt)]
    except Exception:
        return []


def scan_acp_sessions() -> List[AcpSession]:
    """List every ACP session indexed by the Devin IDE. The sessioninfo keys
    are authoritative; transcripts with no index entry (orphaned .db files)
    are surfaced too so they remain visible and deletable. This is the full
    list including transcript-less husks/ghosts — the browser views
    (scan_acp_projects/scan_acp_spaces) filter those out via
    _has_viewable_transcript, while reconcile paths use the full list."""
    sessions = []
    seen_uuids = set()
    state = _get_state_db()
    if state is not None:
        uuid_by_ref = {}
        row = state.execute(
            "SELECT value FROM ItemTable WHERE key = ?", (_MESSAGE_STORE_KEY,)
        ).fetchone()
        if row:
            try:
                for ref, entry in json.loads(row[0]).items():
                    # index keys are "acp/{provider}/{sid}"; sessioninfo keys
                    # omit the leading "acp/"
                    uuid_by_ref[ref.split("/", 1)[1] if "/" in ref else ref] = entry.get("uuid", "")
            except (json.JSONDecodeError, AttributeError):
                pass

        rows = state.execute(
            "SELECT key, value FROM ItemTable WHERE key LIKE ?",
            (_SESSIONINFO_PREFIX + "%",),
        ).fetchall()
        for row in rows:
            ref = row["key"][len(_SESSIONINFO_PREFIX):]  # "{provider}/{sid}"
            try:
                info = json.loads(row["value"]).get("info") or {}
            except (json.JSONDecodeError, AttributeError):
                info = {}
            provider, _, sid = ref.partition("/")
            uuid = uuid_by_ref.get(ref, "")
            meta = info.get("_meta") or {}
            created = _iso_to_epoch(meta.get("cognition.ai/createdAt", ""))
            updated = _iso_to_epoch(info.get("updatedAt", ""))
            db_path = os.path.join(ACP_MESSAGES_DIR, uuid + ".db") if uuid else ""
            size = _acp_db_size(uuid) if uuid else 0
            count = _acp_message_count(uuid) if uuid else 0
            if uuid:
                seen_uuids.add(uuid)
            sessions.append(AcpSession(
                session_id=ref,
                provider=provider,
                uuid=uuid,
                db_path=db_path,
                directory=info.get("cwd", "") or "",
                title=(info.get("title") or "").strip(),
                time_created=created,
                time_updated=updated or created,
                message_count=count,
                total_size=size,
                is_archived=bool(meta.get("cognition.ai/isArchived")),
            ))

        # Ghost registrations: `windsurf.acp.session/*` keys (start times,
        # message counts, …) with no sessioninfo row. Devin rebuilds sidebar
        # stubs from these on restart — shown as "ACP Session" / "Untitled
        # session" — so they must be visible and deletable here too.
        start_times = {}
        counts = {}
        known_refs = {row["key"][len(_SESSIONINFO_PREFIX):] for row in rows}
        for row in state.execute(
            "SELECT key, value FROM ItemTable WHERE key LIKE ?",
            (_ACP_SESSION_KEYS_PREFIX + "%",),
        ).fetchall():
            tail = row["key"][len(_ACP_SESSION_KEYS_PREFIX):]
            parts = tail.split("/")
            # shape: {kind}/acp/{provider}/{sid} — e.g.
            # session_start_time/acp/deepseek-harness-acp/<uuid>
            if len(parts) < 4 or parts[-3] != "acp":
                continue
            ref = parts[-2] + "/" + parts[-1]
            if ref in known_refs:
                continue
            if "/session_start_time/" in row["key"]:
                start_times[ref] = row["value"]
            elif "/userMessageCount/" in row["key"]:
                try:
                    counts[ref] = int(row["value"])
                except (TypeError, ValueError):
                    pass
        ghost_refs = sorted(set(start_times) | set(counts))
        for ref in ghost_refs:
            provider, _, sid = ref.partition("/")
            uuid = uuid_by_ref.get(ref, "")
            sessions.append(AcpSession(
                session_id=ref,
                provider=provider,
                uuid=uuid,
                db_path=os.path.join(ACP_MESSAGES_DIR, uuid + ".db") if uuid else "",
                directory="",
                title="",
                time_created=_iso_to_epoch(start_times.get(ref, "")),
                time_updated=_iso_to_epoch(start_times.get(ref, "")),
                message_count=counts.get(ref, _acp_message_count(uuid) if uuid else 0),
                total_size=_acp_db_size(uuid) if uuid else 0,
                ghost=True,
            ))

        # Native Cascade sessions: same ItemTable, key WITHOUT the acp/
        # infix (`...session.{uuid}`, providerId "cascade"). Non-cascade
        # rows under this broader prefix are ignored.
        try:
            cascade_rows = state.execute(
                "SELECT key, value FROM ItemTable WHERE key LIKE ?",
                (_CASCADE_SESSIONINFO_PREFIX + "%",),
            ).fetchall()
        except sqlite3.Error:
            cascade_rows = []
        for row in cascade_rows:
            tail = row["key"][len(_CASCADE_SESSIONINFO_PREFIX):]
            if tail.startswith("acp/"):
                continue
            try:
                blob = json.loads(row["value"])
            except (json.JSONDecodeError, AttributeError):
                continue
            if not isinstance(blob, dict) or blob.get("providerId") != "cascade":
                continue
            info = blob.get("info") or {}
            uuid = tail
            seen_uuids.add("cascade:" + uuid)
            meta = info.get("_meta") or {}
            created = _iso_to_epoch(meta.get("cognition.ai/createdAt", ""))
            updated = _iso_to_epoch(info.get("updatedAt", ""))
            pb_path = _cascade_pb_path(uuid)
            # Prefer sessioninfo cwd/title, fall back to the trajectory's own
            # metadata (cwd is embedded as file:/// in f7).
            directory = info.get("cwd", "") or ""
            title = (info.get("title") or "").strip()
            if (not directory or not title) and os.path.isfile(pb_path):
                pt = _cascade_decrypt(uuid)
                if pt is not None:
                    try:
                        cm = _cascade_meta(pt)
                    except Exception:
                        cm = {}
                    directory = directory or cm.get("directory", "")
                    title = title or cm.get("title", "")
            count = _cascade_message_count(uuid)
            sessions.append(AcpSession(
                session_id=f"cascade/{uuid}",
                provider="cascade",
                uuid=uuid,
                db_path=pb_path,
                directory=directory,
                title=title,
                time_created=created,
                time_updated=updated or created,
                message_count=count,
                total_size=_cascade_size(uuid),
                is_archived=bool(meta.get("cognition.ai/isArchived")),
            ))
        state.close()

    # Orphaned transcript files with no sessioninfo/index entry.
    if os.path.isdir(ACP_MESSAGES_DIR):
        known_dbs = {s.uuid + ".db" for s in sessions if s.provider != "cascade" and s.uuid}
        for fname in sorted(os.listdir(ACP_MESSAGES_DIR)):
            if not fname.endswith(".db") or fname in known_dbs:
                continue
            uuid = fname[:-3]
            st = os.stat(os.path.join(ACP_MESSAGES_DIR, fname))
            sessions.append(AcpSession(
                session_id=f"orphan/{uuid}",
                provider="orphan",
                uuid=uuid,
                db_path=os.path.join(ACP_MESSAGES_DIR, fname),
                directory="",
                title="",
                time_created=int(st.st_birthtime) if hasattr(st, "st_birthtime") else 0,
                time_updated=int(st.st_mtime),
                message_count=_acp_message_count(uuid),
                total_size=_acp_db_size(uuid),
            ))

    # Orphaned cascade transcripts: .pb file with no sessioninfo row
    # (e.g. index wiped but files left behind). Surfaced as cascade/{uuid}
    # so they stay visible and deletable via the normal cascade path.
    if os.path.isdir(_CASCADE_DIR):
        known_cascade = {s.uuid for s in sessions if s.provider == "cascade" and s.uuid}
        for fname in sorted(os.listdir(_CASCADE_DIR)):
            if not fname.endswith(".pb") or fname.endswith(".pb.archived"):
                continue
            uuid = fname[:-3]
            if uuid in known_cascade:
                continue
            pb_path = os.path.join(_CASCADE_DIR, fname)
            try:
                st = os.stat(pb_path)
            except OSError:
                continue
            directory, title = "", ""
            pt = _cascade_decrypt(uuid)
            if pt is not None:
                try:
                    cm = _cascade_meta(pt)
                except Exception:
                    cm = {}
                directory, title = cm.get("directory", ""), cm.get("title", "")
            sessions.append(AcpSession(
                session_id=f"cascade/{uuid}",
                provider="cascade",
                uuid=uuid,
                db_path=pb_path,
                directory=directory,
                title=title,
                time_created=int(getattr(st, "st_birthtime", st.st_mtime)),
                time_updated=int(st.st_mtime),
                message_count=_cascade_message_count(uuid),
                total_size=_cascade_size(uuid),
            ))

    sessions.sort(key=lambda s: s.time_updated or 0, reverse=True)
    return sessions


def _has_viewable_transcript(s: AcpSession) -> bool:
    """Whether an ACP session has anything to open: a transcript file that
    exists with at least one message row. Index-only husks (no uuid),
    ghosts that only carry a registration count, and empty-DB husks/orphans
    (0 messages) all return False and are hidden from the browser views —
    they remain in scan_acp_sessions()/scan_acp_extras() for reconcile."""
    return bool(s.uuid and s.db_path and os.path.isfile(s.db_path)
                and s.message_count > 0)


def scan_acp_projects() -> List[AcpProject]:
    """Group ACP sessions by cwd — one project per working directory, with
    cwd-less sessions (incl. orphans) under "(unknown)".

    Only sessions with a readable, non-empty transcript are shown: index
    husks (no transcript file), empty-DB husks (0 messages), ghosts and
    orphans without content are hidden. They still exist in
    scan_acp_sessions()/scan_acp_extras() for the r/R reconcile paths."""
    sessions = [s for s in scan_acp_sessions() if _has_viewable_transcript(s)]
    by_dir = {}
    home = os.path.expanduser("~")
    for s in sessions:
        by_dir.setdefault(s.directory or UNKNOWN_PROJECT, []).append(s)

    projects = []
    for directory, sess in by_dir.items():
        display = directory
        if display != UNKNOWN_PROJECT and display.startswith(home):
            display = "~" + display[len(home):]
        projects.append(AcpProject(
            display_name=display,
            sessions=sess,
            total_size=sum(s.total_size for s in sess),
        ))

    projects.sort(key=lambda p: p.total_size, reverse=True)
    return projects


def get_acp_messages(session: AcpSession) -> List[dict]:
    """Render an ACP transcript: each `messages` row's payload is a JSON blob
    whose `content` holds ACP sessionUpdate chunks (text/resource chunks on
    message rows; title/rawInput/result on tool_call rows).

    Provider "cascade" sessions dispatch to the encrypted-protobuf decoder
    (get_cascade_messages) instead."""
    if session.provider == "cascade":
        if not session.uuid:
            return []
        return get_cascade_messages(session.uuid)
    if not session.uuid or not os.path.isfile(session.db_path):
        return []
    messages = []
    try:
        con = sqlite3.connect(f"file:{session.db_path}?mode=ro", uri=True)
    except sqlite3.Error:
        return messages
    try:
        rows = con.execute(
            "SELECT kind, payload FROM messages ORDER BY position"
        ).fetchall()
    except sqlite3.Error:
        return messages
    finally:
        con.close()

    for kind, payload in rows:
        try:
            blob = json.loads(payload)
        except (json.JSONDecodeError, TypeError):
            continue
        content = blob.get("content")
        chunks = content if isinstance(content, list) else []
        ts = ""
        raw_input = None
        tool_title = ""
        texts = []
        result_texts = []
        if isinstance(content, dict):
            ts = (content.get("_meta") or {}).get("cognition.ai/timestamp", "")
            tool_title = content.get("title", "")
            raw_input = content.get("rawInput")
            # tool_call rows keep their result chunks under this same
            # dict's own `content` key ([{"type":"content","content":{...}}])
            inner_list = content.get("content")
            if isinstance(inner_list, list):
                chunks = inner_list

        def harvest_text(node):
            if isinstance(node, dict) and node.get("type") == "text":
                t = node.get("text", "")
                if t.strip():
                    texts.append(t)

        for chunk in chunks:
            if not isinstance(chunk, dict):
                continue
            if chunk.get("type") == "content":
                inner = chunk.get("content")
                if isinstance(inner, dict) and inner.get("type") == "text":
                    t = inner.get("text", "")
                    if t.strip():
                        result_texts.append(t)
                continue
            inner = chunk.get("content")
            if isinstance(inner, dict) and inner.get("type") == "resource":
                res = inner.get("resource") or {}
                if isinstance(res, dict) and res.get("text"):
                    texts.append(res["text"])
            else:
                harvest_text(inner)

        if kind == "user_message":
            text = "\n".join(texts).strip()
            if text:
                messages.append({"role": "USER", "text": text, "timestamp": ts})
        elif kind == "agent_message":
            text = "\n".join(texts).strip()
            if text:
                messages.append({"role": "ASSISTANT", "text": text, "timestamp": ts})
        elif kind == "agent_thought":
            continue  # thinking blocks skipped, like pi.dev
        elif kind == "tool_call":
            name = (content.get("_meta") or {}).get("cognition.ai/inferenceToolName") if isinstance(content, dict) else None
            parts = [format_tool_call(name or tool_title or "?",
                                      raw_input if raw_input is not None else {})]
            result = "\n".join(result_texts).strip()
            if result:
                body = format_tool_result(result)
                parts.append(body.split("\n", 1)[1] if "\n" in body else "")
            messages.append({
                "role": "TOOL",
                "text": "\n".join(p for p in parts if p),
                "timestamp": ts,
            })
    return messages


def delete_acp_session(session: AcpSession) -> dict:
    """Delete an ACP session: transcript file(s), its sessioninfo row, its
    messageStore.index entry, every `windsurf.acp.session/*` registration key
    (start time, message count, summaryState — without these Devin rebuilds a
    stub entry on restart), and its Space ref.

    Provider "cascade" sessions take the native-cascade path instead:
    ~/.codeium/windsurf/cascade/{uuid}.pb (+ .pb.archived), the
    `...session.{uuid}` sessioninfo row, and the `cascade-{uuid}` Space ref.
    Cascade has no messageStore.index entry or acp registration keys."""
    stats = {"files_removed": 0, "bytes": 0, "index_entry": 0,
             "sessioninfo": 0, "session_keys": 0}

    if session.provider == "cascade":
        for suffix in (".pb", ".pb.archived"):
            p = os.path.join(_CASCADE_DIR, session.uuid + suffix)
            if session.uuid and os.path.isfile(p):
                try:
                    stats["bytes"] += os.path.getsize(p)
                    stats["files_removed"] += 1
                    os.remove(p)
                except OSError:
                    pass
        state = sqlite3.connect(STATE_DB)
        try:
            cur = state.execute(
                "DELETE FROM ItemTable WHERE key = ?",
                (_CASCADE_SESSIONINFO_PREFIX + session.uuid,),
            )
            stats["sessioninfo"] = cur.rowcount
            state.commit()
        finally:
            state.close()
        if session.session_id and not session.session_id.startswith("orphan/"):
            stats["space_ref_removed"] = 1 if remove_session_from_space(session) else 0
        return stats

    for suffix in (".db", ".db-wal", ".db-shm"):
        p = os.path.join(ACP_MESSAGES_DIR, session.uuid + suffix)
        if session.uuid and os.path.isfile(p):
            try:
                stats["bytes"] += os.path.getsize(p)
                stats["files_removed"] += 1
                os.remove(p)
            except OSError:
                pass

    state = sqlite3.connect(STATE_DB)
    try:
        cur = state.execute(
            "DELETE FROM ItemTable WHERE key = ?",
            (_SESSIONINFO_PREFIX + session.session_id,),
        )
        stats["sessioninfo"] = cur.rowcount
        # Every per-session registration key ends with "/acp/{provider}/{sid}"
        # (summaryState, session_start_time, userMessageCount, future kinds) —
        # sweep them all so nothing can resurrect the entry.
        ref_tail = "acp/" + session.session_id
        cur = state.execute(
            "DELETE FROM ItemTable WHERE key LIKE ? AND substr(key, -length(?)) = ?",
            (_ACP_SESSION_KEYS_PREFIX + "%", ref_tail, ref_tail),
        )
        stats["session_keys"] = cur.rowcount
        row = state.execute(
            "SELECT value FROM ItemTable WHERE key = ?", (_MESSAGE_STORE_KEY,)
        ).fetchone()
        if row:
            try:
                index = json.loads(row[0])
                if index.pop("acp/" + session.session_id, None) is not None:
                    stats["index_entry"] = 1
                    state.execute(
                        "UPDATE ItemTable SET value = ? WHERE key = ?",
                        (json.dumps(index), _MESSAGE_STORE_KEY),
                    )
            except json.JSONDecodeError:
                pass
        state.commit()
    finally:
        state.close()

    if session.session_id and not session.session_id.startswith("orphan/"):
        stats["space_ref_removed"] = 1 if remove_session_from_space(session) else 0
        ws_key = _SPACE_WORKSPACE_PREFIX + session.session_id
        try:
            s2 = sqlite3.connect(STATE_DB)
            try:
                cur = s2.execute("DELETE FROM ItemTable WHERE key = ?", (ws_key,))
                if cur.rowcount:
                    stats["workspace_ref_removed"] = cur.rowcount
                    s2.commit()
            finally:
                s2.close()
        except sqlite3.Error:
            pass

    return stats


def delete_acp_sessions(sessions: List[AcpSession]) -> dict:
    total = {"sessions": 0, "bytes": 0}
    for s in sessions:
        r = delete_acp_session(s)
        total["sessions"] += 1
        total["bytes"] += r["bytes"]
    return total


def _cli_session_ids() -> set:
    """Live CLI session ids from sessions.db."""
    try:
        db = _get_db()
        rows = db.execute("SELECT id FROM sessions").fetchall()
        return {r[0] for r in rows}
    except Exception:
        return set()


def scan_cli_extras() -> dict:
    """Summarise every CLI-side cache that can show conversations at startup.

    Devin resurfaces history from all of these; the DB alone is not the
    full picture. Orphaned files remain visible as startup artefacts even
    when sessions.db is empty.
    """
    live = _cli_session_ids()
    orphan_locks = []
    lock_bytes = 0
    if os.path.isdir(LOCK_DIR):
        for fname in os.listdir(LOCK_DIR):
            if not fname.endswith(".lock"):
                continue
            sid = fname[:-5]
            if sid not in live:
                fp = os.path.join(LOCK_DIR, fname)
                try:
                    lock_bytes += os.path.getsize(fp)
                except OSError:
                    pass
                orphan_locks.append(fname)
    orphan_transcripts = []
    transcript_bytes = 0
    if os.path.isdir(TRANSCRIPTS_DIR):
        for fname in os.listdir(TRANSCRIPTS_DIR):
            if not fname.endswith(".json"):
                continue
            sid = fname[:-5]
            if sid not in live:
                fp = os.path.join(TRANSCRIPTS_DIR, fname)
                try:
                    transcript_bytes += os.path.getsize(fp)
                except OSError:
                    pass
                orphan_transcripts.append(fname)
    summaries = []
    summary_bytes = 0
    if os.path.isdir(SUMMARIES_DIR):
        for fname in os.listdir(SUMMARIES_DIR):
            fp = os.path.join(SUMMARIES_DIR, fname)
            if os.path.isfile(fp):
                try:
                    summary_bytes += os.path.getsize(fp)
                except OSError:
                    pass
                summaries.append(fname)
    logs = []
    logs_bytes = 0
    if os.path.isdir(LOGS_DIR):
        for fname in os.listdir(LOGS_DIR):
            fp = os.path.join(LOGS_DIR, fname)
            if os.path.isfile(fp):
                try:
                    logs_bytes += os.path.getsize(fp)
                except OSError:
                    pass
                logs.append(fname)
    db_bytes = 0
    try:
        db_bytes = os.path.getsize(DB_PATH)
    except OSError:
        pass
    return {
        "live_sessions": len(live),
        "orphan_locks": orphan_locks,
        "orphan_locks_bytes": lock_bytes,
        "orphan_transcripts": orphan_transcripts,
        "orphan_transcripts_bytes": transcript_bytes,
        "summaries": summaries,
        "summaries_bytes": summary_bytes,
        "logs": logs,
        "logs_bytes": logs_bytes,
        "db_bytes": db_bytes,
    }


def reconcile_cli(delete_summaries: bool = False, delete_logs: bool = False) -> dict:
    """Delete orphaned CLI caches and VACUUM the DB when bloated.

    Always deletes orphan locks + orphan transcripts (1:1 with sessions
    and safe to sweep). Summaries and logs are only deleted when
    explicitly requested — they are useful diagnostics and not strictly
    session-scoped — so the TUI asks separately. Caller must have
    obtained user confirmation.
    """
    stats: dict = {"locks_removed": 0, "locks_bytes": 0,
                   "transcripts_removed": 0, "transcripts_bytes": 0,
                   "summaries_removed": 0, "summaries_bytes": 0,
                   "logs_removed": 0, "logs_bytes": 0,
                   "vacuumed": False, "vacuum_bytes": 0}
    extras = scan_cli_extras()
    for fname in extras["orphan_locks"]:
        fp = os.path.join(LOCK_DIR, fname)
        try:
            stats["locks_bytes"] += os.path.getsize(fp)
            os.remove(fp)
            stats["locks_removed"] += 1
        except OSError:
            pass
    for fname in extras["orphan_transcripts"]:
        fp = os.path.join(TRANSCRIPTS_DIR, fname)
        try:
            stats["transcripts_bytes"] += os.path.getsize(fp)
            os.remove(fp)
            stats["transcripts_removed"] += 1
        except OSError:
            pass
    if delete_summaries:
        for fname in extras["summaries"]:
            fp = os.path.join(SUMMARIES_DIR, fname)
            try:
                stats["summaries_bytes"] += os.path.getsize(fp)
                os.remove(fp)
                stats["summaries_removed"] += 1
            except OSError:
                pass
    if delete_logs:
        for fname in extras["logs"]:
            fp = os.path.join(LOGS_DIR, fname)
            try:
                stats["logs_bytes"] += os.path.getsize(fp)
                os.remove(fp)
                stats["logs_removed"] += 1
            except OSError:
                pass
    try:
        before = os.path.getsize(DB_PATH)
        live = extras["live_sessions"]
        if live == 0 and before > 5 * 1024 * 1024:
            global _conn
            if _conn is not None:
                try:
                    _conn.close()
                except Exception:
                    pass
                _conn = None
            con = sqlite3.connect(DB_PATH)
            try:
                con.execute("VACUUM")
                con.commit()
            finally:
                con.close()
            after = os.path.getsize(DB_PATH)
            stats["vacuumed"] = True
            stats["vacuum_bytes"] = before - after
    except Exception:
        pass
    return stats


def scan_acp_extras() -> dict:
    """Summarise ACP-side orphans not covered by the main scan.

    The main scan already surfaces orphan transcript DBs and ghosts, but
    dangling windsurfSpace.sessionWorkspace/acp/* keys have no dedicated
    row and are invisible to it — they keep dead conversations listed at
    startup until swept. Husks (0-msg sessions backed by an empty DB) are
    also reported here — they are what flash in the agent control centre
    toolbar at startup (sessionInfoCache rehydration) then disappear after
    live validation. See devin-decompiled/workbench/ylr/chunk_dVl.js
    sessionInfoCache and workbench/ylr.js acp-messages JUi (DIR="acp-messages").
    """
    live_ids = {s.session_id for s in scan_acp_sessions() if not s.session_id.startswith("orphan/")}
    ws_orphans = []
    legacy_keys = []
    state = _get_state_db()
    if state is not None:
        try:
            rows = state.execute(
                "SELECT key FROM ItemTable WHERE key LIKE ?", (_SPACE_WORKSPACE_PREFIX + "%",)
            ).fetchall()
            for (k,) in rows:
                sid = k[len(_SPACE_WORKSPACE_PREFIX):]
                if sid not in live_ids:
                    ws_orphans.append(k)
            # Legacy/decompiled-discovered keys that can hide stale sessions
            for lk in ("windsurf.acp.metadataCache", "windsurf.acp.eventLog.index",
                       "windsurf.acp.connectorRegistryCache"):
                row = state.execute("SELECT 1 FROM ItemTable WHERE key = ?", (lk,)).fetchone()
                if row:
                    legacy_keys.append(lk)
        finally:
            state.close()
    sessions = scan_acp_sessions()
    ghosts = [s for s in sessions if s.ghost]
    orphans = [s for s in sessions if s.session_id.startswith("orphan/")]
    husks = [s for s in sessions if s.message_count == 0 and not s.ghost and not s.session_id.startswith("orphan/")]
    # Per-workspace agentSessions model/state caches (workbench/ylr/chunk_Z1l.js)
    ws_caches = []
    import glob
    for ws_db in glob.glob(os.path.expanduser("~/Library/Application Support/Devin/User/workspaceStorage/*/state.vscdb")):
        try:
            c2 = sqlite3.connect(f"file:{ws_db}?mode=ro", uri=True)
            try:
                for k in ("agentSessions.model.cache", "agentSessions.state.cache",
                          "agentSessions.readDateBaseline2", "chat.ChatSessionStore.index"):
                    row = c2.execute("SELECT value FROM ItemTable WHERE key = ?", (k,)).fetchone()
                    if row and row[0] not in ("[]", "{}", '{"version":1,"entries":{}}', None, ""):
                        ws_caches.append((ws_db, k, row[0][:120]))
            finally:
                c2.close()
        except Exception:
            pass
    # acp-events dir (legacy, workbench/ylr/chunk_dVl.js _cleanupLegacyEventCache)
    acp_events_dir = os.path.join(DEVIN_APP_DIR, "User", "acp-events")
    acp_events_exists = os.path.isdir(acp_events_dir)
    return {
        "workspace_orphans": ws_orphans,
        "ghosts": ghosts,
        "orphan_dbs": orphans,
        "husks": husks,
        "husks_bytes": sum(s.total_size for s in husks),
        "legacy_keys": legacy_keys,
        "workspace_caches": ws_caches,
        "acp_events_exists": acp_events_exists,
        "acp_events_dir": acp_events_dir,
    }


def reconcile_acp(delete_husks: bool = False, delete_legacy: bool = False) -> dict:
    """Delete ACP-side orphans.

    - Always: dangling sessionWorkspace keys.
    - Optionally: husks (0-msg sessions that flash at startup) and legacy
      caches discovered in devin-decompiled (windsurf.acp.metadataCache,
      windsurf.acp.eventLog.index + User/acp-events, connectorRegistry).
      Bulk husk deletes are batched per-connection to avoid the TUI hang
      (452× sequential open/close held the UI thread). Caller must have
      obtained user confirmation for destructive deletes.
    """
    stats: dict = {"workspace_removed": 0, "husks_removed": 0, "husks_bytes": 0,
                   "legacy_removed": 0, "workspace_caches_cleared": 0}
    extras = scan_acp_extras()
    if extras["workspace_orphans"]:
        con = sqlite3.connect(STATE_DB)
        try:
            for k in extras["workspace_orphans"]:
                cur = con.execute("DELETE FROM ItemTable WHERE key = ?", (k,))
                stats["workspace_removed"] += cur.rowcount
            con.commit()
        finally:
            con.close()
    if delete_husks and extras["husks"]:
        # Build lookup for bulk messageStore.index rewrite and collect file deletes
        uuids_to_remove: set = set()
        for s in extras["husks"]:
            if s.uuid:
                uuids_to_remove.add(s.uuid)
        # Bulk-delete sessioninfo + registration keys in one transaction
        if extras["husks"]:
            con = sqlite3.connect(STATE_DB)
            try:
                for s in extras["husks"]:
                    # sessioninfo row (cascade rows live under the broader
                    # prefix without the acp/ infix)
                    if s.provider == "cascade":
                        cur = con.execute(
                            "DELETE FROM ItemTable WHERE key = ?",
                            (_CASCADE_SESSIONINFO_PREFIX + s.uuid,),
                        )
                    else:
                        cur = con.execute(
                            "DELETE FROM ItemTable WHERE key = ?",
                            (_SESSIONINFO_PREFIX + s.session_id,),
                        )
                    stats["husks_removed"] += 1 if cur.rowcount else 0
                    # per-session registration keys (session_start_time, userMessageCount, summaryState…)
                    ref_tail = "acp/" + s.session_id
                    con.execute(
                        "DELETE FROM ItemTable WHERE key LIKE ? AND substr(key, -length(?)) = ?",
                        (_ACP_SESSION_KEYS_PREFIX + "%", ref_tail, ref_tail),
                    )
                    # workspace binding for this session
                    con.execute("DELETE FROM ItemTable WHERE key = ?", (_SPACE_WORKSPACE_PREFIX + s.session_id,))
                # messageStore.index entry: rewrite blob once
                row = con.execute("SELECT value FROM ItemTable WHERE key = ?", (_MESSAGE_STORE_KEY,)).fetchone()
                if row:
                    try:
                        index = json.loads(row[0])
                        removed = 0
                        for key in list(index.keys()):
                            # index keys are "acp/{provider}/{sid}"
                            sid = key.split("/", 1)[1] if "/" in key else key
                            if sid in {s.session_id for s in extras["husks"]}:
                                index.pop(key, None)
                                removed += 1
                        if removed:
                            con.execute("UPDATE ItemTable SET value = ? WHERE key = ?",
                                        (json.dumps(index), _MESSAGE_STORE_KEY))
                    except json.JSONDecodeError:
                        pass
                con.commit()
            finally:
                con.close()
        # Bulk space-ref removal: rewrite blobs once per blob key
        if extras["husks"]:
            con = sqlite3.connect(STATE_DB)
            try:
                row = con.execute("SELECT value FROM ItemTable WHERE key = ?", (_SPACE_RES_KEY,)).fetchone()
                if row:
                    try:
                        res = json.loads(row[0])
                        husk_refs = set()
                        for s in extras["husks"]:
                            if s.provider == "cascade":
                                husk_refs.add(_CASCADE_SPACE_REF_PREFIX + s.uuid)
                            else:
                                husk_refs.add(_SPACE_REF_PREFIX + s.session_id)
                        changed = False
                        for sid, refs in list(res.items()):
                            if isinstance(refs, list):
                                before = len(refs)
                                refs[:] = [r for r in refs if r not in husk_refs]
                                if len(refs) != before:
                                    changed = True
                                    if not refs:
                                        # prune auto singleton
                                        meta_row = con.execute("SELECT value FROM ItemTable WHERE key = ?", (_SPACE_META_KEY,)).fetchone()
                                        if meta_row:
                                            try:
                                                meta = json.loads(meta_row[0])
                                                info = meta.get(sid)
                                                if info and not (info.get("isExplicit") or info.get("isGrouped")):
                                                    meta.pop(sid, None)
                                                    res.pop(sid, None)
                                                    con.execute("UPDATE ItemTable SET value = ? WHERE key = ?", (json.dumps(meta), _SPACE_META_KEY))
                                            except json.JSONDecodeError:
                                                pass
                        if changed:
                            con.execute("UPDATE ItemTable SET value = ? WHERE key = ?", (json.dumps(res), _SPACE_RES_KEY))
                            con.commit()
                    except json.JSONDecodeError:
                        pass
            finally:
                con.close()
        # Delete transcript files (ACP .db set or cascade .pb set)
        import glob as _glob
        for s in extras["husks"]:
            suffixes = ((".pb", ".pb.archived") if s.provider == "cascade"
                        else (".db", ".db-wal", ".db-shm"))
            base = _CASCADE_DIR if s.provider == "cascade" else ACP_MESSAGES_DIR
            for suffix in suffixes:
                p = os.path.join(base, s.uuid + suffix) if s.uuid else ""
                if p and os.path.isfile(p):
                    try:
                        stats["husks_bytes"] += os.path.getsize(p)
                        os.remove(p)
                    except OSError:
                        pass
        # Correct husks_removed if some had no uuid / already gone
        if stats["husks_removed"] == 0:
            stats["husks_removed"] = len(extras["husks"])
    if delete_legacy:
        # Legacy global keys
        if extras["legacy_keys"]:
            con = sqlite3.connect(STATE_DB)
            try:
                for k in extras["legacy_keys"]:
                    # Keep connectorRegistryCache unless explicitly stale — delete metadata/eventLog only
                    if k == "windsurf.acp.connectorRegistryCache":
                        continue
                    cur = con.execute("DELETE FROM ItemTable WHERE key = ?", (k,))
                    stats["legacy_removed"] += cur.rowcount
                con.commit()
            finally:
                con.close()
        if extras["acp_events_exists"]:
            import shutil
            try:
                shutil.rmtree(extras["acp_events_dir"])
                stats["legacy_removed"] += 1
            except OSError:
                pass
        # Per-workspace agentSessions/chat stores if they ever become non-empty
        import glob
        for ws_db, key, _ in extras["workspace_caches"]:
            try:
                c2 = sqlite3.connect(ws_db)
                try:
                    c2.execute("DELETE FROM ItemTable WHERE key = ?", (key,))
                    c2.commit()
                    stats["workspace_caches_cleared"] += 1
                finally:
                    c2.close()
            except Exception:
                pass
    return stats



# ---------------------------------------------------------------------------
# Source reconciliation (Devin ACP cache vs native agent stores)
# ---------------------------------------------------------------------------

# Providers whose sid is the native session id and can therefore be
# validated. Anything else is always skipped — never bulk-deleted on a
# guess. In particular:
# - "devin-cli" is NOT a cache of the CLI sessions.db: the IDE creates its
#   own devin-cli sessions (autocomplete, background runs) that never
#   appear there — only ~28/232 overlap — so CLI absence proves nothing
#   and sweeping on it would nuke live IDE state.
# - deepseek-harness-acp / summary-agent have no local native store here.
_SOURCE_PROVIDERS = ("claude-acp", "codex-acp", "opencode", "opencode-acp")

# Canonical CLI binary per provider. A provider is only reconciled when its
# tool is installed: without the tool nothing could have deleted sessions
# out-of-band, the Devin cache may be the only record left, and lingering
# data dirs from an uninstall must not read as authoritative.
_TOOL_BINARIES = {
    "claude-acp": ("claude",),
    "codex-acp": ("codex",),
    "opencode": ("opencode",),
    "opencode-acp": ("opencode",),
}

# Bundled locations for tools that ship inside a .app rather than on PATH
# (Codex ships inside ChatGPT.app). Checked in addition to _TOOL_BINARIES.
_TOOL_BUNDLED_PATHS = {
    "codex-acp": (
        "/Applications/ChatGPT.app/Contents/Resources/codex",
        os.path.expanduser("~/Applications/ChatGPT.app/Contents/Resources/codex"),
    ),
}


def _is_tool_installed(provider: str) -> bool:
    """Whether the provider's tool looks installed: CLI binary on PATH or
    a known bundled location present and executable."""
    import shutil
    for binary in _TOOL_BINARIES.get(provider, ()):
        if shutil.which(binary):
            return True
    for path in _TOOL_BUNDLED_PATHS.get(provider, ()):
        if os.path.isfile(path) and os.access(path, os.X_OK):
            return True
    return False

_CODEX_UUID_RE = re.compile(
    r"[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}"
)


def _native_claude_ids() -> Optional[set]:
    """Live Claude Code session ids: basenames of
    ~/.claude/projects/*/*.jsonl plus any cliSessionId the Desktop index
    points at. Returns None when the store is absent/unreadable — the
    caller must skip the provider, not delete it."""
    base = CLAUDE_PROJECTS_DIR
    if not os.path.isdir(base):
        return None
    try:
        entries = os.listdir(base)
    except OSError:
        return None
    ids = set()
    for entry in entries:
        d = os.path.join(base, entry)
        if not os.path.isdir(d):
            continue
        try:
            for fname in os.listdir(d):
                if fname.endswith(".jsonl"):
                    ids.add(fname[:-len(".jsonl")])
        except OSError:
            return None
    # Best-effort union: the file set above is authoritative (every
    # cliSessionId with a live transcript is already in it), so a partial
    # walk here can only shrink the union back towards the file set, never
    # below it — it cannot cause a false orphan.
    desk = CLAUDE_DESKTOP_SESSIONS_DIR
    if os.path.isdir(desk):
        for root, _, files in os.walk(desk):
            for fn in files:
                if not fn.endswith(".json"):
                    continue
                try:
                    with open(os.path.join(root, fn), errors="replace") as fh:
                        cid = json.load(fh).get("cliSessionId")
                    if cid:
                        ids.add(cid)
                except (OSError, ValueError, AttributeError):
                    continue
    return ids


def _native_codex_ids() -> Optional[set]:
    """Live Codex session ids: session_index.jsonl ∪ sessions/*.jsonl
    filenames ∪ app SQLite threads/catalog. Returns None when no source
    exists at all, or when any existing source fails to read — a partial
    set must never drive deletes (it would miss app-only threads)."""
    base = CODEX_DIR
    index = os.path.join(base, "session_index.jsonl")
    sessions_dir = os.path.join(base, "sessions")
    import glob
    state_dbs = sorted(glob.glob(os.path.join(base, "state_*.sqlite")))
    catalog = os.path.join(base, "sqlite", "codex-dev.db")
    if not (os.path.isfile(index) or os.path.isdir(sessions_dir)
            or state_dbs or os.path.isfile(catalog)):
        return None
    ids = set()
    if os.path.isfile(index):
        try:
            with open(index, errors="replace") as fh:
                for line in fh:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        sid = json.loads(line).get("id")
                    except (ValueError, AttributeError):
                        continue
                    if sid:
                        ids.add(sid)
        except OSError:
            return None
    if os.path.isdir(sessions_dir):
        walk_errors = []
        for root, _, files in os.walk(sessions_dir, onerror=walk_errors.append):
            for fn in files:
                if not fn.endswith(".jsonl"):
                    continue
                m = _CODEX_UUID_RE.search(fn)
                if m:
                    ids.add(m.group(0))
        if walk_errors:
            return None
    for db_path in state_dbs:
        try:
            con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
            try:
                ids.update(r[0] for r in con.execute("SELECT id FROM threads").fetchall() if r[0])
            finally:
                con.close()
        except sqlite3.Error:
            return None
    if os.path.isfile(catalog):
        try:
            con = sqlite3.connect(f"file:{catalog}?mode=ro", uri=True)
            try:
                ids.update(
                    r[0] for r in con.execute(
                        "SELECT thread_id FROM local_thread_catalog").fetchall() if r[0])
            finally:
                con.close()
        except sqlite3.Error:
            return None
    return ids


def _native_opencode_ids() -> Optional[set]:
    """Live OpenCode session ids from opencode.db. None when the DB is
    absent/unreadable."""
    path = OPENCODE_DB_PATH
    if not os.path.isfile(path):
        return None
    try:
        con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        try:
            return {r[0] for r in con.execute("SELECT id FROM session").fetchall() if r[0]}
        finally:
            con.close()
    except sqlite3.Error:
        return None


def _source_native_ids(provider: str) -> Optional[set]:
    if provider == "claude-acp":
        return _native_claude_ids()
    if provider == "codex-acp":
        return _native_codex_ids()
    if provider in ("opencode", "opencode-acp"):
        return _native_opencode_ids()
    return None


def reconcile_acp_with_sources(*, dry_run: bool = False,
                               known_sessions: Optional[List[AcpSession]] = None) -> dict:
    """Delete Devin-cached ACP sessions whose native session is gone.

    Each cached session_id is "{provider}/{sid}" where {sid} is the id in
    the agent's own store; when that store no longer contains {sid} (deleted
    out-of-band, e.g. via the agent's own cleaner) the Devin cache entry —
    sessioninfo row, registration keys, messageStore.index entry, transcript
    file, Space ref — is removed via delete_acp_session. Ghost
    registrations are covered too (same id shape, no sessioninfo row).

    Safety: a provider is only reconciled when its tool is installed
    (binary on PATH or known .app bundle) AND its native store is present
    and readable — either check failing means skip, never sweep. Unknown providers (no local
    store — deepseek-harness-acp, summary-agent) and transcript orphans
    ("orphan/…", owned by reconcile_acp) are likewise skipped. One
    provider's failure never blocks the rest. Caller must have obtained
    user confirmation for destructive deletes — except the startup sweep,
    which the user explicitly opted into as auto-delete.
    """
    sessions = known_sessions if known_sessions is not None else scan_acp_sessions()
    stats: dict = {"removed": 0, "bytes": 0, "by_provider": {},
                   "removed_ids": [], "skipped_providers": [], "errors": [],
                   "dry_run": dry_run}
    by_provider: dict = {}
    for s in sessions:
        if not s.session_id or "/" not in s.session_id:
            continue
        provider, _, sid = s.session_id.partition("/")
        if provider == "orphan" or not sid:
            continue
        by_provider.setdefault(provider, []).append(s)

    native_cache: dict = {}
    for provider, members in by_provider.items():
        if provider not in _SOURCE_PROVIDERS:
            stats["skipped_providers"].append(provider)
            continue
        if not _is_tool_installed(provider):
            stats["skipped_providers"].append(provider)
            continue
        if provider not in native_cache:
            try:
                native_cache[provider] = _source_native_ids(provider)
            except Exception as e:  # never let one provider break the rest
                stats["errors"].append(f"{provider}: {e}")
                native_cache[provider] = None
        native = native_cache[provider]
        if native is None:
            stats["skipped_providers"].append(provider)
            continue
        for s in members:
            sid = s.session_id.partition("/")[2]
            if sid in native:
                continue
            if dry_run:
                stats["removed"] += 1
                stats["by_provider"][provider] = stats["by_provider"].get(provider, 0) + 1
                stats["removed_ids"].append(s.session_id)
                continue
            try:
                r = delete_acp_session(s)
            except Exception as e:
                stats["errors"].append(f"{s.session_id}: {e}")
                continue
            stats["removed"] += 1
            stats["bytes"] += r.get("bytes", 0)
            stats["by_provider"][provider] = stats["by_provider"].get(provider, 0) + 1
            stats["removed_ids"].append(s.session_id)
    return stats


def wipe_archived_caches(*, dry_run: bool = False) -> dict:
    """Wipe every archived session-derived cache.

    CLI: rows where `sessions.hidden = 1` plus their child tables and
    session_locks/summaries/transcripts sidecars.  ACP: any
    `windsurf.acp.sessioninfo.session.*` whose info._meta
    `cognition.ai/isArchived` is truthy.  Preserves auth/config and
    non-archived sessions.  dry_run returns counts only.

    No-ops cleanly when nothing is archived.
    """
    acp_archived: List[AcpSession] = [s for s in scan_acp_sessions() if s.is_archived]

    cli_archived_ids: List[str] = []
    cli_archived_bytes = 0
    try:
        if os.path.isfile(DB_PATH):
            con2 = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
            try:
                ac = con2.execute("SELECT id FROM sessions WHERE hidden = 1").fetchall()
                cli_archived_ids = [r[0] for r in ac]
                for sid in cli_archived_ids:
                    try:
                        b = con2.execute(
                            "SELECT COALESCE(SUM(LENGTH(chat_message)),0) FROM message_nodes WHERE session_id=?",
                            (sid,),
                        ).fetchone()[0]
                        cli_archived_bytes += b or 0
                    except Exception:
                        pass
            finally:
                con2.close()
    except Exception:
        pass

    preview = {
        "cli_archived": len(cli_archived_ids),
        "cli_bytes": cli_archived_bytes,
        "acp_archived": len(acp_archived),
        "acp_bytes": sum(s.total_size for s in acp_archived),
    }
    if dry_run:
        return {"dry_run": True, "preview": preview, **preview, "archived": acp_archived, "cli_ids": cli_archived_ids}

    stats: dict = {"cli": {}, "acp": {},
                   "cli_archived": len(cli_archived_ids), "acp_archived": len(acp_archived)}

    # CLI archived
    if cli_archived_ids:
        try:
            global _conn
            if _conn is not None:
                try:
                    _conn.close()
                except Exception:
                    pass
                _conn = None
            con = sqlite3.connect(DB_PATH)
            try:
                for sid in cli_archived_ids:
                    for tbl in _CHILD_TABLES:
                        try:
                            con.execute(f"DELETE FROM {tbl} WHERE session_id=?", (sid,))
                        except Exception:
                            pass
                    con.execute("DELETE FROM sessions WHERE id=?", (sid,))
                con.commit()
                con.execute("VACUUM")
                con.commit()
            finally:
                con.close()
            for sid in cli_archived_ids:
                for pth in (os.path.join(LOCK_DIR, sid + ".lock"),
                            os.path.join(SUMMARIES_DIR, sid + ".md"),
                            os.path.join(TRANSCRIPTS_DIR, sid + ".json")):
                    try:
                        if os.path.isfile(pth):
                            os.remove(pth)
                    except OSError:
                        pass
            stats["cli"] = {"archived_removed": len(cli_archived_ids), "bytes": cli_archived_bytes}
        except Exception as e:
            stats["cli_error"] = str(e)
        # refresh cached connection
        try:
            _conn = None
        except Exception:
            pass
    else:
        stats["cli"] = {"archived_removed": 0, "bytes": 0}

    # ACP archived — reuse per-session deleter (handles DB, state.vscdb, messageStore, Space)
    removed = 0
    removed_bytes = 0
    for s in acp_archived:
        try:
            r = delete_acp_session(s)
            removed += 1
            removed_bytes += r.get("bytes", 0)
        except Exception:
            pass
    stats["acp"] = {"archived_removed": removed, "bytes": removed_bytes}
    return stats


def wipe_all_caches(*, dry_run: bool = False) -> dict:
    """Fully wipe every session-derived cache so Devin repopulates on restart.

    Preserves auth/config: credentials.toml, mcp/, plugins/, app_state.json,
    installation_id, trusted_workspaces.json (CLI) and secret://windsurf_auth.*,
    codeium.windsurf, memento/*, workbench.* (IDE). Every destructive step is
    bulk-batched. With dry_run=True nothing is deleted — counts are returned for
    the confirm dialog / --dry-run.
    """
    cli = scan_cli_extras()
    acp = scan_acp_extras()
    # IDE counts for dry_run
    import sqlite3 as _sql
    ide_counts: dict = {}
    try:
        con = _get_state_db()
        if con is not None:
            try:
                ide_counts["sessioninfo"] = con.execute("SELECT count(*) FROM ItemTable WHERE key LIKE ?", (_CASCADE_SESSIONINFO_PREFIX + "%",)).fetchone()[0]
                ide_counts["session_keys"] = con.execute("SELECT count(*) FROM ItemTable WHERE key LIKE ?", (_ACP_SESSION_KEYS_PREFIX + "%",)).fetchone()[0]
                row = con.execute("SELECT value FROM ItemTable WHERE key=?", (_MESSAGE_STORE_KEY,)).fetchone()
                try:
                    ide_counts["messageStore"] = len(__import__("json").loads(row[0])) if row and row[0] else 0
                except Exception:
                    ide_counts["messageStore"] = 0
                ide_counts["workspace_bindings"] = con.execute("SELECT count(*) FROM ItemTable WHERE key LIKE ?", (_SPACE_WORKSPACE_PREFIX + "%",)).fetchone()[0]
            finally:
                con.close()
    except Exception:
        pass
    acp_files = 0
    cascade_files = 0
    try:
        import glob as _glob
        acp_files = len(_glob.glob(os.path.join(ACP_MESSAGES_DIR, "*.db")))
        cascade_files = len(_glob.glob(os.path.join(_CASCADE_DIR, "*.pb")))
    except Exception:
        pass
    preview = {
        "cli": cli,
        "acp": acp,
        "ide_counts": ide_counts,
        "acp_files": acp_files,
        "cascade_files": cascade_files,
    }
    if dry_run:
        return {"dry_run": True, "preview": preview,
                "cli_db_bytes": cli.get("db_bytes", 0),
                "cli_locks": len(cli.get("orphan_locks", [])),
                "cli_transcripts": len(cli.get("orphan_transcripts", [])),
                "cli_summaries": len(cli.get("summaries", [])),
                "cli_logs": len(cli.get("logs", [])),
                "acp_husks": len(acp.get("husks", [])),
                "acp_total_sessions": len(acp.get("husks", [])) + len(acp.get("ghosts", [])) + len(acp.get("orphan_dbs", [])),
                **{k: v for k, v in ide_counts.items()},
                "acp_files": acp_files,
                "cascade_files": cascade_files}

    stats: dict = {"cli": {}, "acp": {},
                   "cli_db_bytes_before": cli.get("db_bytes", 0),
                   "acp_files_before": acp_files,
                   "cascade_files_before": cascade_files}

    # CLI: truncate DB + remove all sidecar files + VACUUM + tip_index
    try:
        # Close cached connection before exclusive work
        global _conn
        if _conn is not None:
            try:
                _conn.close()
            except Exception:
                pass
            _conn = None
        # Truncate all session-derived tables
        if os.path.isfile(DB_PATH):
            con = _sql.connect(DB_PATH)
            try:
                for tbl in _CHILD_TABLES:
                    try:
                        con.execute(f"DELETE FROM {tbl}")
                    except Exception:
                        pass
                try:
                    con.execute("DELETE FROM sessions")
                except Exception:
                    pass
                con.commit()
                con.execute("VACUUM")
                con.commit()
            finally:
                con.close()
        # Remove sidecar files (guarded to our own dirs)
        import glob as _glob, shutil
        from common import is_within as _is_within
        for pattern in [os.path.join(LOCK_DIR, "*.lock"),
                        os.path.join(TRANSCRIPTS_DIR, "*.json"),
                        os.path.join(SUMMARIES_DIR, "*"),
                        os.path.join(LOGS_DIR, "*")]:
            for fp in _glob.glob(pattern):
                if not _is_within(os.path.dirname(pattern.replace("*","").replace("*.","")), fp) and not fp.startswith(os.path.dirname(pattern).replace("*","")):
                    # Fallback guard: only delete inside our known roots
                    if not any(fp.startswith(d) for d in (LOCK_DIR, TRANSCRIPTS_DIR, SUMMARIES_DIR, LOGS_DIR)):
                        continue
                try:
                    if os.path.isfile(fp):
                        os.remove(fp)
                    elif os.path.isdir(fp):
                        shutil.rmtree(fp)
                except OSError:
                    pass
        # Reset tip_index
        tip = os.path.join(DEVIN_DIR, "cli", "tip_index")
        try:
            if os.path.isfile(tip):
                with open(tip, "w") as fh:
                    fh.write("0")
        except OSError:
            pass
        stats["cli"] = reconcile_cli(delete_summaries=True, delete_logs=True)
        # reconcile_cli already vacuumed if needed, but we did above too
    except Exception as e:
        stats["cli_error"] = str(e)

    # IDE: bulk wipe ACP caches in single transactions
    try:
        # acp-messages files
        import glob as _glob
        removed_files = 0
        removed_bytes = 0
        for fp in _glob.glob(os.path.join(ACP_MESSAGES_DIR, "*.db")):
            for suf in (".db", ".db-wal", ".db-shm"):
                pth = fp[:-3] + suf if fp.endswith(".db") else fp + suf
                if os.path.isfile(pth):
                    try:
                        removed_bytes += os.path.getsize(pth)
                        os.remove(pth)
                        if suf == ".db":
                            removed_files += 1
                    except OSError:
                        pass
        stats["acp"]["files_removed"] = removed_files
        stats["acp"]["bytes"] = removed_bytes
        # Native cascade transcripts (encrypted .pb, no wal/shm sidecars)
        removed_cascade = 0
        for fp in _glob.glob(os.path.join(_CASCADE_DIR, "*.pb")):
            for pth in (fp, fp + ".archived"):
                if os.path.isfile(pth):
                    try:
                        removed_bytes += os.path.getsize(pth)
                        os.remove(pth)
                        if pth == fp:
                            removed_cascade += 1
                    except OSError:
                        pass
        stats["acp"]["files_removed"] += removed_cascade
        stats["acp"]["bytes"] = removed_bytes
        stats["acp"]["cascade_files_removed"] = removed_cascade
        con = _sql.connect(STATE_DB)
        try:
            # sessioninfo rows (broader prefix covers acp/ and cascade rows)
            cur = con.execute("DELETE FROM ItemTable WHERE key LIKE ?", (_CASCADE_SESSIONINFO_PREFIX + "%",))
            stats["acp"]["sessioninfo"] = cur.rowcount
            # registration keys
            cur = con.execute("DELETE FROM ItemTable WHERE key LIKE ?", (_ACP_SESSION_KEYS_PREFIX + "%",))
            stats["acp"]["session_keys"] = cur.rowcount
            # messageStore index -> empty object
            con.execute("UPDATE ItemTable SET value=? WHERE key=?", (__import__("json").dumps({}), _MESSAGE_STORE_KEY))
            # workspace bindings
            cur = con.execute("DELETE FROM ItemTable WHERE key LIKE ?", (_SPACE_WORKSPACE_PREFIX + "%",))
            stats["acp"]["workspace_bindings"] = cur.rowcount
            # Space refs: strip cascade-acp AND native cascade- refs (the
            # shorter cascade- prefix matches both — prune empty singletons)
            row = con.execute("SELECT value FROM ItemTable WHERE key=?", (_SPACE_RES_KEY,)).fetchone()
            if row:
                try:
                    res = __import__("json").loads(row[0])
                    changed = False
                    for sid, refs in list(res.items()):
                        if isinstance(refs, list):
                            new_refs = [r for r in refs if not r.startswith(_CASCADE_SPACE_REF_PREFIX)]
                            if len(new_refs) != len(refs):
                                changed = True
                                if new_refs:
                                    res[sid] = new_refs
                                else:
                                    # prune singleton space
                                    res.pop(sid, None)
                                    meta_row = con.execute("SELECT value FROM ItemTable WHERE key=?", (_SPACE_META_KEY,)).fetchone()
                                    if meta_row:
                                        try:
                                            meta = __import__("json").loads(meta_row[0])
                                            if sid in meta and not (meta[sid].get("isExplicit") or meta[sid].get("isGrouped")):
                                                meta.pop(sid, None)
                                                con.execute("UPDATE ItemTable SET value=? WHERE key=?", (__import__("json").dumps(meta), _SPACE_META_KEY))
                                        except Exception:
                                            pass
                    if changed:
                        con.execute("UPDATE ItemTable SET value=? WHERE key=?", (__import__("json").dumps(res), _SPACE_RES_KEY))
                except Exception:
                    pass
            # legacy keys (except connectorRegistryCache)
            for lk in ("windsurf.acp.metadataCache", "windsurf.acp.eventLog.index"):
                cur = con.execute("DELETE FROM ItemTable WHERE key=?", (lk,))
                stats["acp"].setdefault("legacy_removed", 0)
                stats["acp"]["legacy_removed"] += cur.rowcount
            con.commit()
        finally:
            con.close()
        # acp-events dir
        acp_events_dir = os.path.join(DEVIN_APP_DIR, "User", "acp-events")
        if os.path.isdir(acp_events_dir):
            import shutil
            try:
                shutil.rmtree(acp_events_dir)
                stats["acp"]["acp_events_removed"] = 1
            except OSError:
                pass
        # per-workspace agentSessions caches
        ws_cleared = 0
        for ws_db in _glob.glob(os.path.expanduser("~/Library/Application Support/Devin/User/workspaceStorage/*/state.vscdb")):
            try:
                c2 = _sql.connect(ws_db)
                try:
                    for k in ("agentSessions.model.cache", "agentSessions.state.cache", "agentSessions.readDateBaseline2", "chat.ChatSessionStore.index"):
                        c2.execute("DELETE FROM ItemTable WHERE key=?", (k,))
                    c2.commit()
                    ws_cleared += 1
                finally:
                    c2.close()
            except Exception:
                pass
        stats["acp"]["workspace_caches_cleared"] = ws_cleared
        # Also sweep any remaining husks/ghosts via bulk (already covered, but ensure)
        try:
            r = reconcile_acp(delete_husks=True, delete_legacy=True)
            stats["acp"]["reconcile_sweep"] = r
        except Exception:
            pass
    except Exception as e:
        stats["acp_error"] = str(e)

    return stats

# ---------------------------------------------------------------------------
# Spaces (conversation folders in the Devin IDE)
# ---------------------------------------------------------------------------


@dataclass
class DevinSpace:
    space_id: str
    title: str = ""          # explicit name, often absent
    is_explicit: bool = False
    is_grouped: bool = False
    time_accessed: int = 0   # unix ms (as stored)
    sessions: List[AcpSession] = field(default_factory=list)

    @property
    def total_size(self) -> int:
        return sum(s.total_size for s in self.sessions)

    @property
    def display_name(self) -> str:
        if self.title:
            return self.title
        # Derive a label from the members' common working directory
        dirs = {s.directory for s in self.sessions if s.directory}
        if len(dirs) == 1:
            d = dirs.pop()
            home = os.path.expanduser("~")
            return ("~" + d[len(home):]) if d.startswith(home) else d
        if self.sessions:
            return f"{self.sessions[0].title.strip() or 'Untitled'} +{max(0, len(self.sessions) - 1)}"
        return "(empty space)"


def scan_acp_spaces(known_sessions: Optional[List[AcpSession]] = None) -> List[DevinSpace]:
    """Return the *real* spaces — those the user grouped explicitly or that
    hold more than one conversation. Auto-created per-conversation singleton
    spaces (the overwhelming majority) are skipped. Members are resolved to
    known AcpSessions; refs with no matching session (deleted transcript,
    native cascade session) are dropped, as are sessions without a
    viewable transcript (see _has_viewable_transcript) — spaces left empty
    by that filter are skipped."""
    state = _get_state_db()
    if state is None:
        return []
    try:
        def _load(key):
            row = state.execute("SELECT value FROM ItemTable WHERE key = ?", (key,)).fetchone()
            try:
                return json.loads(row[0]) if row else {}
            except (json.JSONDecodeError, TypeError):
                return {}

        meta = _load(_SPACE_META_KEY)
        res = _load(_SPACE_RES_KEY)
    finally:
        state.close()

    by_sid = {}
    if known_sessions is None:
        known_sessions = scan_acp_sessions()
    for s in known_sessions:
        by_sid[s.session_id] = s

    spaces = []
    for space_id, info in meta.items():
        if not isinstance(info, dict):
            continue
        explicit = bool(info.get("isExplicit"))
        grouped = bool(info.get("isGrouped"))
        refs = res.get(space_id) or []
        members = []
        for ref in refs:
            if not isinstance(ref, str):
                continue
            sid = None
            if ref.startswith(_SPACE_REF_PREFIX):
                sid = ref[len(_SPACE_REF_PREFIX):]
            elif ref.startswith(_CASCADE_SPACE_REF_PREFIX):
                # Native cascade: `.../cascade-{uuid}` -> "cascade/{uuid}".
                # (Checked second: every cascade-acp ref also starts with
                # the shorter cascade- prefix.)
                tail = ref[len(_CASCADE_SPACE_REF_PREFIX):]
                if tail.startswith("acp/"):
                    continue
                sid = "cascade/" + tail
            if sid and sid in by_sid and _has_viewable_transcript(by_sid[sid]):
                members.append(by_sid[sid])
        if not members:
            continue
        if not explicit and not grouped and len(members) < 2:
            continue
        spaces.append(DevinSpace(
            space_id=space_id,
            title=str(info.get("title") or ""),
            is_explicit=explicit,
            is_grouped=grouped,
            time_accessed=int(info.get("lastAccessed") or 0),
            sessions=members,
        ))

    spaces.sort(key=lambda sp: sp.time_accessed or 0, reverse=True)
    return spaces


def ungroup_acp_space(space: DevinSpace) -> dict:
    """Remove a space's own entries (metadata + resource refs) from the IDE
    blobs WITHOUT touching the member conversations — they stay and simply
    fall back to directory grouping."""
    stats = {"sessions_kept": len(space.sessions), "space_removed": 0}

    state = sqlite3.connect(STATE_DB)
    try:
        row = state.execute(
            "SELECT value FROM ItemTable WHERE key = ?", (_SPACE_META_KEY,)
        ).fetchone()
        if row:
            try:
                meta = json.loads(row[0])
                if meta.pop(space.space_id, None) is not None:
                    stats["space_removed"] = 1
                    state.execute(
                        "UPDATE ItemTable SET value = ? WHERE key = ?",
                        (json.dumps(meta), _SPACE_META_KEY),
                    )
            except json.JSONDecodeError:
                pass
        row = state.execute(
            "SELECT value FROM ItemTable WHERE key = ?", (_SPACE_RES_KEY,)
        ).fetchone()
        if row:
            try:
                res = json.loads(row[0])
                if res.pop(space.space_id, None) is not None:
                    stats["space_removed"] += 1
                    state.execute(
                        "UPDATE ItemTable SET value = ? WHERE key = ?",
                        (json.dumps(res), _SPACE_RES_KEY),
                    )
            except json.JSONDecodeError:
                pass
        state.commit()
    finally:
        state.close()
    return stats


def remove_session_from_space(session: AcpSession) -> bool:
    """Drop a deleted session's ref from whichever space held it, so the
    space view never lists ghosts."""
    if session.provider == "cascade":
        refs_to_drop = {_CASCADE_SPACE_REF_PREFIX + session.uuid}
    else:
        refs_to_drop = {_SPACE_REF_PREFIX + session.session_id}
    state = sqlite3.connect(STATE_DB)
    try:
        row = state.execute(
            "SELECT value FROM ItemTable WHERE key = ?", (_SPACE_RES_KEY,)
        ).fetchone()
        if not row:
            return False
        try:
            res = json.loads(row[0])
        except json.JSONDecodeError:
            return False
        changed = False
        for sid, refs in list(res.items()):
            if not isinstance(refs, list):
                continue
            hit = refs_to_drop & set(refs)
            if not hit:
                continue
            for ref in hit:
                refs.remove(ref)
            changed = True
            # an auto-created singleton left empty is dead weight — drop it
            info = None
            meta_row = state.execute(
                "SELECT value FROM ItemTable WHERE key = ?", (_SPACE_META_KEY,)
            ).fetchone()
            if meta_row:
                try:
                    meta = json.loads(meta_row[0])
                    info = meta.get(sid)
                    if info and not (info.get("isExplicit") or info.get("isGrouped")) \
                            and not [r for r in refs if r not in refs_to_drop]:
                        meta.pop(sid, None)
                        res.pop(sid, None)
                        state.execute(
                            "UPDATE ItemTable SET value = ? WHERE key = ?",
                            (json.dumps(meta), _SPACE_META_KEY),
                        )
                except json.JSONDecodeError:
                    pass
        if changed:
            state.execute(
                "UPDATE ItemTable SET value = ? WHERE key = ?",
                (json.dumps(res), _SPACE_RES_KEY),
            )
            state.commit()
        return changed
    finally:
        state.close()
