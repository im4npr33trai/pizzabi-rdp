#!/usr/bin/env python3
"""Validate Pizzabi runner snapshot artifacts and encrypted OCI state bundles."""

from __future__ import annotations

import argparse
import hashlib
import json
import posixpath
import sys
import tarfile
from pathlib import Path, PurePosixPath

ARCHIVES = [
    "workspace.tar.gz", "projects.tar.gz", "omx-home-data.tar.gz",
    "omx-runs-data.tar.gz", "opencode-data.tar.gz", "opencode-config.tar.gz",
    "claude-data.tar.gz", "claude-json.tar.gz", "codex-data.tar.gz",
    "shell-state.tar.gz", "herdr-config.tar.gz", "herdr-worktrees.tar.gz",
    "cargo-home.tar.gz",
]
SOURCE_FILES = ARCHIVES + ["snapshot-manifest.json", "checksums.sha256"]


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _normalized_archive_path(parts: tuple[str, ...], *, base: tuple[str, ...] = ()) -> tuple[str, ...]:
    """Resolve POSIX archive path components without allowing escape above root."""
    resolved = list(base)
    for part in parts:
        if part in ("", "."):
            continue
        if part == "..":
            if not resolved:
                raise ValueError("path resolves outside the archive root")
            resolved.pop()
            continue
        resolved.append(part)
    return tuple(resolved)


def validate_archives(directory: Path) -> None:
    """Reject traversal, escaping links and special files before extraction.

    Tar symlink targets are relative to the directory containing the link.
    Tar hard-link targets are archive-root-relative. A relative target may
    contain '..' when its normalized destination still remains inside the
    archive (for example, a link from a deeply nested plugin directory back
    to a top-level shared directory).
    """
    for archive in sorted(directory.glob("*.tar.gz")):
        with tarfile.open(archive, "r:gz") as handle:
            for member in handle.getmembers():
                member_path = PurePosixPath(member.name)
                if member_path.is_absolute() or ".." in member_path.parts:
                    raise ValueError(f"Unsafe path in {archive.name}: {member.name!r}")
                if member.isdev() or member.isfifo():
                    raise ValueError(f"Unsupported special file in {archive.name}: {member.name!r}")
                if member.issym() or member.islnk():
                    link_text = member.linkname
                    target = PurePosixPath(link_text)
                    if not link_text or target.is_absolute():
                        raise ValueError(
                            f"Unsafe link in {archive.name}: {member.name!r} -> {link_text!r}"
                        )
                    base = member_path.parent.parts if member.issym() else ()
                    try:
                        _normalized_archive_path(target.parts, base=base)
                    except ValueError as error:
                        raise ValueError(
                            f"Unsafe link in {archive.name}: {member.name!r} -> {link_text!r}"
                        ) from error



def sanitize_codex_runtime_socket(directory: Path) -> None:
    """Remove known ephemeral Codex app-server sockets from the state archive.

    These runtime endpoints under /tmp are not durable user state. They can
    appear as symlinks, hardlinks, or regular placeholders depending on how
    the daemon and archive were created. Remove only exact known archive paths.
    """
    import copy

    archive = directory / "codex-data.tar.gz"
    checksum_file = directory / "checksums.sha256"
    if not archive.is_file() or not checksum_file.is_file():
        raise ValueError("Codex archive or checksum manifest is missing")

    lines = checksum_file.read_text(encoding="utf-8").splitlines()
    entries = {}
    for line in lines:
        digest, separator, name = line.partition("  ")
        if separator:
            entries[name] = digest
    expected = entries.get("codex-data.tar.gz")
    if not expected or sha256(archive) != expected:
        raise ValueError("Original codex-data.tar.gz checksum mismatch before sanitization")

    def normalized_name(name: str) -> str:
        while name.startswith("./"):
            name = name[2:]
        return name.rstrip("/")

    runtime_socket_paths = {
        "app-server-daemon/daemon-updater.sock",
        "app-server-control/app-server-control.sock",
    }
    temp_archive = archive.with_name(archive.name + ".sanitizing")
    removed = 0
    changed = False
    found = []
    try:
        with tarfile.open(archive, "r:gz") as source, tarfile.open(temp_archive, "w:gz") as target:
            for member in source:
                member_name = normalized_name(member.name)
                if member_name in runtime_socket_paths:
                    found.append((member.name, member.type, member.linkname, member.isfile(), member.issym(), member.islnk()))
                    # These daemon sockets are never portable user data. Drop only
                    # the explicitly enumerated paths, regardless of tar member type.
                    removed += 1
                    changed = True
                    continue
                info = copy.copy(member)
                if info.issym() and info.linkname.startswith("/"):
                    codex_root = "/home/remote/.codex/"
                    if not info.linkname.startswith(codex_root):
                        raise ValueError(
                            "Refusing absolute Codex symlink outside CODEX_HOME: "
                            f"{info.name!r} -> {info.linkname!r}"
                        )
                    target_path = info.linkname[len(codex_root):]
                    normalized_target = posixpath.normpath(target_path)
                    if (
                        normalized_target in ("", ".", "..")
                        or normalized_target.startswith("../")
                    ):
                        raise ValueError(
                            "Refusing absolute Codex symlink escaping CODEX_HOME: "
                            f"{info.name!r} -> {info.linkname!r}"
                        )
                    member_parent = posixpath.dirname(normalized_name(info.name))
                    info.linkname = posixpath.relpath(
                        normalized_target,
                        start=member_parent or ".",
                    )
                    changed = True
                    print(
                        "Rewrote internal absolute Codex symlink: "
                        f"name={info.name!r}, target={member.linkname!r}, "
                        f"relative_target={info.linkname!r}"
                    )
                data = source.extractfile(member) if member.isfile() else None
                target.addfile(info, data)

        if changed:
            temp_archive.replace(archive)
            new_digest = sha256(archive)
            checksum_lines = []
            for line in lines:
                digest, separator, name = line.partition("  ")
                checksum_lines.append(
                    f"{new_digest}  {name}"
                    if separator and name == "codex-data.tar.gz"
                    else line
                )
            checksum_file.write_text("\n".join(checksum_lines) + "\n", encoding="utf-8")
        else:
            temp_archive.unlink(missing_ok=True)

        print(
            f"Codex sanitizer: archive={archive.name}, removed={removed}, "
            f"rewritten={changed and removed == 0}"
        )
        for name, member_type, linkname, is_file, is_symlink, is_hardlink in found:
            print(
                "Removed Codex runtime member: "
                f"name={name!r}, type={member_type!r}, linkname={linkname!r}, "
                f"file={is_file}, symlink={is_symlink}, hardlink={is_hardlink}"
            )
    finally:
        temp_archive.unlink(missing_ok=True)


