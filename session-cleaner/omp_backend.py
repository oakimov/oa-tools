"""Oh My Pi (omp) session data model, scanning, and deletion logic.

Oh My Pi stores each session as a JSONL file under
~/.omp/agent/sessions/{encoded-cwd}/{timestamp}_{uuid}.jsonl — the same
per-project directory layout as pi.dev. A same-named sidecar directory
(`…/{timestamp}_{uuid}/`) holds truncated tool-output logs and subagent
artifacts; `history.db` keeps `session_titles` and prompt `history` rows keyed
by session id. The authoritative cwd is read from each file's `session`
event (files may also begin with a fixed-width `title` slot).
"""

import json
import os
import shutil
import sqlite3
import tempfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import List, Optional

from common import format_tool_call, format_tool_result, is_within
from transcript_ir import Transcript, TranscriptMessage

OMP_AGENT_DIR = os.path.expanduser("~/.omp/agent")
SESSIONS_DIR = os.path.join(OMP_AGENT_DIR, "sessions")
HISTORY_DB = os.path.join(OMP_AGENT_DIR, "history.db")
BLOBS_DIR = os.path.join(OMP_AGENT_DIR, "blobs")

UNKNOWN_PROJECT = "(unknown)"

# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------


@dataclass
class OmpSession:
    session_id: str
    file_path: str
    title: str
    created_at: str
    updated_at: str
    message_count: int = 0
    file_size: int = 0       # jsonl + sidecar bytes
    sidecar_path: str = ""   # artifact directory next to the jsonl, if any
    cwd: str = ""


@dataclass
class OmpProject:
    display_name: str
    dir_path: str
    sessions: List[OmpSession] = field(default_factory=list)
    total_size: int = 0

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def parse_ts(s: str) -> Optional[datetime]:
    if not s:
        return None
    for fmt in ("%Y-%m-%dT%H:%M:%S.%fZ", "%Y-%m-%dT%H:%M:%SZ"):
        try:
            return datetime.strptime(s, fmt).replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


def _read_jsonl_lines(path: str):
    try:
        with open(path, "r", errors="replace") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    yield json.loads(line)
                except json.JSONDecodeError:
                    continue
    except OSError:
        return


def _sidecar_path_for(jsonl_path: str) -> str:
    return os.path.splitext(jsonl_path)[0]


def _dir_size(path: str) -> int:
    total = 0
    if not os.path.isdir(path):
        return 0
    for root, _dirs, files in os.walk(path):
        for fname in files:
            try:
                total += os.path.getsize(os.path.join(root, fname))
            except OSError:
                pass
    return total


def _encode_cwd(cwd: str) -> str:
    """Match omp's bucket naming (docs/session.md): home-relative `-…`,
    temp-relative `-tmp-…`, otherwise `--absolute--`."""
    home = os.path.expanduser("~")
    tmp = os.path.realpath(tempfile.gettempdir())
    try:
        real = os.path.realpath(cwd) if os.path.exists(cwd) else cwd
    except OSError:
        real = cwd
    if real == home or real.startswith(home + os.sep):
        rel = real[len(home):].lstrip("/").replace("/", "-")
        return f"-{rel}" if rel else "-"
    if real == tmp or real.startswith(tmp + os.sep):
        rel = real[len(tmp):].lstrip("/").replace("/", "-")
        return f"-tmp-{rel}" if rel else "-tmp-"
    enc = real.strip("/").replace("/", "-")
    return f"--{enc}--"

# ---------------------------------------------------------------------------
# Scanning
# ---------------------------------------------------------------------------


def scan_session_file(path: str) -> Optional[OmpSession]:
    session_id = ""
    created_at = ""
    updated_at = ""
    title = ""
    title_from_slot = ""
    cwd = ""
    message_count = 0

    for obj in _read_jsonl_lines(path):
        ts = obj.get("timestamp", "") or obj.get("updatedAt", "")
        if ts:
            updated_at = ts
        t = obj.get("type")
        if t == "title":
            title_from_slot = (obj.get("title") or "").strip() or title_from_slot
        elif t == "session":
            session_id = obj.get("id", "") or session_id
            created_at = ts or created_at
            cwd = obj.get("cwd", "") or cwd
            if obj.get("title"):
                title = str(obj["title"]).strip()
        elif t == "title_change":
            if obj.get("title"):
                title = str(obj["title"]).strip()
        elif t == "message":
            message_count += 1
            if not title:
                msg = obj.get("message", {})
                if msg.get("role") == "user":
                    for block in msg.get("content", []):
                        if isinstance(block, dict) and block.get("type") == "text":
                            text = block.get("text", "").strip()
                            if text:
                                title = text[:60]
                                break

    if not title:
        title = title_from_slot

    if not session_id:
        base = os.path.splitext(os.path.basename(path))[0]
        parts = base.split("_", 1)
        session_id = parts[1] if len(parts) == 2 else base

    try:
        size = os.path.getsize(path)
    except OSError:
        size = 0

    sidecar = _sidecar_path_for(path)
    if os.path.isdir(sidecar):
        size += _dir_size(sidecar)
    else:
        sidecar = ""

    return OmpSession(
        session_id=session_id,
        file_path=path,
        title=title,
        created_at=created_at,
        updated_at=updated_at or created_at,
        message_count=message_count,
        file_size=size,
        sidecar_path=sidecar,
        cwd=cwd,
    )


