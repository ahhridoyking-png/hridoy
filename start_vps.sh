#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"

if ! command -v python3 >/dev/null 2>&1; then
  echo "python3 not found. Install Python 3.10+ first (sudo apt update && sudo apt install -y python3)."
  exit 1
fi

if [ ! -f "d.bin" ] && [ -z "${MAIN_BOT_TOKEN:-}" ]; then
  echo "Missing d.bin vault file. Copy d.bin next to bot.py or run set_token.py."
  exit 1
fi

echo "Starting SMS HUB bot (auto-restart enabled)..."
while true; do
  python3 -u bot.py || true
  echo "Bot exited; restarting in 3s..."
  sleep 3
done
