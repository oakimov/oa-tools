#!/usr/bin/env python3
"""Propagate default permissions to all .claude/settings.local.json files,
plus translated copies to Devin and Cursor CLI configs.

Translation (Claude Code rule -> target syntax):

  Claude                     Devin                    Cursor CLI
  ------------------------   ----------------------   ---------------------
  Bash(git *)                Exec(git)                Shell(git:*)
  Bash(python3 -m json.tool) Exec(python3 -m ...)     Shell(python3:*)
  Read(~/.claude/**)         Read(~/.claude/**)       Read(/Users/x/.claude/**)
  Edit(src/**)               Write(src/**)            Write(src/**)
  Read(//tmp/*)              Read(/tmp/*)             Read(/tmp/*)   // = abs
  mcp__srv__*                mcp__srv__*              Mcp(srv:*)
  mcp__srv__tool             mcp__srv__tool           Mcp(srv:tool)
  Skill(firecrawl-*)         (no equivalent — skipped)

Devin: user-wide ~/.config/devin/config.json and per-project
.devin/config.local.json. Cursor: user-wide ~/.cursor/cli-config.json and
per-project .cursor/cli.json.
"""

import argparse
import json
import os
import re
import sys

from common import load_json_file, save_json_file

DEVIN_GLOBAL_CONFIG = "~/.config/devin/config.json"
CURSOR_GLOBAL_CONFIG = "~/.cursor/cli-config.json"

# ---------------------------------------------------------------------------
# Rule translation: Claude Code -> Devin / Cursor CLI
# ---------------------------------------------------------------------------


def _split_rule(rule):
    m = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)\((.*)\)$", rule.strip())
    if not m:
        return None, None
    return m.group(1), m.group(2)


def _load_json_tolerant(path):
    """Load JSON, stripping // and /* */ comments if present (Devin configs
    allow them). Falls back to strict json.load."""
    try:
        return load_json_file(path)
    except json.JSONDecodeError:
        pass
    import json as _json
    text = open(path).read()
    # strip // line comments and /* block comments */ outside strings — simple
    # state machine good enough for config files (no comment markers inside
    # permission strings).
    out, in_str, esc = [], False, False
    i = 0
    while i < len(text):
        ch = text[i]
        nxt = text[i + 1] if i + 1 < len(text) else ""
        if in_str:
            out.append(ch)
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            i += 1
            continue
        if ch == '"':
            in_str = True
            out.append(ch)
            i += 1
            continue
        if ch == "/" and nxt == "/":
            # skip to end of line
            while i < len(text) and text[i] != "\n":
                i += 1
            continue
        if ch == "/" and nxt == "*":
            i += 2
            while i + 1 < len(text) and not (text[i] == "*" and text[i + 1] == "/"):
                i += 1
            i += 2
            continue
        out.append(ch)
        i += 1
    return _json.loads("".join(out))


def _normalize_path_pattern(pattern):
    """Claude marks absolute paths with a leading //; both targets want a
    plain absolute path."""
    if pattern.startswith("//"):
        return pattern[1:]
    return pattern


def claude_to_devin(rule):
    """Translate one Claude permission rule to Devin syntax, or None if the
    rule has no Devin equivalent."""
    kind, arg = _split_rule(rule)
    if kind is None or arg is None:
        if rule.startswith("mcp__"):
            return rule
        return None
    if kind == "Bash":
        return f"Exec({arg[:-2] if arg.endswith(' *') else arg})"
    if kind == "Edit":
        return f"Write({_normalize_path_pattern(arg)})"
    if kind in ("Read", "Write"):
        return f"{kind}({_normalize_path_pattern(arg)})"
    if rule.startswith("mcp__"):
        return rule  # Devin uses the same mcp__server__tool syntax
    return None


