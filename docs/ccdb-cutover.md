# Operator note: cutover from ccdb

Internal / legacy. Most users can ignore this file.

Only **one** process may hold `DISCORD_BOT_TOKEN` at a time.

```bash
# 1. Copy token + channels + allowlist into this repo’s .env (mode 600)
CCDB_ENV=/path/to/claude-code-discord-bridge/.env ./scripts/cutover-from-ccdb.sh
# hand-edit .env — do not commit it

# 2. Stop ccdb so the gateway disconnects cleanly
sudo systemctl stop ccdb.service
sudo systemctl disable ccdb.service   # when ready permanently

# 3. Install + start grok-discord
./scripts/install-systemd.sh --enable
sudo journalctl -u grok-discord.service -f
```

Old ccdb thread session IDs are **not** migrated. Start new threads.
