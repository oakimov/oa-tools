# session-cleaner

CLI and TUI tools for browsing and cleaning up local session data left behind
by Claude Code, Cursor, Codex CLI, OpenCode, pi.dev, Oh My Pi (omp), and the Devin CLI. All
tools share the same
navigation model — **project list → conversation/session list → message
deep-dive** — and the same look, built on a common TUI toolkit.

## Screenshots

**Conversation list** (Claude Code, project detail view — conversations on
the left, MCP servers/memories/plans on the right):

![Conversation list](assets/conversation-list.png)

**Message viewer** (tool calls and their results rendered inline, not just
prose text):

![Message viewer](assets/message-viewer.png)

## Architecture

| File | Purpose |
|------|---------|
| `common.py` | Low-level utilities shared by everything: size/timestamp formatting, JSON I/O, path-safety checks, and tool-call/tool-result rendering (`format_tool_call`, `format_tool_result`, `strip_top_lines`) used by all six backends' message viewers. |
| `tui_kit.py` | Shared `prompt_toolkit` scaffolding: canonical style sheet, app bootstrapping (`run_app`/`run_custom`), declarative key-binding wiring (`bind_keys`), the confirm-before-delete dialog (`ConfirmMixin`), and the scrollable message-transcript viewer (`MessageScrollMixin`, used by all six tools). |
| `browser_tui.py` | Generic **project → item → message** browser (`ListDrillTUI`). Codex, OpenCode, and Cursor's primary chat view are thin subclasses of this: they configure a handful of class attributes (noun labels, optional archive/reconcile/multi-select) and implement small data-access hooks (`_scan_top`, `_mid_row_text`, `_delete_mid_one`, ...); navigation, rendering scaffold, confirm dialog, key dispatch, and app bootstrap all live here once. |
| `claude_backend.py` / `claude_tui.py` | Claude Code: scans `~/.claude.json` and `~/.claude/projects/`, and (transparently, on every delete) the Claude Desktop app's own session index at `~/Library/Application Support/Claude/claude-code-sessions/{account}/{org}/local_*.json` — a separate mirror the Desktop app uses for its own session sidebar, keyed to the CLI transcript by `cliSessionId`. `ClaudeCleanerTUI` is **not** built on `browser_tui` — its dual-pane project-detail layout (conversations + memories/MCP/plans side-by-side) is a genuinely different shape — but it shares `tui_kit`'s confirm dialog and message-transcript viewer, and implements the same `Space`-to-select / bulk-delete pattern independently for both its project list and conversation list. |
| `cursor_backend.py` / `cursor_tui.py` | Cursor **IDE**: scans the global SQLite store (`state.vscdb`) and workspace mappings. `CursorCleanerTUI` subclasses `browser_tui.ListDrillTUI` for its workspace → conversation → message flow (opting into archive, reconcile, and top-level multi-select). It also embeds a second, independent `ListDrillTUI` instance, `CursorCliChatsTUI` (`c` key), for the **CLI** (`cursor-agent`)'s separate `~/.cursor/chats/` store — and layers a third, bespoke pair of views (`g`) for Cursor's local **agent projects** (Background Agents), whose shape (members are either real chats or agent-only, no per-member delete) doesn't fit the generic engine at all. |
| `cursor_crypt.py` | Decryption for Cursor's `EncryptedBlobStore` (AES-256-GCM), reverse-engineered from Cursor's own shipped JS — see the module docstring for the full writeup, including what it's actually used for. Pure crypto primitive (`derive_key`, `decrypt_blob`); `cursor_backend.py` owns finding candidate keys/ciphertext and wiring it in as a seamless fallback in `get_bubble_messages`. |
| `codex_backend.py` / `codex_tui.py` | Codex CLI **and** Codex/ChatGPT desktop app: scans `~/.codex/session_index.jsonl`, `history.jsonl`, the `sessions/` tree, **and** the app's SQLite stores (`state_*.sqlite` threads, `thread_history_*.sqlite`, `sqlite/codex-dev.db` catalog, plus goals/queue/memories and `.codex-global-state.json`). Sessions are grouped into "projects" by `cwd`. `CodexCleanerTUI` is a ~90-line `browser_tui.ListDrillTUI` subclass. |
| `opencode_backend.py` / `opencode_tui.py` | OpenCode: scans `~/.local/share/opencode/opencode.db` (SQLite). Sessions are grouped into "projects" by `session.directory` directly. `OpencodeCleanerTUI` is a ~75-line `browser_tui.ListDrillTUI` subclass. |
| `pi_backend.py` / `pi_tui.py` | pi.dev: scans `~/.pi/agent/sessions/{encoded-cwd}/{timestamp}_{uuid}.jsonl` — sessions are already grouped one directory per project, and the real cwd is read directly from each session file's leading `session` event. `PiCleanerTUI` is a ~65-line `browser_tui.ListDrillTUI` subclass. |
| `omp_backend.py` / `omp_tui.py` | Oh My Pi (omp): same JSONL-per-project layout as pi.dev under `~/.omp/agent/sessions/`, plus per-session artifact sidecar dirs (`…/{timestamp}_{uuid}/`) and `history.db` (`session_titles` / prompt history). Titles prefer the session header / `title` slot / `title_change` events. `OmpCleanerTUI` is a thin `ListDrillTUI` subclass. |
| `devin_backend.py` / `devin_tui.py` | Devin CLI (Cognition): scans `~/.local/share/devin/cli/sessions.db` (SQLite) plus its sidecar caches (`session_locks/`, `transcripts/`, `cli/summaries/`, `logs/`; see Data models — verified against `devin-decompiled/workbench/ylr/chunk_dVl.js` sessionInfoCache/messageStore). Sessions are grouped into "projects" by `sessions.working_directory`. Transcripts live in the `message_nodes` *forest* — each turn re-parents onto a fresh copy of the context prefix, so the readable transcript is the single root→tip chain picked by `sessions.main_chain_id`; copies of earlier messages created by branching/compaction share a `message_id` and are deduped on render. `DevinCleanerTUI` subclasses `browser_tui.ListDrillTUI` (`r` reconciles orphaned CLI caches and vacuums the DB; `R` also clears summaries/logs), plus an embedded second browser (`a` key) for **ACP agent sessions** (`r` sweeps `windsurfSpace.sessionWorkspace` orphans; `R` bulk-deletes 0-msg husks that flash at startup — via `sessionInfoCache` rehydration in `devin-decompiled` — plus legacy `windsurf.acp.metadataCache`/`eventLog` and per-workspace `agentSessions` caches). **`W`** fully wipes every session-derived cache (CLI + IDE) and repopulates on restart — `devin_backend.wipe_all_caches()` bulk-deletes `acp-messages/*.db`, `windsurf.acp.sessioninfo.*`/`session/*`/`messageStore`/`connectorRegistry`, Spaces ACP refs, `agentSessions` workspace caches, and CLI DB+sidecars, preserving `secret://windsurf_auth.*`/`credentials.toml`; also `devin-cleaner.py --wipe` / `cleaner.py devin --wipe` (with `--dry-run`) and `rpc_server devin.wipe` (confirm-gated) — see below. |
| `claude-cleaner.py` / `cursor-cleaner.py` / `codex-cleaner.py` / `opencode-cleaner.py` / `pi-cleaner.py` / `omp-cleaner.py` / `devin-cleaner.py` | Thin entry points — each just launches its tool's TUI. |
| `claude-mcp.py` | CLI for MCP server management and project cleanup (Claude Code only — the others have no equivalent config). |
| `cleaner.py` | Unified dispatcher: `python cleaner.py <claude\|cursor\|codex\|opencode\|pi\|omp\|devin>`. |
| `rpc_server.py` | Headless JSON-RPC front end over `convert_backends`' tool registry, spoken in line-delimited JSON on stdin/stdout. Backs the macOS app; the TUIs don't use it. Method dispatch is an explicit allowlist, and session objects cross the pipe as opaque handles because several backend calls take live dataclass instances rather than ids. |
| `mcp_config.py` | Reads and flips MCP server enablement for every tool, at global **and** project scope, deriving the scope from which file a server actually comes from. Writes are anchored line edits that leave the rest of the file byte-identical — `~/.codex/config.toml` and the OpenCode-family files carry comments a reserialise would eat — with a timestamped `.bak` before each change. |
| `macapp/` | SwiftUI front end (`swift build`, or `./macapp/make_app.sh` for a `.app`). Sidebar tree of tools → projects → conversations, transcript reader, and a right rail that shows a scope-aware MCP panel for a tool or project, and session stats plus the project's plans and memories for a conversation. Drag a conversation onto another tool to copy it; multi-select and right-click to delete. |
| `settings-propagate.py` | Propagates default permissions and skill overrides to all `.claude/settings.local.json` files, plus the same permissions translated to Devin (`Exec(...)`/`Write(...)`, into `~/.config/devin/config.json` + per-project `.devin/config.local.json`) and Cursor CLI (`Shell(cmd:*)`/`Mcp(server:tool)`, into `~/.cursor/cli-config.json` + per-project `.cursor/cli.json`). `Skill(...)` rules have no equivalent and are skipped; `--no-global` skips the user-wide configs. |
| `settings.local.json` | Canonical defaults file used by `settings-propagate.py`. |

