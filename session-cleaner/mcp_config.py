"""Read and flip MCP server enablement for every tool the manager knows about.

Each tool keeps its MCP servers in its own file, in its own format, with its
own idea of what "off" means. The table below was verified against the tools'
own sources rather than their docs:

| Tool                  | Global                             | Project                        | Off means               |
|-----------------------|------------------------------------|--------------------------------|-------------------------|
| Claude Code / Desktop | ~/.claude.json `mcpServers`        | <proj>/.mcp.json               | see below               |
| Codex CLI             | ~/.codex/config.toml               | <proj>/.codex/config.toml      | `enabled = false`       |
| Cursor IDE / CLI      | ~/.cursor/mcp.json                 | <proj>/.cursor/mcp.json        | `"disabled": true`      |
| OpenCode family       | ~/.config/<tool>/<tool>.json[c]    | <proj>/.<tool>/<tool>.json[c]  | `"enabled": false`      |
| pi.dev                | ~/.pi/agent/mcp.json               | <proj>/.pi/mcp.json            | name in `disabledServers` |
| Oh My Pi (omp)        | ~/.omp/agent/mcp.json              | <proj>/.omp/mcp.json           | name in `disabledServers` |

Claude is the odd one — see `ClaudeMcp` for the full rule. Globally its entries
carry a plain `disabled` bool; per project, servers are switched off by name in
`projects[<abs path>].disabledMcpServers`, while servers from a committed
`.mcp.json` are instead *approved* through `enabledMcpjsonServers` /
`disabledMcpjsonServers`. Claude treats a committed server in neither list as
pending and prompts for it; this module exposes the binary view the UI asked
for — pending reads as off, and a write always puts the name explicitly into
one list and removes it from the other.

Two rules hold for every writer here:

  * **Targeted edits only.** We replace the exact span of the one value being
    changed and leave every other byte alone. `~/.codex/config.toml` and the
    OpenCode-family files carry comments (the latter fails a plain
    `json.load`), and a reserialise would silently eat them.
  * **Fail loudly.** If the anchor for a value can't be found, raise rather
    than guess — a wrong offset here corrupts a config the user depends on.
"""

import json
import os
import re
import shutil
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

# ---------------------------------------------------------------------------
# Config locations
# ---------------------------------------------------------------------------

CLAUDE_CONFIG = os.path.expanduser("~/.claude.json")
CODEX_CONFIG = os.path.expanduser("~/.codex/config.toml")
CURSOR_CONFIG = os.path.expanduser("~/.cursor/mcp.json")
PI_CONFIG = os.path.expanduser("~/.pi/agent/mcp.json")
OMP_CONFIG = os.path.expanduser("~/.omp/agent/mcp.json")

# display name -> (global config dir, candidate filenames, project subdirectory)
FAMILY_PATHS = {
    "OpenCode": ("~/.config/opencode", ("opencode.json", "opencode.jsonc"), ".opencode"),
    "KiloCode": ("~/.config/kilo", ("kilo.json", "kilo.jsonc"), ".kilo"),
    "MiMoCode": ("~/.config/mimocode", ("mimocode.json", "mimocode.jsonc"), ".mimocode"),
}

GLOBAL = "global"
PROJECT = "project"


@dataclass
class ServerState:
    name: str
    enabled: bool
    scope: str                 # GLOBAL | PROJECT
    source_file: str           # file the state was read from ("" if none yet)
    inherited: bool = False    # project row showing a server defined globally


class McpUnsupported(Exception):
    """Raised for a tool/scope with no MCP configuration available."""


# ---------------------------------------------------------------------------
# JSON / JSONC span scanner
#
# We need the character span of one value inside a file we must not reformat,
# so a parse-and-dump round trip is out. This walks the raw text and records
# the span of every value by key path, tolerating // and /* */ comments.
# ---------------------------------------------------------------------------


def _skip_ws(s: str, i: int) -> int:
    n = len(s)
    while i < n:
        c = s[i]
        if c in " \t\r\n":
            i += 1
        elif c == "/" and i + 1 < n and s[i + 1] == "/":
            j = s.find("\n", i)
            i = n if j < 0 else j + 1
        elif c == "/" and i + 1 < n and s[i + 1] == "*":
            j = s.find("*/", i)
            i = n if j < 0 else j + 2
        else:
            break
    return i


def _end_of_string(s: str, i: int) -> int:
    i += 1
    while i < len(s):
        if s[i] == "\\":
            i += 2
            continue
        if s[i] == '"':
            return i + 1
        i += 1
    raise ValueError("unterminated string in config")