def _resolve_project_cwd(dir_path: str) -> str:
    """Read the real cwd from any session file's header; fall back to a best-
    effort decode of the directory name."""
    for fname in sorted(os.listdir(dir_path)):
        if not fname.endswith(".jsonl"):
            continue
        for obj in _read_jsonl_lines(os.path.join(dir_path, fname)):
            if obj.get("type") == "session" and obj.get("cwd"):
                return obj["cwd"]
            if obj.get("type") == "title":
                continue
            break
    name = os.path.basename(dir_path)
    if name.startswith("-tmp-"):
        return os.path.join(tempfile.gettempdir(), name[5:].replace("-", "/"))
    if name.startswith("--") and name.endswith("--"):
        return "/" + name.strip("-").replace("-", "/")
    if name.startswith("-"):
        return os.path.join(os.path.expanduser("~"), name[1:].replace("-", "/"))
    return UNKNOWN_PROJECT


def scan_projects() -> List[OmpProject]:
    projects = []
    if not os.path.isdir(SESSIONS_DIR):
        return projects

    home = os.path.expanduser("~")
    for entry in sorted(os.listdir(SESSIONS_DIR)):
        dir_path = os.path.join(SESSIONS_DIR, entry)
        if not os.path.isdir(dir_path):
            continue

        sessions = []
        for fname in os.listdir(dir_path):
            if not fname.endswith(".jsonl"):
                continue
            fpath = os.path.join(dir_path, fname)
            if not os.path.isfile(fpath):
                continue
            s = scan_session_file(fpath)
            if s:
                sessions.append(s)

        if not sessions:
            continue

        cwd = next((s.cwd for s in sessions if s.cwd), "") or _resolve_project_cwd(dir_path)
        display = cwd
        if display != UNKNOWN_PROJECT and display.startswith(home):
            display = "~" + display[len(home):]

        sessions.sort(key=lambda s: s.updated_at or "", reverse=True)
        projects.append(OmpProject(
            display_name=display,
            dir_path=dir_path,
            sessions=sessions,
            total_size=sum(s.file_size for s in sessions),
        ))

    projects.sort(key=lambda p: p.total_size, reverse=True)
    return projects


def get_session_messages(session: OmpSession) -> List[dict]:
    messages = []
    for obj in _read_jsonl_lines(session.file_path):
        if obj.get("type") != "message":
            continue
        msg = obj.get("message", {})
        role = msg.get("role", "?")
        if role == "toolResult":
            text = format_tool_result(_extract_text(msg.get("content", [])))
            messages.append({"role": "TOOL", "text": text, "timestamp": obj.get("timestamp", "")})
            continue
        if role not in ("user", "assistant"):
            continue
        texts = []
        for block in msg.get("content", []):
            if not isinstance(block, dict):
                continue
            btype = block.get("type")
            if btype == "text":
                text = block.get("text", "")
                if text:
                    texts.append(text)
            elif btype == "toolCall":
                texts.append(format_tool_call(block.get("name", "?"), block.get("arguments", {})))
        if not texts:
            continue
        messages.append({
            "role": role.upper(),
            "text": "\n".join(texts),
            "timestamp": obj.get("timestamp", ""),
        })
    return messages


def _extract_text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(
            b.get("text", "") for b in content
            if isinstance(b, dict) and b.get("type") == "text"
        )
    return ""

# ---------------------------------------------------------------------------
# Deletion
# ---------------------------------------------------------------------------


def _delete_history_rows(session_id: str) -> int:
    if not os.path.isfile(HISTORY_DB):
        return 0
    removed = 0
    try:
        conn = sqlite3.connect(HISTORY_DB, timeout=10)
        try:
            cur = conn.execute("DELETE FROM session_titles WHERE session_id = ?", (session_id,))
            removed += cur.rowcount if cur.rowcount > 0 else 0
            cur = conn.execute("DELETE FROM history WHERE session_id = ?", (session_id,))
            removed += cur.rowcount if cur.rowcount > 0 else 0
            conn.commit()
        finally:
            conn.close()
    except sqlite3.Error:
        pass
    return removed


def delete_session(session: OmpSession) -> dict:
    """Delete a session jsonl, its artifact sidecar directory, and history.db
    rows. Removes the parent project directory when it becomes empty."""
    stats = {"file": 0, "sidecar": 0, "history": 0}

    if session.file_path and os.path.isfile(session.file_path):
        if not is_within(SESSIONS_DIR, session.file_path):
            return stats
        stats["file"] = os.path.getsize(session.file_path)
        os.remove(session.file_path)

    sidecar = session.sidecar_path or _sidecar_path_for(session.file_path)
    if sidecar and os.path.isdir(sidecar) and is_within(SESSIONS_DIR, sidecar):
        stats["sidecar"] = _dir_size(sidecar)
        shutil.rmtree(sidecar)

    stats["history"] = _delete_history_rows(session.session_id)

    parent = os.path.dirname(session.file_path) if session.file_path else ""
    try:
        if parent and parent != SESSIONS_DIR and is_within(SESSIONS_DIR, parent) and not os.listdir(parent):
            os.rmdir(parent)
    except OSError:
        pass
    return stats