def claude_to_cursor(rule):
    """Translate one Claude permission rule to Cursor CLI syntax, or None if
    the rule has no Cursor equivalent."""
    kind, arg = _split_rule(rule)
    if kind is None or arg is None:
        if rule.startswith("mcp__"):
            server, _, tool = rule[len("mcp__"):].rpartition("__")
            return f"Mcp({server}:{tool})" if server else None
        return None
    if kind == "Bash":
        base = arg[:-2] if arg.endswith(" *") else arg.split()[0]
        return f"Shell({base}:*)"
    if kind == "Edit":
        return f"Write({os.path.expanduser(_normalize_path_pattern(arg))})"
    if kind in ("Read", "Write"):
        # Cursor globs are workspace-relative; expand ~ so home paths work
        return f"{kind}({os.path.expanduser(_normalize_path_pattern(arg))})"
    if rule.startswith("mcp__"):
        server, _, tool = rule[len("mcp__"):].rpartition("__")
        if server:
            return f"Mcp({server}:{tool})"
        return None
    return None


def translate_rules(rules, converter):
    out, skipped, seen = [], [], set()
    for rule in rules:
        translated = converter(rule)
        if translated is None:
            skipped.append(rule)
        elif translated not in seen:
            seen.add(translated)
            out.append(translated)
    return out, skipped

# ---------------------------------------------------------------------------
# Claude propagation (unchanged behavior)
# ---------------------------------------------------------------------------


def find_settings_files(root):
    results = []
    for dirpath, dirnames, filenames in os.walk(root):
        if ".claude" in dirnames:
            candidate = os.path.join(dirpath, ".claude", "settings.local.json")
            if os.path.isfile(candidate):
                results.append(candidate)
    return sorted(results)


