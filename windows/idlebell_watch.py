#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
idlebell for Windows — rings when an AI agent in your terminal finishes and
goes idle.

Two sources are monitored:
  - Windows Terminal panes, read via UI Automation (the same text interface
    screen readers use). Only panes in the currently visible tab of each
    Windows Terminal window are exposed by UIA; background tabs cannot be read.
  - AgentDeck-style spool files: any app with embedded terminals can dump its
    rendered screens into %LOCALAPPDATA%/idlebell/agentdeck/<id>.txt
    (see docs/agentdeck-protocol.md).

Notifications are Windows toasts; clicking one focuses the matching window.

Supported agents: Claude Code, Antigravity (agy), Grok CLI.

Dependencies (see requirements.txt): uiautomation, windows-toasts, psutil.
"""

from __future__ import annotations

import ctypes
import hashlib
import logging
import os
import re
import time
from dataclasses import dataclass
from pathlib import Path

import psutil
import uiautomation as auto
from windows_toasts import Toast, WindowsToaster

DATA_DIR = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "idlebell"
LOG_FILE = DATA_DIR / "watch.log"
STABLE_SECONDS = 3
POLL_INTERVAL = 2  # UIA tree walks are slower than AppleScript; poll less often.

WT_WINDOW_CLASS = "CASCADIA_HOSTING_WINDOW_CLASS"
WT_PROCESS = "WindowsTerminal.exe"

AGENTDECK_DIR = DATA_DIR / "agentdeck"
AGENTDECK_PROCESSES = ("AgentDeck.exe", "agentdeck.exe")
AGENTDECK_WINDOW_TITLE = "AgentDeck"
AGENTDECK_STALE_SECONDS = 8

FALLBACK_SUMMARY = "Open the terminal to view"
DEFAULT_TITLE = "AI Agent"

AGENTS = (
    {
        "id": "claude",
        "title": "Claude Code",
        "detect": (
            r"bypass permissions",
            r"Claude Code",
            r"Model:\s+(?:Opus|Haiku|Sonnet|Fable)",
            r"← for agents",
        ),
        "idle": (
            r"bypass permissions on",
            r"← for agents",
            r"^❯\s*$",
            r"^>\s+What do you want",
            r"Enter to confirm",
        ),
    },
    {
        "id": "agy",
        "title": "Antigravity",
        "detect": (
            r"Antigravity CLI",
            r"Antigravity",
            r"for shortcuts",
            r"Gemini\s+[\d.]",
            r"Google AI Pro",
            r"● (?:WebSearch|Bash|Read|Search|Thought)",
        ),
        "idle": (
            r"for shortcuts",
            r"^>\s*$",
            r"Context:\s*\[",
            r"Enter to confirm",
            r"Esc to cancel",
        ),
    },
    {
        "id": "grok",
        "title": "Grok",
        "detect": (
            r"Build anything",
            r"Composer",
            r"Ctrl\+o:interject",
            r"always-approve",
            r"\bgrok\b",
        ),
        "idle": (
            r"Build anything",
            r"│\s*❯\s*│",
        ),
    },
)

ACTIVE_PATTERNS = (
    r"Running\.\.\.",
    r"[⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏⣾⣽⣻⢿⡿⣟⣯⣷]",
    r"⎿\s+Running",
    r"Tip: Use /help",
    r"\bRun\s+\S",
    r"\d+\.\d+s ⇣",
    r"⇣\d",
    # Claude Code live working indicators (only present while a turn is running)
    r"esc to interrupt",
    r"\(\d+s\s*·",                 # "(10s ·" elapsed timer in the status line
    r"…\s*\(\d+s",                # "Doodling… (10s"
    r"[↑↓]\s*[\d.]+k?\s+tokens",   # live token counter
)

IGNORE_LINE_PATTERNS = (
    r"^❯\s*$",
    r"^>\s*$",
    r"^>\s+\S",
    r"^─+$",
    r"^=+$",
    r"^%$",
    r"^~\s*$",
    r"^●\s",
    r"^⎿",
    r"^▸\s",
    r"\(ctrl\+o to expand\)",
    r"for shortcuts",
    r"bypass permissions",
    r"← for agents",
    r"Ctrl\+",
    r"Shift\+Tab",
    r"Build anything",
    r"Enter to confirm",
    r"Esc to cancel",
    r"Context:\s*\[",
    r"Model:\s+",
    r"Session:\s+",
    r"Cost:\s+",
    r"Weekly",
    r"Thinking:",
    r"Cached:",
    r"Reset:",
    r"Total:",
    r"Refreshes in",
    r"Antigravity CLI",
    r"Google AI Pro",
    r"Running\.\.\.",
    r"backgrounded ·",
    r"claude (?:agents|attach|logs|stop)",
    r"^Model set to",
    r"^⚠\s",
    r"^Update available",
    r"^[╭╰│┌┐└┘├┤┬┴┼─═\s]+$",
    r"^╰.*Composer",
    r"^╭",
    r"^│\s*❯",
    r"^█+$",
    r"always-approve",
    r"Composer \d",
)


@dataclass
class TabState:
    tail_hash: str = ""
    agent_id: str | None = None
    agent_title: str = DEFAULT_TITLE
    is_active: bool = False
    stable_count: int = 0
    notified: bool = True
    last_notified_hash: str = ""
    last_summary: str = ""


states: dict[str, TabState] = {}
toaster: WindowsToaster | None = None


def setup_logging() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        filename=LOG_FILE,
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        encoding="utf-8",
    )


def process_name(pid: int) -> str:
    try:
        return psutil.Process(pid).name()
    except Exception:
        return ""


def foreground_process() -> str:
    """Process name of the foreground window's owner, or '' on failure."""
    try:
        hwnd = ctypes.windll.user32.GetForegroundWindow()
        if not hwnd:
            return ""
        pid = ctypes.c_ulong(0)
        ctypes.windll.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return process_name(pid.value)
    except Exception:
        return ""


