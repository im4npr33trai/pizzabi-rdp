#!/usr/bin/env python3
"""Carry failed snapshot components from the newest already-restored source."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

NAME_RE = re.compile(r"[A-Za-z0-9._-]+\Z")
FAILURE_RE = re.compile(r"^([A-Za-z0-9._-]+) \(([^()]*)\)$")
ELIGIBLE_REASONS = {
    "staging failed",
    "staging directory failed",
    "archive/validation failed",
    "time budget",
}


def sha256(path: Path, deadline: float | None = None) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while True:
            if deadline is not None and time.monotonic() >= deadline:
                raise TimeoutError("carry-forward time budget exhausted while hashing")
            chunk = handle.read(1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def atomic_write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=path.name + ".", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_name, path)
    finally:
        if os.path.exists(temp_name):
            os.unlink(temp_name)


def read_lines(path: Path) -> list[str]:
    if not path.is_file():
        return []
    return [line.strip() for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def parse_failure(value: str) -> tuple[str, str] | None:
    match = FAILURE_RE.fullmatch(value.strip())
    if not match:
        return None
    return match.group(1), match.group(2)


def read_run_id(summary: Path) -> str | None:
    if not summary.is_file():
        return None
    for line in summary.read_text(encoding="utf-8").splitlines():
        if line.startswith("run_id="):
            value = line.partition("=")[2].strip()
            return value if value.isdigit() else None
    return None


def source_record(source: str, root: Path, summary: Path, verified_list: Path) -> dict | None:
    if not root.is_dir() or not (root / "snapshot-manifest.json").is_file():
        return None
    run_id = read_run_id(summary)
    names = {name for name in read_lines(verified_list) if NAME_RE.fullmatch(name)}
    if not run_id or not names:
        return None
    try:
        manifest = json.loads((root / "snapshot-manifest.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if str(manifest.get("run_id", "")) != run_id:
        return None
    legacy_source = "successful_archives" not in manifest
    if legacy_source:
        required = {"artifact_name", "created_at", "ref", "run_attempt", "run_id", "run_number", "runner_id", "sha"}
        if set(manifest) != required:
            return None
    elif not isinstance(manifest.get("successful_archives"), list):
        return None
    return {
        "source": source,
        "root": root,
        "run_id": run_id,
        "manifest": manifest,
        "names": names,
        "legacy_source": legacy_source,
    }


def verify_source_archive(
    record: dict, name: str, restore_script: Path, timeout_seconds: float
) -> bool:
    artifact_name = str(record["manifest"].get("artifact_name", ""))
    command = [
        "bash",
        str(restore_script),
        "--verify-archive",
        str(record["root"]),
        name,
        record["run_id"],
        artifact_name,
    ]
    try:
        result = subprocess.run(
            command,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
            timeout=max(1.0, timeout_seconds),
        )
        return result.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def carry_component(
    name: str,
    sources: list[dict],
    snapshot_dir: Path,
    restore_script: Path,
    max_generation: int,
    carried: dict,
    deadline: float,
) -> bool:
    candidates = [record for record in sources if name in record["names"]]
    if not candidates:
        return False

    # Newest run ID wins. On a tie, prefer Drive deterministically.
    candidates.sort(
        key=lambda item: (int(item["run_id"]), item["source"] == "drive"),
        reverse=True,
    )
    selected = candidates[0]
    source_manifest = selected["manifest"]
    prior_map = source_manifest.get("carried_forward", {})
    prior = prior_map.get(name) if isinstance(prior_map, dict) else None

    if prior is None:
        original_run_id = selected["run_id"]
        generation = 1
    else:
        if not isinstance(prior, dict):
            print(f"::warning::Cannot carry {name}: prior carry-forward metadata is invalid.")
            return False
        original_run_id = str(prior.get("original_run_id", ""))
        try:
            previous_generation = int(prior.get("generation"))
        except (TypeError, ValueError):
            print(f"::warning::Cannot carry {name}: prior generation is invalid.")
            return False
        if not original_run_id.isdigit() or previous_generation < 1:
            print(f"::warning::Cannot carry {name}: prior carry-forward metadata is incomplete.")
            return False
        if previous_generation >= max_generation:
            print(
                f"::warning::{name} has not been refreshed for {previous_generation} runs; "
                f"carry-forward generation cap {max_generation} reached."
            )
            return False
        generation = previous_generation + 1

    remaining = deadline - time.monotonic()
    if remaining <= 0:
        print(f"::warning::Carry-forward time budget exhausted before {name}; leaving it failed.")
        return False
    if not verify_source_archive(selected, name, restore_script, remaining):
        print(
            f"::warning::Carry-forward skipped for {name}: {selected['source']} archive "
            f"from run {selected['run_id']} failed re-verification."
        )
        return False

    source_archive = selected["root"] / f"{name}.tar.gz"
    destination = snapshot_dir / f"{name}.tar.gz"
    temporary = snapshot_dir / f".{name}.carry-forward.tmp"
    try:
        expected_hash = sha256(source_archive, deadline)
        size = source_archive.stat().st_size
        with source_archive.open("rb") as src, temporary.open("wb") as dst:
            while True:
                if time.monotonic() >= deadline:
                    raise TimeoutError("carry-forward time budget exhausted")
                chunk = src.read(1024 * 1024)
                if not chunk:
                    break
                dst.write(chunk)
            dst.flush()
            os.fsync(dst.fileno())
        copied_hash = sha256(temporary, deadline)
        if copied_hash != expected_hash:
            raise OSError("copied archive checksum mismatch")
        if time.monotonic() >= deadline:
            raise TimeoutError("carry-forward time budget exhausted before promotion")
        os.replace(temporary, destination)
    except OSError as error:
        temporary.unlink(missing_ok=True)
        print(
            f"::warning::Carry-forward failed for {name} from run {selected['run_id']} "
            f"({type(error).__name__}); the component remains failed."
        )
        return False

    carried[name] = {
        "source": selected["source"],
        "source_run_id": selected["run_id"],
        "original_run_id": original_run_id,
        "generation": generation,
        "sha256": copied_hash,
        **({"legacy_source": True} if selected.get("legacy_source") else {}),
        "_size_bytes": size,
    }
    print(
        f"::warning::Carry-forward candidate for {name} copied from {selected['source']} run "
        f"{selected['run_id']} (generation {generation})."
    )
    return True


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--snapshot-dir", required=True, type=Path)
    parser.add_argument("--successful-file", required=True, type=Path)
    parser.add_argument("--failed-file", required=True, type=Path)
    parser.add_argument("--carried-forward-file", required=True, type=Path)
    parser.add_argument("--restore-script", required=True, type=Path)
    parser.add_argument("--max-generation", type=int, default=3)
    parser.add_argument("--timeout-seconds", type=int, default=120)
    parser.add_argument("--drive-dir", type=Path, default=Path("/nonexistent"))
    parser.add_argument("--drive-summary", type=Path, default=Path("/nonexistent"))
    parser.add_argument("--drive-verified", type=Path, default=Path("/nonexistent"))
    parser.add_argument("--artifact-dir", type=Path, default=Path("/nonexistent"))
    parser.add_argument("--artifact-summary", type=Path, default=Path("/nonexistent"))
    parser.add_argument("--artifact-verified", type=Path, default=Path("/nonexistent"))
    args = parser.parse_args()

    if args.max_generation < 1:
        raise ValueError("--max-generation must be at least 1")
    if args.timeout_seconds < 1:
        raise ValueError("--timeout-seconds must be at least 1")
    deadline = time.monotonic() + args.timeout_seconds

    successes = read_lines(args.successful_file)
    failures = read_lines(args.failed_file)
    sources = []
    drive = source_record("drive", args.drive_dir, args.drive_summary, args.drive_verified)
    artifact = source_record(
        "artifact", args.artifact_dir, args.artifact_summary, args.artifact_verified
    )
    if drive:
        sources.append(drive)
    if artifact:
        sources.append(artifact)

    carried: dict[str, dict] = {}
    for failure in failures:
        parsed = parse_failure(failure)
        if not parsed:
            continue
        name, reason = parsed
        if name in successes or reason not in ELIGIBLE_REASONS:
            continue
        if not any(name in record["names"] for record in sources):
            continue
        if time.monotonic() >= deadline:
            print("::warning::Carry-forward time budget exhausted; remaining components stay failed.")
            break
        try:
            carry_component(
                name,
                sources,
                args.snapshot_dir,
                args.restore_script,
                args.max_generation,
                carried,
                deadline,
            )
        except Exception as error:  # Carry-forward is strictly best-effort.
            print(
                f"::warning::Carry-forward failed for {name} ({type(error).__name__}); "
                "the component remains failed."
            )

    carried_names = set(carried)
    updated_failures = []
    for failure in failures:
        parsed = parse_failure(failure)
        if parsed and parsed[0] in carried_names:
            updated_failures.append(f"{failure} (carried forward)")
        else:
            updated_failures.append(failure)

    for name in carried_names:
        if name not in successes:
            successes.append(name)

    manifest_carried = {
        name: {key: value for key, value in metadata.items() if key != "_size_bytes"}
        for name, metadata in carried.items()
    }
    atomic_write(args.successful_file, "".join(f"{name}\n" for name in successes))
    atomic_write(args.failed_file, "".join(f"{item}\n" for item in updated_failures))
    atomic_write(args.carried_forward_file, json.dumps(manifest_carried, indent=2) + "\n")

    if carried:
        print("::group::Carry-forward candidates")
        for name, metadata in carried.items():
            print(
                f"{name}: source={metadata['source']} "
                f"source_run_id={metadata['source_run_id']} "
                f"original_run_id={metadata['original_run_id']} "
                f"generation={metadata['generation']} "
                f"size_bytes={metadata['_size_bytes']} "
                f"sha256={metadata['sha256']}"
            )
        print("::endgroup::")
    else:
        print("Carried forward: none")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as error:
        # Snapshot results remain usable even if best-effort carry-forward itself fails.
        print(
            f"::warning::Carry-forward helper failed ({type(error).__name__}); "
            "continuing without carry-forward."
        )
        raise SystemExit(1)
