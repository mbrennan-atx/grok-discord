# grok-discord

Personal Discord gateway for **Grok Build** over **ACP** (Agent Client Protocol).

Replaces ccdb for this machine: one bot, one agent, vault as default cwd,
always-approve tools. Each Discord thread is one Grok session.

## Architecture

```
Discord thread  →  grok-discord  →  grok agent stdio (ACP)  →  ~/.grok
```

- **Answer mode `finalize`** (default): tool/status updates stream live; assistant
  markdown is buffered and posted once per turn (Discord-safe chunking).
- **Sessions**: SQLite maps `thread_id → acp_session_id`; Grok owns history under
  `~/.grok/sessions/`.
- **MCP / skills / auth**: entirely Grok’s (`~/.grok/config.toml`, credentials).
  This process does not reconfigure MCP.

## Cutover from ccdb (same Discord app)

Only **one** process may hold `DISCORD_BOT_TOKEN` at a time.

```bash
# 1. Copy token + channel + allowlist into this repo’s .env (mode 600)
cp /home/mbrennan/claude-code-discord-bridge/.env /tmp/ccdb.env.ref  # read only
# hand-edit grok-discord/.env — do not commit it

# 2. Stop ccdb so the gateway disconnects cleanly
sudo systemctl stop ccdb.service
sudo systemctl disable ccdb.service   # when ready permanently

# 3. Install + start grok-discord
cd /home/mbrennan/workspace/devx/grok-discord
uv sync
sudo cp systemd/grok-discord.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now grok-discord.service
sudo journalctl -u grok-discord.service -f
```

Old ccdb thread session IDs are **not** migrated. Start new threads.

## Dev

```bash
cd /home/mbrennan/workspace/devx/grok-discord
uv sync --group dev
cp .env.example .env   # fill token + allowlist
uv run pytest
uv run grok-discord    # foreground
```

## Slash / text commands (v1)

| Command | Action |
|---------|--------|
| `/stop` | Cancel in-flight turn (`session/cancel`) |
| `/new` | Fresh ACP session in this thread |
| `/status` | Session id, model, cwd, busy |
| `/compact` | Compact conversation (extension or `/compact` prompt) |
| `/help` | Short help |

With `GROK_TEXT_SLASH=1`, the same verbs work as message prefixes.

## Status

Scaffold / MVP in progress. Broker + fake-agent tests land first; full Discord
turn loop next.