def merge_permissions(target_path, default_allow, default_deny, dry_run=False):
    changed = False
    added_allow = []
    added_deny = []

    if os.path.isfile(target_path):
        try:
            data = _load_json_tolerant(target_path)
        except (OSError, json.JSONDecodeError):
            data = load_json_file(target_path)
        if not isinstance(data, dict):
            data = {}
    else:
        data = {}

    perms = data.setdefault("permissions", {})
    allow = perms.setdefault("allow", [])
    deny = perms.setdefault("deny", [])

    existing_allow = set(allow)
    existing_deny = set(deny)

    for entry in default_allow:
        if entry not in existing_allow:
            allow.append(entry)
            added_allow.append(entry)
            changed = True

    for entry in default_deny:
        if entry not in existing_deny:
            deny.append(entry)
            added_deny.append(entry)
            changed = True

    if changed and not dry_run:
        parent = os.path.dirname(target_path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        save_json_file(target_path, data)

    return changed, added_allow, added_deny


def merge_skill_overrides(target_path, default_overrides, dry_run=False):
    """Replace skillOverrides in target file with defaults. Returns True if changed."""
    if not default_overrides:
        return False

    if os.path.isfile(target_path):
        try:
            data = _load_json_tolerant(target_path)
        except (OSError, json.JSONDecodeError):
            data = load_json_file(target_path)
        if not isinstance(data, dict):
            data = {}
    else:
        data = {}

    existing = data.get("skillOverrides", {})
    if existing == default_overrides:
        return False

    if not dry_run:
        data["skillOverrides"] = dict(default_overrides)
        save_json_file(target_path, data)

    return True


# ---------------------------------------------------------------------------
# Devin / Cursor propagation (translated rules)
# ---------------------------------------------------------------------------


def propagate_translated(project_roots, default_allow, default_deny, dry_run=False):
    """Write translated rules to every project's .devin/config.local.json and
    .cursor/cli.json. Returns {target: [added entries per path]}."""
    results = {"devin": [], "cursor": []}
    for root in sorted(set(project_roots)):
        for name, rel in (("devin", os.path.join(".devin", "config.local.json")),
                          ("cursor", os.path.join(".cursor", "cli.json"))):
            converter = claude_to_devin if name == "devin" else claude_to_cursor
            allow, _ = translate_rules(default_allow, converter)
            deny, _ = translate_rules(default_deny, converter)
            target = os.path.join(root, rel)
            changed, added_a, added_d = merge_permissions(target, allow, deny, dry_run)
            if changed:
                results[name].append((target, added_a, added_d))
    return results


def main():
    parser = argparse.ArgumentParser(
        description="Propagate default permissions to .claude/settings.local.json "
                    "files plus translated Devin/Cursor CLI configs"
    )
    parser.add_argument(
        "search_root", nargs="?", default=os.path.expanduser("~"),
        help="Directory to search from (default: ~)"
    )
    parser.add_argument(
        "--defaults-file", default=None,
        help="JSON file with canonical permissions (default: settings.local.json next to script)"
    )
    parser.add_argument(
        "--no-global", action="store_true",
        help="Skip the user-wide ~/.config/devin/config.json and ~/.cursor/cli-config.json"
    )
    parser.add_argument(
        "--dry-run", action="store_true",
        help="Show what would change without writing"
    )
    args = parser.parse_args()

    if not os.path.isdir(args.search_root):
        print(f"Error: {args.search_root} is not a directory", file=sys.stderr)
        sys.exit(1)

    here = os.path.dirname(os.path.abspath(__file__))

    if args.defaults_file:
        defaults_path = args.defaults_file
    else:
        defaults_path = os.path.join(here, "settings.local.json")

    if not os.path.isfile(defaults_path):
        print(f"Defaults file not found: {defaults_path}", file=sys.stderr)
        sys.exit(1)

    defaults = load_json_file(defaults_path)
    default_allow = defaults.get("permissions", {}).get("allow", [])
    default_deny = defaults.get("permissions", {}).get("deny", [])
    default_skill_overrides = defaults.get("skillOverrides", {})

    # ---- Claude (native rules) -------------------------------------------
    files = find_settings_files(args.search_root)
    if not files:
        print("No .claude/settings.local.json files found.")
        return

    updated = 0
    unchanged = 0

    updated_sk = 0
    unchanged_sk = 0

    for fpath in files:
        changed, added_a, added_d = merge_permissions(fpath, default_allow, default_deny, args.dry_run)
        rel = os.path.relpath(fpath, args.search_root)
        if changed:
            updated += 1
            verb = "Would update" if args.dry_run else "Updated"
            print(f"  {verb}: {rel}")
            for entry in added_a:
                print(f"    + allow: {entry}")
            for entry in added_d:
                print(f"    + deny: {entry}")
        else:
            unchanged += 1

        sk_changed = merge_skill_overrides(fpath, default_skill_overrides, args.dry_run)
        if sk_changed:
            updated_sk += 1
        else:
            unchanged_sk += 1

    summary = f"Claude permissions: {len(files)} scanned, {updated} "
    summary += "would be updated" if args.dry_run else "updated"
    summary += f", {unchanged} unchanged"
    print(f"\n{summary}")

    sk_verb = "Would update" if args.dry_run else "Updated"
    print(f"SkillOverrides: {len(files)} scanned, {updated_sk} {sk_verb.lower()}, {unchanged_sk} unchanged")

    # ---- Devin / Cursor (translated rules) --------------------------------
    # The home root is skipped for per-project writes — the user-wide configs
    # below already cover everything under ~.
    project_roots = [os.path.dirname(os.path.dirname(f)) for f in files]
    project_roots = [r for r in project_roots if os.path.expanduser("~") not in ("", r)]
    devin_global = os.path.expanduser(DEVIN_GLOBAL_CONFIG)
    cursor_global = os.path.expanduser(CURSOR_GLOBAL_CONFIG)
    results = propagate_translated(project_roots, default_allow, default_deny, args.dry_run)
    if not args.no_global:
        # global configs land at fixed paths; add them to the per-root results
        for name, gpath in (("devin", devin_global), ("cursor", cursor_global)):
            converter = claude_to_devin if name == "devin" else claude_to_cursor
            allow, _ = translate_rules(default_allow, converter)
            deny, _ = translate_rules(default_deny, converter)
            changed, added_a, added_d = merge_permissions(gpath, allow, deny, args.dry_run)
            if changed:
                results[name].append((gpath, added_a, added_d))

    verb = "would update" if args.dry_run else "updated"
    for name in ("devin", "cursor"):
        print(f"\n{name.capitalize()} ({'~/.config/devin/config.json + .devin/config.local.json' if name == 'devin' else '~/.cursor/cli-config.json + .cursor/cli.json'}):")
        if not results[name]:
            print(f"  all up to date")
            continue
        for target, added_a, added_d in results[name]:
            print(f"  {verb}: {target}")
            for entry in added_a:
                print(f"    + allow: {entry}")
            for entry in added_d:
                print(f"    + deny: {entry}")


if __name__ == "__main__":
    main()