def _scan(s: str, i: int, path: list, out: Dict[Tuple, Tuple[int, int]]) -> int:
    i = _skip_ws(s, i)
    start = i
    c = s[i]
    if c == "{":
        i += 1
        while True:
            i = _skip_ws(s, i)
            if s[i] == "}":
                i += 1
                break
            key_end = _end_of_string(s, i)
            key = json.loads(s[i:key_end])
            i = _skip_ws(s, key_end)
            if s[i] != ":":
                raise ValueError(f"expected ':' at offset {i}")
            i = _scan(s, i + 1, path + [key], out)
            i = _skip_ws(s, i)
            if s[i] == ",":
                i += 1
    elif c == "[":
        i += 1
        idx = 0
        while True:
            i = _skip_ws(s, i)
            if s[i] == "]":
                i += 1
                break
            i = _scan(s, i, path + [idx], out)
            idx += 1
            i = _skip_ws(s, i)
            if s[i] == ",":
                i += 1
    elif c == '"':
        i = _end_of_string(s, i)
    else:
        while i < len(s) and s[i] not in ",}]" and not s[i].isspace():
            i += 1
    out[tuple(path)] = (start, i)
    return i


def _spans(text: str) -> Dict[Tuple, Tuple[int, int]]:
    out: Dict[Tuple, Tuple[int, int]] = {}
    _scan(text, 0, [], out)
    return out


def _member_indent(text: str, brace: int) -> str:
    """Indentation used by the first member of the object opening at `brace`."""
    line_end = text.find("\n", brace)
    if line_end < 0:
        return "  "
    m = re.match(r"[ \t]*", text[line_end + 1:])
    return m.group(0) or "  "


def _set_json(text: str, path: Tuple, literal: str) -> str:
    """Replace the value at `path`, or insert the key if its parent exists."""
    spans = _spans(text)
    if path in spans:
        start, end = spans[path]
        return text[:start] + literal + text[end:]
    parent = path[:-1]
    if parent not in spans:
        raise KeyError(f"no anchor for {'.'.join(map(str, path))} — refusing to guess")
    pstart, _ = spans[parent]
    brace = text.index("{", pstart)
    indent = _member_indent(text, brace)
    member = f"\n{indent}{json.dumps(path[-1])}: {literal},"
    return text[:brace + 1] + member + text[brace + 1:]


def _read_jsonc(path: str) -> Tuple[str, dict]:
    """Return the raw text and its parsed form, tolerating comments."""
    text = open(path).read()
    stripped = re.sub(r"^[ \t]*//.*$", "", text, flags=re.M)
    stripped = re.sub(r"/\*.*?\*/", "", stripped, flags=re.S)
    stripped = re.sub(r",(\s*[}\]])", r"\1", stripped)
    return text, json.loads(stripped)


def _save(path: str, text: str) -> str:
    """Write `text` to `path`, leaving a timestamped backup of the original."""
    backup = ""
    if os.path.exists(path):
        backup = f"{path}.bak-mcp-{time.strftime('%Y%m%d%H%M%S')}"
        shutil.copy2(path, backup)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)
    return backup


def _first_existing(directory: str, names) -> str:
    directory = os.path.expanduser(directory)
    for name in names:
        candidate = os.path.join(directory, name)
        if os.path.isfile(candidate):
            return candidate
    return os.path.join(directory, names[0])


# ---------------------------------------------------------------------------
# Per-tool handlers
# ---------------------------------------------------------------------------


class _Handler:
    """Reads and writes one tool's MCP state for one scope."""

    def path(self, scope: str, project: Optional[str]) -> str:
        raise NotImplementedError

    def read(self, scope: str, project: Optional[str]) -> List[ServerState]:
        raise NotImplementedError

    def write(self, scope: str, project: Optional[str], name: str, enabled: bool) -> dict:
        raise NotImplementedError