## Usage

```bash
python cleaner.py claude    # or: python claude-cleaner.py
python cleaner.py cursor    # or: python cursor-cleaner.py  (press 'c' inside for CLI chats)
python cleaner.py codex     # or: python codex-cleaner.py
python cleaner.py opencode  # or: python opencode-cleaner.py
python cleaner.py pi        # or: python pi-cleaner.py
python cleaner.py omp       # or: python omp-cleaner.py
python cleaner.py devin     # or: python devin-cleaner.py
python cleaner.py devin --wipe --dry-run   # preview full wipe counts
python cleaner.py devin --wipe             # confirm-gated full wipe (repopulates on restart)

python devin-cleaner.py --wipe --dry-run   # same, via thin entry
python devin-cleaner.py --wipe             # confirm-gated

python claude-mcp.py tui   # same Claude TUI, reached through the MCP CLI
python claude-mcp.py list  # list registered Claude Code project paths
```

### macOS app

```bash
./macapp/make_app.sh && open macapp/build/SessionManager.app
```

The bundle carries a copy of the Python modules in `Contents/Resources` and
spawns `rpc_server.py` as a child process, which exits with the app. For
development, `swift run` from `macapp/` falls back to the checkout instead.

The app covers all ten tools in `convert_backends.BACKENDS`, not just the six
with TUIs — Claude Desktop, Cursor CLI, KiloCode and MiMoCode included. Claude
Code and Claude Desktop (and Cursor IDE and Cursor CLI) stay separate rows,
since they are separate stores.

