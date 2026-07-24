#!/usr/bin/env bash
# Render a host-specific systemd unit from the template and optionally install it.
#
# Usage (from repo root or any path; script finds the root):
#   ./scripts/install-systemd.sh              # write unit + uv sync; print next steps
#   ./scripts/install-systemd.sh --enable     # also install + enable + start (system)
#   ./scripts/install-systemd.sh --user --enable
#   ./scripts/install-systemd.sh --dry-run    # print unit to stdout only
#   ./scripts/install-systemd.sh --no-sync
#
# Never overwrites an existing .env. Does not set DISCORD_BOT_TOKEN.
set -euo pipefail

USER_MODE=0
ENABLE=0
DRY_RUN=0
DO_SYNC=1
INSTALL_DIR=""
SERVICE_USER="${SUDO_USER:-${USER:-}}"
if [[ -z "$SERVICE_USER" || "$SERVICE_USER" == "root" ]]; then
  SERVICE_USER="$(id -un)"
fi

usage() {
  sed -n '2,14p' "$0" | sed 's/^# \?//'
  exit "${1:-0}"
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --user) USER_MODE=1; shift ;;
    --enable) ENABLE=1; shift ;;
    --dry-run) DRY_RUN=1; shift ;;
    --no-sync) DO_SYNC=0; shift ;;
    --install-dir) INSTALL_DIR="${2:?}"; shift 2 ;;
    --user-name) SERVICE_USER="${2:?}"; shift 2 ;;
    -h|--help) usage 0 ;;
    *) echo "Unknown option: $1" >&2; usage 1 ;;
  esac
done

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
INSTALL_DIR="${INSTALL_DIR:-$ROOT}"
INSTALL_DIR="$(cd "$INSTALL_DIR" && pwd)"

TEMPLATE="$ROOT/systemd/grok-discord.service.example"
OUT_UNIT="$ROOT/systemd/grok-discord.service"
ENV_EXAMPLE="$ROOT/.env.example"
ENV_FILE="$INSTALL_DIR/.env"

if [[ ! -f "$TEMPLATE" ]]; then
  echo "Missing template: $TEMPLATE" >&2
  exit 1
fi

# Resolve home for the service user (not necessarily the invoker when using sudo)
SERVICE_HOME="$(getent passwd "$SERVICE_USER" | cut -d: -f6 || true)"
if [[ -z "$SERVICE_HOME" ]]; then
  SERVICE_HOME="${HOME:-/home/$SERVICE_USER}"
fi
LOCAL_BIN="${SERVICE_HOME}/.local/bin"

render_unit() {
  local body
  body="$(cat "$TEMPLATE" | sed '/^#/d')"
  body="${body//__USER__/$SERVICE_USER}"
  body="${body//__HOME__/$SERVICE_HOME}"
  body="${body//__INSTALL_DIR__/$INSTALL_DIR}"
  body="${body//__LOCAL_BIN__/$LOCAL_BIN}"
  if [[ "$USER_MODE" -eq 1 ]]; then
    # User units must not set User=; they run as the session user.
    body="$(printf '%s\n' "$body" | sed '/^User=/d')"
    body="${body//WantedBy=multi-user.target/WantedBy=default.target}"
  fi
  printf '%s\n' "$body"
}

if [[ "$DRY_RUN" -eq 1 ]]; then
  render_unit
  exit 0
fi

echo "Install dir:  $INSTALL_DIR"
echo "Service user: $SERVICE_USER"
echo "Mode:         $([[ $USER_MODE -eq 1 ]] && echo user || echo system)"

if [[ "$DO_SYNC" -eq 1 ]]; then
  if ! command -v uv >/dev/null 2>&1; then
    echo "uv not found on PATH. Install: https://docs.astral.sh/uv/" >&2
    exit 1
  fi
  (cd "$INSTALL_DIR" && uv sync)
fi

if [[ ! -x "$INSTALL_DIR/.venv/bin/grok-discord" ]]; then
  echo "Missing $INSTALL_DIR/.venv/bin/grok-discord — run: cd $INSTALL_DIR && uv sync" >&2
  exit 1
fi

if [[ ! -f "$ENV_FILE" ]]; then
  if [[ -f "$ENV_EXAMPLE" ]]; then
    cp "$ENV_EXAMPLE" "$ENV_FILE"
    chmod 600 "$ENV_FILE"
    echo "Created $ENV_FILE from .env.example (mode 600). Edit before starting."
  else
    echo "No .env and no .env.example at $INSTALL_DIR" >&2
    exit 1
  fi
else
  echo "Keeping existing $ENV_FILE"
fi

mkdir -p "$INSTALL_DIR/data" "$INSTALL_DIR/logs"
render_unit >"$OUT_UNIT"
echo "Wrote $OUT_UNIT"

if [[ "$ENABLE" -eq 0 ]]; then
  cat <<EOF

Next steps:
  1. Edit $ENV_FILE  (DISCORD_BOT_TOKEN, DISCORD_CHANNEL_ID, GROK_CWD, …)
  2. Smoke-test:  cd $INSTALL_DIR && uv run grok-discord
  3. Install unit:
$(if [[ "$USER_MODE" -eq 1 ]]; then
  cat <<'EOS'
       mkdir -p ~/.config/systemd/user
       cp systemd/grok-discord.service ~/.config/systemd/user/
       systemctl --user daemon-reload
       systemctl --user enable --now grok-discord.service
       # linger so it survives logout: sudo loginctl enable-linger "$USER"
EOS
else
  cat <<'EOS'
       sudo cp systemd/grok-discord.service /etc/systemd/system/
       sudo systemctl daemon-reload
       sudo systemctl enable --now grok-discord.service
       sudo journalctl -u grok-discord.service -f
EOS
fi)

Or re-run with --enable to install and start now (after .env is filled).
EOF
  exit 0
fi

# --enable path
if [[ ! -s "$ENV_FILE" ]] || ! grep -qE '^DISCORD_BOT_TOKEN=.+' "$ENV_FILE"; then
  echo "Refusing --enable: set DISCORD_BOT_TOKEN in $ENV_FILE first" >&2
  exit 1
fi
if ! grep -qE '^DISCORD_CHANNEL_ID=[0-9]' "$ENV_FILE"; then
  echo "Refusing --enable: set DISCORD_CHANNEL_ID in $ENV_FILE first" >&2
  exit 1
fi

if [[ "$USER_MODE" -eq 1 ]]; then
  mkdir -p "${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
  cp "$OUT_UNIT" "${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user/grok-discord.service"
  systemctl --user daemon-reload
  systemctl --user enable --now grok-discord.service
  echo "Enabled user unit. Logs: journalctl --user -u grok-discord.service -f"
else
  if [[ "$(id -u)" -ne 0 ]]; then
    sudo cp "$OUT_UNIT" /etc/systemd/system/grok-discord.service
    sudo systemctl daemon-reload
    sudo systemctl enable --now grok-discord.service
  else
    cp "$OUT_UNIT" /etc/systemd/system/grok-discord.service
    systemctl daemon-reload
    systemctl enable --now grok-discord.service
  fi
  echo "Enabled system unit. Logs: journalctl -u grok-discord.service -f"
fi
