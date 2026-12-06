#!/usr/bin/env python3
"""Completeness audit using the same exclusions file as tar and rsync."""
import argparse
import fnmatch
import os
import posixpath
import sys
import tarfile
from pathlib import PurePosixPath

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
    seen = set()
    with tarfile.open(path, "r:gz") as archive:
        for member in archive:
            raw_name = member.name
            if raw_name.startswith("/") or PurePosixPath(raw_name).is_absolute():
                raise ValueError(f"absolute archive path: {raw_name}")
            name = posixpath.normpath(raw_name)
            if name == ".." or name.startswith("../"):
                raise ValueError(f"path traversal archive member: {raw_name}")
            if name in seen:
                raise ValueError(f"duplicate archive member: {raw_name}")
            seen.add(name)
            if not (member.isdir() or member.isfile() or member.issym() or member.islnk()):
                raise ValueError(f"unsupported special archive member: {raw_name}")
            if member.issym():
                target = member.linkname
                resolved = posixpath.normpath(posixpath.join(posixpath.dirname(name), target))
                if target.startswith("/") or resolved == ".." or resolved.startswith("../"):
                    raise ValueError(f"unsafe symlink: {raw_name} -> {target}")
            if member.islnk():
                target = posixpath.normpath(member.linkname)
                if member.linkname.startswith("/") or target == ".." or target.startswith("../"):
                    raise ValueError(f"unsafe hardlink: {raw_name} -> {member.linkname}")
            if member.isdir():
                continue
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