Two things worth knowing:

* **Copy keeps the source cwd.** Dropping a conversation on a tool imports it
  under the project it came from, so the same project groups it on both sides.
  Cursor IDE is export-only (`import_transcript` raises — its chat storage is
  encrypted), and copying *into* the OpenCode family currently no-ops: the
  `opencode import` CLI accepts the document and writes nothing. Copying into
  Claude Code, Codex CLI and pi.dev round-trips cleanly.
* **MCP state is binary.** On means approved, off means rejected. Claude treats
  a `.mcp.json` server in neither list as *pending* and prompts for it; the app
  shows pending as off and writes an explicit decision on the first toggle.
* **Artifacts are Claude-only.** Opening a conversation lists its project's
  plans (with status) and memories (with type) in the rail; clicking one opens
  the file. A `↳` marks an artifact the open conversation itself produced —
  the plan it last exited plan mode with, or a memory whose frontmatter names
  it as `originSessionId`. The other tools keep no equivalent artifact store,
  so the section is hidden rather than shown empty.

To sanity-check the backend without the app:

```bash
echo '{"id":1,"method":"tools.detect"}' | python3 rpc_server.py
```

## Views (all tools)

| View | Description |
|------|-------------|
| **Project list** | Projects/workspaces sorted by total size, with conversation/session counts. |
| **Conversation / session list** | Items within a project, newest first. Claude Code also shows a memories/MCP/plans side panel here. |
| **Message viewer** | Full message history for the selected conversation/session, scrollable. Renders tool calls and their results too (`[tool call] name: args` / `[tool result]\n...`), not just prose text — a turn that's purely a tool invocation used to render as "(no text content)". Tool *result* text has its first 5 lines stripped (`common.strip_top_lines`) to drop the boilerplate preamble some tools prepend (e.g. Codex's exec_command: chunk id, wall time, exit code, token count, an "Output:" marker). |
| **Confirm delete** | Confirm prompt before removing any item. |

### Keybindings

| Key | Context | Action |
|-----|---------|--------|
| `↑`/`↓` | everywhere | Navigate / scroll |
| `PgUp`/`PgDn` | message/memory viewer | Scroll pages |
| `Enter` | project list, item list | Open selected item |
| `Space` | project list, item list | Toggle multi-select — at both levels, in all six tools |
| `d` | everywhere | Delete current item, or every selected item if any are checked |
| `y` | confirm | Confirm action |
| `Esc` / `Backspace` | everywhere | Go back |
| `q` | top level | Quit; elsewhere, go back |

