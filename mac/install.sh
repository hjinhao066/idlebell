#!/bin/bash
# Install idlebell on macOS: copy scripts to ~/.local/bin and register a
# LaunchAgent (com.idlebell.watch) that keeps the daemon running.

set -euo pipefail

BIN_DIR="${HOME}/.local/bin"
DATA_DIR="${HOME}/.local/share/idlebell"
PLIST="${HOME}/Library/LaunchAgents/com.idlebell.watch.plist"
SRC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

echo "==> Checking notifier"
if ! command -v alerter >/dev/null && ! command -v terminal-notifier >/dev/null; then
  echo "Neither 'alerter' nor 'terminal-notifier' found."
  echo "Install one first (alerter recommended, it supports click actions):"
  echo "  brew install alerter"
  exit 1
fi

echo "==> Installing scripts to ${BIN_DIR}"
mkdir -p "$BIN_DIR" "$DATA_DIR/agentdeck"
for f in idlebell-watch idlebell-notify term-focus tmux-focus; do
  install -m 0755 "${SRC_DIR}/bin/${f}" "${BIN_DIR}/${f}"
done

echo "==> Writing LaunchAgent ${PLIST}"
mkdir -p "$(dirname "$PLIST")"
cat > "$PLIST" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key>
    <string>com.idlebell.watch</string>
    <key>ProgramArguments</key>
    <array>
        <string>/usr/bin/python3</string>
        <string>${BIN_DIR}/idlebell-watch</string>
    </array>
    <key>RunAtLoad</key>
    <true/>
    <key>KeepAlive</key>
    <true/>
    <key>StandardOutPath</key>
    <string>${DATA_DIR}/stdout.log</string>
    <key>StandardErrorPath</key>
    <string>${DATA_DIR}/stderr.log</string>
    <key>EnvironmentVariables</key>
    <dict>
        <key>PATH</key>
        <string>/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin</string>
    </dict>
</dict>
</plist>
EOF

echo "==> Loading LaunchAgent"
launchctl unload "$PLIST" 2>/dev/null || true
launchctl load "$PLIST"

echo
echo "idlebell installed and running."
echo "  Logs:    ${DATA_DIR}/watch.log"
echo "  Restart: launchctl kickstart -k \"gui/\$(id -u)/com.idlebell.watch\""
echo
echo "Note: the daemon reads Apple Terminal via AppleScript and checks the"
echo "frontmost app via System Events. On first run macOS will ask you to grant"
echo "Automation permissions (System Settings > Privacy & Security > Automation);"
echo "approve them or the daemon cannot see your terminals."
