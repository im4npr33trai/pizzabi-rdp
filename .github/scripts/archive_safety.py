#!/usr/bin/env python3
"""Shared strict tar validation for snapshot auditing, restore, and carry-forward."""
from __future__ import annotations

import posixpath
import tarfile
from pathlib import Path, PurePosixPath


def _member_name(name: str) -> str:
    if not isinstance(name, str) or not name or name.startswith("/") or PurePosixPath(name).is_absolute():
        raise ValueError("absolute or empty archive member path")
    if ".." in name.split("/"):
        raise ValueError("archive member path traversal")
    normalized = posixpath.normpath(name)
    if normalized in ("", "."):
        return normalized
    if normalized == ".." or normalized.startswith("../"):
        raise ValueError("archive member path traversal")
    return normalized


def inspect_archive(path: str | Path) -> tuple[list[tarfile.TarInfo], set[str], int]:
    """Validate every header without extracting; return members, names, absolute symlink count."""
    with tarfile.open(path, "r:gz") as archive:
        members = archive.getmembers()
    seen: set[str] = set()
    symlinks: set[str] = set()
    regular: set[str] = set()
    absolute_symlinks = 0
    for member in members:
        name = _member_name(member.name)
        if name in seen:
            raise ValueError("duplicate archive member path")
        seen.add(name)
        if not (member.isfile() or member.isdir() or member.issym() or member.islnk()):
            raise ValueError("unsupported special archive member")
        if member.issym():
            symlinks.add(name)
            if member.linkname.startswith("/"):
                absolute_symlinks += 1
        elif member.isfile():
            regular.add(name)
        elif member.islnk():
            target = _member_name(member.linkname)
            if target not in regular:
                raise ValueError("hardlink target is not a regular archive member")
    # No later member may traverse a symlink supplied by this archive.
    for member in members:
        name = _member_name(member.name)
        parts = name.split("/")[:-1]
        for index in range(1, len(parts) + 1):
            if "/".join(parts[:index]) in symlinks:
                raise ValueError("archive member traverses an archive symlink")
    return members, seen, absolute_symlinks


def validate_archive(
    path: str | Path,
    destination: str | Path | None = None,
    *,
    skip_top_level: set[str] | tuple[str, ...] | list[str] = (),
) -> tuple[set[str], int]:
    members, names, absolute_symlinks = inspect_archive(path)
    if destination is None:
        return names, absolute_symlinks
    root = Path(destination)
    root.mkdir(parents=True, exist_ok=True)
    if root.is_symlink():
        raise ValueError("destination root is a symlink")
    # Validate the complete archive above, including skipped legacy members.
    # Skipped entries are not destination-preflighted or extracted: the existing
    # prepared checkout may itself contain links and is intentionally untouched.
    skipped = set(skip_top_level)

    def should_skip(member: tarfile.TarInfo) -> bool:
        normalized = _member_name(member.name)
        top_level = normalized.split("/", 1)[0] if normalized not in ("", ".") else ""
        return top_level in skipped

    # Refuse to extract through any symlink already present in the destination.
    for member in members:
        if should_skip(member):
            continue
        name = _member_name(member.name)
        if name in ("", "."):
            continue
        current = root
        for part in name.split("/")[:-1]:
            current = current / part
            if current.is_symlink():
                raise ValueError("destination path traverses an existing symlink")
        final_path = root / name
        if final_path.is_symlink():
            raise ValueError("destination member would overwrite an existing symlink")
    extract_members = [member for member in members if not should_skip(member)]
    with tarfile.open(path, "r:gz") as archive:
        def safe_filter(member: tarfile.TarInfo, destination_path: str) -> tarfile.TarInfo:
            _member_name(member.name)
            # Header relationships were checked as a complete set above. Keep
            # symlink targets unchanged, including absolute targets.
            return member
        archive.extractall(path=root, members=extract_members, filter=safe_filter)
    return names, absolute_symlinks
