# grok-discord

Personal Discord gateway for **[Grok Build](https://grok.x.ai/)** over **ACP** (Agent Client Protocol).

One Discord bot process, one Grok agent backend, always-approve tools for unattended use. **Each Discord thread is one Grok session.**

```
Discord thread  →  grok-discord  →  grok agent stdio (ACP)  →  ~/.grok
```

- **Answer mode `finalize`** (default): tool/status updates stream live (icon line + blockquoted intermediate narrations); final assistant markdown is posted once per turn with intermediate lines quoted under `-# intermediate` (Discord-safe chunking). Unfenced GFM pipe tables are rewritten to labeled bullets (Discord does not render tables; fencing them as monospace is avoided). Long answers may insert a `DISCORD_CHUNK` line to force a message boundary; the gateway also splits at headings, closed fences, and paragraphs.
- **Sessions**: SQLite maps `thread_id → acp_session_id`; Grok owns history under `~/.grok/sessions/`. Long turns retain a two-hour hard ceiling and use a 15-minute no-agent-event idle timeout by default (`GROK_DISCORD_PROMPT_IDLE_TIMEOUT_SEC`). Discord status heartbeats continue every 15 seconds during quiet CI/build waits.
- **MCP / skills / auth**: entirely Grok’s (`~/.grok/config.toml`, credentials). This process does not re-host MCP. Chat turns already use MCP tools through the ACP agent. `/mcps` runs `grok mcp doctor` for a health inventory.

## Prerequisites

| Need | Notes |
|------|--------|
| Linux (systemd optional) | Install script targets systemd; foreground mode works without it |
| Python **3.12+** | |
| [uv](https://docs.astral.sh/uv/) | dependency + venv management |
| [Grok Build CLI](https://grok.x.ai/) (`grok`) | on `PATH` or set `GROK_COMMAND` |
| Discord application + bot | Message Content intent; bot invited to your server |

## Quick start

```bash
git clone https://github.com/mbrennan-atx/grok-discord.git
cd grok-discord

uv sync --group dev
cp .env.example .env
chmod 600 .env
# edit .env — at minimum:
#   DISCORD_BOT_TOKEN=
#   DISCORD_CHANNEL_ID=          # parent text or forum channel snowflake
#   GROK_CWD=                    # default agent working directory
#   DISCORD_ALLOW_USER_IDS=      # strongly recommended if the channel is not private

uv run pytest
uv run grok-discord              # foreground smoke test
```

### Discord bot setup (summary)

1. Create an application at the [Discord Developer Portal](https://discord.com/developers/applications).
2. Bot → reset token → paste into `DISCORD_BOT_TOKEN`.
3. Enable **Message Content Intent** (and whatever else you need).
4. OAuth2 URL generator: `bot` + `applications.commands`; permissions for reading/sending messages and managing threads (rename needs manage-threads or equivalent).
5. Invite the bot to your server. Copy the **channel ID** of the text channel or forum you want as “home” into `DISCORD_CHANNEL_ID`.
6. Optional but recommended: set `DISCORD_GUILD_ID` for instant guild slash-command sync; set `DISCORD_ALLOW_USER_IDS` to your user snowflake(s).

## Environment

Canonical list: **[`.env.example`](.env.example)**. Copy to `.env` (gitignored, mode `600`).

| Variable | Required | Purpose |
|----------|----------|---------|
| `DISCORD_BOT_TOKEN` | yes | Bot token |
| `DISCORD_CHANNEL_ID` | yes | Home parent channel(s), snowflake or CSV |
| `DISCORD_CHANNEL_IDS` | no | Extra home channels (merged) |
| `DISCORD_GUILD_ID` | no | Guild-scoped slash commands |
| `DISCORD_ALLOW_USER_IDS` | no* | User allowlist; empty = anyone in a home channel |
| `GROK_COMMAND` | no | Default `grok` |
| `GROK_CWD` | no | Default agent cwd (default: process cwd) |
| `GROK_ALWAYS_APPROVE` | no | Default on — tools run without prompts |
| `GROK_ANSWER_MODE` | no | `finalize` (default) or `live` |
| `GROK_AUTO_RENAME_THREADS` | no | Default on — renames text threads *and* forum posts |
| `GROK_AUTO_TAG_THREADS` | no | Default on — applies one forum tag from available_tags |
| `GROK_INJECT_CHANNEL_CONTEXT` | no | Default on |
| `GROK_DISCORD_ATTACHMENTS_DIR` | no | Default: sibling `attachments/` next to `GROK_DISCORD_DB` (e.g. `./data/attachments`) |
| `GROK_DISCORD_ATTACHMENT_MAX_MB` | no | Per-attachment size cap in MB; default `10`. Larger files are skipped, not downloaded |

\*Empty allowlist is fine only on a **private** personal server. On a shared channel, lock it down.

### Security notes

- **`GROK_ALWAYS_APPROVE=1`** means the agent can run shell/MCP tools from Discord with no interactive approval. Treat the home channel like a root shell.
- Prefer a private server or channel + `DISCORD_ALLOW_USER_IDS`.
- Never commit `.env`. Rotate the bot token if it leaks.
- Only one process may use a given bot token at a time.

## Attachments

Files uploaded in a home-channel thread are downloaded and made available to
the agent — not just mentioned by name.

- Saved under `{GROK_DISCORD_ATTACHMENTS_DIR}/{thread_id}/{message_id}/{safe_filename}`
  (default `./data/attachments/...`, gitignored — never committed).
- Filenames are sanitized (path components stripped, unsafe characters
  replaced) before writing to disk.
- The agent prompt gets a note with the real, absolute path(s) instead of the
  old `[Attachments not yet forwarded: ...]` stub, e.g.:

  ```text
  [Discord attachments saved]
  - activity.csv → /home/you/grok-discord/data/attachments/123/456/activity.csv (12.3 KB, text/csv)
  ```

- Attachments over `GROK_DISCORD_ATTACHMENT_MAX_MB` (default 10 MB) are
  skipped (not downloaded) and reported as skipped in the same note.
- Known executable/script extensions (`.exe`, `.sh`, `.ps1`, `.jar`, …) are
  still saved but flagged `[warning: executable/script file — treat as
  untrusted]` in the note.
- Nothing is auto-deleted today; clean up `data/attachments/` periodically if
  disk usage matters for your deployment.

## Systemd install

Template: [`systemd/grok-discord.service.example`](systemd/grok-discord.service.example)  
Generator: [`scripts/install-systemd.sh`](scripts/install-systemd.sh)

```bash
# Render host-specific unit (does not overwrite an existing .env)
./scripts/install-systemd.sh

# After .env is filled and foreground smoke test works:
./scripts/install-systemd.sh --enable          # system unit (uses sudo)
./scripts/install-systemd.sh --user --enable   # user unit (~/.config/systemd/user)

# Preview only:
./scripts/install-systemd.sh --dry-run
```

The script:

1. Runs `uv sync` (skip with `--no-sync`)
2. Creates `.env` from `.env.example` only if missing
3. Writes `systemd/grok-discord.service` (gitignored; rendered from the template)
4. With `--enable`, installs the unit and starts it (refuses if token/channel missing)

Manual path:

```bash
./scripts/install-systemd.sh --no-sync   # or substitute placeholders by hand
sudo cp systemd/grok-discord.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now grok-discord.service
sudo journalctl -u grok-discord.service -f
```

### Restart (prefer this over bare `systemctl restart`)

Bare `systemctl restart` can block agent tool runs, race an in-flight Discord turn, and skip the pending-restart bump.

```bash
./scripts/restart-gateway.sh \
  --thread-id <discord_thread_id> \
  --reason deploy
```

Same behavior as Discord `/restart`: write `data/pending_restart.json` → SIGTERM → systemd `Restart=always` → re-warm and bump in-thread.

## Home channels

`DISCORD_CHANNEL_ID` is required (one snowflake or CSV). Optional `DISCORD_CHANNEL_IDS` adds more parents (text **or** forum). The bot answers threads whose **parent** is in that set.

```bash
DISCORD_CHANNEL_ID=123456789012345678
# DISCORD_CHANNEL_IDS=987654321098765432
```

## Thread auto-rename + forum tags

**Text channels:** new threads are created as **`New chat`**.

**Forum channels:** Discord requires a post title when you create the post — treat whatever you type as a stub. The gateway renames it to a real topic summary on the first turn(s).

Until a real topic is stored, each turn injects an instruction telling Grok to emit:

```text
DISCORD_THREAD_RENAME: <short logical title>
```

On **forum** parents, it also asks for a category tag (must match an `available_tags` name on the channel):

```text
DISCORD_THREAD_TAG: <tag name>
```

The gateway renames/tags the thread, strips those lines from the visible answer, and records both in SQLite so it stops re-prompting. If the model omits a tag, a keyword heuristic picks one (default **Quick ask**). After three misses, fallbacks force a title + tag so the loop ends.

Asking in chat to change the model (this thread, this channel, or the harness/system default) is the same control-line pattern. The agent emits:

```text
DISCORD_MODEL_SET: <id> [effort] [thread|channel|harness]
```

The gateway applies `session/set_model` after that turn, persists the scoped default, and strips the line. Scope defaults to `thread`; `system` maps to `harness`. Short names (`sonnet`, `opus`, `grok`) resolve against `grok models` when unique.

Long answers may also emit a standalone `DISCORD_CHUNK` line between Discord messages. Markers inside a fenced code block are ignored. A fence that fits in one message is never split; only a fence larger than ~1950 chars is close/reopened, and each piece is a complete fence (no empty ` ```lang ` / stray closer). Leftover prose is split on heading / paragraph / list boundaries. The marker is never shown to the user.

`/new` clears stored title + tag (rename/tag re-prompt on the next message). Disable with `GROK_AUTO_RENAME_THREADS=0` / `GROK_AUTO_TAG_THREADS=0`.

### Suggested `#main` tag catalog

| Tag | Use for |
|-----|---------|
| Status Reports | Weekly status collect/generate/publish |
| Grogu | AI tooling standards, skills, Grogu program |
| Code | MRs, builds, bugs, implementation |
| Harness | Grok/Discord/MCP/cron/agent infra |
| 1:1 | Direct reports, agendas, people |
| Meetings | Zoom transcripts, meeting writeups |
| Vault | Obsidian notes, session logs, PARA |
| Quick ask | One-off questions that don't fit above |

## Channel awareness (Discord vs CLI)

Default on (`GROK_INJECT_CHANNEL_CONTEXT=1`):

1. **Session rules** on ACP `session/new` (same idea as `grok --rules`)
2. **Per-turn header** on every user message:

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

CLI chats never see these.

## Slash / text commands

### Gateway (handled in-process)

| Command | Action |
|---------|--------|
| `/stop` | Cancel in-flight turn (`session/cancel`) |
| `/new` | Fresh ACP session in this thread (re-enables rename) |
| `/status` | Gateway session map: session id, model, cwd, busy, agent |
| `/restart` | Clean gateway restart + in-thread bump after systemd restart |
| `/mcps [server]` | MCP health via `grok mcp doctor --json` |
| `/help` | Short help |

### Grok passthrough (bare `/…` prompt)

| Command | Action |
|---------|--------|
| `/session-info` | Grok session details (text alias: `/info`) |
| `/context` | Context window breakdown |
| `/compact [note]` | Compress history |
| `/model [id] [effort] [scope]` | List CLI models, or set the model for `thread` (default), `channel`, or `harness`; the current thread switches immediately and the chosen default persists in SQLite. Asking in chat also works (`DISCORD_MODEL_SET:`) |
| `/effort [level]` | Show or set reasoning effort |
| `/doctor` | Grok diagnostic report |
| `/workflows` | Forward `/workflows` (TUI dashboard is text-only over ACP) |
| `/workflow [args]` | Launch or manage a run (`pause`/`resume`/`stop`/`save`); text alias `/wf` |

With `GROK_TEXT_SLASH=1`, the same verbs work as message prefixes.

Set `DISCORD_GUILD_ID` to register slash commands **guild-only** (instant in that server). Startup clears any global command list so names are not registered twice.

## Development

```bash
uv sync --group dev
uv run pytest
uv run ruff check src tests
uv run grok-discord
```

## License

MIT — see [LICENSE](LICENSE).
