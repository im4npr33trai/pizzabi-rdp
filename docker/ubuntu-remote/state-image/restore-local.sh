#!/usr/bin/env bash
set -Eeuo pipefail

usage() {
  cat <<'USAGE'
Usage:
  restore-local.sh [snapshot-tag] [output-directory] [age-identity-file]

Environment:
  GHCR_USERNAME   GitHub username used to authenticate to GHCR.
  GHCR_TOKEN      Token with read:packages access to the private state package.

Defaults:
  snapshot-tag       latest
  output-directory   ./pizzabi-state-restore
  age-identity-file  ~/.config/age/pizzabi-state-identity.txt

The script downloads the encrypted OCI image, verifies every ciphertext hash,
decrypts into a new local directory, and verifies the original snapshot
checksums. It does not extract archives into your home directory.
USAGE
}

if [[ "${1:-}" == "-h" || "${1:-}" == "--help" ]]; then
  usage
  exit 0
fi

TAG="${1:-latest}"
OUTPUT_DIR="${2:-./pizzabi-state-restore}"
IDENTITY_FILE="${3:-$HOME/.config/age/pizzabi-state-identity.txt}"
IMAGE="ghcr.io/imanpr33trai/pizzabi-rdp-state"

if [[ ! "$TAG" =~ ^[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}$ ]]; then
  echo "Invalid OCI image tag: $TAG" >&2
  exit 2
fi

: "${GHCR_USERNAME:?Set GHCR_USERNAME to your GitHub username.}"
: "${GHCR_TOKEN:?Set GHCR_TOKEN to a token with read:packages access.}"

for command_name in docker age python3; do
  if ! command -v "$command_name" >/dev/null 2>&1; then
    echo "Required command is missing: $command_name" >&2
    exit 1
  fi
done

if [ ! -r "$IDENTITY_FILE" ]; then
  echo "Age identity file is missing or unreadable: $IDENTITY_FILE" >&2
  exit 1
fi

if [ -e "$OUTPUT_DIR" ] || [ -L "$OUTPUT_DIR" ]; then
  echo "Refusing to overwrite an existing output path: $OUTPUT_DIR" >&2
  echo "Choose a new, unused output directory." >&2
  exit 1
fi

umask 077


SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"
VALIDATOR="$SCRIPT_DIR/state_bundle.py"
if [ ! -f "$VALIDATOR" ]; then
  echo "State validator is missing next to this script: $VALIDATOR" >&2
  exit 1
fi

TMP_DIR="$(mktemp -d)"
CONTAINER_ID=""
OUTPUT_DIR_CREATED=false
SUCCESS=false
export DOCKER_CONFIG="$TMP_DIR/docker-config"

cleanup() {
  if [ -n "$CONTAINER_ID" ]; then
    docker rm "$CONTAINER_ID" >/dev/null 2>&1 || true
  fi
  docker logout ghcr.io >/dev/null 2>&1 || true
  if [ "$OUTPUT_DIR_CREATED" = true ] && [ "$SUCCESS" != true ]; then
    rm -rf -- "$OUTPUT_DIR"
  fi
  rm -rf -- "$TMP_DIR"
}
trap cleanup EXIT INT TERM

mkdir -p "$DOCKER_CONFIG"
mkdir -p -- "$OUTPUT_DIR"
OUTPUT_DIR_CREATED=true
chmod 700 "$OUTPUT_DIR"
OUTPUT_DIR="$(cd "$OUTPUT_DIR" && pwd -P)"
STATE_DIR="$TMP_DIR/state"
mkdir -p "$STATE_DIR"

echo "Authenticating to GHCR..."
printf '%s' "$GHCR_TOKEN" |
  docker login ghcr.io --username "$GHCR_USERNAME" --password-stdin >/dev/null

echo "Pulling $IMAGE:$TAG ..."
docker pull "$IMAGE:$TAG"

CONTAINER_ID="$(docker create "$IMAGE:$TAG")"
docker cp "$CONTAINER_ID:/state/." "$STATE_DIR/"
docker rm "$CONTAINER_ID" >/dev/null
CONTAINER_ID=""

RUNNER_ID="$(python3 - "$STATE_DIR/manifest.json" <<'PY'
import json
import sys
with open(sys.argv[1], encoding="utf-8") as handle:
    manifest = json.load(handle)
print(manifest["runner_id"])
PY
)"

python3 "$VALIDATOR" verify-encrypted \
  --directory "$STATE_DIR" \
  --runner-id "$RUNNER_ID"

readarray -t METADATA < <(python3 - "$STATE_DIR/manifest.json" <<'PY'
import json
import re
import sys

with open(sys.argv[1], encoding="utf-8") as handle:
    manifest = json.load(handle)

run_id = str(manifest["source_run_id"])
artifact_name = str(manifest["source_artifact_name"])
if not re.fullmatch(r"[0-9]+", run_id):
    raise SystemExit("Invalid source run ID in state manifest")
if not re.fullmatch(r"linux-remote-workspace-[A-Za-z0-9._-]+-[0-9]+-[0-9]+", artifact_name):
    raise SystemExit("Invalid source artifact name in state manifest")

print(run_id)
print(artifact_name)
PY
)
SOURCE_RUN_ID="${METADATA[0]}"
SOURCE_ARTIFACT_NAME="${METADATA[1]}"

python3 - "$STATE_DIR/manifest.json" > "$TMP_DIR/files.tsv" <<'PY'
import json
import sys
with open(sys.argv[1], encoding="utf-8") as handle:
    manifest = json.load(handle)
for entry in manifest["files"]:
    print(entry["source_name"] + "\t" + entry["encrypted_name"])
PY

echo "Decrypting state archives into: $OUTPUT_DIR"
while IFS=$'\t' read -r source_name encrypted_name; do
  [ -n "$source_name" ] || continue
  age --decrypt \
    --identity "$IDENTITY_FILE" \
    --output "$OUTPUT_DIR/$source_name" \
    "$STATE_DIR/payload/$encrypted_name"
done < "$TMP_DIR/files.tsv"

python3 "$VALIDATOR" verify-source \
  --directory "$OUTPUT_DIR" \
  --runner-id "$RUNNER_ID" \
  --run-id "$SOURCE_RUN_ID" \
  --artifact-name "$SOURCE_ARTIFACT_NAME"

cat <<SUMMARY

Verified Pizzabi runner state has been recovered locally.

  Runner:       $RUNNER_ID
  Source run:   $SOURCE_RUN_ID
  Artifact:     $SOURCE_ARTIFACT_NAME
  Output:       $OUTPUT_DIR

The files are compressed tar archives, not yet extracted into your home
directory. Inspect the archives and manifest before restoring them to any
live environment. Keep this directory private: it contains agent credentials,
workspace files, histories, and configuration.
SUMMARY

SUCCESS=true