Claude Code adds `Tab` (switch conversations/memories pane), `1`/`2` (sort by
date/size), `m` (toggle MCP status), `D`/`A` (disable MCP for one/all
projects), `p` (plans cleanup view), `r` (reconcile — removes Claude Desktop
session-index entries that no longer point at a real transcript). Cursor adds `a` (archive), `A`
(delete all in workspace), `r` (reconcile — sweeps orphaned chat records **and**
leftover agent-store artifacts), `g` (open the agent-projects view), and `c`
(open the CLI-chats view — a second, independent project → chat → message
browser for `cursor-agent`'s own store; `Esc`/`q` at its top level returns to
the IDE view). Codex adds `D` (delete all sessions in project) and `r`
(reconcile — reports orphaned index/file entries). OpenCode adds `D` (delete
all sessions in project), matching Codex. pi.dev adds `D` (delete all
sessions in project), also matching Codex. Devin adds `a` (open the ACP
agent-sessions view — a second, independent directory → session → message
browser for the transcripts other ACP agents wrote into Devin's store;
only sessions with a readable, non-empty transcript are listed — index-only
husks, empty-DB husks, and transcript-less ghosts/orphans are hidden (they
remain cleanable via `r`/`R` below);
`Esc`/`q` at its top level returns to the CLI-sessions view), `r`
(ACP `r` sweeps `windsurfSpace.sessionWorkspace/acp/*` orphans found in
`devin-decompiled/workbench/ylr/chunk_dVl.js` sessionInfoCache/messageStore;
`R` bulk-deletes husks — 0-msg `acp-messages/{uuid}.db` sessions that flash
in the agent control centre toolbar at startup before live validation,
then vanish), `W` (fully wipe every Devin cache — `wipe_all_caches()`, bulk-deletes
CLI DB+sidecars and IDE `acp-messages`/`sessioninfo`/`session`/`messageStore`/Spaces/legacy/workspace caches; `state.vscdb` auth `secret://windsurf_auth.*` + `codeium.windsurf` + `memento` are preserved; repopulates on restart) and `s` (inside the ACP view's top level: toggle grouping
between working directory and Space). On startup the Devin TUI also auto-sweeps cached `claude-acp`/`codex-acp`/`opencode` sessions whose native session is gone
(`devin_backend.reconcile_acp_with_sources()` — deleted out-of-band via the agent's own cleaner; only installed tools are reconciled, everything else is skipped).

## Data models

### Claude Code

`~/.claude.json` holds project registration and MCP config. `~/.claude/projects/{encoded-path}/` holds one `.jsonl` per conversation plus `subagents/`, `tool-results/`, `memory/`, and `plans/` subdirectories. Session-level artifacts also live in `~/.claude/session-env/`, `~/.claude/file-history/`, and `~/.claude/sessions/`.

**Claude Desktop's session index.** The desktop app keeps a separate per-account/org index at `~/Library/Application Support/Claude/claude-code-sessions/{account}/{org}/local_*.json` — metadata only (title, cwd, model, timestamps), no message content — that it uses for its own session sidebar, linked to the real transcript via a `cliSessionId` field. Deleting a conversation or project through this tool removes the matching index entry too, so nothing is orphaned in the Desktop app. Some entries have no `cliSessionId` at all and are flagged `transcriptUnavailable` — those are real remote/cloud Cowork sessions that ran without ever producing a local `.jsonl` transcript. `scan_all_projects` surfaces these directly (merged into their project's conversation list by matching `cwd`, or as a new project if that `cwd` has no local `~/.claude/projects/` directory at all) so they're actually visible and deletable in the TUI — marked with a `☁` tag and a "turns" count instead of "msgs" (there's no local transcript to open, so the message viewer shows an explanatory placeholder instead). `r` (reconcile) is a separate, narrower cleanup: it only removes index entries whose `cliSessionId` pointed at a transcript that's since been deleted — it correctly leaves the cloud sessions alone since they were never orphaned, just never local. The desktop app also keeps `local-agent-mode-sessions/` (plugin manifests, feature-flag caches) — that's app config, not session data, and isn't touched.

### Cursor

Everything lives in one SQLite DB (`~/Library/Application Support/Cursor/User/globalStorage/state.vscdb`). Cursor has changed this schema at least once:

- **Older versions**: the `composerHeaders` table (one row per conversation, with a `workspaceId` column) is authoritative, and message "bubbles" live at `bubbleId:{composerId}:{uuid}` in `cursorDiskKV` (`type` `1` = user, `2` = assistant, plus a `text` field). Workspace → project-folder mapping comes from `~/Library/Application Support/Cursor/User/workspaceStorage/{hash}/workspace.json`.
- **Newer versions** (detected automatically): `composerHeaders` is no longer kept complete — some real conversations exist only in the `composer.composerHeaders` blob under `ItemTable`, which is read as the authoritative list instead. Each entry there embeds the workspace path directly (`workspaceIdentifier.uri.fsPath`), so no separate `workspace.json` lookup is needed for those. Its title (`subtitle` in this schema, replacing the old `name` field) is read from there too. A conversation is considered real (not a discardable empty draft) via its `isDraft` flag, the same signal Cursor's own UI uses, since a conversation can have real content with an empty title or vice versa.
- Message content normally lives at `bubbleId:{composerId}:{uuid}` as plain JSON, and the message viewer reads it from there directly. A bubble with empty `text` and a `toolFormerData` field is a tool call — unlike Claude/Codex/pi.dev, Cursor stores the call *and* its result in the same bubble (`toolFormerData.name`/`.params`/`.result`), rendered the same `[tool call]`/`[tool result]` way. As a **seamless fallback** for the rare case where that comes up empty on a real (non-draft) conversation, `get_bubble_messages` also speaks Cursor's `EncryptedBlobStore` format directly via `cursor_crypt.py` (full writeup there): AES-256-GCM, key = `SHA-256(UTF-8 bytes of blobEncryptionKey-or-speculativeSummarizationEncryptionKey)`, both read fresh from that specific conversation's own `composerData` record — never hardcoded, since every conversation has its own random key. Candidate ciphertext is any binary-typed row under `composer.content.*`; GCM's authentication tag makes trying the wrong key a clean, safe no-op (no false-positive decrypts), so this fallback can't corrupt or misattribute anything. In practice every real conversation we've populated so far kept its messages in the plain `bubbleId:*` store, so this fallback hasn't had a live ciphertext example to decrypt yet — but it's wired in and will fire automatically the moment one exists, with no user action needed. Requires the `cryptography` package (`pip install cryptography`); if it's missing, the fallback silently yields nothing instead of erroring, so Cursor still works without it.
- Workspaces without a saved folder (quick-open windows, `Cmd+N` scratch windows) show as `[orphan] {id}` — this is expected, not a bug; Cursor itself has nowhere to persist a name for them either.

