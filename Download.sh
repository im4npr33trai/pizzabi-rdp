#!/usr/bin/env bash
#
# Download.sh
# Linux setup script for the Ubuntu 24.04 remote container.
#
set -Eeuo pipefail

log() {
  printf '[Download.sh] %s\n' "$*"
}

fail() {
  printf '[Download.sh] ERROR: %s\n' "$*" >&2
  exit 1
}

if [[ ! -r /etc/os-release ]]; then
  fail "Cannot identify the Linux distribution."
fi

. /etc/os-release

if [[ "${ID:-}" != "ubuntu" ]]; then
  fail "This script is designed for Ubuntu; detected: ${PRETTY_NAME:-unknown}."
fi

if [[ "$(id -u)" -eq 0 ]]; then
  apt_install() {
    DEBIAN_FRONTEND=noninteractive apt-get "$@"
  }
elif command -v sudo >/dev/null 2>&1 && sudo -n true 2>/dev/null; then
  apt_install() {
    sudo -n env DEBIAN_FRONTEND=noninteractive apt-get "$@"
  }
else
  fail "This script needs root or passwordless sudo to install packages."
fi

log "Preparing user directories..."
mkdir -p "$HOME/Downloads" "$HOME/Projects" "$HOME/.local/bin"

log "Updating Ubuntu package indexes..."
apt_install update

log "Installing development and terminal utilities..."
apt_install install -y --no-install-recommends \
  zsh \
  fish \
  ripgrep \
  fd-find \
  bat \
  tree \
  fzf \
  neovim \
  p7zip-full \
  btop \
  cmake \
  ninja-build \
  clang \
  lldb

log "Installing PostgreSQL 18 from the official PostgreSQL APT repository..."

# Keep the repository key separate from trusted global apt keys.
apt_install install -y --no-install-recommends ca-certificates curl
PGDG_KEYRING_DIR="/usr/share/postgresql-common/pgdg"
PGDG_KEYRING="$PGDG_KEYRING_DIR/apt.postgresql.org.asc"
PGDG_LIST="/etc/apt/sources.list.d/pgdg.list"
PGDG_KEY_TMP="$(mktemp)"
curl -fsS -o "$PGDG_KEY_TMP" https://www.postgresql.org/media/keys/ACCC4CF8.asc
if [[ "$(id -u)" -eq 0 ]]; then
  install -d -m 0755 "$PGDG_KEYRING_DIR"
  install -m 0644 "$PGDG_KEY_TMP" "$PGDG_KEYRING"
else
  sudo -n install -d -m 0755 "$PGDG_KEYRING_DIR"
  sudo -n install -m 0644 "$PGDG_KEY_TMP" "$PGDG_KEYRING"
fi
rm -f "$PGDG_KEY_TMP"
printf 'deb [signed-by=%s] https://apt.postgresql.org/pub/repos/apt %s-pgdg main\n' \
  "$PGDG_KEYRING" "${VERSION_CODENAME:?Ubuntu VERSION_CODENAME is unavailable}" \
  > /tmp/pgdg.list
if [[ ! -f "$PGDG_LIST" ]] || ! cmp -s /tmp/pgdg.list "$PGDG_LIST"; then
  if [[ "$(id -u)" -eq 0 ]]; then
    install -m 0644 /tmp/pgdg.list "$PGDG_LIST"
  else
    sudo -n install -m 0644 /tmp/pgdg.list "$PGDG_LIST"
  fi
fi
rm -f /tmp/pgdg.list

apt_install update
apt_install install -y --no-install-recommends postgresql-18

# The container may not run systemd. Use the cluster utilities directly and
# avoid restarting an already-running cluster or recreating existing data.
if [[ "$(id -u)" -eq 0 ]]; then
  pg_admin() { "$@"; }
else
  pg_admin() { sudo -n "$@"; }
fi
if ! pg_lsclusters --no-header | awk '$1 == "18" && $2 == "main" { found=1 } END { exit !found }'; then
  log "Creating the PostgreSQL 18 main cluster..."
  pg_admin pg_createcluster 18 main
fi
if ! pg_admin pg_ctlcluster 18 main status >/dev/null 2>&1; then
  log "Starting PostgreSQL 18 main cluster..."
  pg_admin pg_ctlcluster 18 main start