def verify_source(directory: Path, runner_id: str, run_id: str, artifact_name: str) -> None:
    missing = [name for name in SOURCE_FILES if not (directory / name).is_file()]
    if missing:
        raise ValueError("Snapshot artifact is missing: " + ", ".join(missing))

    manifest = json.loads((directory / "snapshot-manifest.json").read_text(encoding="utf-8"))
    expected = {"runner_id": runner_id, "run_id": run_id, "artifact_name": artifact_name}
    for field, value in expected.items():
        if str(manifest.get(field, "")) != value:
            raise ValueError(f"Snapshot manifest {field} mismatch")

    listed: dict[str, str] = {}
    for line in (directory / "checksums.sha256").read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        digest, separator, name = line.partition("  ")
        if not separator or len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
            raise ValueError(f"Invalid checksum entry: {line!r}")
        if name not in SOURCE_FILES or name in listed:
            raise ValueError(f"Unexpected or duplicate checksum entry: {name!r}")
        listed[name] = digest

    expected_checksums = set(ARCHIVES + ["snapshot-manifest.json"])
    if set(listed) != expected_checksums:
        raise ValueError("Checksum manifest does not contain the exact required file set")
    for name, expected_digest in listed.items():
        if sha256(directory / name) != expected_digest:
            raise ValueError(f"Checksum mismatch for {name}")

    validate_archives(directory)
    print(f"Validated runner snapshot {artifact_name}: {len(ARCHIVES)} archives, runner={runner_id}, run={run_id}")


def verify_encrypted(directory: Path, runner_id: str) -> None:
    manifest_path = directory / "manifest.json"
    if not manifest_path.is_file():
        raise ValueError("Encrypted state manifest is missing")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("schema_version") != 1:
        raise ValueError("Unsupported encrypted state schema_version")
    if str(manifest.get("runner_id", "")) != runner_id:
        raise ValueError("Encrypted state belongs to a different runner_id")
    if manifest.get("encryption", {}).get("format") != "age":
        raise ValueError("Unsupported state encryption format")

    entries = manifest.get("files")
    if not isinstance(entries, list):
        raise ValueError("Encrypted state manifest files must be a list")
    expected_names = set(SOURCE_FILES)
    by_source: dict[str, dict] = {}
    for entry in entries:
        if not isinstance(entry, dict):
            raise ValueError("Invalid encrypted state file entry")
        source_name = str(entry.get("source_name", ""))
        encrypted_name = str(entry.get("encrypted_name", ""))
        if source_name not in expected_names or encrypted_name != source_name + ".age":
            raise ValueError(f"Unexpected encrypted state filename: {encrypted_name!r}")
        if source_name in by_source:
            raise ValueError(f"Duplicate encrypted state entry: {source_name}")
        digest = str(entry.get("sha256", ""))
        if len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
            raise ValueError(f"Invalid encrypted checksum for {encrypted_name}")
        by_source[source_name] = entry

    if set(by_source) != expected_names:
        raise ValueError("Encrypted state file set does not match the required snapshot")
    payload = directory / "payload"
    for source_name, entry in by_source.items():
        encrypted_name = str(entry["encrypted_name"])
        encrypted_path = payload / encrypted_name
        if not encrypted_path.is_file() or encrypted_path.is_symlink():
            raise ValueError(f"Encrypted payload is missing or unsafe: {encrypted_name}")
        if sha256(encrypted_path) != str(entry["sha256"]):
            raise ValueError(f"Encrypted payload checksum mismatch: {encrypted_name}")
    print(f"Validated encrypted state bundle: runner={runner_id}, source_run={manifest.get('source_run_id')}, files={len(entries)}")


def main() -> int:
    parser = argparse.ArgumentParser()
    subparsers = parser.add_subparsers(dest="command", required=True)
    source = subparsers.add_parser("verify-source")
    source.add_argument("--directory", type=Path, required=True)
    source.add_argument("--runner-id", required=True)
    source.add_argument("--run-id", required=True)
    source.add_argument("--artifact-name", required=True)
    sanitize = subparsers.add_parser("sanitize-codex-runtime-socket")
    sanitize.add_argument("--directory", type=Path, required=True)
    encrypted = subparsers.add_parser("verify-encrypted")
    encrypted.add_argument("--directory", type=Path, required=True)
    encrypted.add_argument("--runner-id", required=True)
    args = parser.parse_args()
    try:
        if args.command == "verify-source":
            verify_source(args.directory, args.runner_id, args.run_id, args.artifact_name)
        elif args.command == "sanitize-codex-runtime-socket":
            sanitize_codex_runtime_socket(args.directory)
        else:
            verify_encrypted(args.directory, args.runner_id)
    except (OSError, ValueError, json.JSONDecodeError, tarfile.TarError) as error:
        print(f"State validation failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