class _JsonFlagHandler(_Handler):
    """Servers live under one object key; one bool per server decides state.

    Covers Cursor (`mcpServers` / `disabled`), the OpenCode family
    (`mcp` / `enabled`) and Claude's global block (`mcpServers` / `disabled`).
    """

    container = "mcpServers"
    flag = "disabled"
    flag_means_off = True      # True: flag=true disables. False: flag=false disables.

    def read(self, scope, project) -> List[ServerState]:
        path = self.path(scope, project)
        if not os.path.isfile(path):
            return []
        _, data = _read_jsonc(path)
        servers = data.get(self.container) or {}
        out = []
        for name, entry in servers.items():
            raw = entry.get(self.flag) if isinstance(entry, dict) else None
            if raw is None:
                enabled = True
            else:
                enabled = (not raw) if self.flag_means_off else bool(raw)
            out.append(ServerState(name, enabled, scope, path))
        return out

    def write(self, scope, project, name, enabled) -> dict:
        path = self.path(scope, project)
        if not os.path.isfile(path):
            raise McpUnsupported(f"{path} does not exist")
        text, data = _read_jsonc(path)
        if name not in (data.get(self.container) or {}):
            raise KeyError(f"{name} is not defined in {path}")
        value = (not enabled) if self.flag_means_off else enabled
        updated = _set_json(text, (self.container, name, self.flag), "true" if value else "false")
        return {"file": path, "backup": _save(path, updated), "enabled": enabled}


class CursorMcp(_JsonFlagHandler):
    container = "mcpServers"
    flag = "disabled"
    flag_means_off = True

    def path(self, scope, project) -> str:
        if scope == GLOBAL:
            return CURSOR_CONFIG
        return os.path.join(project, ".cursor", "mcp.json")


class OpencodeFamilyMcp(_JsonFlagHandler):
    container = "mcp"
    flag = "enabled"
    flag_means_off = False

    def __init__(self, display_name: str):
        self._dir, self._names, self._subdir = FAMILY_PATHS[display_name]

    def path(self, scope, project) -> str:
        if scope == GLOBAL:
            return _first_existing(self._dir, self._names)
        return _first_existing(os.path.join(project, self._subdir), self._names)


class PiMcp(_Handler):
    """pi has no native MCP — support comes from the third-party
    `pi-mcp-adapter`, which keeps a `disabledServers` name list alongside
    `mcpServers`. Absent the adapter there is simply no file."""

    def path(self, scope, project) -> str:
        if scope == GLOBAL:
            return PI_CONFIG
        return os.path.join(project, ".pi", "mcp.json")

    def read(self, scope, project) -> List[ServerState]:
        path = self.path(scope, project)
        if not os.path.isfile(path):
            return []
        _, data = _read_jsonc(path)
        off = set(data.get("disabledServers") or [])
        return [
            ServerState(name, name not in off, scope, path)
            for name in (data.get("mcpServers") or {})
        ]

    def write(self, scope, project, name, enabled) -> dict:
        path = self.path(scope, project)
        if not os.path.isfile(path):
            raise McpUnsupported(
                "pi has no MCP config — install pi-mcp-adapter to create " + path
            )
        text, data = _read_jsonc(path)
        off = [s for s in (data.get("disabledServers") or []) if s != name]
        if not enabled:
            off.append(name)
        updated = _set_array(text, ("disabledServers",), sorted(off))
        return {"file": path, "backup": _save(path, updated), "enabled": enabled}


class OmpMcp(_Handler):
    """Oh My Pi keeps `mcpServers` + `disabledServers` in ~/.omp/agent/mcp.json
    (and optionally `<proj>/.omp/mcp.json`), same shape as pi-mcp-adapter."""

    def path(self, scope, project) -> str:
        if scope == GLOBAL:
            return OMP_CONFIG
        return os.path.join(project, ".omp", "mcp.json")

    def read(self, scope, project) -> List[ServerState]:
        path = self.path(scope, project)
        if not os.path.isfile(path):
            return []
        _, data = _read_jsonc(path)
        off = set(data.get("disabledServers") or [])
        return [
            ServerState(name, name not in off, scope, path)
            for name in (data.get("mcpServers") or {})
        ]

    def write(self, scope, project, name, enabled) -> dict:
        path = self.path(scope, project)
        if not os.path.isfile(path):
            raise McpUnsupported("Oh My Pi MCP config not found at " + path)
        text, data = _read_jsonc(path)
        off = [s for s in (data.get("disabledServers") or []) if s != name]
        if not enabled:
            off.append(name)
        updated = _set_array(text, ("disabledServers",), sorted(off))
        return {"file": path, "backup": _save(path, updated), "enabled": enabled}


