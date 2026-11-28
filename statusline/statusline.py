#!/usr/bin/env python3
"""Claude Code status line: active account + subscription usage.

Reads the status-line JSON Claude Code pipes on stdin and prints one line:

    Opus 5.5 │ user@example.com (Org) │ 5h 8% ↻13:10 │ 7d 41% ↻Nov 01

- Account: ``oauthAccount`` from the config dir's ``.claude.json``
  (``$CLAUDE_CONFIG_DIR/.claude.json`` when set, else ``~/.claude.json``), so it
  is right for plain ``claude`` and for any tool that switches config dirs.
- Usage: Claude Code's own ``rate_limits`` field (Pro/Max only, present after
  the first API response). The last values seen per account are cached next to
  this script so a fresh session shows them immediately (marked with ``~``);
  windows whose reset time has passed are dropped.

Setup (~/.claude/settings.json):
    "statusLine": {"type": "command", "command": "python ~/.claude-tools/statusline/statusline.py"}
(claude-tools' install.py writes this for you.)

Options: ``--left`` disables right alignment (right alignment pads with spaces
up to $COLUMNS, which Claude Code exports to status-line commands).
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
from datetime import datetime
from pathlib import Path

CACHE_FILE = Path(__file__).with_name("usage-cache.json")
RIGHT_MARGIN = 4  # leave room for Claude Code's own right-side padding

RESET = "\033[0m"
DIM = "\033[2m"
CYAN = "\033[36m"
GREEN = "\033[32m"
YELLOW = "\033[33m"
RED = "\033[31m"
SEP = f" {DIM}│{RESET} "
ANSI_RE = re.compile(r"\033\[[0-9;]*m")


def read_account() -> dict:
    config_dir = os.environ.get("CLAUDE_CONFIG_DIR")
    path = Path(config_dir) / ".claude.json" if config_dir else Path.home() / ".claude.json"
    try:
        return json.loads(path.read_text(encoding="utf-8")).get("oauthAccount") or {}
    except (OSError, ValueError):
        return {}


def load_cache() -> dict:
    try:
        return json.loads(CACHE_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_cache(cache: dict) -> None:
    tmp = CACHE_FILE.with_suffix(f".{os.getpid()}.tmp")
    try:
        tmp.write_text(json.dumps(cache), encoding="utf-8")
        os.replace(tmp, CACHE_FILE)
    except OSError:
        tmp.unlink(missing_ok=True)


def current_limits(data: dict, email: str) -> tuple[dict, bool]:
    """Live rate_limits when Claude Code sent them, else the cached ones."""
    live = {k: v for k, v in (data.get("rate_limits") or {}).items()
            if k in ("five_hour", "seven_day") and isinstance(v, dict)}
    cache = load_cache()
    if live:
        if email and cache.get(email) != live:
            cache[email] = live
            save_cache(cache)
        return live, False
    now = time.time()
    cached = {k: v for k, v in (cache.get(email) or {}).items()
              if (v.get("resets_at") or 0) > now}
    return cached, True


def color_for(pct: float) -> str:
    return RED if pct >= 80 else YELLOW if pct >= 50 else GREEN


def format_window(label: str, window: dict | None, stale: bool, long_reset: bool) -> str:
    if not window or window.get("used_percentage") is None:
        return f"{DIM}{label} –{RESET}"
    pct = float(window["used_percentage"])
    text = f"{label} {color_for(pct)}{'~' if stale else ''}{pct:.0f}%{RESET}"
    resets_at = window.get("resets_at")
    if resets_at:
        when = datetime.fromtimestamp(float(resets_at))
        text += f" {DIM}↻{when.strftime('%b %d' if long_reset else '%H:%M')}{RESET}"
    return text


def main() -> None:
    try:
        sys.stdout.reconfigure(encoding="utf-8", newline="\n")
    except AttributeError:
        pass
    try:
        data = json.loads(sys.stdin.buffer.read().decode("utf-8-sig") or "{}")
    except ValueError:
        data = {}

    account = read_account()
    email = account.get("emailAddress") or ""
    org = account.get("organizationName") or ""
    limits, stale = current_limits(data, email)

    parts = []
    model = (data.get("model") or {}).get("display_name")
    if model:
        parts.append(f"{DIM}{model}{RESET}")
    if email:
        parts.append(f"{CYAN}{email}{RESET}" + (f" {DIM}({org}){RESET}" if org and org != email and not org.startswith(email) else ""))
    else:
        parts.append(f"{DIM}(no account){RESET}")
    parts.append(format_window("5h", limits.get("five_hour"), stale, long_reset=False))
    parts.append(format_window("7d", limits.get("seven_day"), stale, long_reset=True))
    line = SEP.join(parts)

    columns = os.environ.get("COLUMNS", "")
    if "--left" not in sys.argv and columns.isdigit():
        width = len(ANSI_RE.sub("", line))
        line = " " * max(0, int(columns) - width - RIGHT_MARGIN) + line
    print(line)


if __name__ == "__main__":
    main()
