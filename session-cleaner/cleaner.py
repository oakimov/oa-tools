#!/usr/bin/env python3
"""Unified entry point for the session cleaners: launch the TUI for whichever
tool's data you want to browse and clean up."""

import argparse
import sys

TOOLS = {
    "claude": "claude_tui.ClaudeCleanerTUI",
    "cursor": "cursor_tui.CursorCleanerTUI",
    "codex": "codex_tui.CodexCleanerTUI",
    "opencode": "opencode_tui.OpencodeCleanerTUI",
    "pi": "pi_tui.PiCleanerTUI",
    "omp": "omp_tui.OmpCleanerTUI",
    "devin": "devin_tui.DevinCleanerTUI",
}


def main():
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("tool", nargs="?", help="Tool to clean")
    parser.add_argument("--wipe", action="store_true", help="Fully wipe cache (repopulates on restart, confirm-gated)")
    parser.add_argument("--archived", action="store_true", help="With --wipe: only archived sessions")
    parser.add_argument("--dry-run", action="store_true", help="With --wipe: only show counts")
    parser.add_argument("-h", "--help", action="store_true")
    args, _ = parser.parse_known_args()

    if args.help or not args.tool or args.tool not in TOOLS:
        print(f"Usage: {sys.argv[0]} <{'|'.join(TOOLS)}> [--wipe [--dry-run]]", file=sys.stderr)
        print("\nFor Claude Code's MCP config commands, use claude-mcp.py instead.", file=sys.stderr)
        if args.wipe and args.tool == "devin":
            pass  # handled below
        elif not args.help and args.tool and args.tool not in TOOLS:
            sys.exit(1)
        if not args.wipe:
            if args.tool not in TOOLS:
                sys.exit(1)
        # --help always exits after printing usage
        if args.help:
            print("\n  --wipe     Fully wipe all Devin caches (repopulates on restart)", file=sys.stderr)
            print("  --archived With --wipe: only archived sessions", file=sys.stderr)
            print("  --dry-run  Preview wipe counts without deleting", file=sys.stderr)
            sys.exit(0)

    if args.wipe:
        if args.tool != "devin":
            print("--wipe is only supported for devin", file=sys.stderr)
            sys.exit(1)
        import devin_backend
        fn = devin_backend.wipe_archived_caches if args.archived else devin_backend.wipe_all_caches
        if args.dry_run:
            import json
            print(json.dumps(fn(dry_run=True), indent=2, default=str))
            sys.exit(0)
        preview = fn(dry_run=True)
        print(f"Will wipe: {preview.get('cli_locks',0)} locks, {preview.get('cli_summaries',0)} summaries, "
              f"{preview.get('cli_logs',0)} logs, {preview.get('sessioninfo',0)} sessioninfo, "
              f"{preview.get('acp_files',0)} transcript files")
        ans = input("Proceed? [y/N] ")
        if ans.strip().lower() != "y":
            print("Aborted.")
            sys.exit(0)
        import json
        print(json.dumps(fn(dry_run=False), indent=2, default=str))
        print("Done — restart Devin to repopulate.")
        sys.exit(0)

    module_name, class_name = TOOLS[args.tool].rsplit(".", 1)
    module = __import__(module_name)
    getattr(module, class_name)().run()


if __name__ == "__main__":
    main()
