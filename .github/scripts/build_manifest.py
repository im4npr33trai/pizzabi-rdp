#!/usr/bin/env python3
"""Re-verify successful archives and write the snapshot manifest and checksum index."""
import argparse
import hashlib
import json
import os
import re
import sys
import tarfile
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from archive_safety import validate_archive


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def readable(path):
    try:
        if not path.is_file() or path.stat().st_size == 0:
            return False
        validate_archive(path)
        return True
    except (OSError, tarfile.TarError, EOFError, ValueError):
        return False


def atomic_write(path, content):
    fd, temporary = tempfile.mkstemp(prefix=path.name + ".", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def load_carried_forward(path, successful, root):
    if not path or not path.is_file():
        return {}, set()
    with path.open(encoding="utf-8") as handle:
        raw = json.load(handle)
    if not isinstance(raw, dict):
        raise SystemExit("carried-forward metadata must be a JSON object")
    carried = {}
    rejected = set()
    for name, metadata in raw.items():
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9._-]+", name):
            continue
        if name not in successful:
            continue
        archive = root / f"{name}.tar.gz"
        if not isinstance(metadata, dict):
            rejected.add(name)
            continue
        source = metadata.get("source")
        source_run_id = str(metadata.get("source_run_id", ""))
        original_run_id = str(metadata.get("original_run_id", ""))
        generation = metadata.get("generation")
        digest = str(metadata.get("sha256", "")).lower()
        if (
            source not in ("drive", "artifact")
            or not source_run_id.isdigit()
            or not original_run_id.isdigit()
            or not isinstance(generation, int)
            or isinstance(generation, bool)
            or generation < 1
            or not re.fullmatch(r"[0-9a-f]{64}", digest)
            or not archive.is_file()
        ):
            rejected.add(name)
            continue
        if sha256(archive) != digest:
            rejected.add(name)
            continue
        carried[name] = {
            "source": source,
            "source_run_id": source_run_id,
            "original_run_id": original_run_id,
            "generation": generation,
            "sha256": digest,
            **({"legacy_source": True} if metadata.get("legacy_source") is True else {}),
        }
    return carried, rejected


parser = argparse.ArgumentParser()
parser.add_argument("--dir", required=True)
parser.add_argument("--runner-id", required=True)
parser.add_argument("--run-id", required=True)
parser.add_argument("--run-number", required=True)
parser.add_argument("--run-attempt", required=True)
parser.add_argument("--artifact-name", required=True)
parser.add_argument("--sha", required=True)
parser.add_argument("--ref", required=True)
parser.add_argument("--ok", nargs="*", default=[])
parser.add_argument("--failed", nargs="*", default=[])
parser.add_argument("--carried-forward-file", type=Path)
args = parser.parse_args()

root = Path(args.dir)
root.mkdir(parents=True, exist_ok=True)
good = []
bad = list(args.failed)
seen = set()
for name in args.ok:
    if not re.fullmatch(r"[A-Za-z0-9._-]+", name) or name in seen:
        bad.append(f"{name} (invalid or duplicate component name)")
        continue
    seen.add(name)
    archive = root / f"{name}.tar.gz"
    if readable(archive):
        good.append(name)
    else:
        bad.append(f"{name} (manifest revalidation failed)")
        try:
            archive.unlink(missing_ok=True)
        except OSError:
            pass

if not good:
    print("::warning::No archive passed manifest revalidation; refusing to publish an empty snapshot.",
          file=sys.stderr)
    raise SystemExit(2)

carried_forward, rejected_carried = load_carried_forward(
    args.carried_forward_file, set(good), root
)
for name in sorted(rejected_carried):
    if name in good:
        good.remove(name)
        try:
            (root / f"{name}.tar.gz").unlink(missing_ok=True)
        except OSError:
            pass
        bad.append(f"{name} (carry-forward revalidation failed)")

if not good:
    print("::warning::Carry-forward revalidation left no valid archive; refusing to publish an empty snapshot.",
          file=sys.stderr)
    raise SystemExit(2)
# If final manifest revalidation rejected a carried archive, do not report that
# component as carried forward; retain only its original failure reason.
carry_suffix = " (carried forward)"
validated_bad = []
for failure in bad:
    if failure.endswith(carry_suffix):
        component = failure.split(" ", 1)[0]
        if component not in carried_forward:
            failure = failure[:-len(carry_suffix)]
    validated_bad.append(failure)
bad = validated_bad

manifest = {
    "artifact_name": args.artifact_name,
    "runner_id": args.runner_id,
    "run_id": args.run_id,
    "run_number": args.run_number,
    "run_attempt": args.run_attempt,
    "sha": args.sha,
    "ref": args.ref,
    "created_at": datetime.now(timezone.utc).isoformat(),
    "successful_archives": good,
    "failed_archives": bad,
    "carried_forward": carried_forward,
}
manifest_path = root / "snapshot-manifest.json"
atomic_write(manifest_path, json.dumps(manifest, indent=2) + "\n")
atomic_write(root / "snapshot-successful-archives.txt",
             "".join(f"{name}\n" for name in good))
atomic_write(root / "snapshot-failed-archives.txt",
             "".join(f"{name}\n" for name in bad))

checksums = [f"{sha256(manifest_path)}  snapshot-manifest.json"]
for name in good:
    archive = root / f"{name}.tar.gz"
    checksums.append(f"{sha256(archive)}  {archive.name}")
atomic_write(root / "checksums.sha256", "\n".join(checksums) + "\n")

print(f"Snapshot manifest: successful={len(good)} failed={len(bad)} carried_forward={len(carried_forward)}")
print("Only archives in snapshot-successful-archives.txt are eligible for publishing.")