**Agent projects (Background Agents).** Cursor's local agent runs are a separate subsystem (internally namespaced `glass`). A *local agent project* is a folder grouping agent conversations; its index is a JSON array in `ItemTable` under `glass.localAgentProjects.v1`, its member→project map is `glass.localAgentProjectMembership.v1`, and per-member UI state lives under `cursor/glass.tabs.v2/...` and `cursor/glass.editorPanelFullscreen/...`. The bulky content is a content-addressed, heavily-deduplicated blob store: `agentKv:blob:{sha256}` in `cursorDiskKV` (this is what "a number of sessions grouped under *What is 17 × 23?*" was — a test-seeded agent project and its ~68 MB of blobs). Crucially, **some agent members are also real regular chats** (they have their own `bubbleId`/`composerHeaders` data), so deleting an agent project must never touch a member's real conversation. The `g` view lists these projects; `Enter` drills into members (flagged *real chat* vs *agent-only*), and `Enter` again opens the transcript for real-chat members.

**CLI chats (`cursor-agent`, the `c` view).** The CLI has its own storage, entirely separate from the IDE's: `~/.cursor/chats/{md5(cwd)}/{chatId}/` holds `meta.json` (title/timestamps), `prompt_history.json`, and `store.db` — a SQLite `blobs` table forming a content-addressed Merkle DAG. Most blobs are protobuf structural nodes (skipped — they simply fail JSON parsing); the actual `{"role", "content"}` message blobs are plain JSON, and reading them in `rowid` (insertion) order reconstructs a coherent transcript without decoding the DAG. The real cwd for a workspace hash isn't stored as a discrete field anywhere — it's recovered by scanning blobs for an injected `Workspace Path: X` context line. Substantial chats are additionally mirrored as a fully-readable JSONL transcript under `~/.cursor/projects/{slugified-cwd}/agent-transcripts/{chatId}/{chatId}.jsonl` (the same directory that also backs the `g` Agent-projects view) — the message viewer prefers this when present since it's already in order and far simpler to parse; deleting a CLI chat removes both copies.

### Codex CLI + Codex/ChatGPT desktop app

**CLI store.** Flat JSONL under `~/.codex/`: `session_index.jsonl` (id/thread_name/updated_at), `history.jsonl` (per-prompt log), and `sessions/YYYY/MM/DD/rollout-*.jsonl` (full event stream per session — `session_meta`/`turn_context` events carry `cwd`; `response_item` events with `type: "message"` carry the actual user/assistant turns, `type: "function_call"`/`"function_call_output"` carry tool invocations and their output, both shown in the message viewer). Sessions may exist in the index without a file, or vice versa — flagged `[index-only]` / `[file-only]`.

**App store (same `~/.codex/` home).** The Codex / ChatGPT desktop app indexes the same threads in SQLite: `state_*.sqlite` (`threads` plus spawn edges / dynamic tools / artifacts), `thread_history_*.sqlite` (projected turns/items used when the rollout file is gone), `sqlite/codex-dev.db` (`local_thread_catalog` — also mirrors ChatGPT cloud threads), plus per-thread rows in `goals_*.sqlite` / `queue_*.sqlite` / `memories_*.sqlite`, thread refs in `.codex-global-state.json`, and optional `visualizations/**/{id}/`. Scan merges CLI + app by thread id; app-only rows (no CLI index/file) are flagged `[app-only]`, and sessions that also live in the app DB show `[app]`. The message viewer prefers the rollout JSONL and falls back to `thread_history` items. **Close the Codex/ChatGPT app before deleting** — it may hold WAL locks or rewrite state on quit.