def foreground_hwnd() -> int:
    try:
        return int(ctypes.windll.user32.GetForegroundWindow())
    except Exception:
        return 0


def switch_to_window(hwnd: int) -> None:
    """Bring a window to the foreground (Alt-Tab style, bypasses focus rules)."""
    try:
        ctypes.windll.user32.SwitchToThisWindow(ctypes.c_void_p(hwnd), True)
    except Exception as exc:
        logging.warning("switch_to_window failed: %s", exc)


def get_wt_panes() -> list[tuple[str, int, str]]:
    """(key, hwnd, screen text) for every readable Windows Terminal pane.

    UIA only exposes the panes of each window's currently visible tab, so a
    background tab is invisible until the user switches to it — its agent will
    notify the first time the tab becomes visible and idle. This is a Windows
    Terminal limitation, not a bug here.

    Panes are keyed by UIA RuntimeId, not by position: switching tabs replaces
    the elements (new RuntimeIds), so the old state is dropped and the new tab
    bootstraps silently instead of being mistaken for fresh agent output.
    """
    panes: list[tuple[str, int, str]] = []
    try:
        root = auto.GetRootControl()
        for win in root.GetChildren():
            if win.ClassName != WT_WINDOW_CLASS:
                continue
            hwnd = win.NativeWindowHandle
            for control, _depth in auto.WalkControl(win, includeTop=False, maxDepth=8):
                if control.ControlTypeName != "DocumentControl":
                    continue
                try:
                    pattern = control.GetPattern(auto.PatternId.TextPattern)
                    text = pattern.DocumentRange.GetText(-1) if pattern else ""
                    runtime_id = control.GetRuntimeId()
                except Exception:
                    continue
                if not text or not text.strip():
                    continue
                key = "wt:" + "-".join(str(part) for part in (runtime_id or (hwnd,)))
                panes.append((key, hwnd, text))
    except Exception as exc:
        logging.warning("UIA walk failed: %s", exc)
    return panes


def get_agentdeck_panes() -> list[tuple[str, str]]:
    """(column_id, screen text) for spooled panes (e.g. AgentDeck columns).

    Embedded terminals (xterm.js + node-pty inside an Electron app) are
    invisible to UIA text patterns, so the host app writes each pane's rendered
    screen to the spool dir. Files not updated recently mean the app is gone,
    so they are ignored by mtime to avoid notifying on stale output.
    """
    try:
        files = list(AGENTDECK_DIR.glob("*.txt"))
    except Exception:
        return []
    now = time.time()
    panes: list[tuple[str, str]] = []
    for f in files:
        try:
            if now - f.stat().st_mtime > AGENTDECK_STALE_SECONDS:
                continue
            panes.append((f.stem, f.read_text(encoding="utf-8", errors="ignore")))
        except Exception:
            continue
    return panes


