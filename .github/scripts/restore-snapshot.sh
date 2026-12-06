#!/usr/bin/env bash
# Restore validated snapshot components independently. Missing/invalid components
# never erase existing state; replacement keeps a rollback copy until install succeeds.
set -Eeuo pipefail

RESTORE_DIR="$1"
TARGET_ROOT="$2"
EXPECTED_RUN_ID="${3:-}"
EXPECTED_ARTIFACT_NAME="${4:-}"
SUMMARY_FILE="${5:-}"
[ -d "$RESTORE_DIR" ] || { echo "::error::Snapshot directory is missing."; exit 1; }
mkdir -p "$TARGET_ROOT"

CANDIDATES=()
HAVE_MANIFEST=false
if [ -s "$RESTORE_DIR/snapshot-manifest.json" ]; then
  HAVE_MANIFEST=true
  [ -s "$RESTORE_DIR/checksums.sha256" ] || { echo "::error::Manifest snapshot is missing checksums.sha256."; exit 1; }
  mapfile -t CANDIDATES < <(python3 - "$RESTORE_DIR/snapshot-manifest.json" "$EXPECTED_RUN_ID" "$EXPECTED_ARTIFACT_NAME" <<'PY'
import json, re, sys
path, expected_run, expected_artifact = sys.argv[1:4]
with open(path, encoding="utf-8") as f:
    manifest = json.load(f)
if expected_run and str(manifest.get("run_id", "")) != expected_run:
    raise SystemExit("Snapshot manifest run ID does not match selected run")
if expected_artifact and str(manifest.get("artifact_name", "")) != expected_artifact:
    raise SystemExit("Snapshot manifest artifact name does not match selected artifact")
names = manifest.get("successful_archives")
if not isinstance(names, list):
    raise SystemExit("Snapshot manifest has no successful_archives list")
seen = set()
for name in names:
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9._-]+", name):
        raise SystemExit(f"Invalid archive name in manifest: {name!r}")
    if name in seen:
        raise SystemExit(f"Duplicate archive name in manifest: {name}")
    seen.add(name)
    print(name)
