#!/usr/bin/env python3
"""Completeness audit using the same exclusions file as tar and rsync."""
import argparse
import fnmatch
import os
import sys
from archive_safety import validate_archive

def load(path, component=None):
    """Load shared rules and only the rules scoped to the requested component."""
    patterns = []
    if path and os.path.exists(path):
        with open(path, encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                if ":" in line and not line.startswith("/"):
                    scope, pattern = line.split(":", 1)
                    if scope != component:
                        continue
                    patterns.append(pattern)
                else:
                    patterns.append(line.rstrip("/"))
    return patterns

def excluded(relative, patterns):
    # Relative paths are rooted at the component directory.
    parts = relative.split("/")
    for pattern in patterns:
        if pattern.startswith("/"):
            # Leading slash anchors the glob at the component root. Wildcards
            # remain supported so a rule can target generated paths at any depth.
            root_entry = pattern.lstrip("/")
            if (
                relative == root_entry
                or relative.startswith(root_entry + "/")
                or fnmatch.fnmatchcase(relative, root_entry)
            ):
                return True
        elif "/" in pattern:
            if fnmatch.fnmatch(relative, pattern):
                return True
        elif any(fnmatch.fnmatch(part, pattern) for part in parts):
            return True
    return False

def expected(source, patterns):
    result = set()
    for root, dirs, files in os.walk(source, followlinks=False):
        rel_root = os.path.relpath(root, source)
        rel_root = "" if rel_root == "." else rel_root
        kept_dirs = []
        for directory in dirs:
            rel = f"{rel_root}/{directory}".lstrip("/")
            full = os.path.join(root, directory)
            if excluded(rel, patterns):
                continue
            if os.path.islink(full):
                result.add(rel)
            else:
                kept_dirs.append(directory)
        dirs[:] = kept_dirs
        for filename in files:
            rel = f"{rel_root}/{filename}".lstrip("/")
            if not excluded(rel, patterns):
                result.add(rel)
    return result

def archived(path):
    names, absolute_symlinks = validate_archive(path)
    print(f"Archive symlinks: absolute={absolute_symlinks}")
    return {name for name in names if name not in ("", ".")}

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--source")
    parser.add_argument("--archive")
    parser.add_argument("--exclusions")
    parser.add_argument("--component")
    parser.add_argument("--print-tar-args", action="store_true")
    parser.add_argument("--print-rsync-args", action="store_true")
    args = parser.parse_args()
    patterns = load(args.exclusions, args.component)
    if args.print_tar_args or args.print_rsync_args:
        if args.print_tar_args and any("**" in pattern for pattern in patterns):
            # GNU tar needs slash-aware wildcard matching for recursive ** rules.
            print("--wildcards")
            print("--wildcards-match-slash")
        for pattern in patterns:
            if pattern.startswith("/"):
                # GNU tar stores paths as ./entry; rsync anchors at transfer root.
                value = "." + pattern if args.print_tar_args else pattern
            else:
                value = pattern
            print(f"--exclude={value}")
        return 0
    if not (args.source and args.archive):
        parser.error("--source and --archive are required")
    try:
        wanted = expected(args.source, patterns)
        present = archived(args.archive)
    except Exception as error:
        print(f"AUDIT FAIL unreadable input: {type(error).__name__}", file=sys.stderr)
        return 2
    missing = sorted(wanted - present)
    if missing:
        print(f"AUDIT FAIL expected={len(wanted)} archived={len(present)} missing={len(missing)}")
        for item in missing[:20]:
            print(f"  missing: {item}")
        return 1
    print(f"AUDIT OK expected={len(wanted)} archived={len(present)}")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
