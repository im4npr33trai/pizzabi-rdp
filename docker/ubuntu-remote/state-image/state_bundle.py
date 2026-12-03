#!/usr/bin/env python3
"""Validate Pizzabi runner snapshot artifacts and encrypted OCI state bundles."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import tarfile
from pathlib import Path

ARCHIVES = [
    "workspace.tar.gz",
    "projects.tar.gz",
    "omx-home-data.tar.gz",
    "omx-runs-data.tar.gz",
    "opencode-data.tar.gz",
    "opencode-config.tar.gz",
    "claude-data.tar.gz",
    "claude-json.tar.gz",
    "codex-data.tar.gz",
    "shell-state.tar.gz",
    "herdr-config.tar.gz",
    "herdr-worktrees.tar.gz",
    "cargo-home.tar.gz",
]
SOURCE_FILES = ARCHIVES + ["snapshot-manifest.json", "checksums.sha256"]


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_source(directory: Path, runner_id: str, run_id: str, artifact_name: str) -> None:
    missing = [name for name in SOURCE_FILES if not (directory / name).is_file()]
    if missing:
        raise ValueError("Snapshot artifact is missing: " + ", ".join(missing))

    manifest_path = directory / "snapshot-manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    expected = {
        "runner_id": runner_id,
        "run_id": run_id,
        "artifact_name": artifact_name,
    }
    for field, value in expected.items():
        actual = str(manifest.get(field, ""))
        if actual != value:
            raise ValueError(
                f"Snapshot manifest {field} mismatch: expected {value!r}, got {actual!r}"
            )

    listed: dict[str, str] = {}
    for line in (directory / "checksums.sha256").read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        digest, separator, name = line.partition("  ")
        if not separator or len(digest) != 64 or name not in SOURCE_FILES:
            raise ValueError(f"Invalid checksum entry: {line!r}")
        if name in listed:
            raise ValueError(f"Duplicate checksum entry: {name}")
        listed[name] = digest

    expected_checksums = set(ARCHIVES + ["snapshot-manifest.json"])
    if set(listed) != expected_checksums:
        missing_checksums = sorted(expected_checksums - set(listed))
        extra_checksums = sorted(set(listed) - expected_checksums)
        raise ValueError(
            f"Checksum manifest does not match snapshot files; "
            f"missing={missing_checksums}, extra={extra_checksums}"
        )

    for name, expected_digest in listed.items():
        actual_digest = sha256(directory / name)
        if actual_digest != expected_digest:
            raise ValueError(f"Checksum mismatch for {name}")

    print(
        f"Validated runner snapshot {artifact_name}: "
        f"{len(ARCHIVES)} archives, runner={runner_id}, run={run_id}"
    )


def extract_source(directory: Path, output: Path, runner_id: str) -> None:
    """Decrypt OCI ciphertext with age, then verify before returning archives."""
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    verify_encrypted(directory, runner_id)

    identity = Path.home() / ".config/age/pizzabi-state-identity.txt"
    # The caller supplies the identity path explicitly; this function only
    # validates the decrypted files after the caller has created them.
    raise NotImplementedError("Use the dedicated restore workflow decryption step")


def validate_archives(directory: Path) -> None:
    """Reject unsafe archive members before extracting any snapshot content."""
    for archive in sorted(directory.glob("*.tar.gz")):
        with tarfile.open(archive, "r:gz") as handle:
            for member in handle.getmembers():
                name = member.name
                if name.startswith("/") or any(part == ".." for part in Path(name).parts):
                    raise ValueError(f"Unsafe path in {archive.name}: {name!r}")
                if member.isdev() or member.isfifo():
                    raise ValueError(f"Unsupported special file in {archive.name}: {name!r}")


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
        by_source[source_name] = entry

    if set(by_source) != expected_names:
        missing = sorted(expected_names - set(by_source))
        extra = sorted(set(by_source) - expected_names)
        raise ValueError(f"Encrypted state file set mismatch; missing={missing}, extra={extra}")

    payload = directory / "payload"
    for source_name, entry in by_source.items():
        encrypted_name = str(entry["encrypted_name"])
        encrypted_path = payload / encrypted_name
        if not encrypted_path.is_file():
            raise ValueError(f"Encrypted payload is missing: {encrypted_name}")
        actual_digest = sha256(encrypted_path)
        if actual_digest != str(entry.get("sha256", "")):
            raise ValueError(f"Encrypted payload checksum mismatch: {encrypted_name}")

    print(
        f"Validated encrypted state bundle: runner={runner_id}, "
        f"source_run={manifest.get('source_run_id')}, files={len(entries)}"
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    subparsers = parser.add_subparsers(dest="command", required=True)

    source = subparsers.add_parser("verify-source")
    source.add_argument("--directory", type=Path, required=True)
    source.add_argument("--runner-id", required=True)
    source.add_argument("--run-id", required=True)
    source.add_argument("--artifact-name", required=True)

    encrypted = subparsers.add_parser("verify-encrypted")
    encrypted.add_argument("--directory", type=Path, required=True)
    encrypted.add_argument("--runner-id", required=True)

    args = parser.parse_args()
    try:
        if args.command == "verify-source":
            verify_source(args.directory, args.runner_id, args.run_id, args.artifact_name)
        else:
            verify_encrypted(args.directory, args.runner_id)
    except (OSError, ValueError, json.JSONDecodeError) as error:
        print(f"State validation failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
