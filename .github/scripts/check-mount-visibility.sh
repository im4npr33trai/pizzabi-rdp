#!/usr/bin/env bash
# Prove bidirectional visibility for the host paths mounted into linux-remote.
set -Eeuo pipefail

if [ "$#" -lt 2 ]; then
  echo "Usage: $0 CONTAINER HOST_DIR=CONTAINER_DIR [HOST_DIR=CONTAINER_DIR ...]" >&2
  exit 2
fi
container="$1"
shift
declare -a CLEANUP_HOST=()
declare -a CLEANUP_CONTAINER=()
cleanup_tokens() {
  local path
  for path in "${CLEANUP_CONTAINER[@]}"; do
    docker exec "$container" rm -f "$path" >/dev/null 2>&1 || true
  done
  for path in "${CLEANUP_HOST[@]}"; do
    rm -f "$path" 2>/dev/null || true
  done
}
trap cleanup_tokens EXIT

index=0
for mapping in "$@"; do
  [[ "$mapping" == *=* ]] || {
    echo "::error::Invalid mount mapping; expected HOST_DIR=CONTAINER_DIR."
    exit 2
  }
  host_dir="${mapping%%=*}"
  container_dir="${mapping#*=}"
  if [ ! -d "$host_dir" ] || [ -L "$host_dir" ]; then
    echo "::error::Host persistence directory is missing or unsafe: $host_dir"
    exit 1
  fi
  index=$((index + 1))
  token_name=".pizzabi-mount-check-${GITHUB_RUN_ID:-local}-${GITHUB_RUN_ATTEMPT:-1}-$$-$index"
  host_file="$host_dir/$token_name.host"
  container_file="$container_dir/$token_name.container"
  CLEANUP_HOST+=("$host_file")
  CLEANUP_HOST+=("$host_dir/$token_name.container")
  CLEANUP_CONTAINER+=("$container_file")
  CLEANUP_CONTAINER+=("$container_dir/$token_name.host")

  token_host="$(od -An -N16 -tx1 /dev/urandom | tr -d ' \n')"
  printf '%s' "$token_host" > "$host_file"
  observed="$(docker exec "$container" cat "$host_file" 2>/dev/null || true)"
  # The path must be read through the container mount, not the host pathname.
  observed="$(docker exec "$container" cat "$container_dir/$token_name.host" 2>/dev/null || true)"
  if [ "$observed" != "$token_host" ]; then
    echo "::error::Mount visibility mismatch: host write is not visible inside container at $container_dir."
    exit 1
  fi

  token_container="$(od -An -N16 -tx1 /dev/urandom | tr -d ' \n')"
  docker exec "$container" sh -c 'printf "%s" "$1" > "$2"' sh \
    "$token_container" "$container_file"
  observed="$(cat "$host_dir/$token_name.container" 2>/dev/null || true)"
  if [ "$observed" != "$token_container" ]; then
    echo "::error::Mount visibility mismatch: container write is not visible on host at $host_dir."
    exit 1
  fi
done

echo "Verified bidirectional host/container visibility for $index persistence mounts."
