#!/bin/bash
# Uninstall idlebell from macOS. Keeps logs/spool dir unless --purge is given.

set -euo pipefail

BIN_DIR="${HOME}/.local/bin"
DATA_DIR="${HOME}/.local/share/idlebell"
PLIST="${HOME}/Library/LaunchAgents/com.idlebell.watch.plist"

echo "==> Unloading LaunchAgent"
launchctl unload "$PLIST" 2>/dev/null || true
rm -f "$PLIST"

echo "==> Removing scripts"
for f in idlebell-watch idlebell-notify term-focus tmux-focus; do
  rm -f "${BIN_DIR}/${f}"
done

if [[ "${1:-}" == "--purge" ]]; then
  echo "==> Removing data dir ${DATA_DIR}"
  rm -rf "$DATA_DIR"
fi

echo "idlebell uninstalled."