print(f"Snapshot manifest verified; successful components={len(names)}.", file=sys.stderr)
PY
)
else
  echo "Legacy snapshot (no manifest): considering archives present."
  shopt -s nullglob
  for archive in "$RESTORE_DIR"/*.tar.gz; do
    CANDIDATES+=("$(basename "$archive" .tar.gz)")
  done
  shopt -u nullglob
fi

verify_checksum() {
  python3 - "$RESTORE_DIR/checksums.sha256" "$2" "$3" <<'PY'
import hashlib, re, sys
checksums, path, checksum_name = sys.argv[1:4]
expected = None
with open(checksums, encoding="utf-8") as f:
    for line in f:
        match = re.fullmatch(r"([0-9a-fA-F]{64})  ([^\r\n]+)\n?", line)
        if match and match.group(2) == checksum_name:
            if expected is not None:
                raise SystemExit("Duplicate checksum entry")
            expected = match.group(1).lower()
if expected is None:
    raise SystemExit("Checksum entry missing")
digest = hashlib.sha256()
with open(path, "rb") as f:
    for chunk in iter(lambda: f.read(1024 * 1024), b""):
        digest.update(chunk)
if digest.hexdigest() != expected:
    raise SystemExit("Checksum mismatch")
PY
}

if [ "$HAVE_MANIFEST" = true ] && ! verify_checksum "manifest" "$RESTORE_DIR/snapshot-manifest.json" "snapshot-manifest.json"; then
  echo "::error::Snapshot manifest checksum is missing or invalid."
  exit 1
fi

safe_extract() {
  python3 - "$1" "$2" <<'PY'
import posixpath, sys, tarfile
from pathlib import PurePosixPath
archive, destination = sys.argv[1:3]
seen = set()
try:
    with tarfile.open(archive, "r:gz") as tf:
        members = tf.getmembers()
        for member in members:
            name = member.name
            if name.startswith("/") or PurePosixPath(name).is_absolute():
                raise ValueError(f"absolute member path: {name}")
            normalized = posixpath.normpath(name)
            if normalized == ".." or normalized.startswith("../"):
                raise ValueError(f"path traversal member: {name}")
            if normalized in seen:
                raise ValueError(f"duplicate member path: {name}")
            seen.add(normalized)
            if not (member.isfile() or member.isdir() or member.issym() or member.islnk()):
                raise ValueError(f"unsupported special member: {name}")
            if member.issym():
                target = member.linkname
                resolved = posixpath.normpath(posixpath.join(posixpath.dirname(normalized), target))
                if target.startswith("/") or resolved == ".." or resolved.startswith("../"):
                    raise ValueError(f"unsafe symlink: {name} -> {target}")
            if member.islnk():
                target = posixpath.normpath(member.linkname)
                if member.linkname.startswith("/") or target == ".." or target.startswith("../"):
                    raise ValueError(f"unsafe hardlink: {name} -> {member.linkname}")
        tf.extractall(destination, members=members, filter="data")
except Exception as error:
    print(f"Unsafe or unreadable archive: {type(error).__name__}: {error}", file=sys.stderr)
    raise SystemExit(1)
PY
}

RESTORED=0
SKIPPED=0
for name in "${CANDIDATES[@]}"; do
  case "$name" in
    workspace) target_name=remote-workspace ;;
    projects) target_name=remote-projects ;;
    omx-home-data) target_name=remote-omx-home-data ;;
    omx-runs-data) target_name=remote-omx-runs-data ;;
    opencode-data) target_name=remote-opencode-data ;;
    opencode-config) target_name=remote-opencode-config ;;
    claude-data) target_name=remote-claude-data ;;
    claude-json) target_name=remote-claude-json ;;
    codex-data) target_name=remote-codex-data ;;
    shell-state) target_name=remote-shell-state ;;
    herdr-config) target_name=remote-herdr-config ;;
    herdr-worktrees) target_name=remote-herdr-worktrees ;;
    cargo-home) target_name=remote-cargo-home ;;
    hermes-data) target_name=remote-hermes-data ;;
    *) echo "::warning::SKIP unknown component: $name"; SKIPPED=$((SKIPPED+1)); continue ;;
  esac

  archive="$RESTORE_DIR/$name.tar.gz"
  if [ ! -s "$archive" ]; then
    echo "::warning::SKIP $name: archive missing; existing state kept."
    SKIPPED=$((SKIPPED+1)); continue
  fi
  if [ "$HAVE_MANIFEST" = true ] && ! verify_checksum "$name" "$archive" "$name.tar.gz"; then
    echo "::warning::SKIP $name: checksum missing or invalid; existing state kept."
    SKIPPED=$((SKIPPED+1)); continue
  fi

  stage="$(mktemp -d "$TARGET_ROOT/.restore-$name.XXXXXX")"
  payload="$stage/payload"
  backup="$TARGET_ROOT/.backup-$name-$$"
  mkdir -p "$payload"
  if ! safe_extract "$archive" "$payload"; then
    rm -rf "$stage"
    echo "::warning::SKIP $name: unsafe/corrupt archive; existing state kept."
    SKIPPED=$((SKIPPED+1)); continue
  fi

  target="$TARGET_ROOT/$target_name"
  had_old=false
  if [ -e "$target" ] || [ -L "$target" ]; then
    rm -rf "$backup"
    if ! mv "$target" "$backup"; then
      rm -rf "$stage"
      echo "::warning::SKIP $name: could not preserve existing target."
      SKIPPED=$((SKIPPED+1)); continue
    fi
    had_old=true
  fi

  if mv "$payload" "$target"; then
    if [ "$had_old" = true ]; then
      rm -rf "$backup" || echo "::warning::Could not remove old backup for $name."
    fi
    rm -rf "$stage"
    RESTORED=$((RESTORED+1))
    echo "Restored $name."
  else
    if [ "$had_old" = true ] && [ ! -e "$target" ]; then
      mv "$backup" "$target" || echo "::error::Rollback failed for $name; backup remains at $backup."
    fi
    rm -rf "$stage"
    echo "::warning::SKIP $name: replacement failed; previous state preserved where possible."
    SKIPPED=$((SKIPPED+1))
  fi
done

echo "Restore summary: restored=$RESTORED skipped=$SKIPPED"
if [ -n "$SUMMARY_FILE" ]; then
  printf 'restored=%s\\nskipped=%s\\n' "$RESTORED" "$SKIPPED" > "$SUMMARY_FILE"
fi
if [ "$RESTORED" -eq 0 ]; then
  echo "::error::No archive from the selected snapshot could be restored."
  exit 1
fi