class ClaudeMcp(_Handler):
    """Globally, each server carries a `disabled` bool.

    Per project there are two separate mechanisms and it matters which one a
    given server falls under:

      * Servers defined globally or in the project's own `mcpServers` block are
        switched off by listing them in `disabledMcpServers`. This is the one
        that is actually in use — 32 of the projects in ~/.claude.json set it.
      * Servers that come from a committed `.mcp.json` are *approved* instead,
        via `enabledMcpjsonServers` / `disabledMcpjsonServers`. Both lists are
        empty in every project here, since none of them ship a `.mcp.json`.

    `claude_backend.get_project_mcp_status` already resolves the first rule
    (global ∪ local, minus disabled), so it is reused rather than restated.
    """

    def path(self, scope, project) -> str:
        if scope == GLOBAL:
            return CLAUDE_CONFIG
        return os.path.join(os.path.expanduser(project), ".mcp.json")

    def read(self, scope, project) -> List[ServerState]:
        if scope == GLOBAL:
            return _ClaudeGlobal().read(scope, project)

        import claude_backend as cb
        key = self._project_key(project)
        data = cb.load_config()
        status = cb.get_project_mcp_status(data, key)
        disabled, local = set(status["disabled"]), set(status["local"])

        # get_project_mcp_status works from global server *names*, so a server
        # switched off globally would still read as on here. Intersect with the
        # global state: off globally means off everywhere.
        globally = {s.name: s.enabled for s in _ClaudeGlobal().read(GLOBAL, None)}
        out = [
            ServerState(name, name not in disabled and globally.get(name, True),
                        PROJECT, CLAUDE_CONFIG, inherited=name not in local)
            for name in sorted(set(cb.get_global_mcp_servers(data)) | local)
        ]

        mcp_json = self.path(PROJECT, project)
        if os.path.isfile(mcp_json):
            approved = set(data["projects"][key].get("enabledMcpjsonServers") or [])
            _, committed = _read_jsonc(mcp_json)
            out.extend(
                ServerState(name, name in approved, PROJECT, mcp_json)
                for name in (committed.get("mcpServers") or {})
            )
        return out

    def write(self, scope, project, name, enabled) -> dict:
        if scope == GLOBAL:
            return _ClaudeGlobal().write(scope, project, name, enabled)

        key = self._project_key(project)
        text = open(CLAUDE_CONFIG).read()
        entry = self._project_entry(project)

        if self._is_committed(project, name):
            on = [s for s in (entry.get("enabledMcpjsonServers") or []) if s != name]
            off = [s for s in (entry.get("disabledMcpjsonServers") or []) if s != name]
            (on if enabled else off).append(name)
            text = _set_array(text, ("projects", key, "enabledMcpjsonServers"), sorted(on))
            text = _set_array(text, ("projects", key, "disabledMcpjsonServers"), sorted(off))
        else:
            off = [s for s in (entry.get("disabledMcpServers") or []) if s != name]
            if not enabled:
                off.append(name)
            text = _set_array(text, ("projects", key, "disabledMcpServers"), sorted(off))

        return {"file": CLAUDE_CONFIG, "backup": _save(CLAUDE_CONFIG, text), "enabled": enabled}

    def _is_committed(self, project: str, name: str) -> bool:
        mcp_json = self.path(PROJECT, project)
        if not os.path.isfile(mcp_json):
            return False
        _, data = _read_jsonc(mcp_json)
        return name in (data.get("mcpServers") or {})

    def _project_key(self, project: str) -> str:
        key = os.path.expanduser(project)
        _, data = _read_jsonc(CLAUDE_CONFIG)
        if key not in (data.get("projects") or {}):
            raise KeyError(f"{key} has no entry in {CLAUDE_CONFIG}")
        return key

    def _project_entry(self, project: str) -> dict:
        _, data = _read_jsonc(CLAUDE_CONFIG)
        return (data.get("projects") or {}).get(os.path.expanduser(project)) or {}


class _ClaudeGlobal(_JsonFlagHandler):
    container = "mcpServers"
    flag = "disabled"
    flag_means_off = True

    def path(self, scope, project) -> str:
        return CLAUDE_CONFIG