else
  log "PostgreSQL 18 main cluster is already running."
fi

PIZZORA_IT_DB_PASSWORD="${PIZZORA_IT_DB_PASSWORD:-pizzora_it_local_disposable}"
if [[ -z "$PIZZORA_IT_DB_PASSWORD" ]]; then
  fail "PIZZORA_IT_DB_PASSWORD must not be empty."
fi

# Run SQL as the postgres OS account. Create the role/database only when
# absent; do not reset an existing role password or change an existing DB.
if [[ "$(id -u)" -eq 0 ]]; then
  postgres_psql() { runuser -u postgres -- psql "$@"; }
else
  postgres_psql() { sudo -n -u postgres psql "$@"; }
fi

postgres_psql -v ON_ERROR_STOP=1 -v db_password="$PIZZORA_IT_DB_PASSWORD" \
  --dbname=postgres <<'POSTGRES_SETUP'
SELECT format(
  'CREATE ROLE pizzora_it_admin LOGIN PASSWORD %L SUPERUSER',
  :'db_password'
)
WHERE NOT EXISTS (
  SELECT 1 FROM pg_roles WHERE rolname = 'pizzora_it_admin'
)
\gexec

SELECT 'CREATE DATABASE pizzora_admin OWNER pizzora_it_admin'
WHERE NOT EXISTS (
  SELECT 1 FROM pg_database WHERE datname = 'pizzora_admin'
)
\gexec

POSTGRES_SETUP

ROLE_IS_SUPERUSER="$(postgres_psql --no-psqlrc --tuples-only --no-align --dbname=postgres \
  --command="SELECT rolsuper FROM pg_roles WHERE rolname = 'pizzora_it_admin'")"
if [[ "$ROLE_IS_SUPERUSER" != "t" ]]; then
  fail "Existing role pizzora_it_admin is not a superuser; leaving it unchanged."
fi

DATABASE_OWNER="$(postgres_psql --no-psqlrc --tuples-only --no-align --dbname=postgres \
  --command="SELECT pg_get_userbyid(datdba) FROM pg_database WHERE datname = 'pizzora_admin'")"
if [[ "$DATABASE_OWNER" != "pizzora_it_admin" ]]; then
  fail "Existing database pizzora_admin is not owned by pizzora_it_admin; leaving it unchanged."
fi



log "Verifying PostgreSQL 18 over TCP as pizzora_it_admin..."
PGPASSWORD="$PIZZORA_IT_DB_PASSWORD" psql \
  -h 127.0.0.1 -U pizzora_it_admin -d pizzora_admin \
  -v ON_ERROR_STOP=1 -tAc "
    SELECT version();
    SELECT count(*) FROM pg_database WHERE datname LIKE 'pizzora_it_%';
    SELECT datname, pid, state
    FROM pg_stat_activity
    WHERE state <> 'idle' AND pid <> pg_backend_pid();
  "

log "Creating convenient command aliases for Ubuntu package names..."
mkdir -p "$HOME/.local/bin"

if command -v fdfind >/dev/null 2>&1 && [[ ! -e "$HOME/.local/bin/fd" ]]; then
  ln -s "$(command -v fdfind)" "$HOME/.local/bin/fd"
fi

if command -v batcat >/dev/null 2>&1 && [[ ! -e "$HOME/.local/bin/bat" ]]; then
  ln -s "$(command -v batcat)" "$HOME/.local/bin/bat"
fi

if ! grep -Fq 'export PATH="$HOME/.local/bin:$PATH"' "$HOME/.profile" 2>/dev/null; then
  printf '\n# User-installed command-line tools\nexport PATH="$HOME/.local/bin:$PATH"\n' >> "$HOME/.profile"
fi

log "Installed tool versions:"
for tool in git curl wget zsh fish rg fzf nvim cmake clang; do
  if command -v "$tool" >/dev/null 2>&1; then
    printf '  %-8s %s\n' "$tool" "$(command -v "$tool")"
  fi
done

log "Linux setup completed."
log "Directories: $HOME/Downloads and $HOME/Projects"
log "This is a headless SSH container; GUI-only and Windows-only installers are not run."
