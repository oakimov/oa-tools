"""Devin CLI session browser: project list (grouped by working directory) ->
session list -> message viewer, built on the shared browser_tui.ListDrillTUI
engine.

The `a` key opens a second, independently-scanned ListDrillTUI (embedded, not
subclassed — one class can't hold two different ListDrillTUI states) for the
**ACP agent sessions** the Devin IDE hosts: transcripts other ACP agents
(deepseek-harness, claude-acp, codex-acp, opencode, and a mirror of
devin-cli itself) wrote into Devin's own store, plus native **Cascade**
sessions (encrypted protobuf at ~/.codeium/windsurf/cascade). Those sessions exist only in
Devin — the originating harness has no copy — so they need their own
browse-and-delete surface.
"""

import devin_backend as backend
from browser_tui import VIEW_CONFIRM, VIEW_TOP, ListDrillTUI
from common import format_relative_ms, format_size


class AcpsCleanerTUI(ListDrillTUI):
    """ACP agent session browser: working directory (or Space) -> session ->
    message. Embedded (not run standalone) by DevinCleanerTUI's `a` view.
    Covers every provider Devin hosts — deepseek-harness-acp, claude-acp,
    codex-acp, opencode, devin-cli's own IDE mirror, and native cascade. `s` toggles the top
    level between grouping by working directory and by Space."""

    APP_TITLE = "Devin ACP Agent Sessions"
    MID_NOUN_PLURAL = "sessions"
    NO_TOP_MSG = "(no ACP sessions found)"
    NO_MID_MSG = "(no sessions)"
    SUPPORTS_TOP_SELECT = True
    SUPPORTS_RECONCILE = True

    @property
    def TOP_NOUN(self):
        return "space" if self.group_mode == "space" else "directory"

    @property
    def TOP_NOUN_PLURAL(self):
        return "spaces" if self.group_mode == "space" else "directories"

    def __init__(self):
        super().__init__()
        self.group_mode = "dir"  # "dir" | "space"
        self.spaces = []

    def _scan_top(self):
        if self.group_mode == "space":
            self.spaces = backend.scan_acp_spaces()
            return self.spaces
        return backend.scan_acp_projects()

    def _toggle_group_mode(self):
        self.group_mode = "space" if self.group_mode == "dir" else "dir"
        self._rescan()
        self.view = VIEW_TOP
        self.current_top = None
        self.sel_top.clear()

    def _top_label(self, top):
        if isinstance(top, backend.DevinSpace):
            n = len(top.sessions)
            kind = []
            if top.is_explicit:
                kind.append("explicit")
            elif top.is_grouped:
                kind.append("grouped")
            tag = f" [{','.join(kind)}]" if kind else ""
            return f"{top.display_name}  ({n} session{'s' if n != 1 else ''}){tag}"
        return top.display_name

    def _top_children(self, top):
        return top.sessions

    def _top_size(self, top):
        return top.total_size

    def _mid_row_text(self, s):
        ts = format_relative_ms((s.time_updated or 0) * 1000) if s.time_updated else "-"
        sz = format_size(s.total_size)
        tags = []
        if s.is_archived:
            tags.append("archived")
        if s.ghost:
            tags.append("ghost")
        elif s.message_count == 0:
            tags.append("empty")
        flag = f"[{','.join(tags)}] " if tags else ""
        name = f"ACP Session ({s.session_id.split('/')[-1][:16]})" if s.ghost else (s.title.strip() or f"[{s.provider}] {s.session_id.split('/')[-1][:20]}")
        return f"{ts:<10s} {flag}{name:<34.34}  [{s.provider}]  {s.message_count:4d} msgs  {sz:>6s}\n"

    def _mid_name(self, s):
        if s.ghost:
            return f"ACP Session ({s.session_id.split('/')[-1][:16]})"
        return s.title.strip() or f"{s.provider}/{s.session_id.split('/')[-1][:16]}"

    def _get_messages(self, s):
        return backend.get_acp_messages(s)

    def _empty_fields_for_mid(self, s):
        if not s:
            return []
        fields = [
            ("Session", s.session_id),
            ("Provider", s.provider),
        ]
        if s.ghost:
            fields.append(("Kind", "ghost registration — shown by Devin as 'ACP Session'/'Untitled session'"))
        if s.uuid and s.provider == "cascade":
            transcript = s.uuid + ".pb"
        elif s.uuid:
            transcript = s.uuid + ".db"
        else:
            transcript = "(none — index-only)"
        fields.extend([
            ("Directory", s.directory or "(unknown)"),
            ("Transcript", transcript),
            ("Messages", str(s.message_count)),
            ("Size", format_size(s.total_size)),
        ])
        if s.time_updated:
            fields.insert(4, ("Updated", format_relative_ms(s.time_updated * 1000)))
        return fields

    def _empty_message_fields(self):
        """Fallback explainer for a session whose transcript vanished between
        scan and open (transcript-less entries are hidden from the list, so
        this should rarely fire)."""
        s = self.current_mid
        if not s:
            return []
        if s.ghost and not s.uuid:
            return [("Reason",
                     "ghost registration — Devin lists this as 'ACP Session'/'Untitled session'; "
                     "no transcript was ever written")]
        if not s.uuid:
            return [("Reason", "index-only session — Devin registered it but no transcript was ever written")]
        if s.message_count == 0:
            return [("Reason", "transcript exists but is empty (abandoned session start)")]
        return [
            ("Session", s.session_id),
            ("Provider", s.provider),
            ("Transcript", s.uuid + (".pb" if s.provider == "cascade" else ".db")),
            ("Messages", str(s.message_count)),
        ]

    # ---- confirm dialogs ----------------------------------------------

    def _confirm_detail_top(self, top):
        if isinstance(top, backend.DevinSpace):
            return f"{len(top.sessions)} conversations kept — only the grouping is removed"
        return super()._confirm_detail_top(top)

    def _confirm_detail_one(self, s):
        return f"{self._mid_name(s)[:30]}…  |  {s.message_count} msgs  |  {format_size(s.total_size)}"

    def _confirm_detail_many(self, sessions):
        total_sz = sum(s.total_size for s in sessions)
        names = [self._mid_name(s) for s in sessions]
        return f"{', '.join(names[:5])}{'...' if len(names) > 5 else ''}  |  {format_size(total_sz)}"

    # ---- deletion -------------------------------------------------------

    def _delete_mid_one(self, s):
        r = backend.delete_acp_session(s)
        bits = [f"{r['files_removed']} file(s)", format_size(r["bytes"])]
        if r["sessioninfo"]:
            bits.append("index row")
        if r["index_entry"]:
            bits.append("store entry")
        if r["session_keys"]:
            bits.append(f"{r['session_keys']} registration key(s)")
        return f"Deleted: {self._mid_name(s)} ({', '.join(bits)})"

    def _delete_mid_many(self, sessions):
        r = backend.delete_acp_sessions(sessions)
        return f"Deleted {r['sessions']} ACP sessions ({format_size(r['bytes'])})"

    def _delete_top_one(self, top):
        if isinstance(top, backend.DevinSpace):
            return self._ungroup_space(top)
        return self._delete_mid_many(self._top_children(top))

    def _delete_top_many(self, tops):
        spaces = [t for t in tops if isinstance(t, backend.DevinSpace)]
        projects = [t for t in tops if not isinstance(t, backend.DevinSpace)]
        parts = []
        if spaces:
            n = 0
            for sp in spaces:
                r = backend.ungroup_acp_space(sp)
                n += r["sessions_kept"]
            parts.append(f"Ungrouped {len(spaces)} spaces ({n} conversations kept)")
        if projects:
            all_sessions = [s for p in projects for s in p.sessions]
            parts.append(self._delete_mid_many(all_sessions))
        return "; ".join(parts)

    def _reconcile_action(self) -> str:
        extras = backend.scan_acp_extras()
        r = backend.reconcile_acp()
        if r.get("workspace_removed"):
            return f"Reconciled ACP: removed {r['workspace_removed']} orphaned workspace binding(s)"
        # Nothing removed — report what remains visible (incl. husks: 0-msg flash-at-startup)
        ghosts = len(extras.get("ghosts") or [])
        orphans = len(extras.get("orphan_dbs") or [])
        husks = len(extras.get("husks") or [])
        if ghosts or orphans or husks:
            bits = []
            if husks:
                bits.append(f"{husks} husk(s, 0 msgs, {format_size(extras.get('husks_bytes', 0))}) — flash at startup; Shift+R to bulk-delete or Space+d to select")
            if ghosts:
                bits.append(f"{ghosts} ghost(s) — delete individually in the list")
            if orphans:
                bits.append(f"{orphans} orphan transcript(s) — delete individually")
            return "Nothing to reconcile — " + ", ".join(bits)
        if extras.get("legacy_keys") or extras.get("workspace_caches") or extras.get("acp_events_exists"):
            return "Nothing to reconcile — legacy caches present; Shift+R to also clear them"
        return "Nothing to reconcile"

    def _reconcile_full(self) -> str:
        r = backend.reconcile_acp(delete_husks=True, delete_legacy=True)
        bits = []
        if r.get("husks_removed"):
            bits.append(f"{r['husks_removed']} husks ({format_size(r.get('husks_bytes', 0))})")
        if r.get("workspace_removed"):
            bits.append(f"{r['workspace_removed']} workspace bindings")
        if r.get("legacy_removed"):
            bits.append(f"{r['legacy_removed']} legacy cache(s)")
        if r.get("workspace_caches_cleared"):
            bits.append(f"{r['workspace_caches_cleared']} workspace cache(s)")
        return "Full ACP purge: " + (", ".join(bits) if bits else "nothing to do")

    def _ungroup_space(self, space):
        r = backend.ungroup_acp_space(space)
        return (f"Ungrouped space '{space.display_name}' "
                f"({r['sessions_kept']} conversations kept)")


