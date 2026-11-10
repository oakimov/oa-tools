"""Codex CLI + Codex/ChatGPT desktop app session data model, scanning, and
deletion logic.

CLI storage is flat JSONL under ~/.codex/sessions/, indexed by
~/.codex/session_index.jsonl and ~/.codex/history.jsonl. Each session file
starts with a `session_meta` (or `turn_context`) event carrying the working
directory the session ran in — that's used here to group sessions into
"projects", mirroring how Claude Code and Cursor group by project folder.

The Codex / ChatGPT desktop app keeps a parallel copy of the same threads in
SQLite under ~/.codex/ (state_*.sqlite, thread_history_*.sqlite,
sqlite/codex-dev.db, plus goals/queue/memories DBs and
.codex-global-state.json). Deleting only the CLI JSONL leaves those rows in
place and the sessions reappear in the app sidebar — so every scan merges both
stores and every delete clears both.
"""

import glob
import json
import os
import re
import shutil
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import List, Optional, Tuple

from common import format_tool_call, format_tool_result
from transcript_ir import Transcript, TranscriptMessage

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

CODEX_DIR = os.path.expanduser("~/.codex")
SESSION_INDEX = os.path.join(CODEX_DIR, "session_index.jsonl")
HISTORY_FILE = os.path.join(CODEX_DIR, "history.jsonl")
SESSIONS_DIR = os.path.join(CODEX_DIR, "sessions")
GLOBAL_STATE_FILE = os.path.join(CODEX_DIR, ".codex-global-state.json")
VISUALIZATIONS_DIR = os.path.join(CODEX_DIR, "visualizations")
APP_CATALOG_DB = os.path.join(CODEX_DIR, "sqlite", "codex-dev.db")

UNKNOWN_PROJECT = "(unknown)"


def _latest_versioned_db(prefix: str) -> Optional[str]:
    """Pick the highest-numbered ``{prefix}_N.sqlite`` under ~/.codex/."""
    matches = sorted(
        glob.glob(os.path.join(CODEX_DIR, f"{prefix}_*.sqlite")),
        key=lambda p: int(re.search(r"_(\d+)\.sqlite$", p).group(1))
        if re.search(r"_(\d+)\.sqlite$", p) else -1,
    )
    return matches[-1] if matches else None


def _state_db() -> Optional[str]:
    return _latest_versioned_db("state")


def _thread_history_db() -> Optional[str]:
    return _latest_versioned_db("thread_history")


def _goals_db() -> Optional[str]:
    return _latest_versioned_db("goals")


def _queue_db() -> Optional[str]:
    return _latest_versioned_db("queue")


def _memories_db() -> Optional[str]:
    return _latest_versioned_db("memories")

# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------


@dataclass
class CodexSession:
    session_id: str
    thread_name: str
    updated_at: str            # iso timestamp from session_index / app DB
    history_count: int = 0     # user message count in history.jsonl
    file_size: int = 0         # bytes of the session jsonl on disk
    file_path: str = ""        # path to the session file, if found
    orphan_file: bool = False  # has file on disk but no index entry
    orphan_index: bool = False  # has index entry but no file on disk
    created_at: str = ""       # extracted from filename if available
    cwd: str = ""              # working directory the session ran in
    in_app_db: bool = False    # present in Codex/ChatGPT app SQLite stores
    app_only: bool = False     # app DB only — no CLI index and no rollout file
    source: str = ""           # cli / vscode / chatgpt / … from app DB


