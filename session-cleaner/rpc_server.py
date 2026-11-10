#!/usr/bin/env python3
"""Headless JSON-RPC front end over the ten session backends.

The macOS app spawns this as a child process and talks to it in
line-delimited JSON over stdin/stdout — one request object per line, one
response object per line. No ports, no auth, no CORS: the pipe is the
security boundary and the server dies with its parent.

    $ echo '{"id":1,"method":"tools.detect"}' | python3 rpc_server.py

Two things are deliberate here:

**The method table is an explicit allowlist.** Dispatch never resolves an
attribute name from the request, so a malformed or hostile line cannot reach
anything that is not listed in `METHODS`.

**Session objects are passed by handle.** Several backend entry points take a
live dataclass instance rather than an id — `pi_backend.delete_session(session)`,
`codex_backend.export_transcript(session)`, `cursor_backend.get_cli_chat_messages(chat)`
— and an instance cannot cross a pipe. `tools.scan` therefore stashes every
object it emits in `_HANDLES` and sends an opaque `_h` alongside its fields;
the client passes that `_h` back. Handles are process-lifetime only and the
whole table is dropped on rescan, so a stale one fails loudly rather than
acting on the wrong session.

Backend instances are cached per tool because some of them are stateful:
`_ClaudeBackendBase` resolves a session's encoded directory from the project
list captured by the most recent `scan_projects`.
"""

import dataclasses
import json
import os
import sys
import traceback
import uuid
from typing import Any, Dict, List, Optional

import convert_backends
import mcp_config
from transcript_ir import Transcript, TranscriptMessage

# The protocol owns the real stdout. Take a private duplicate of it before
# anything else can write there, then point sys.stdout at stderr: a stray
# print() anywhere in a backend would otherwise land mid-stream and desync the
# client, which is a miserable bug to diagnose from the Swift side.
_PROTOCOL = os.fdopen(os.dup(sys.stdout.fileno()), "w")
sys.stdout = sys.stderr

_BACKENDS: Dict[str, Any] = {}
_HANDLES: Dict[str, Any] = {}
_PLANS: Optional[List[Any]] = None       # scan_all_plans is a full walk; cache it


# ---------------------------------------------------------------------------
# Handles and serialisation
# ---------------------------------------------------------------------------


def _backend(tool: str):
    if tool not in convert_backends.BACKENDS:
        raise KeyError(f"unknown tool {tool!r}")
    if tool not in _BACKENDS:
        _BACKENDS[tool] = convert_backends.BACKENDS[tool]()
    return _BACKENDS[tool]


def _handle(obj, tool: str) -> str:
    """Register an object and return its handle. The owning tool is recorded so
    a rescan of one tool doesn't invalidate handles the client still holds for
    the other eight."""
    h = uuid.uuid4().hex
    _HANDLES[h] = (tool, obj)
    return h


def _resolve(h: str):
    try:
        return _HANDLES[h][1]
    except KeyError:
        raise KeyError(f"stale handle {h!r} — rescan before acting on it")


def _plain(obj) -> Any:
    """Best-effort JSON view of a backend dataclass."""
    if dataclasses.is_dataclass(obj):
        out = {}
        for f in dataclasses.fields(obj):
            v = getattr(obj, f.name)
            if isinstance(v, (str, int, float, bool)) or v is None:
                out[f.name] = v
        return out
    return {}


def _when(obj) -> str:
    """Short relative age for a session row ("7h", "2d", "Jul 04").

    Every backend records a timestamp under a different field name and in a
    different type — ISO string, unix ms, or nothing — so probe the known names
    and hand both shapes to the formatters the TUIs already use."""
    from datetime import datetime, timezone
    from common import format_relative, format_relative_ms

    for attr in ("timestamp", "updated_at", "time_updated", "created_at", "time_created"):
        value = getattr(obj, attr, None)
        if not value:
            continue
        if isinstance(value, (int, float)):
            return format_relative_ms(int(value)).removesuffix(" ago")
        try:
            parsed = datetime.fromisoformat(str(value)[:19])
        except (ValueError, OverflowError):
            continue
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return format_relative(parsed).removesuffix(" ago")
    return ""