def tail_lines(text: str, count: int = 30) -> list[str]:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return lines[-count:]


def normalize_for_hash(text: str) -> str:
    """Drop timer/status noise so idle panes are not treated as constantly changing."""
    kept: list[str] = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        if re.search(
            r"Reset:|Weekly|Session:\s+\d|Cost:\s+\$|Cached:\s+\d|Context:\s*\[|"
            r"\d+%|Refreshes in|task\(s\)|\d+\.?\d*s ⇣|⇣\d|"
            r"\bRun\s+\S|⠼|█",
            line,
            re.IGNORECASE,
        ):
            continue
        kept.append(line)
    return "\n".join(kept[-30:])


def hash_tail(text: str) -> str:
    normalized = normalize_for_hash(text)
    return hashlib.sha1(normalized.encode("utf-8", errors="ignore")).hexdigest()


def detect_agent(text: str) -> tuple[str | None, str]:
    for agent in AGENTS:
        for pattern in agent["detect"]:
            if re.search(pattern, text, re.IGNORECASE | re.MULTILINE):
                return agent["id"], agent["title"]
    return None, DEFAULT_TITLE


def is_active_output(text: str) -> bool:
    tail = "\n".join(tail_lines(text, 12))
    return any(re.search(pattern, tail, re.MULTILINE) for pattern in ACTIVE_PATTERNS)


def is_idle_ready(text: str, agent_id: str | None) -> bool:
    if is_active_output(text):
        return False

    tail = "\n".join(tail_lines(text, 15))
    if agent_id:
        agent = next((a for a in AGENTS if a["id"] == agent_id), None)
        if agent:
            return any(re.search(pattern, tail, re.MULTILINE | re.IGNORECASE) for pattern in agent["idle"])

    generic_idle = (
        r"bypass permissions on",
        r"for shortcuts",
        r"Build anything",
        r"Enter to confirm",
        r"^❯\s*$",
    )
    return any(re.search(pattern, tail, re.MULTILINE | re.IGNORECASE) for pattern in generic_idle)


def is_valid_summary(summary: str) -> bool:
    if summary in (FALLBACK_SUMMARY,) or len(summary.strip()) < 4:
        return False
    if re.match(r"^[╭╰│─═\s.…]+$", summary):
        return False
    if summary.count("─") > len(summary) * 0.5:
        return False
    return True


def summarize(text: str) -> str:
    for line in reversed(tail_lines(text, 40)):
        if any(re.search(pattern, line, re.IGNORECASE) for pattern in IGNORE_LINE_PATTERNS):
            continue
        if len(line) > 10 and len(set(line)) <= 2 and line[0] in "─=_-%╭╰│":
            continue
        if len(line) > 80:
            return line[:80] + "..."
        return line
    return FALLBACK_SUMMARY


def find_agentdeck_hwnd() -> int:
    """hwnd of the AgentDeck main window, or 0 if not found."""
    try:
        for win in auto.GetRootControl().GetChildren():
            if AGENTDECK_WINDOW_TITLE.lower() in (win.Name or "").lower():
                return win.NativeWindowHandle
    except Exception:
        pass
    return 0


def send_notification(title: str, message: str, target: tuple[str, int]) -> None:
    """Show a toast; clicking it focuses the matching window.

    The click callback only fires while this daemon is alive, which it always
    is (it is the thing watching). Toasts dismissed to the Action Center still
    activate the callback when clicked later in the same run.
    """
    global toaster
    kind, hwnd = target

    def on_activated(_args) -> None:
        if kind == "agentdeck":
            target_hwnd = find_agentdeck_hwnd()
        else:
            target_hwnd = hwnd
        if target_hwnd:
            switch_to_window(target_hwnd)

    try:
        if toaster is None:
            toaster = WindowsToaster("idlebell")
        toast = Toast([title, message])
        toast.on_activated = on_activated
        toaster.show_toast(toast)
        logging.info("notify %s %s:%s: %s", title, kind, hwnd, message)
    except Exception as exc:
        logging.error("notification failed: %s", exc)