def delete_sessions(sessions: List[OmpSession]) -> dict:
    total = {"sessions": 0, "bytes": 0, "history": 0}
    for s in sessions:
        r = delete_session(s)
        bytes_removed = r["file"] + r["sidecar"]
        if bytes_removed or r["history"]:
            total["sessions"] += 1
            total["bytes"] += bytes_removed
            total["history"] += r["history"]
    return total


def export_transcript(session: OmpSession) -> Transcript:
    """Export an Oh My Pi session to Transcript IR."""
    ir_messages = []
    created_at = session.created_at
    updated_at = session.updated_at
    cwd = session.cwd
    title = session.title

    for obj in _read_jsonl_lines(session.file_path):
        ts = obj.get("timestamp", "")
        if ts:
            updated_at = ts

        t = obj.get("type")
        if t == "session":
            if not created_at:
                created_at = ts
            cwd = obj.get("cwd", "") or cwd
            if obj.get("title"):
                title = str(obj["title"]).strip() or title
        elif t == "title" and obj.get("title"):
            title = str(obj["title"]).strip() or title
        elif t == "title_change" and obj.get("title"):
            title = str(obj["title"]).strip() or title
        elif t == "message":
            msg = obj.get("message", {})
            role = msg.get("role", "?")
            if role == "toolResult":
                text = _extract_text(msg.get("content", []))
                if text:
                    ir_messages.append(TranscriptMessage(
                        role="assistant", kind="tool_result", text=text, timestamp=ts,
                    ))
                continue
            if role not in ("user", "assistant"):
                continue
            for block in msg.get("content", []):
                if not isinstance(block, dict):
                    continue
                btype = block.get("type")
                if btype == "text":
                    text = block.get("text", "")
                    if text:
                        ir_messages.append(TranscriptMessage(
                            role=role, kind="text", text=text, timestamp=ts,
                        ))
                elif btype == "thinking":
                    text = block.get("thinking", "") or block.get("text", "")
                    if text:
                        ir_messages.append(TranscriptMessage(
                            role=role, kind="thinking", text=text, timestamp=ts,
                        ))
                elif btype == "toolCall":
                    inp = block.get("arguments", {})
                    ir_messages.append(TranscriptMessage(
                        role=role, kind="tool_call",
                        tool_name=block.get("name", "?"),
                        tool_input=inp if isinstance(inp, dict) else {"_raw": str(inp)},
                        timestamp=ts,
                    ))

    return Transcript(
        source_tool="omp",
        session_id=session.session_id,
        title=title or session.session_id[:12],
        cwd=cwd or "",
        created_at=created_at or "",
        updated_at=updated_at or "",
        messages=ir_messages,
    )


def import_transcript(transcript: Transcript, target_cwd: str) -> str:
    """Import a Transcript IR into Oh My Pi's storage format.

    Creates a JSONL session file under ~/.omp/agent/sessions/ and returns
    the new session id.
    """
    import uuid

    session_id = str(uuid.uuid4())
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    fname = f"{ts.replace(':', '-')}_{session_id}.jsonl"
    session_dir = os.path.join(SESSIONS_DIR, _encode_cwd(target_cwd))
    os.makedirs(session_dir, exist_ok=True)
    session_path = os.path.join(session_dir, fname)

    title = transcript.title or "Imported transcript"
    with open(session_path, "w") as f:
        # Fixed-width title slot is optional for the runtime; a compact title
        # event plus session header is enough for scan/export round-trips.
        f.write(json.dumps({
            "type": "title", "v": 1, "title": title, "source": "import",
            "updatedAt": ts,
        }, ensure_ascii=False) + "\n")
        f.write(json.dumps({
            "type": "session",
            "version": 3,
            "id": session_id,
            "cwd": target_cwd,
            "title": title,
            "titleSource": "import",
            "timestamp": ts,
        }, ensure_ascii=False) + "\n")

        for msg in transcript.messages:
            content = []
            role = msg.role
            kind = msg.kind

            if kind == "text":
                content.append({"type": "text", "text": msg.text})
            elif kind == "thinking":
                content.append({"type": "thinking", "thinking": msg.text})
            elif kind == "tool_call":
                content.append({
                    "type": "toolCall",
                    "name": msg.tool_name or "?",
                    "arguments": msg.tool_input or {},
                })
            elif kind == "tool_result":
                role = "toolResult"
                content.append({"type": "text", "text": msg.text})
            else:
                continue

            event = {
                "type": "message",
                "timestamp": ts or msg.timestamp,
                "message": {"role": role, "content": content},
            }
            f.write(json.dumps(event, ensure_ascii=False) + "\n")

    return session_id