def _session(backend, obj) -> dict:
    return {
        "_h": _handle(obj, backend.name),
        "id": backend.session_id(obj),
        "name": backend.mid_name(obj),
        "when": _when(obj),
        "row": backend.mid_row_text(obj).rstrip("\n"),
        "exportable": backend.is_exportable(obj),
        "fields": [list(pair) for pair in backend.empty_fields(obj)],
        "raw": _plain(obj),
    }


def _project(backend, obj) -> dict:
    children = backend.top_children(obj)
    return {
        "_h": _handle(obj, backend.name),
        "label": backend.top_label(obj),
        "size": backend.top_size(obj),
        "count": len(children),
        "sessions": [_session(backend, c) for c in children],
    }


def _emit(payload: dict) -> None:
    # flush is mandatory — the client blocks on a line and stdout is a pipe.
    _PROTOCOL.write(json.dumps(payload, default=str) + "\n")
    _PROTOCOL.flush()


def _notify(method: str, **params) -> None:
    """Out-of-band message with no id — the client may ignore these."""
    _emit({"method": method, "params": params})


# ---------------------------------------------------------------------------
# Methods
# ---------------------------------------------------------------------------


def tools_detect() -> List[dict]:
    return [{"name": n, "available": ok} for n, ok in convert_backends.detect_tools()]


def tools_scan(tool: Optional[str] = None) -> dict:
    """Scan one tool, or every available tool when `tool` is omitted.

    Invalidates the handles of the tools being rescanned — and only those. The
    client keeps whole trees for the other tools on screen, and their handles
    stay live."""
    global _PLANS
    names = [tool] if tool else [n for n, ok in convert_backends.detect_tools() if ok]
    for h in [h for h, (owner, _) in _HANDLES.items() if owner in names]:
        del _HANDLES[h]
    _PLANS = None
    out: Dict[str, Any] = {}
    for name in names:
        _notify("scan.progress", tool=name)
        backend = _backend(name)
        try:
            out[name] = [_project(backend, p) for p in backend.scan_projects()]
        except Exception as exc:
            out[name] = {"error": f"{type(exc).__name__}: {exc}"}
    return out


def session_messages(handle: str, tool: str) -> List[dict]:
    """Every backend already yields {role, text, timestamp}, but the timestamp
    is an ISO string, a unix-ms int or None depending on the tool. Normalise it
    with the same helper the TUIs use so the client sees one type."""
    from common import format_message_timestamp
    return [
        {
            "role": str(m.get("role") or ""),
            "text": str(m.get("text") or ""),
            "timestamp": format_message_timestamp(m.get("timestamp")),
        }
        for m in _backend(tool).get_messages(_resolve(handle))
    ]


def session_export(handle: str, tool: str) -> dict:
    return dataclasses.asdict(_backend(tool).export_transcript(_resolve(handle)))


def session_import(tool: str, transcript: dict, target_cwd: str) -> dict:
    payload = dict(transcript)
    payload["messages"] = [TranscriptMessage(**m) for m in payload.get("messages", [])]
    session_id = _backend(tool).import_transcript(Transcript(**payload), target_cwd)
    return {"session_id": session_id, "tool": tool, "cwd": target_cwd}


def session_copy(handles: List[str], source_tool: str, target_tool: str) -> List[dict]:
    """Drag-and-drop: copy sessions into another tool, keeping each one's own
    cwd. The transcript carries the cwd, so the drop target never has to."""
    source, target = _backend(source_tool), _backend(target_tool)
    results = []
    for h in handles:
        obj = _resolve(h)
        if not source.is_exportable(obj):
            results.append({"handle": h, "error": "session has no local transcript to export"})
            continue
        try:
            transcript = source.export_transcript(obj)
            new_id = target.import_transcript(transcript, transcript.cwd)
            results.append({"handle": h, "session_id": new_id, "cwd": transcript.cwd})
        except Exception as exc:
            results.append({"handle": h, "error": f"{type(exc).__name__}: {exc}"})
    return results


def session_delete(tool: str, handles: List[str]) -> dict:
    return _backend(tool).delete_sessions([_resolve(h) for h in handles])


def project_delete(tool: str, handle: str) -> dict:
    return _backend(tool).delete_project(_resolve(handle))


