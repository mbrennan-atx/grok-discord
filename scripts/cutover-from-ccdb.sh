#!/usr/bin/env bash
# Migrate the shared Discord bot token from ccdb → grok-discord.
# Run from the grok-discord repo root. Requires sudo for systemd.
set -euo pipefail

# Override with CCDB_ENV=/path/to/ccdb/.env if needed.
CCDB_ENV="${CCDB_ENV:-$HOME/claude-code-discord-bridge/.env}"
GD_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
GD_ENV="${GD_ENV:-$GD_ROOT/.env}"

if [[ ! -f "$CCDB_ENV" ]]; then
  echo "ccdb .env not found: $CCDB_ENV" >&2
  exit 1
fi

if [[ ! -f "$GD_ENV" ]]; then
  echo "Creating $GD_ENV from .env.example + ccdb token/channel"
  cp "$GD_ROOT/.env.example" "$GD_ENV"
  chmod 600 "$GD_ENV"
fi

# Pull token + channels from ccdb without printing secrets
token=$(grep -E '^DISCORD_BOT_TOKEN=' "$CCDB_ENV" | head -1 | cut -d= -f2-)
channel=$(grep -E '^DISCORD_CHANNEL_ID=' "$CCDB_ENV" | head -1 | cut -d= -f2-)
extra_channels=$(grep -E '^CCDB_CHANNEL_IDS=' "$CCDB_ENV" | head -1 | cut -d= -f2- || true)

if [[ -z "$token" || "$token" == "your-bot-token-here" ]]; then
  echo "No usable DISCORD_BOT_TOKEN in $CCDB_ENV" >&2
  exit 1
fi

# Upsert keys in GD_ENV
upsert() {
  local key="$1" val="$2" file="$3"
  if grep -qE "^${key}=" "$file"; then
    # portable-ish in-place replace
    python3 - "$file" "$key" "$val" <<'PY'
import sys
path, key, val = sys.argv[1], sys.argv[2], sys.argv[3]
lines = open(path).read().splitlines()
out = []
found = False
for line in lines:
    if line.startswith(key + "="):
        out.append(f"{key}={val}")
        found = True
    else:
        out.append(line)
if not found:
    out.append(f"{key}={val}")
open(path, "w").write("\n".join(out) + "\n")
PY
  else
    echo "${key}=${val}" >>"$file"
  fi
}

upsert DISCORD_BOT_TOKEN "$token" "$GD_ENV"
if [[ -n "$channel" && "$channel" != "your-channel-id-here" ]]; then
  upsert DISCORD_CHANNEL_ID "$channel" "$GD_ENV"
fi
if [[ -n "${extra_channels:-}" ]]; then
  upsert DISCORD_CHANNEL_IDS "$extra_channels" "$GD_ENV"
fi
upsert GROK_AUTO_RENAME_THREADS "1" "$GD_ENV"

echo "Wrote token/channels into $GD_ENV (mode $(stat -c %a "$GD_ENV"))"
echo
echo "Still required in $GD_ENV before start:"
echo "  DISCORD_ALLOW_USER_IDS=<your snowflake>   # optional; empty = any user"
echo
echo "Cutover commands:"
echo "  sudo systemctl stop ccdb.service"
echo "  sudo systemctl disable ccdb.service   # when permanent"
echo "  cd $GD_ROOT && uv sync"
echo "  sudo cp systemd/grok-discord.service /etc/systemd/system/"
echo "  sudo systemctl daemon-reload"
echo "  sudo systemctl enable --now grok-discord.service"
echo "  sudo journalctl -u grok-discord.service -f"
