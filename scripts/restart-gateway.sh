#!/usr/bin/env bash
# Programmatic restart matching Discord /restart (pending marker + clean SIGTERM).
# Do NOT use `systemctl restart` from agents — it blocks and leaves Discord turns hung.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
exec uv run python scripts/restart_gateway.py "$@"