@dataclass
class CodexProject:
    display_name: str
    sessions: List[CodexSession] = field(default_factory=list)
    total_size: int = 0


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def parse_ts(s: str) -> Optional[datetime]:
    if not s:
        return None
    for fmt in ("%Y-%m-%dT%H:%M:%S.%fZ", "%Y-%m-%dT%H:%M:%SZ",
                "%Y-%m-%dT%H:%M:%S.%f", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(s.rstrip("Z"), fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def _extract_session_id_from_filename(name: str) -> Optional[str]:
    m = re.search(r'([a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12})', name)
    return m.group(1) if m else None


def _extract_created_from_filename(name: str) -> str:
    m = re.search(r'(\d{4}-\d{2}-\d{2}T\d{2}-\d{2}-\d{2})', name)
    if m:
        return m.group(1).replace("-", ":", 2).replace("-", ":", 2).replace("-", ":")  # T00-00-00 -> T00:00:00
    return ""


def _extract_cwd(path: str) -> str:
    """Read the working directory from a session file's leading meta lines."""
    try:
        with open(path, "r", errors="replace") as f:
            for _ in range(5):
                line = f.readline()
                if not line:
                    break
                try:
                    obj = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if obj.get("type") in ("session_meta", "turn_context"):
                    cwd = obj.get("payload", {}).get("cwd")
                    if cwd:
                        return cwd
    except OSError:
        pass
    return ""


def _epoch_to_iso(seconds: Optional[float]) -> str:
    if not seconds:
        return ""
    try:
        return datetime.fromtimestamp(float(seconds), tz=timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%S.%fZ"
        )
    except (OSError, OverflowError, ValueError):
        return ""


def _connect_db(path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(path, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=5000")
    return conn


# ---------------------------------------------------------------------------
# Scanning
# ---------------------------------------------------------------------------

def _read_jsonl(path: str) -> List[dict]:
    if not os.path.isfile(path):
        return []
    entries = []
    with open(path) as f:
        for line in f:
            line = line.strip()
            if line:
                try:
                    entries.append(json.loads(line))
                except json.JSONDecodeError:
                    pass
    return entries


def _write_jsonl(path: str, entries: List[dict]) -> None:
    with open(path, "w") as f:
        for e in entries:
            f.write(json.dumps(e, ensure_ascii=False) + "\n")


def _scan_app_threads() -> dict:
    """Return session_id -> metadata from Codex/ChatGPT app SQLite stores.

    Primary source is state_*.sqlite ``threads`` (local CLI/IDE sessions the
    app indexes). ``sqlite/codex-dev.db`` ``local_thread_catalog`` adds any
    catalog-only rows (notably ChatGPT cloud threads mirrored into the app).
    """
    by_id: dict = {}

    state_path = _state_db()
    if state_path and os.path.isfile(state_path):
        try:
            conn = _connect_db(state_path)
            try:
                rows = conn.execute(
                    """
                    SELECT id, title, name, cwd, source, thread_source,
                           rollout_path, created_at, updated_at,
                           created_at_ms, updated_at_ms, preview
                    FROM threads
                    """
                )
                for row in rows:
                    sid = row["id"]
                    if not sid:
                        continue
                    title = (row["title"] or row["name"] or row["preview"] or "").strip()
                    updated = _epoch_to_iso(
                        (row["updated_at_ms"] or 0) / 1000.0
                        if row["updated_at_ms"]
                        else row["updated_at"]
                    )
                    created = _epoch_to_iso(
                        (row["created_at_ms"] or 0) / 1000.0
                        if row["created_at_ms"]
                        else row["created_at"]
                    )
                    source = row["thread_source"] or row["source"] or ""
                    if isinstance(source, str) and source.startswith("{"):
                        source = row["thread_source"] or "subagent"
                    by_id[sid] = {
                        "title": title,
                        "cwd": row["cwd"] or "",
                        "updated_at": updated,
                        "created_at": created,
                        "source": source if isinstance(source, str) else "app",
                        "rollout_path": row["rollout_path"] or "",
                        "in_state": True,
                    }
            finally:
                conn.close()
        except sqlite3.Error:
            pass

    if os.path.isfile(APP_CATALOG_DB):
        try:
            conn = _connect_db(APP_CATALOG_DB)
            try:
                rows = conn.execute(
                    """
                    SELECT thread_id, display_title, cwd, source_kind,
                           thread_source, source_updated_at, source_created_at,
                           source_recency_at
                    FROM local_thread_catalog
                    """
                )
                for row in rows:
                    sid = row["thread_id"]
                    if not sid:
                        continue
                    existing = by_id.get(sid)
                    title = (row["display_title"] or "").strip()
                    updated = _epoch_to_iso(
                        row["source_recency_at"]
                        or row["source_updated_at"]
                        or 0
                    )
                    created = _epoch_to_iso(row["source_created_at"] or 0)
                    source = row["thread_source"] or row["source_kind"] or ""
                    if existing:
                        if not existing["title"] and title:
                            existing["title"] = title
                        if not existing["cwd"] and row["cwd"]:
                            existing["cwd"] = row["cwd"]
                        if not existing["updated_at"] and updated:
                            existing["updated_at"] = updated
                        if not existing["source"] and source:
                            existing["source"] = source
                        existing["in_catalog"] = True
                    else:
                        by_id[sid] = {
                            "title": title,
                            "cwd": row["cwd"] or "",
                            "updated_at": updated,
                            "created_at": created,
                            "source": source if isinstance(source, str) else "chatgpt",
                            "rollout_path": "",
                            "in_state": False,
                            "in_catalog": True,
                        }
            finally:
                conn.close()
        except sqlite3.Error:
            pass

    return by_id


def scan_sessions() -> List[CodexSession]:
    index_entries = _read_jsonl(SESSION_INDEX)
    index_by_id: dict = {}
    for e in index_entries:
        sid = e.get("id", "")
        if sid:
            existing = index_by_id.get(sid)
            if not existing or (e.get("updated_at", "") >= existing.get("updated_at", "")):
                index_by_id[sid] = e

    history = _read_jsonl(HISTORY_FILE)
    history_counts: dict = {}
    for h in history:
        sid = h.get("session_id", "")
        if sid:
            history_counts[sid] = history_counts.get(sid, 0) + 1

    file_entries: dict = {}  # id -> (path, created_at, size)
    if os.path.isdir(SESSIONS_DIR):
        for root, _dirs, files in os.walk(SESSIONS_DIR):
            for fname in files:
                if not fname.endswith(".jsonl"):
                    continue
                sid = _extract_session_id_from_filename(fname)
                if not sid:
                    continue
                fpath = os.path.join(root, fname)
                try:
                    sz = os.path.getsize(fpath)
                except OSError:
                    sz = 0
                created = _extract_created_from_filename(fname)
                existing = file_entries.get(sid)
                if not existing or sz > existing[2]:
                    file_entries[sid] = (fpath, created, sz)

    app_by_id = _scan_app_threads()

    all_ids = set(index_by_id.keys()) | set(file_entries.keys()) | set(app_by_id.keys())
    sessions: List[CodexSession] = []

    for sid in sorted(all_ids):
        ie = index_by_id.get(sid)
        fe = file_entries.get(sid)
        app = app_by_id.get(sid)

        s = CodexSession(
            session_id=sid,
            thread_name=(ie or {}).get("thread_name", "") or "",
            updated_at=(ie or {}).get("updated_at", "") or "",
            history_count=history_counts.get(sid, 0),
            file_size=fe[2] if fe else 0,
            file_path=fe[0] if fe else "",
            created_at=fe[1] if fe else "",
            orphan_file=fe is not None and ie is None,
            orphan_index=ie is not None and fe is None,
            in_app_db=app is not None,
            source=(app or {}).get("source", "") if app else "",
        )

        if app:
            if not s.thread_name and app.get("title"):
                s.thread_name = app["title"]
            if not s.cwd and app.get("cwd"):
                s.cwd = app["cwd"]
            if not s.updated_at and app.get("updated_at"):
                s.updated_at = app["updated_at"]
            if not s.created_at and app.get("created_at"):
                s.created_at = app["created_at"]
            if not s.file_path and app.get("rollout_path") and os.path.isfile(app["rollout_path"]):
                s.file_path = app["rollout_path"]
                try:
                    s.file_size = os.path.getsize(s.file_path)
                except OSError:
                    pass

        s.app_only = bool(app) and ie is None and not s.file_path

        if not s.thread_name:
            for h in history:
                if h.get("session_id") == sid:
                    txt = h.get("text", "")
                    s.thread_name = txt[:60].strip()
                    if s.thread_name:
                        break

        if not s.updated_at:
            created = parse_ts(s.created_at)
            if created:
                s.updated_at = created.strftime("%Y-%m-%dT%H:%M:%S.%fZ")

        if s.file_path and not s.cwd:
            s.cwd = _extract_cwd(s.file_path)

        sessions.append(s)

    sessions.sort(key=lambda s: s.updated_at or "", reverse=True)
    return sessions


def scan_projects() -> List[CodexProject]:
    """Group sessions by the cwd they ran in, mirroring Claude/Cursor's
    project-list view."""
    sessions = scan_sessions()
    by_cwd: dict = {}
    for s in sessions:
        key = s.cwd or UNKNOWN_PROJECT
        by_cwd.setdefault(key, []).append(s)

    home = os.path.expanduser("~")
    projects = []
    for cwd, sess in by_cwd.items():
        display = cwd
        if display != UNKNOWN_PROJECT and display.startswith(home):
            display = "~" + display[len(home):]
        sess.sort(key=lambda s: s.updated_at or "", reverse=True)
        projects.append(CodexProject(
            display_name=display,
            sessions=sess,
            total_size=sum(s.file_size for s in sess),
        ))

    projects.sort(key=lambda p: p.total_size, reverse=True)
    return projects


def get_session_messages(session: CodexSession) -> List[dict]:
    """Return the user/assistant message turns for a session, oldest first.

    Prefers the CLI rollout JSONL when present; otherwise falls back to the
    Codex/ChatGPT app's ``thread_history_*.sqlite`` projection.
    """
    if session.file_path and os.path.isfile(session.file_path):
        messages = _messages_from_rollout(session.file_path)
        if messages:
            return messages
    return _messages_from_app_history(session.session_id)


def _messages_from_rollout(path: str) -> List[dict]:
    messages = []
    try:
        with open(path, "r", errors="replace") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if obj.get("type") != "response_item":
                    continue
                payload = obj.get("payload", {})
                ptype = payload.get("type")
                if ptype == "message":
                    role = payload.get("role", "?")
                    if role not in ("user", "assistant"):
                        continue
                    texts = []
                    for block in payload.get("content", []):
                        if isinstance(block, dict) and block.get("type") in ("input_text", "output_text", "text"):
                            texts.append(block.get("text", ""))
                    text = "\n".join(t for t in texts if t)
                    if not text:
                        continue
                    messages.append({
                        "role": role.upper(),
                        "text": text,
                        "timestamp": obj.get("timestamp", ""),
                    })
                elif ptype == "function_call":
                    args = payload.get("arguments", "")
                    try:
                        args = json.loads(args) if isinstance(args, str) else args
                    except (json.JSONDecodeError, TypeError):
                        pass
                    messages.append({
                        "role": "ASSISTANT",
                        "text": format_tool_call(payload.get("name", "?"), args),
                        "timestamp": obj.get("timestamp", ""),
                    })
                elif ptype == "function_call_output":
                    messages.append({
                        "role": "TOOL",
                        "text": format_tool_result(payload.get("output", "")),
                        "timestamp": obj.get("timestamp", ""),
                    })
    except OSError:
        pass
    return messages


def _messages_from_app_history(session_id: str) -> List[dict]:
    hist_path = _thread_history_db()
    if not hist_path or not os.path.isfile(hist_path):
        return []
    messages: List[dict] = []
    try:
        conn = _connect_db(hist_path)
        try:
            rows = conn.execute(
                """
                SELECT created_at_ms, item_type, item_json
                FROM thread_items
                WHERE thread_id = ?
                ORDER BY rollout_ordinal ASC
                """,
                (session_id,),
            )
            for row in rows:
                try:
                    item = json.loads(row["item_json"] or "{}")
                except json.JSONDecodeError:
                    continue
                ts = _epoch_to_iso((row["created_at_ms"] or 0) / 1000.0)
                itype = row["item_type"] or item.get("type", "")
                if itype == "userMessage":
                    texts = []
                    for block in item.get("content", []) or []:
                        if isinstance(block, dict) and block.get("type") == "text":
                            texts.append(block.get("text", ""))
                    text = "\n".join(t for t in texts if t) or item.get("text", "")
                    if text:
                        messages.append({"role": "USER", "text": text, "timestamp": ts})
                elif itype == "agentMessage":
                    text = item.get("text", "")
                    if text:
                        messages.append({"role": "ASSISTANT", "text": text, "timestamp": ts})
                elif itype == "commandExecution":
                    cmd = item.get("command", "")
                    messages.append({
                        "role": "ASSISTANT",
                        "text": format_tool_call("commandExecution", {"command": cmd}),
                        "timestamp": ts,
                    })
                elif itype in ("webSearch", "fileChange"):
                    messages.append({
                        "role": "ASSISTANT",
                        "text": format_tool_call(itype, item),
                        "timestamp": ts,
                    })
        finally:
            conn.close()
    except sqlite3.Error:
        pass
    return messages


# ---------------------------------------------------------------------------
# Deletion
# ---------------------------------------------------------------------------

def _find_session_file_by_id(session_id: str) -> Optional[str]:
    """Find session file on disk by UUID."""
    if not os.path.isdir(SESSIONS_DIR):
        return None
    for root, _dirs, files in os.walk(SESSIONS_DIR):
        for fname in files:
            if session_id in fname and fname.endswith(".jsonl"):
                return os.path.join(root, fname)
    return None


def _exec_deletes(path: Optional[str], statements: List[Tuple[str, tuple]]) -> int:
    """Run DELETE statements against a sqlite DB. Returns total rows affected."""
    if not path or not os.path.isfile(path):
        return 0
    total = 0
    try:
        conn = _connect_db(path)
        try:
            conn.execute("PRAGMA foreign_keys=ON")
            for sql, params in statements:
                cur = conn.execute(sql, params)
                total += cur.rowcount if cur.rowcount > 0 else 0
            conn.commit()
        finally:
            conn.close()
    except sqlite3.Error:
        pass
    return total


def _delete_app_thread(session_id: str) -> int:
    """Remove a thread from every Codex/ChatGPT app store. Returns rows touched."""
    removed = 0

    removed += _exec_deletes(_state_db(), [
        ("DELETE FROM thread_dynamic_tools WHERE thread_id = ?", (session_id,)),
        ("DELETE FROM thread_spawn_edges WHERE parent_thread_id = ? OR child_thread_id = ?",
         (session_id, session_id)),
        # thread_artifacts cascades from threads when FKs are on
        ("DELETE FROM threads WHERE id = ?", (session_id,)),
    ])

    removed += _exec_deletes(_thread_history_db(), [
        ("DELETE FROM thread_items WHERE thread_id = ?", (session_id,)),
        ("DELETE FROM thread_turns WHERE thread_id = ?", (session_id,)),
        ("DELETE FROM thread_realtime_items WHERE thread_id = ?", (session_id,)),
        ("DELETE FROM thread_history_projection_state WHERE thread_id = ?", (session_id,)),
    ])

    removed += _exec_deletes(_goals_db(), [
        ("DELETE FROM thread_goal_continuation_deferrals WHERE thread_id = ?", (session_id,)),
        ("DELETE FROM thread_goals WHERE thread_id = ?", (session_id,)),
    ])

    removed += _exec_deletes(_queue_db(), [
        ("DELETE FROM queued_items WHERE thread_id = ?", (session_id,)),
        ("DELETE FROM queued_thread_revisions WHERE thread_id = ?", (session_id,)),
    ])

    removed += _exec_deletes(_memories_db(), [
        ("DELETE FROM stage1_outputs WHERE thread_id = ?", (session_id,)),
        ("DELETE FROM jobs WHERE job_key = ? OR job_key LIKE ?",
         (session_id, f"%{session_id}%")),
    ])

    removed += _exec_deletes(APP_CATALOG_DB if os.path.isfile(APP_CATALOG_DB) else None, [
        ("DELETE FROM local_thread_catalog WHERE thread_id = ?", (session_id,)),
        ("DELETE FROM thread_timeline_ledger WHERE thread_id = ?", (session_id,)),
        ("DELETE FROM inbox_items WHERE thread_id = ?", (session_id,)),
        ("DELETE FROM automation_runs WHERE thread_id = ?", (session_id,)),
    ])

    removed += _strip_global_state_thread(session_id)
    removed += _delete_visualization_dir(session_id)
    return removed


def _strip_global_state_thread(session_id: str) -> int:
    """Drop thread refs from .codex-global-state.json. Returns 1 if changed."""
    if not os.path.isfile(GLOBAL_STATE_FILE):
        return 0
    try:
        with open(GLOBAL_STATE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError):
        return 0

    changed = False

    plist = data.get("projectless-thread-ids")
    if isinstance(plist, list) and session_id in plist:
        data["projectless-thread-ids"] = [x for x in plist if x != session_id]
        changed = True

    assigns = data.get("thread-project-assignments")
    if isinstance(assigns, dict) and session_id in assigns:
        del assigns[session_id]
        changed = True

    roots = data.get("thread-writable-roots")
    if isinstance(roots, dict) and session_id in roots:
        del roots[session_id]
        changed = True

    orders = data.get("sidebar-project-thread-orders")
    if isinstance(orders, dict):
        for _pid, entry in list(orders.items()):
            if not isinstance(entry, dict):
                continue
            ids = entry.get("threadIds")
            if isinstance(ids, list) and session_id in ids:
                entry["threadIds"] = [x for x in ids if x != session_id]
                changed = True

    if not changed:
        return 0

    tmp = GLOBAL_STATE_FILE + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.write("\n")
        os.replace(tmp, GLOBAL_STATE_FILE)
    except OSError:
        try:
            if os.path.isfile(tmp):
                os.remove(tmp)
        except OSError:
            pass
        return 0
    return 1


def _delete_visualization_dir(session_id: str) -> int:
    if not os.path.isdir(VISUALIZATIONS_DIR):
        return 0
    removed = 0
    for root, dirs, _files in os.walk(VISUALIZATIONS_DIR):
        for d in list(dirs):
            if d == session_id:
                path = os.path.join(root, d)
                try:
                    shutil.rmtree(path)
                    removed += 1
                except OSError:
                    pass
    return removed


def delete_session(session_id: str) -> dict:
    """Delete a session from all storage layers (CLI JSONL + app DBs)."""
    stats = {"index": 0, "history": 0, "file": 0, "app": 0}

    if os.path.isfile(SESSION_INDEX):
        entries = _read_jsonl(SESSION_INDEX)
        before = len(entries)
        entries = [e for e in entries if e.get("id") != session_id]
        stats["index"] = before - len(entries)
        _write_jsonl(SESSION_INDEX, entries)

    if os.path.isfile(HISTORY_FILE):
        entries = _read_jsonl(HISTORY_FILE)
        before = len(entries)
        entries = [e for e in entries if e.get("session_id") != session_id]
        stats["history"] = before - len(entries)
        _write_jsonl(HISTORY_FILE, entries)

    fpath = _find_session_file_by_id(session_id)
    if fpath and os.path.isfile(fpath):
        sz = os.path.getsize(fpath)
        os.remove(fpath)
        stats["file"] = sz

        parent = os.path.dirname(fpath)
        while parent and parent != SESSIONS_DIR:
            try:
                if not os.listdir(parent):
                    os.rmdir(parent)
                else:
                    break
            except OSError:
                break
            parent = os.path.dirname(parent)

    stats["app"] = _delete_app_thread(session_id)
    return stats


def delete_sessions(session_ids: List[str]) -> dict:
    """Delete multiple sessions. Returns aggregate stats."""
    stats = {"index": 0, "history": 0, "files": 0, "bytes": 0, "app": 0}
    for sid in session_ids:
        r = delete_session(sid)
        stats["index"] += r["index"]
        stats["history"] += r["history"]
        stats["app"] += r["app"]
        if r["file"]:
            stats["files"] += 1
            stats["bytes"] += r["file"]
    if os.path.isdir(SESSIONS_DIR) and not any(
        f for _, _, files in os.walk(SESSIONS_DIR) for f in files
    ):
        shutil.rmtree(SESSIONS_DIR)
    return stats


def delete_all_sessions() -> dict:
    """Delete all sessions. Returns stats."""
    return delete_sessions([s.session_id for s in scan_sessions()])


def export_transcript(session: CodexSession) -> Transcript:
    """Export a Codex session to Transcript IR by reading the raw JSONL."""
    if not session.file_path or not os.path.isfile(session.file_path):
        raise ValueError(f"Session file not found: {session.file_path}")

    cwd = session.cwd
    ir_messages = []
    created_at = session.created_at
    updated_at = session.updated_at

    with open(session.file_path, "r", errors="replace") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue

            ts = obj.get("timestamp", "")
            if ts:
                updated_at = ts

            t = obj.get("type")
            if t in ("session_meta", "turn_context"):
                if not created_at:
                    created_at = ts
                payload = obj.get("payload", {})
                if not cwd:
                    cwd = payload.get("cwd", "")

            elif t == "response_item":
                payload = obj.get("payload", {})
                ptype = payload.get("type")

                if ptype == "message":
                    role = payload.get("role", "?")
                    if role not in ("user", "assistant"):
                        continue
                    for block in payload.get("content", []):
                        if not isinstance(block, dict):
                            continue
                        btype = block.get("type")
                        if btype in ("input_text", "output_text", "text"):
                            text = block.get("text", "")
                            if text:
                                ir_messages.append(TranscriptMessage(role=role, kind="text", text=text, timestamp=ts))

                elif ptype == "function_call":
                    args = payload.get("arguments", "")
                    try:
                        args = json.loads(args) if isinstance(args, str) else args
                    except (json.JSONDecodeError, TypeError):
                        pass
                    ir_messages.append(TranscriptMessage(
                        role="assistant", kind="tool_call",
                        tool_name=payload.get("name", "?"),
                        tool_input=args if isinstance(args, dict) else {"_raw": str(args)},
                        timestamp=ts,
                    ))

                elif ptype == "function_call_output":
                    output = payload.get("output", "")
                    ir_messages.append(TranscriptMessage(
                        role="assistant", kind="tool_result",
                        text=output if isinstance(output, str) else json.dumps(output),
                        timestamp=ts,
                    ))

    return Transcript(
        source_tool="codex",
        session_id=session.session_id,
        title=session.thread_name or session.session_id[:12],
        cwd=cwd or "",
        created_at=created_at or "",
        updated_at=updated_at or "",
        messages=ir_messages,
    )


def import_transcript(transcript: Transcript, target_cwd: str) -> str:
    """Import a Transcript IR into Codex's storage format.

    Creates a JSONL session file under ~/.codex/sessions/ and updates
    session_index.jsonl and history.jsonl.  Returns the new session id.
    """
    session_id = _gen_codex_id()
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    fname = f"{ts.replace(':', '-')}_{session_id}.jsonl"
    subdir_name = _slugify_cwd(target_cwd)
    session_dir = os.path.join(SESSIONS_DIR, subdir_name)
    os.makedirs(session_dir, exist_ok=True)
    session_path = os.path.join(session_dir, fname)

    with open(session_path, "w") as f:
        meta = {
            "type": "session_meta",
            "timestamp": ts,
            "payload": {"cwd": target_cwd},
        }
        f.write(json.dumps(meta, ensure_ascii=False) + "\n")

        for msg in transcript.messages:
            role = msg.role
            payload = {}
            if msg.kind == "text":
                payload = {
                    "type": "message",
                    "role": role,
                    "content": [{"type": "output_text" if role == "assistant" else "input_text", "text": msg.text}],
                }
            elif msg.kind == "thinking":
                payload = {
                    "type": "message",
                    "role": "assistant",
                    "content": [{"type": "output_text", "text": msg.text}],
                }
            elif msg.kind == "tool_call":
                payload = {
                    "type": "function_call",
                    "name": msg.tool_name or "?",
                    "arguments": json.dumps(msg.tool_input or {}),
                }
            elif msg.kind == "tool_result":
                payload = {
                    "type": "function_call_output",
                    "output": msg.text,
                }
            else:
                continue
            event = {"type": "response_item", "timestamp": ts, "payload": payload}
            f.write(json.dumps(event, ensure_ascii=False) + "\n")

    # update index
    index_entry = {
        "id": session_id,
        "thread_name": transcript.title or "Imported transcript",
        "updated_at": ts,
    }
    _append_jsonl(SESSION_INDEX, index_entry)

    # update history
    hist_entry = {
        "session_id": session_id,
        "text": transcript.title or "Imported transcript",
        "role": "user",
    }
    _append_jsonl(HISTORY_FILE, hist_entry)

    return session_id


def _gen_codex_id() -> str:
    import uuid
    return str(uuid.uuid4())


def _slugify_cwd(path: str) -> str:
    return path.strip("/").replace("/", "-") or "root"


def _append_jsonl(path: str, entry: dict) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def reconcile_sessions() -> dict:
    """Report orphaned index entries, orphaned files, and app-only threads
    (no auto-delete)."""
    sessions = scan_sessions()
    return {
        "file_orphans": sum(1 for s in sessions if s.orphan_file),
        "index_orphans": sum(1 for s in sessions if s.orphan_index),
        "app_orphans": sum(1 for s in sessions if s.app_only),
    }