class CodexMcp(_Handler):
    """TOML tables, one per server, with an optional `enabled` key. The file is
    heavily commented, so edits are anchored to the table header."""

    def path(self, scope, project) -> str:
        if scope == GLOBAL:
            return CODEX_CONFIG
        return os.path.join(project, ".codex", "config.toml")

    def read(self, scope, project) -> List[ServerState]:
        path = self.path(scope, project)
        if not os.path.isfile(path):
            return []
        text = open(path).read()
        out = []
        for name, start, end in _toml_tables(text):
            body = text[start:end]
            # [ \t] not \s — \s would eat the newline and glue the next table on.
            m = re.search(r"^enabled[ \t]*=[ \t]*(true|false)[ \t]*$", body, re.M)
            out.append(ServerState(name, m.group(1) == "true" if m else True, scope, path))
        return out

    def write(self, scope, project, name, enabled) -> dict:
        path = self.path(scope, project)
        if not os.path.isfile(path):
            raise McpUnsupported(f"{path} does not exist")
        text = open(path).read()
        for table, start, end in _toml_tables(text):
            if table != name:
                continue
            body = text[start:end]
            literal = "true" if enabled else "false"
            # [ \t] not \s — \s would eat the newline and glue the next table on.
            m = re.search(r"^enabled[ \t]*=[ \t]*(true|false)[ \t]*$", body, re.M)
            if m:
                body = body[:m.start()] + f"enabled = {literal}" + body[m.end():]
            else:
                header_end = body.index("\n") + 1
                body = body[:header_end] + f"enabled = {literal}\n" + body[header_end:]
            updated = text[:start] + body + text[end:]
            return {"file": path, "backup": _save(path, updated), "enabled": enabled}
        raise KeyError(f"[mcp_servers.{name}] not found in {path}")


def _toml_tables(text: str):
    """Yield (server_name, span_start, span_end) for each [mcp_servers.X] table.

    The span runs to the next top-level table header so that nested tables
    such as [mcp_servers.X.env] stay inside their parent's body."""
    headers = [
        (m.start(), m.group(1) or m.group(2))
        for m in re.finditer(r'^\[mcp_servers\.(?:"([^"]+)"|([^\].]+))\]\s*$', text, re.M)
    ]
    bounds = [m.start() for m in re.finditer(r"^\[", text, re.M)]
    for start, name in headers:
        following = [b for b in bounds if b > start and not _is_subtable(text, b, name)]
        yield name, start, following[0] if following else len(text)


def _is_subtable(text: str, offset: int, name: str) -> bool:
    line = text[offset:text.find("\n", offset)]
    return line.startswith(f'[mcp_servers."{name}".') or line.startswith(f"[mcp_servers.{name}.")


def _set_array(text: str, path: Tuple, values: List[str]) -> str:
    """Replace a string array with a re-serialised one at the same indent."""
    spans = _spans(text)
    if path in spans:
        start, end = spans[path]
        indent = re.match(r"[ \t]*", text[text.rfind("\n", 0, start) + 1:]).group(0)
    else:
        parent = path[:-1]
        if parent not in spans:
            raise KeyError(f"no anchor for {'.'.join(map(str, path))} — refusing to guess")
        pstart, _ = spans[parent]
        brace = text.index("{", pstart)
        indent = _member_indent(text, brace)
        literal = _array_literal(values, indent)
        member = f"\n{indent}{json.dumps(path[-1])}: {literal},"
        return text[:brace + 1] + member + text[brace + 1:]
    return text[:start] + _array_literal(values, indent) + text[end:]


def _array_literal(values: List[str], indent: str) -> str:
    if not values:
        return "[]"
    inner = indent + "  "
    body = ",\n".join(f"{inner}{json.dumps(v)}" for v in values)
    return "[\n" + body + f"\n{indent}]"


# ---------------------------------------------------------------------------
# Registry + public API
# ---------------------------------------------------------------------------

HANDLERS: Dict[str, Any] = {
    "Claude Code": ClaudeMcp,
    "Claude Desktop": ClaudeMcp,
    "Cursor IDE": CursorMcp,
    "Cursor CLI": CursorMcp,
    "Codex CLI": CodexMcp,
    "OpenCode": lambda: OpencodeFamilyMcp("OpenCode"),
    "KiloCode": lambda: OpencodeFamilyMcp("KiloCode"),
    "MiMoCode": lambda: OpencodeFamilyMcp("MiMoCode"),
    "pi.dev": PiMcp,
    "Oh My Pi": OmpMcp,
}


def _handler(tool: str) -> _Handler:
    try:
        return HANDLERS[tool]()
    except KeyError:
        raise McpUnsupported(f"unknown tool {tool!r}")


def read_servers(tool: str, project: Optional[str] = None) -> List[ServerState]:
    """MCP servers for `tool`. Global scope when `project` is None."""
    scope = PROJECT if project else GLOBAL
    return _handler(tool).read(scope, project)


def set_server(tool: str, name: str, enabled: bool, project: Optional[str] = None) -> dict:
    """Flip one server on or off. Returns the file touched and its backup."""
    scope = PROJECT if project else GLOBAL
    return _handler(tool).write(scope, project, name, enabled)


def config_path(tool: str, project: Optional[str] = None) -> str:
    """The file `read_servers`/`set_server` would use for this tool and scope."""
    return _handler(tool).path(PROJECT if project else GLOBAL, project)
