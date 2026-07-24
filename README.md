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
  This process does not re-host MCP. Normal Discord chat turns already use MCP
  tools through the ACP agent (`always-approve`). `/mcps` runs
  `grok mcp doctor` for a health inventory (Discord has no TUI modal).

## Cutover from ccdb (same Discord app)

Only **one** process may hold `DISCORD_BOT_TOKEN` at a time.

```bash
# 1. Copy token + channels + allowlist into this repo’s .env (mode 600)
./scripts/cutover-from-ccdb.sh
# hand-edit grok-discord/.env — do not commit it
# Home channels: DISCORD_CHANNEL_ID (+ optional DISCORD_CHANNEL_IDS for more forums/text)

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

## Home channels

`DISCORD_CHANNEL_ID` is required (one snowflake or CSV). Optional
`DISCORD_CHANNEL_IDS` adds more parents (text **or** forum). The bot answers
threads whose **parent** is in that set — same multi-channel model as ccdb.

Example (personal server: `#general` + forum `main`):

```bash
DISCORD_CHANNEL_ID=1523719831441117299
DISCORD_CHANNEL_IDS=1523746469381800207
```

## Thread auto-rename

New text-channel threads are created as **`New chat`** (not the raw first
message). Until a real topic title is stored, each turn injects an instruction
telling Grok to emit:

```text
DISCORD_THREAD_RENAME: <short logical title>
```

The gateway renames the Discord thread, strips that line from the visible
answer, and only then marks the thread as renamed. If the model omits the
directive for a few turns, a short fallback is derived from the user message.
`/new` clears the stored title so rename runs again. Disable with
`GROK_AUTO_RENAME_THREADS=0`.

## Channel awareness (Discord vs CLI)

So Grok can tell Discord turns from a normal CLI/TUI chat, the gateway injects
two layers (default on, `GROK_INJECT_CHANNEL_CONTEXT=1`):

1. **Session rules** — ACP `session/new` `_meta.rules` (same as `grok --rules`):
   durable note that this session is Discord-mediated.
2. **Per-turn header** — every user message is prefixed with:

```text
<channel_context>
channel: discord
gateway: grok-discord
thread_id: …
thread_name: "…"
author: Name (id)
parent_channel_id: …
</channel_context>

{user message}
```

Existing threads only get the per-turn header until `/new` (rules attach on
`session/new`). CLI chats never see these.

## Slash / text commands

### Gateway (handled in-process)

| Command | Action |
|---------|--------|
| `/stop` | Cancel in-flight turn (`session/cancel`) |
| `/new` | Fresh ACP session in this thread (re-enables rename prompt) |
| `/status` | Gateway session map: session id, model, cwd, busy, agent process |
| `/restart` | Clean gateway restart: writes `data/pending_restart.json` (thread + session), stops ACP, exits; systemd `Restart=always` brings it back; on ready, re-warms that thread's session and posts a bump in the thread |
| `/mcps [server]` | MCP health via `grok mcp doctor --json` (optional single server). Chat already invokes MCP tools — this is inventory only |
| `/help` | Short help |

### Grok passthrough (bare `/…` prompt, no channel_context wrapper)

| Command | Action |
|---------|--------|
| `/session-info` | Grok session details (text alias: `/info`) |
| `/context` | Context window breakdown |
| `/compact [note]` | Compress history |
| `/model [id]` | **List** all CLI models (`grok models`) when omitted; **switch** when `id` given (Discord autocomplete, same catalog as CLI) |
| `/effort [level]` | Show or set reasoning effort |
| `/doctor` | Grok diagnostic report |

With `GROK_TEXT_SLASH=1`, the same verbs work as message prefixes.

Set `DISCORD_GUILD_ID` to register slash commands **guild-only** (instant in that
server). Startup clears any global command list so the same names are not
registered twice (Discord shows duplicates when both scopes are populated).

## Status

Live on this host as **`grok-discord.service`** (enabled, multi-user.target)
since 2026-07-23. Replaced ccdb; that install was removed.

```bash
sudo systemctl status grok-discord.service
sudo journalctl -u grok-discord.service -f
```

### Restart (same path as Discord `/restart`)

**Do not** use bare `sudo systemctl restart` from agents — it blocks the tool
session, races the Discord turn, and skips the pending-restart bump.

Use the script (writes `data/pending_restart.json`, SIGTERM, waits for new PID):

```bash
# From this machine / agents working on the wrapper:
./scripts/restart-gateway.sh \
  --thread-id <discord_thread_id> \
  --reason deploy

# Optional: DISCORD_THREAD_ID / DISCORD_GUILD_ID env instead of flags
# Dry-run marker only:
./scripts/restart-gateway.sh --thread-id … --dry-run
```

Parity with `/restart`:

1. Persist pending marker (thread + mapped session id from SQLite)
2. SIGTERM the unit → main closes Discord + stops ACP broker
3. systemd `Restart=always` starts a new process
4. `on_ready` consumes the marker, re-warms the session, posts a bump in-thread