def maybe_notify(
    key: str,
    text: str,
    state: TabState,
    current_hash: str,
    visible: bool,
    target: tuple[str, int],
) -> bool:
    if visible:
        logging.info("skip %s (%s): visible", key, state.agent_title)
        return False

    summary = summarize(text)
    if not is_valid_summary(summary):
        logging.debug("skip %s: invalid summary", key)
        state.notified = True
        return False

    if current_hash == state.last_notified_hash or summary == state.last_summary:
        state.notified = True
        return False

    send_notification(state.agent_title, summary, target)
    state.last_notified_hash = current_hash
    state.last_summary = summary
    state.notified = True
    return True


def process_source(
    key: str,
    text: str,
    visible: bool,
    target: tuple[str, int],
) -> None:
    current_hash = hash_tail(text)
    agent_id, agent_title = detect_agent(text)

    if not agent_id:
        states.pop(key, None)
        return

    state = states.get(key)
    if state is None:
        states[key] = TabState(
            tail_hash=current_hash,
            agent_id=agent_id,
            agent_title=agent_title,
            notified=True,
        )
        return

    state.agent_id = agent_id
    state.agent_title = agent_title

    if current_hash != state.tail_hash:
        # Output is still changing: keep waiting. Never notify here, otherwise a
        # live status line (e.g. Claude's "Doodling… (28s · 1.3k tokens)") fires
        # a notification on every tick. Wait for STABLE_SECONDS of no change below.
        state.tail_hash = current_hash
        state.is_active = True
        state.stable_count = 0
        state.notified = False
        return

    if not state.is_active:
        if (
            not state.notified
            and not visible
            and not is_active_output(text)
            and is_idle_ready(text, agent_id)
        ):
            maybe_notify(key, text, state, current_hash, visible, target)
        return

    state.stable_count += 1
    if state.stable_count < STABLE_SECONDS:
        return

    state.is_active = False
    state.stable_count = 0

    if state.notified:
        return

    if not is_idle_ready(text, agent_id):
        logging.debug("skip %s (%s): not idle", key, agent_id)
        return

    maybe_notify(key, text, state, current_hash, visible, target)


def collect_sources() -> list[tuple[str, str, bool, tuple[str, int]]]:
    """Gather all sources as (key, text, visible, target) tuples."""
    front_proc = foreground_process()
    front_hwnd = foreground_hwnd()
    items: list[tuple[str, str, bool, tuple[str, int]]] = []

    # Windows Terminal: UIA only exposes the visible tab, so if that window is
    # foreground the user is looking at every pane we can read — suppress them.
    for key, hwnd, text in get_wt_panes():
        visible = front_proc == WT_PROCESS and hwnd == front_hwnd
        items.append((key, text, visible, ("wt", hwnd)))

    # AgentDeck: when its window is frontmost the user is looking at the deck,
    # so treat all columns as visible (suppress); otherwise a finished agent fires.
    agentdeck_front = front_proc in AGENTDECK_PROCESSES
    for pane_id, text in get_agentdeck_panes():
        key = f"agentdeck:{pane_id}"
        items.append((key, text, agentdeck_front, ("agentdeck", 0)))

    return items


def bootstrap() -> None:
    for key, text, _visible, _target in collect_sources():
        agent_id, agent_title = detect_agent(text)
        if not agent_id:
            continue
        states[key] = TabState(
            tail_hash=hash_tail(text),
            agent_id=agent_id,
            agent_title=agent_title,
            notified=True,
        )


def main() -> None:
    setup_logging()
    logging.info("idlebell started (pid=%s)", os.getpid())
    bootstrap()

    while True:
        sources = collect_sources()
        live_keys = {key for key, _, _, _ in sources}

        for key in list(states):
            if key not in live_keys:
                del states[key]

        for key, text, visible, target in sources:
            try:
                process_source(key, text, visible, target)
            except Exception as exc:
                logging.exception("process_source %s failed: %s", key, exc)

        time.sleep(POLL_INTERVAL)


if __name__ == "__main__":
    main()
