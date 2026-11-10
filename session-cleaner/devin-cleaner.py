#!/usr/bin/env python3
"""Devin CLI session browser and cleanup tool."""

import argparse
import json
import sys

from devin_tui import DevinCleanerTUI


if __name__ == "__main__":
    p = argparse.ArgumentParser(add_help=False)
    p.add_argument("--wipe", action="store_true", help="Fully wipe cache (repopulates on restart)")
    p.add_argument("--archived", action="store_true", help="With --wipe: only archived")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("-h", "--help", action="store_true")
    args, _ = p.parse_known_args()
    if args.help:
        print("Usage: devin-cleaner.py [--wipe [--dry-run]]", file=sys.stderr)
        print("  --wipe     Fully wipe all Devin caches (repopulates on restart)", file=sys.stderr)
        print("  --archived With --wipe: only archived", file=sys.stderr)
        print("  --dry-run  With --wipe: preview counts only", file=sys.stderr)
        sys.exit(0)
    if args.wipe:
        import devin_backend
        fn = devin_backend.wipe_archived_caches if args.archived else devin_backend.wipe_all_caches
        if args.dry_run:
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
        print(json.dumps(fn(dry_run=False), indent=2, default=str))
        print("Done — restart Devin to repopulate.")
        sys.exit(0)
    DevinCleanerTUI().run()
