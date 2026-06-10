# Spool-file protocol (AgentDeck integration)

Apps with embedded terminals (e.g. an Electron app using xterm.js + node-pty)
are invisible to AppleScript, tmux, and UIA text patterns. idlebell still
monitors them through a simple file protocol: the host app periodically dumps
each pane's rendered screen to a text file, and the daemon reads those files
as just another source.

## Spool directory

| Platform | Directory |
|----------|-----------|
| macOS    | `~/.local/share/idlebell/agentdeck/` |
| Windows  | `%LOCALAPPDATA%\idlebell\agentdeck\` |

(The macOS daemon also reads the legacy `~/.local/share/watch-ai/agentdeck/`
directory for backward compatibility.)

## Rules

1. **One file per pane**, named `<pane-id>.txt`. The pane id is any stable
   string identifying the pane/column (e.g. a UUID assigned at creation).
2. **Content** is the pane's currently rendered screen as plain text — what the
   user would see — with ANSI escape codes stripped. The last ~40 non-empty
   lines are enough.
3. **Write every 1–2 seconds** while the app is running, even if the screen has
   not changed (the write updates the file's mtime, which doubles as a
   heartbeat).
4. **Staleness**: the daemon ignores files whose mtime is older than 8 seconds.
   This is how "the app quit" is detected — no explicit cleanup is required,
   though deleting a pane's file when the pane closes is polite.
5. **Focus on click**: when a notification for a spooled pane is clicked, the
   daemon activates the host app's window (`AgentDeck` by name). It cannot
   focus an individual column; do that in-app if you want finer behavior.

## Reference implementation (Electron + xterm.js)

```js
// In the renderer (or main via IPC), every 2 seconds per terminal column:
const os = require("os");
const path = require("path");
const fs = require("fs");

const spoolDir = process.platform === "win32"
  ? path.join(process.env.LOCALAPPDATA, "idlebell", "agentdeck")
  : path.join(os.homedir(), ".local", "share", "idlebell", "agentdeck");
fs.mkdirSync(spoolDir, { recursive: true });

function dumpScreen(columnId, term /* xterm.js Terminal */) {
  const buf = term.buffer.active;
  const lines = [];
  const start = Math.max(0, buf.length - 40);
  for (let i = start; i < buf.length; i++) {
    const line = buf.getLine(i);
    if (line) lines.push(line.translateToString(true));
  }
  // Write-then-rename keeps readers from seeing a half-written file.
  const file = path.join(spoolDir, `${columnId}.txt`);
  const tmp = file + ".tmp";
  fs.writeFileSync(tmp, lines.join("\n"), "utf8");
  fs.renameSync(tmp, file);
}
```