class DevinCleanerTUI(ListDrillTUI):
    APP_TITLE = "Devin Session Cleaner"
    TOP_NOUN = "project"
    TOP_NOUN_PLURAL = "projects"
    MID_NOUN_PLURAL = "sessions"
    NO_TOP_MSG = "(no sessions found)"
    NO_MID_MSG = "(no sessions found)"
    SUPPORTS_TOP_SELECT = True
    SUPPORTS_RECONCILE = True

    def __init__(self):
        super().__init__()
        # ACP agent sessions — a second, independently-scanned ListDrillTUI
        # embedded here; see AcpsCleanerTUI below.
        self.mode = "main"
        self.acp_browser = None

    def _in_acp_mode(self):
        return self.mode == "acp" and self.acp_browser is not None

    def _enter_acp_mode(self):
        if self.acp_browser is None:
            self.acp_browser = AcpsCleanerTUI()
            self.acp_browser.top_items = backend.scan_acp_projects()
        self.mode = "acp"

    def run(self):
        # Startup sweep: Devin caches external ACP sessions (claude-acp,
        # codex-acp, opencode) by native session id, so sessions deleted
        # out-of-band — via the agent's own cleaner — linger as cache
        # entries until swept here. Only installed tools are reconciled;
        # providers without an authoritative native store (devin-cli,
        # deepseek-harness-acp, …) are skipped.
        try:
            r = backend.reconcile_acp_with_sources()
            n = r.get("removed", 0)
            if n:
                bits = ", ".join(f"{p}:{c}" for p, c in sorted(r.get("by_provider", {}).items()))
                self.status_message = (
                    f"Startup reconcile: removed {n} orphaned ACP session(s) ({bits})"
                )
        except Exception as e:
            self.status_message = f"Startup reconcile failed: {e}"
        super().run()

    # ---- data access ------------------------------------------------

    def _scan_top(self):
        return backend.scan_projects()

    def _top_label(self, top):
        return top.display_name

    def _top_children(self, top):
        return top.sessions

    def _top_size(self, top):
        return top.total_size

    def _mid_row_text(self, s):
        name = s.title.strip() or "(empty)"
        ts = format_relative_ms(s.time_updated * 1000)
        sz = format_size(s.total_size)
        flag = "[hidden] " if s.hidden else ""
        return f"{ts:<10s} {flag}{name:<34.34}  {s.message_count:4d} msgs  {sz:>6s}\n"

    def _mid_name(self, s):
        return s.title.strip() or s.session_id[:12]

    def _get_messages(self, s):
        return backend.get_session_messages(s)

    def _empty_fields_for_mid(self, s):
        if not s:
            return []
        return [
            ("ID", s.session_id),
            ("Directory", s.directory or "(unknown)"),
            ("Model", s.model or "(unknown)"),
            ("Mode", s.agent_mode or "(unknown)"),
            ("Updated", format_relative_ms(s.time_updated * 1000)),
            ("Created", format_relative_ms(s.time_created * 1000)),
            ("Size", format_size(s.total_size)),
        ]

    # ---- confirm dialogs ----------------------------------------------

    def _confirm_detail_one(self, s):
        return f"{s.session_id[:20]}…  |  {s.message_count} messages  |  {format_size(s.total_size)}"

    def _confirm_detail_many(self, sessions):
        total_sz = sum(s.total_size for s in sessions)
        names = [self._mid_name(s) for s in sessions]
        return f"{', '.join(names[:5])}{'...' if len(names) > 5 else ''}  |  {format_size(total_sz)}"

    # ---- deletion -------------------------------------------------------

    def _delete_mid_one(self, s):
        r = backend.delete_session(s.session_id)
        extra = []
        if r.get("lock_file"):
            extra.append("lock")
        if r.get("summary_file"):
            extra.append("summary")
        extras = f", {'+'.join(extra)} removed" if extra else ""
        return (f"Deleted: {self._mid_name(s)} (nodes:{r['message_nodes']}, "
                f"{format_size(r['bytes'])}{extras})")

    def _delete_mid_many(self, sessions):
        r = backend.delete_sessions([s.session_id for s in sessions])
        return (f"Deleted {r['sessions']} sessions "
                f"(nodes:{r['nodes']}, {format_size(r['bytes'])})")

    def _delete_top_many(self, projects):
        all_sessions = [s for p in projects for s in p.sessions]
        return self._delete_mid_many(all_sessions)

    def _reconcile_action(self) -> str:
        extras = backend.scan_cli_extras()
        r = backend.reconcile_cli(delete_summaries=False, delete_logs=False)
        bits = []
        if r["locks_removed"]:
            bits.append(f"{r['locks_removed']} locks ({format_size(r['locks_bytes'])})")
        if r["transcripts_removed"]:
            bits.append(f"{r['transcripts_removed']} transcripts ({format_size(r['transcripts_bytes'])})")
        if r.get("vacuumed"):
            bits.append(f"vacuumed {format_size(r['vacuum_bytes'])}")
        if bits:
            return "Reconciled CLI: " + ", ".join(bits)
        pending = []
        if extras["summaries"]:
            pending.append(f"{len(extras['summaries'])} summaries ({format_size(extras['summaries_bytes'])})")
        if extras["logs"]:
            pending.append(f"{len(extras['logs'])} logs ({format_size(extras['logs_bytes'])})")
        if pending:
            return "Nothing orphaned (locks/transcripts clean) — " + ", ".join(pending) + " remain; press Shift+R to also clear them"
        # Also sweep ACP workspace orphans as part of same r
        acp = backend.reconcile_acp()
        if acp.get("workspace_removed"):
            return f"Reconciled: removed {acp['workspace_removed']} orphaned ACP workspace binding(s)"
        return "Nothing to reconcile"

    def _reconcile_full(self) -> str:
        extras = backend.scan_cli_extras()
        if not extras["summaries"] and not extras["logs"]:
            return self._reconcile_action()
        r = backend.reconcile_cli(delete_summaries=True, delete_logs=True)
        acp = backend.reconcile_acp()
        bits = []
        if r["locks_removed"]:
            bits.append(f"{r['locks_removed']} locks")
        if r["transcripts_removed"]:
            bits.append(f"{r['transcripts_removed']} transcripts")
        if r["summaries_removed"]:
            bits.append(f"{r['summaries_removed']} summaries ({format_size(r['summaries_bytes'])})")
        if r["logs_removed"]:
            bits.append(f"{r['logs_removed']} logs ({format_size(r['logs_bytes'])})")
        if r.get("vacuumed"):
            bits.append(f"vacuumed {format_size(r['vacuum_bytes'])}")
        if acp.get("workspace_removed"):
            bits.append(f"{acp['workspace_removed']} ACP workspace bindings")
        return "Full reconcile: " + (", ".join(bits) if bits else "nothing to do")

    # ---- rendering ------------------------------------------------------

    def _render_main(self):
        if self._in_acp_mode():
            return self.acp_browser._render_main()
        return super()._render_main()

    def _render_toolbar(self):
        if self._in_acp_mode():
            items = list(self.acp_browser._render_toolbar())
            if self.acp_browser.view == VIEW_TOP:
                hint = ("  [s] group by directories" if self.acp_browser.group_mode == "space"
                        else "  [s] group by spaces")
                items.append(("class:toolbar.hint", hint + "  [a] back  [W] Wipe cache"))
            return items
        items = super()._render_toolbar()
        if self.view == VIEW_TOP:
            items.append(("class:toolbar.hint", "  [a] ACP agent sessions  [W] Wipe cache"))
            extras = backend.scan_cli_extras()
            hints = []
            if extras["orphan_locks"] or extras["orphan_transcripts"] or extras["db_bytes"] > 5 * 1024 * 1024:
                hints.append("r:Reconcile")
            if extras["summaries"] or extras["logs"]:
                hints.append("R:Full purge")
            if hints:
                pending = []
                if extras["orphan_locks"]:
                    pending.append(f"{len(extras['orphan_locks'])} locks")
                if extras["orphan_transcripts"]:
                    pending.append(f"{len(extras['orphan_transcripts'])} transcripts")
                if extras["summaries"]:
                    pending.append(f"{len(extras['summaries'])} summaries")
                if extras["logs"]:
                    pending.append(f"{len(extras['logs'])} logs")
                items.append(("class:toolbar.hint", "  [" + "/".join(pending) + "]"))
        return items

    def _render_status_bar(self):
        if self._in_acp_mode():
            return [
                ("class:status", f" {self.acp_browser.status_message} "),
                ("class:status.right", " Devin ACP Agent Sessions "),
            ]
        return [
            ("class:status", f" {self.status_message} "),
            ("class:status.right", " Devin Session Cleaner "),
        ]

    # ---- key dispatch ---------------------------------------------------

    def _go_back(self):
        if self._in_acp_mode():
            self.acp_browser._go_back()
        else:
            super()._go_back()

    def _setup_keybindings(self):
        keys = super()._setup_keybindings()
        keys["a"] = self._handle_a
        keys["s"] = self._handle_s
        keys["R"] = self._handle_R
        keys["W"] = self._handle_W
        keys["A"] = self._handle_A
        return keys

    def _handle_r(self, event):
        if self._in_acp_mode():
            self.acp_browser._handle_r(event)
        else:
            super()._handle_r(event)

    def _handle_R(self, event):
        if self._in_acp_mode():
            if self.acp_browser.view != VIEW_TOP:
                event.app.invalidate()
                return
            extras = backend.scan_acp_extras()
            husks = len(extras.get("husks") or [])
            pending = []
            if husks:
                pending.append(f"{husks} husks ({format_size(extras.get('husks_bytes', 0))})")
            if extras.get("workspace_orphans"):
                pending.append(f"{len(extras['workspace_orphans'])} workspace bindings")
            if extras.get("legacy_keys"):
                pending.append(f"{len(extras['legacy_keys'])} legacy key(s)")
            if not pending:
                self.acp_browser._handle_r(event)
                return
            detail = ", ".join(pending) + " — bulk-delete 0-msg husks that flash at startup"
            self.acp_browser._start_confirm(
                "Full ACP purge: husks + workspace + legacy caches",
                detail,
                lambda: (self.acp_browser._set_status(self.acp_browser._reconcile_full()),
                         self.acp_browser._rescan()),
                self.acp_browser.view,
            )
            self.acp_browser.view = VIEW_CONFIRM
            event.app.invalidate()
            return
        if self.view != VIEW_TOP:
            event.app.invalidate()
            return
        extras = backend.scan_cli_extras()
        if not extras["summaries"] and not extras["logs"]:
            self._handle_r(event)
            return
        detail = f"{len(extras['summaries'])} summaries ({format_size(extras['summaries_bytes'])}) + {len(extras['logs'])} logs ({format_size(extras['logs_bytes'])})"
        self._start_confirm(
            "Full purge: summaries + logs + orphans",
            detail,
            lambda: (self._set_status(self._reconcile_full()), self._rescan()),
            self.view,
        )
        self.view = VIEW_CONFIRM
        event.app.invalidate()

    def _handle_W(self, event):
        if self.view != VIEW_TOP and not (self._in_acp_mode() and self.acp_browser.view == VIEW_TOP):
            event.app.invalidate()
            return
        preview = backend.wipe_all_caches(dry_run=True)
        cli_locks = preview.get("cli_locks", 0)
        cli_logs = preview.get("cli_logs", 0)
        cli_summaries = preview.get("cli_summaries", 0)
        cli_trans = preview.get("cli_transcripts", 0)
        acp_files = preview.get("acp_files", 0)
        sess = preview.get("sessioninfo", 0)
        keys = preview.get("session_keys", 0)
        husks = preview.get("acp_husks", 0)
        total = preview.get("acp_total_sessions", 0)
        detail = f"CLI: {cli_locks} locks, {cli_trans} transcripts, {cli_summaries} summaries, {cli_logs} logs; ACP: {total} sessions ({husks} husks), {sess} sessioninfo, {keys} keys, {acp_files} files"
        self._start_confirm(
            "WIPE all Devin caches (repopulates on restart)",
            detail + " — auth/config preserved. This cannot be undone.",
            lambda: (self._set_status(self._do_wipe()), self._rescan()),
            self.view if not self._in_acp_mode() else self.acp_browser.view,
        )
        if self._in_acp_mode():
            self.acp_browser.view = VIEW_CONFIRM
        else:
            self.view = VIEW_CONFIRM
        event.app.invalidate()

    def _handle_A(self, event):
        # Archived wipe — works from either main or ACP top level
        if self.view != VIEW_TOP and not (self._in_acp_mode() and self.acp_browser.view == VIEW_TOP):
            event.app.invalidate()
            return
        preview = backend.wipe_archived_caches(dry_run=True)
        cli_n = preview.get("cli_archived", 0)
        acp_n = preview.get("acp_archived", 0)
        if cli_n + acp_n == 0:
            self._set_status("No archived sessions to wipe")
            event.app.invalidate()
            return
        detail = f"{cli_n} CLI archived, {acp_n} ACP archived ({format_size(preview.get('acp_bytes', 0) + preview.get('cli_bytes', 0))}) — other sessions preserved"
        self._start_confirm(
            "Wipe all archived sessions",
            detail,
            lambda: (self._set_status(self._do_wipe_archived()), self._rescan()),
            self.view if not self._in_acp_mode() else self.acp_browser.view,
        )
        if self._in_acp_mode():
            self.acp_browser.view = VIEW_CONFIRM
        else:
            self.view = VIEW_CONFIRM
        event.app.invalidate()

    def _do_wipe_archived(self) -> str:
        stats = backend.wipe_archived_caches(dry_run=False)
        cli = stats.get("cli", {})
        acp = stats.get("acp", {})
        return (f"Wiped archived: CLI {cli.get('archived_removed', 0)} "
                f"({format_size(cli.get('bytes', 0))}), ACP {acp.get('archived_removed', 0)} "
                f"({format_size(acp.get('bytes', 0))})")

    def _do_wipe(self) -> str:
        stats = backend.wipe_all_caches(dry_run=False)
        cli = stats.get("cli", {})
        acp = stats.get("acp", {})
        bits = []
        if cli.get("locks_removed") or cli.get("summaries_removed") or cli.get("logs_removed"):
            bits.append(f"CLI {cli.get('locks_removed',0)} locks, {cli.get('summaries_removed',0)} summaries, {cli.get('logs_removed',0)} logs")
        if acp.get("sessioninfo"):
            bits.append(f"{acp['sessioninfo']} sessioninfo")
        if acp.get("session_keys"):
            bits.append(f"{acp['session_keys']} keys")
        if acp.get("files_removed"):
            bits.append(f"{acp['files_removed']} files")
        return "Wiped: " + (", ".join(bits) if bits else "nothing to wipe") + " — restart Devin to repopulate"

    def _handle_s(self, event):
        if self._in_acp_mode() and self.acp_browser.view == VIEW_TOP:
            self.acp_browser._toggle_group_mode()
            event.app.invalidate()

    def _handle_a(self, event):
        if not self._in_acp_mode() and self.view == VIEW_TOP:
            self._enter_acp_mode()
        event.app.invalidate()

    def _handle_up(self, event):
        if self._in_acp_mode():
            self.acp_browser._handle_up(event)
        else:
            super()._handle_up(event)

    def _handle_down(self, event):
        if self._in_acp_mode():
            self.acp_browser._handle_down(event)
        else:
            super()._handle_down(event)

    def _handle_page_up(self, event):
        if self._in_acp_mode():
            self.acp_browser._handle_page_up(event)
        else:
            super()._handle_page_up(event)

    def _handle_page_down(self, event):
        if self._in_acp_mode():
            self.acp_browser._handle_page_down(event)
        else:
            super()._handle_page_down(event)

    def _handle_enter(self, event):
        if self._in_acp_mode():
            self.acp_browser._handle_enter(event)
        else:
            super()._handle_enter(event)

    def _handle_escape(self, event):
        if self._in_acp_mode():
            if self.acp_browser.view == VIEW_TOP:
                self.mode = "main"
                event.app.invalidate()
            else:
                self.acp_browser._handle_escape(event)
        else:
            super()._handle_escape(event)

    def _handle_q(self, event):
        if self._in_acp_mode():
            if self.acp_browser.view == VIEW_TOP:
                self.mode = "main"
                event.app.invalidate()
            else:
                self.acp_browser._handle_q(event)
        else:
            super()._handle_q(event)

    def _handle_d(self, event):
        if self._in_acp_mode():
            self.acp_browser._handle_d(event)
        else:
            super()._handle_d(event)

    def _handle_delete_all(self, event):
        if self._in_acp_mode():
            self.acp_browser._handle_delete_all(event)
        else:
            super()._handle_delete_all(event)

    def _handle_space(self, event):
        if self._in_acp_mode():
            self.acp_browser._handle_space(event)
        else:
            super()._handle_space(event)

    def _handle_y(self, event):
        if self._in_acp_mode():
            self.acp_browser._handle_y(event)
        else:
            super()._handle_y(event)


