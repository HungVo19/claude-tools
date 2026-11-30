#!/usr/bin/env python3
"""Claude Code hook (macOS/Linux): desktop notification when a session waits for you.

Used by the Stop and Notification hooks; reads the hook's JSON payload from stdin.
Windows uses notify.ps1 instead.
"""
import json
import os
import shutil
import subprocess
import sys

try:
    data = json.loads(sys.stdin.read() or "{}")
except ValueError:
    data = {}
if not isinstance(data, dict):
    data = {}

# Only notify for the main conversation. Skip a hook that runs inside a subagent,
# and a Stop while subagents, workflows or teammates are still running: Claude resumes when they finish.
BUSY_TYPES = {"subagent", "workflow", "teammate"}
skip = bool(data.get("agent_id")) or (data.get("hook_event_name") == "Stop" and any(
    isinstance(t, dict) and t.get("type") in BUSY_TYPES and t.get("status") == "running"
    for t in data.get("background_tasks") or []))
if os.environ.get("CT_NOTIFY_DRY") == "1":  # test hook: print the decision, show nothing
    print("skip" if skip else "notify")
    sys.exit(0)
if skip:
    sys.exit(0)

project = os.path.basename(data.get("cwd") or "") or "Claude Code"
event = data.get("hook_event_name")
if event == "Stop":
    title, body = f"Claude finished - {project}", "Done. Waiting for your next message."
elif event == "Notification":
    title, body = f"Claude needs you - {project}", data.get("message") or "Claude is waiting for your input."
else:
    title, body = f"Claude Code - {project}", "Claude is waiting for you."

try:
    if sys.platform == "darwin":
        # Pass text as arguments so quotes in it can't break the AppleScript.
        subprocess.run(
            ["osascript", "-e", "on run argv", "-e",
             'display notification (item 2 of argv) with title (item 1 of argv) sound name "Glass"',
             "-e", "end run", title, body],
            check=False, timeout=10)
    elif shutil.which("notify-send"):
        subprocess.run(["notify-send", "-a", "Claude Code", title, body], check=False, timeout=10)
except (OSError, subprocess.SubprocessError):
    pass
sys.exit(0)