### OpenCode

One SQLite database, `~/.local/share/opencode/opencode.db`: `session` rows (id, directory, title, timestamps), `message` rows (one per turn, `data` JSON has `role`), and `part` rows (one per content block, `data` JSON has `type`/`text`/`tool`/`state` — `text` and `tool` parts are both shown in the message viewer, `tool` rendered as its name/input/output). `todo`, `session_input`, `session_context_epoch`, `session_message`, and `session_share` are session-scoped side tables. A parallel diff file lives at `storage/session_diff/{session_id}.json`. Note: `session.project_id` is frequently `"global"` even for sessions that ran in a real project directory, so projects are grouped by `session.directory` instead — the same approach used for Codex's `cwd`. `snapshot/`, `repos/`, and `tool-output/` are shared caches keyed by content hash, not by session, and are intentionally left alone.

### pi.dev

Flat JSONL under `~/.pi/agent/sessions/{encoded-cwd}/{timestamp}_{uuid}.jsonl` — sessions are already grouped one directory per project, unlike Codex/OpenCode's flat layout. Each file's leading `session` event carries the real `cwd` directly (no multi-line scanning needed, unlike Codex). `message` events carry `message.role`/`message.content` (`text` and `toolCall` content blocks are both shown; `thinking` blocks are skipped; a separate `role: "toolResult"` message carries the tool's output). There's no separate index to go stale — deleting a session just removes its `.jsonl` file, and its parent project directory too if that was the last one in it.

### Oh My Pi (omp)

Same JSONL-per-project shape as pi.dev, under `~/.omp/agent/sessions/<encoded-cwd>/` (home-relative buckets are `-Projects-…`, temp is `-tmp-…`, otherwise `--absolute--`; see oh-my-pi `docs/session.md`). Files may start with a fixed-width `type: "title"` slot, then `type: "session"` (cwd/title/id) and the usual `message` / `title_change` / `model_change` events. Each session also has an artifact sidecar directory `…/{timestamp}_{uuid}/` (truncated tool logs, subagent outputs). Prompt history and titles live in `~/.omp/agent/history.db` (`history`, `session_titles`). Content-addressed `blobs/` are shared across sessions and left alone. Deleting a session removes the `.jsonl`, its sidecar dir, matching `history.db` rows, and the parent project directory when empty.

### Devin CLI

One SQLite database, `~/.local/share/devin/cli/sessions.db`. The `sessions` table carries everything the project view needs directly — `working_directory`, `title`, `model`, `agent_mode`, timestamps (unix seconds), and a `hidden` flag. The transcript is *not* a flat message list: `message_nodes` is a forest in which every turn re-parents onto a fresh copy of the context prefix (system prompts are duplicated per branch, and compaction adds further copies). The readable transcript is therefore the single root→tip chain selected by `sessions.main_chain_id` — walk `parent_node_id` up from that node id. Each node's `chat_message` is a JSON blob (`role`, `content`, `tool_calls[]` on assistant turns, `tool_call_id` on `tool` results, optional `thinking`); branching/compaction copies share a `message_id`, which is deduped on render so each real turn appears once. Tool names for `role: "tool"` results are recovered from `tool_call_state`. Session-scoped extras: `prompt_history`, `rendered_commits`, a `session_locks/{id}.lock` marker, and an optional `cli/summaries/{id}.md` summary. Additional startup caches that are visible at launch but not tied to a live row: ATIF transcripts at `cli/transcripts/{slug}.json` (5 in this install), `cli/logs/devin_*.log[.gz]` (per-run logs, ~27 MB), and the bloated `sessions.db` itself (398 MB with 0 live rows — reclaimed by `VACUUM`). `r` (reconcile) sweeps orphaned locks + orphaned transcripts + dangling `windsurfSpace.sessionWorkspace/acp/*` bindings and vacuums the DB; `R` (full purge, with confirmation) also clears `cli/summaries/` and `cli/logs/`; **`W` (full wipe, confirm) calls `wipe_all_caches()` — truncates `sessions.db` + deletes all sidecars (`session_locks`, `transcripts`, `cli/summaries`, `logs`, `tip_index`→0) + bulk-deletes every IDE cache (`acp-messages/*.db`, `windsurf.acp.sessioninfo.*`/`session/*`/`messageStore`/`connectorRegistry`, `windsurfSpace` ACP refs, `agentSessions` per-workspace, `acp-events` dir) — toolbar empty until server `session/list` repopulates (`workbench/ylr/chunk_dVl.js:SESSION_INFO_CACHE_KEY_PREFIX`, `DIR="acp-messages"`). Auth preserved: `credentials.toml`, `mcp/`, `plugins/`, `secret://windsurf_auth.*`, `codeium.windsurf`, `memento/*`, `workbench.*`.

**ACP agent sessions (the `a` view).** The Devin IDE app also acts as an ACP hub for *other* agents — deepseek-harness, claude-acp, codex-acp, opencode, plus a mirror of devin-cli itself — and those agents' transcripts live only in Devin's own store; the originating harness has no copy. Each session's transcript is a per-session SQLite DB at `~/Library/Application Support/Devin/User/acp-messages/{uuid}.db`: `meta` (title, message count), and `messages(position, kind, payload)` where kind is `user_message`/`agent_message`/`agent_thought`/`tool_call` and payload holds ACP sessionUpdate chunks (`text`/`resource` chunks on message rows; title/rawInput/result on tool rows — call and result together in one row). The index lives in the IDE's globalStorage `state.vscdb` ItemTable: `windsurf.acp.sessioninfo.session.acp/{provider}/{sid}` keys carry title/cwd/timestamps, the `windsurf.acp.messageStore.index` blob maps each session to its transcript uuid, and `windsurf.acp.session/*` keys (session_start_time, userMessageCount, summaryState) hold per-session registration state. Most indexed sessions are index-only husks (abandoned starts with no transcript) — flagged `[empty]`, and opening one explains that instead of showing a bare "(no messages)". Transcript files whose index entries are gone surface as `[orphan]`. **Ghost registrations** — refs present only in the `windsurf.acp.session/*` keys with no sessioninfo row — are flagged `[ghost]`: Devin rebuilds sidebar stubs from them on restart, shown as "ACP Session"/"Untitled session", so they're surfaced here for deletion too. Deleting an ACP session removes *everything* that could resurrect it: the transcript `.db` (+ `-wal`/`-shm`), its sessioninfo row, its messageStore.index entry, every `windsurf.acp.session/*` registration key, and its ref from whichever Space held it. Native **Cascade** sessions (`cascade/{uuid}`, providerId `cascade`) appear in the same view: their sessioninfo key omits the `acp/` infix, transcripts are AES-256-GCM encrypted protobuf (`CortexTrajectory`) at `~/.codeium/windsurf/cascade/{uuid}.pb` decrypted with the hardcoded key from the shipped `language_server` binary, and Space refs use the `cascade-{uuid}` form — delete removes the `.pb` (+ `.pb.archived`), the sessioninfo row, and the Space ref. `Esc`/`q` at the ACP view's top level returns to the CLI-sessions view.

**Spaces (the `s` toggle inside the `a` view).** Devin's sidebar folders are stored in the same `state.vscdb` as two JSON blobs: `windsurfSpace.metadata` (spaceId → `{title?, isExplicit?, isGrouped?, lastAccessed}`) and `windsurfSpace.resourceToSpace` (spaceId → `vscode-cascade-editor:///cascade-acp/{provider}/{sid}` refs, or `vscode-cascade-editor:///cascade-{uuid}` for native Cascade sessions). Nearly all spaces are auto-created singletons — one per conversation window — so the space view lists only *real* ones: explicit or grouped spaces, or those holding 2+ conversations; untitled spaces get a label derived from their members. `s` flips the top level between by-directory and by-space (toolbar hint shows which). Deleting a space **only ungroups** — its own entries are removed from both blobs while every member conversation survives and falls back to directory grouping (the confirm dialog says so); delete the conversations themselves from either grouping mode.

## Unified deletion

Every "delete" action in every tool removes **all** artifacts for that item, not just the index entry:

- **Claude Code** — conversation delete removes the `.jsonl`, its `{uuid}/` subdirectory (subagents, tool-results), matching entries in `session-env/`, `file-history/`, `sessions/`, the plan file for that conversation's slug, and its Claude Desktop session-index entry (`claude-code-sessions/.../local_*.json`) if one exists. Project delete does all of that for every conversation plus the `.claude.json` entry. Desktop-only (cloud) sessions, which have no `.jsonl`, delete by simply removing their index entry — same `d`/`Space`+`d` flow as any other conversation. `r` (reconcile) sweeps any pre-existing Desktop index entries left orphaned before this tool covered them.
- **Cursor (IDE)** — conversation delete removes the `composerHeaders` row, all `bubbleId`/`checkpointId` entries, `composerData`, `composerVirtualRowHeights`, and the composer's entry in the `ItemTable` blob. Workspace delete does that for every conversation plus the `workspaceStorage/{hash}/` directory. **Agent-project delete** removes the project's entry from `glass.localAgentProjects.v1`, its members from the membership map, its per-member UI-state keys, and a dangling `selectedAgent` pointer — then garbage-collects the `agentKv` blob store: if no agent projects remain, the whole store is purged; otherwise only blobs unique to the deleted members are swept (a blob shared with a surviving project is kept). Members that are also real chats keep their `bubbleId`/`composerHeaders` data untouched. `r` (reconcile) additionally sweeps pre-existing agent orphans (membership pointing at missing projects, UI-state for unknown members, unreachable blobs).
- **Cursor (CLI)** — chat delete removes the whole `~/.cursor/chats/{hash}/{chatId}/` directory (meta.json, prompt_history.json, store.db) *and* its `agent-transcripts/{chatId}/` mirror if one exists — both are the same session, so removing only one would leave the other as a real orphan. Workspace delete does that for every chat sharing that hash.
- **Codex** — session delete removes the `session_index.jsonl` entry, all matching `history.jsonl` entries, the session file on disk (plus now-empty parent date directories), **and** every Codex/ChatGPT app copy: `state_*.sqlite` thread (+ related), `thread_history_*.sqlite` rows, `local_thread_catalog` / timeline / inbox / automation_runs, goals/queue/memories rows, `.codex-global-state.json` thread refs, and `visualizations/**/{id}/`. Project delete does that for every session sharing that `cwd`.
- **OpenCode** — session delete removes the `part`, `message`, `todo`, `session_input`, `session_context_epoch`, `session_message`, and `session_share` rows for that session, the `session` row itself, and its `storage/session_diff/{id}.json` file. Project delete does that for every session sharing that `directory`.
- **pi.dev** — session delete removes the `.jsonl` file, and the parent project directory too if it was the last session in it. Project delete does that for every session in the directory.
- **Oh My Pi** — session delete removes the `.jsonl`, its artifact sidecar directory, matching `history.db` `session_titles`/`history` rows, and the parent project directory if empty. Project delete does that for every session in the directory. Shared `blobs/` are not touched.
- **Devin CLI** — session delete removes the `message_nodes`, `tool_call_state`, `prompt_history`, and `rendered_commits` rows for that session, the `sessions` row itself, and its `session_locks/{id}.lock` marker plus `cli/summaries/{id}.md` and `cli/transcripts/{id}.json` if they exist. Project delete does that for every session sharing that `working_directory`. `r` (reconcile) sweeps orphaned locks, orphaned transcripts, and VACUUMs the DB when it is bloated with 0 live rows; `R` (full purge, confirm) additionally clears all `cli/summaries/` and `cli/logs/`; **`W` (full wipe, confirm) calls `wipe_all_caches()` — see Data models — and leaves toolbar empty until restart.** **ACP agent session** delete removes the transcript `.db` (+ `-wal`/`-shm`) from `acp-messages/`, the session's `windsurf.acp.sessioninfo.*` row from the IDE's `state.vscdb`, its entry in the `windsurf.acp.messageStore.index` blob, any `windsurf.acp.session/*` registration key, its `windsurfSpace.sessionWorkspace/acp/{provider}/{sid}` binding, and its ref from whichever Space held it. ACP `r` sweeps dangling workspace bindings; **ACP `R` bulk-deletes husks + legacy caches; `W` wipes every ACP cache (see Data models) and also clears IDE `acp-messages` + per-workspace `agentSessions` caches.** All `W`/`--wipe` paths require `y` confirm and preserve `secret://windsurf_auth.*`/`credentials.toml` (no re-login).

## Safety

- Path containment checks (`common.is_within`) guard all file deletions against path traversal.
- `claude_backend.load_config()` handles a missing `.claude.json` gracefully and raises with context on corrupt JSON.
- Every delete action goes through the shared confirm dialog (`tui_kit.ConfirmMixin`) — nothing is removed without an explicit `y`.
- Cursor's database is queried in read mode until a delete action is confirmed. Deleting an agent project never touches a member's real conversation data — those remain first-class chats.
- **Close Cursor before deleting Cursor data.** The cleaner writes directly to Cursor's live SQLite DB; if Cursor is running it may hold cached state and overwrite the changes (or vice-versa).
- **Close the Codex / ChatGPT desktop app before deleting Codex data.** Same reason — the app's `state_*.sqlite` / `thread_history_*.sqlite` / `codex-dev.db` are live WAL databases the cleaner writes to.
- Scan failures log warnings to stderr instead of silently swallowing exceptions.

## Guard Rules: cc-safety-net

Dangerous commands (`git push --force`, `git reset --hard`, `find -delete`, `rm -rf` outside cwd, shell wrappers, interpreter one-liners) are blocked by the [cc-safety-net](https://github.com/kenryu42/claude-code-safety-net) plugin (1.3k stars, active).

Install once, applies to all projects:

```
/plugin marketplace add kenryu42/cc-marketplace
/plugin install safety-net@cc-marketplace
/reload-plugins
```

Custom rules (user-wide, central location): `~/.cc-safety-net/config.json`. Run `npx cc-safety-net doctor` to verify installation.
