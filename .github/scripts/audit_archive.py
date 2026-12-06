#!/usr/bin/env python3
"""Completeness audit using the same exclusions file as tar and rsync."""
import argparse
import fnmatch
import os
import sys
import tarfile

def load(path):
    patterns = []
    if path and os.path.exists(path):
        with open(path, encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if line and not line.startswith("#"):
                    patterns.append(line.rstrip("/"))
    return patterns

def excluded(relative, patterns):
    parts = relative.split("/")
    for pattern in patterns:
        if "/" in pattern:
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
    names = set()
    with tarfile.open(path, "r:gz") as archive:
        for member in archive:
            if member.isdir():
                continue
            name = member.name
            while name.startswith("./"):
                name = name[2:]
            if name not in ("", "."):
                names.add(name)
    return names

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--source")
    parser.add_argument("--archive")
    parser.add_argument("--exclusions")
    parser.add_argument("--print-tar-args", action="store_true")
    args = parser.parse_args()
    patterns = load(args.exclusions)
    if args.print_tar_args:
        for pattern in patterns:
            print(f"--exclude={pattern}")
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