def devin_wipe(dry_run: bool = False, confirm: bool = False, archived_only: bool = False) -> dict:
    """Fully wipe every session-derived Devin cache (CLI + IDE).

    With dry_run=True returns counts only. With dry_run=False requires
    confirm=True, otherwise raises — the macOS app must pass confirm
    after showing its own dialog, mirroring the TUI ConfirmMixin gate.
    With archived_only=True only archived sessions are wiped.
    """
    if not dry_run and not confirm:
        raise ValueError("devin.wipe requires confirm=true when dry_run is false")
    import devin_backend
    if archived_only:
        return devin_backend.wipe_archived_caches(dry_run=dry_run)
    return devin_backend.wipe_all_caches(dry_run=dry_run)

def devin_wipe_archived(dry_run: bool = False, confirm: bool = False) -> dict:
    return devin_wipe(dry_run=dry_run, confirm=confirm, archived_only=True)


def project_artifacts(tool: str, project: str, session: Optional[str] = None) -> dict:
    """Plans and memories belonging to a project.

    Only Claude Code and Claude Desktop have these — the other tools keep no
    equivalent per-project artifact store — so `supported` tells the client
    whether an empty result means "none yet" or "not a thing for this tool".

    When `session` is given, artifacts that came out of that specific
    conversation are flagged: a plan records the session that last exited plan
    mode, and a memory's frontmatter records the session that wrote it.
    """
    global _PLANS
    if not tool.startswith("Claude"):
        return {"supported": False, "plans": [], "memories": []}

    import claude_backend as cb
    proj = _resolve(project)
    session_id = _backend(tool).session_id(_resolve(session)) if session else None

    if _PLANS is None:
        _PLANS = cb.scan_all_plans()

    plans = [
        {
            "slug": p.slug,
            "status": p.status,
            "timestamp": p.timestamp or "",
            "paths": p.plan_paths,
            "from_session": bool(session_id) and p.last_session_id == session_id,
        }
        for p in _PLANS
        if p.project_dir == proj.encoded_dir
    ]
    memories = [
        {
            "name": m.name,
            "description": m.description,
            "type": m.mem_type,
            "path": m.filepath,
            "from_session": bool(session_id) and m.origin_session == session_id,
        }
        for m in proj.memories
    ]
    return {"supported": True, "plans": plans, "memories": memories}


def artifact_read(path: str) -> dict:
    """Read a plan or memory file.

    Confined to ~/.claude with the same `is_within` check the delete paths use —
    without it this method would be an arbitrary file-read primitive on the
    other end of the pipe."""
    import claude_backend as cb
    from common import is_within

    if not is_within(cb.CLAUDE_DIR, path):
        raise ValueError(f"refusing to read outside {cb.CLAUDE_DIR}")
    frontmatter, body = cb.get_memory_content(path)
    return {"path": path, "frontmatter": frontmatter, "body": body}


def mcp_read(tool: str, project: Optional[str] = None) -> List[dict]:
    return [dataclasses.asdict(s) for s in mcp_config.read_servers(tool, project)]


def mcp_write(tool: str, name: str, enabled: bool, project: Optional[str] = None) -> dict:
    return mcp_config.set_server(tool, name, enabled, project)


METHODS = {
    "tools.detect": tools_detect,
    "tools.scan": tools_scan,
    "session.messages": session_messages,
    "session.export": session_export,
    "session.import": session_import,
    "session.copy": session_copy,
    "session.delete": session_delete,
    "project.delete": project_delete,
    "devin.wipe": devin_wipe,
    "devin.wipeArchived": devin_wipe_archived,
    "project.artifacts": project_artifacts,
    "artifact.read": artifact_read,
    "mcp.read": mcp_read,
    "mcp.write": mcp_write,
}


# ---------------------------------------------------------------------------
# Loop
# ---------------------------------------------------------------------------


def handle_request(req: dict) -> dict:
    rid = req.get("id")
    method = req.get("method")
    if method not in METHODS:
        return {"id": rid, "error": {"type": "UnknownMethod", "message": f"no method {method!r}"}}
    try:
        return {"id": rid, "result": METHODS[method](**(req.get("params") or {}))}
    except Exception as exc:
        return {
            "id": rid,
            "error": {
                "type": type(exc).__name__,
                "message": str(exc),
                "traceback": traceback.format_exc(),
            },
        }


def main() -> None:
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError as exc:
            _emit({"id": None, "error": {"type": "JSONDecodeError", "message": str(exc)}})
        else:
            _emit(handle_request(req))


if __name__ == "__main__":
    main()
