#!/usr/bin/env python3
"""Preserve a verified artifact extraction for carry-forward without copying it."""
from __future__ import annotations

import argparse
import os
import re
import sys
from pathlib import Path


def preserve(source: Path, temp_root: Path) -> Path:
    root = temp_root.resolve(strict=True)
    if not root.is_dir():
        raise ValueError("temporary root is not a directory")
    if source.is_symlink():
        raise ValueError("restore source must not be a symlink")
    resolved_source = source.resolve(strict=True)
    if resolved_source.parent != root:
        raise ValueError("restore source must be a direct child of RUNNER_TEMP")
    if not re.fullmatch(r"restore-attempt-[1-3]", resolved_source.name):
        raise ValueError("restore source must be a numbered restore-attempt directory")
    if not resolved_source.is_dir():
        raise ValueError("restore source is not a directory")
    if not (resolved_source / "snapshot-manifest.json").is_file():
        raise ValueError("verified restore source is missing snapshot-manifest.json")
    if not (resolved_source / "checksums.sha256").is_file():
        raise ValueError("verified restore source is missing checksums.sha256")

    parent = root / "workspace-restore"
    if parent.is_symlink():
        raise ValueError("carry-forward directory must not be a symlink")
    parent.mkdir(mode=0o700, exist_ok=True)
    destination = parent / "selected"
    if destination.exists() or destination.is_symlink():
        raise FileExistsError(f"refusing to overwrite existing carry-forward source: {destination}")

    # Both paths are under RUNNER_TEMP, so rename retains the verified bytes and
    # avoids a multi-gigabyte second copy. The operation never touches mounted state.
    os.rename(resolved_source, destination)
    return destination


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--temp-root", required=True, type=Path)
    args = parser.parse_args()
    try:
        destination = preserve(args.source, args.temp_root)
    except (OSError, ValueError) as error:
        print(f"Could not preserve verified carry-forward source: {error}", file=sys.stderr)
        return 1
    print(f"restore_source_dir={destination}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
