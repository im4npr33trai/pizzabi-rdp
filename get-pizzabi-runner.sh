#!/usr/bin/env bash
#
# Discover and connect to a running Pizzabi remote runner over Tailscale.
#
# Arch: pizzabi-runner-<run-id>-<attempt> + tag:github-actions
# GHCR: pizzabi-ghcr-remote-<run-id>-<attempt>
#
set -Eeuo pipefail

PROFILE="arch"
ACTION="show"
SSH_USER="remote"
SSH_PORT="2222"
SSH_KEY="$HOME/.ssh/pizzabi_rdp"

usage() {
  cat <<'USAGE'
Usage: ./get-pizzabi-runner.sh [--arch|--ghcr] [--ip|--connect] [options]

Runner profiles:
  --arch       Find the existing Arch remote runner (default).
  --ghcr       Find the GHCR-backed Ubuntu runner using the
               pizzabi-ghcr-remote- hostname prefix.

Actions:
  --ip         Print only the selected runner IPv4 address.
  --connect    SSH into the selected runner.
  (default)    Show the selected runner and SSH command.

Options:
  --key PATH   SSH private key (default: ~/.ssh/pizzabi_rdp)
  --port PORT  SSH port (default: 2222)
  --user USER  SSH user (default: remote)
  -h, --help   Show this help.

Requirements: tailscale, jq, nc
USAGE
}

while (($#)); do
  case "$1" in
    --arch) PROFILE="arch" ;;
    --ghcr) PROFILE="ghcr" ;;
    --ip) ACTION="ip" ;;
    --connect) ACTION="connect" ;;
    --key)
      (($# >= 2)) || { echo "Missing value for --key" >&2; exit 2; }
      SSH_KEY="$2"; shift
      ;;
    --port)
      (($# >= 2)) || { echo "Missing value for --port" >&2; exit 2; }
      SSH_PORT="$2"; shift
      ;;
    --user)
      (($# >= 2)) || { echo "Missing value for --user" >&2; exit 2; }
      SSH_USER="$2"; shift
      ;;
    -h|--help) usage; exit 0 ;;
    *) echo "Unknown argument: $1" >&2; usage >&2; exit 2 ;;
  esac
  shift
done

for command_name in tailscale jq nc; do
  command -v "$command_name" >/dev/null 2>&1 || {
    echo "Required command not found: $command_name" >&2
    exit 1
  }
done

[[ "$SSH_PORT" =~ ^[0-9]{1,5}$ ]] && (( SSH_PORT >= 1 && SSH_PORT <= 65535 )) || {
  echo "Invalid SSH port: $SSH_PORT" >&2
  exit 2
}

if [[ "$PROFILE" == "ghcr" ]]; then
  HOST_PREFIX="pizzabi-ghcr-remote-"
else
  HOST_PREFIX=""
fi

echo "Reading Tailscale peer status..." >&2
STATUS_JSON="$(tailscale status --json)"

mapfile -t ONLINE_CANDIDATES < <(
  jq -r --arg profile "$PROFILE" --arg prefix "$HOST_PREFIX" '
    (.Peer // {})
    | to_entries[]
    | .value as $peer
    | select($peer.Online == true)
    | (($peer.HostName // ($peer.DNSName // "" | split(".")[0])) | ascii_downcase) as $hostname
    | if $profile == "arch" then
        select(($peer.Tags // []) | index("tag:github-actions") != null)
      else
        select($hostname | startswith($prefix))
      end
    | [
        $hostname,
        (($peer.TailscaleIPs // []) | map(select(test("^100\\."))) | .[0] // "")
      ]
    | @tsv
  ' <<< "$STATUS_JSON"
)

if (( ${#ONLINE_CANDIDATES[@]} == 0 )); then
  if [[ "$PROFILE" == "arch" ]]; then
    echo "No online Arch Pizzabi runner with tag:github-actions was found." >&2
  else
    echo "No online GHCR Pizzabi runner found (hostname prefix: $HOST_PREFIX)." >&2
  fi
  exit 1
fi

declare -a REACHABLE=()
for candidate in "${ONLINE_CANDIDATES[@]}"; do
  IFS=$'\t' read -r hostname ip <<< "$candidate"
  [[ -n "$ip" ]] || continue
  if nc -z -w 3 "$ip" "$SSH_PORT" >/dev/null 2>&1; then
    REACHABLE+=("$hostname"$'\t'"$ip")
  fi
done

if (( ${#REACHABLE[@]} == 0 )); then
  echo "Found ${#ONLINE_CANDIDATES[@]} online runner(s), but none accepted TCP connections on port $SSH_PORT." >&2
  printf '  %s\n' "${ONLINE_CANDIDATES[@]}" >&2
  exit 1
fi

if (( ${#REACHABLE[@]} > 1 )); then
  echo "Multiple active $PROFILE runners have SSH reachable; refusing to guess:" >&2
  printf '  %s\n' "${REACHABLE[@]}" >&2
  exit 1
fi

IFS=$'\t' read -r RUNNER_HOST RUNNER_IP <<< "${REACHABLE[0]}"

if [[ "$ACTION" == "ip" ]]; then
  printf '%s\n' "$RUNNER_IP"
  exit 0
fi

if [[ "$ACTION" == "connect" ]]; then
  [[ -r "$SSH_KEY" ]] || {
    echo "SSH private key is not readable: $SSH_KEY" >&2
    exit 1
  }
  echo "Connecting to $PROFILE runner $RUNNER_HOST ($RUNNER_IP:$SSH_PORT)..." >&2
  exec ssh -p "$SSH_PORT" -i "$SSH_KEY" -o IdentitiesOnly=yes "$SSH_USER@$RUNNER_IP"
fi

printf 'Runner profile: %s\n' "$PROFILE"
printf 'Runner host:    %s\n' "$RUNNER_HOST"
printf 'Tailscale IP:   %s\n' "$RUNNER_IP"
printf 'SSH endpoint:   %s@%s:%s\n' "$SSH_USER" "$RUNNER_IP" "$SSH_PORT"
printf 'Connect:        ssh -p %s -i %s -o IdentitiesOnly=yes %s@%s\n' \
  "$SSH_PORT" "$SSH_KEY" "$SSH_USER" "$RUNNER_IP"
