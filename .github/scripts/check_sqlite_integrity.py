#!/usr/bin/env python3
"""Read-only SQLite integrity checks for an isolated staged snapshot directory."""
from __future__ import annotations
import argparse
import os
import sqlite3
import sys
from pathlib import Path

SQLITE_MAGIC = b"SQLite format 3" + bytes((0,))
SQLITE_SUFFIXES = {".db", ".sqlite", ".sqlite3", ".db3"}

def database_candidates(root: Path) -> list[Path]:
    found: list[Path] = []
    for current, directories, files in os.walk(root, followlinks=False):
        directories[:] = [name for name in directories if not (Path(current) / name).is_symlink()]
        for name in files:
            candidate = Path(current) / name
            if name.endswith(("-wal", "-shm", "-journal")):
                continue
            if candidate.is_symlink():
                if candidate.suffix.lower() in SQLITE_SUFFIXES:
                    raise ValueError(f"SQLite candidate is a symlink: {candidate.relative_to(root)}")
                continue
            is_candidate = candidate.suffix.lower() in SQLITE_SUFFIXES
            if not is_candidate:
                try:
                    with candidate.open("rb") as handle:
                        is_candidate = handle.read(len(SQLITE_MAGIC)) == SQLITE_MAGIC
                except OSError as error:
                    raise ValueError(f"Could not inspect staged file {candidate.relative_to(root)}: {type(error).__name__}") from error
            if is_candidate:
                found.append(candidate)
    return sorted(found)

def check_database(path: Path) -> None:
    uri = path.resolve(strict=True).as_uri() + "?mode=ro"
    connection = sqlite3.connect(uri, uri=True, timeout=10)
    try:
        connection.execute("PRAGMA query_only=ON")
        rows = [str(row[0]).strip().lower() for row in connection.execute("PRAGMA integrity_check")]
        if not rows or any(value != "ok" for value in rows):
            raise sqlite3.DatabaseError("integrity_check did not return only 'ok'")
    finally:
        connection.close()

def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("staged_directory", type=Path)
    args = parser.parse_args()
    root = args.staged_directory
    if root.is_symlink() or not root.is_dir():
        print("SQLite integrity check requires a real staged directory.", file=sys.stderr)
        return 2
    try:
        candidates = database_candidates(root)
        for database in candidates:
            check_database(database)
            print(f"SQLite integrity OK: {database.relative_to(root)}")
    except (OSError, ValueError, sqlite3.Error) as error:
        print(f"::error::Staged SQLite integrity check failed ({type(error).__name__}).", file=sys.stderr)
        return 1
    if not candidates:
        print("No SQLite database files found in staged directory.")
    else:
        print(f"Verified {len(candidates)} staged SQLite database(s) read-only.")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
