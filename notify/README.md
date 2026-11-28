# notify

Pops up a desktop notification when a Claude Code session is waiting for you:

| Hook event | When | Notification |
|---|---|---|
| `Stop` | Claude finished its reply | **Claude finished - &lt;project&gt;** |
| `Notification` | Permission prompt, question, or ~60 s idle at the prompt | **Claude needs you - &lt;project&gt;**, with Claude Code's own message |

`<project>` is the session's working folder name.

Only the main conversation notifies. Subagents don't fire these hooks themselves, but the main session's `Stop` also fires when Claude ends a turn while subagents are still running in the background. That `Stop` is skipped (it's detected from `background_tasks` in the payload), because Claude carries on when they finish. You get one **Claude finished** once nothing is left running. A hook payload carrying `agent_id`, which marks one sent from inside a subagent, is skipped too.

## Files

| File | Platform | Role |
|---|---|---|
| `notify.ps1` | Windows | Hook script: shows a toast (falls back to a tray balloon) |
| `focus.pyw` | Windows | Click handler: brings the session's terminal window to the front |
| `notify.py` | macOS / Linux | Hook script: `osascript` on macOS, `notify-send` on Linux |

## Clicking a notification (Windows)

`notify.ps1` walks up the process tree to the `claude` process that ran the hook and puts its PID in the toast as `claude-focus:<pid>/<fallback hwnd>`. `install.py` registers that `claude-focus:` URL protocol under `HKCU\Software\Classes` to run `pythonw focus.pyw`. Through that PID, `focus.pyw` finds the session's console window. In Windows Terminal, that's a hidden pseudo-console whose owner is the real terminal window. `focus.pyw` then brings that window to the front.

- It focuses the **window**, not the tab. When several sessions run as tabs of one Windows Terminal window, use the project name in the title to pick the tab.
- In VS Code's terminal it falls back to focusing the VS Code window.
- If the session has ended, clicking does nothing.

## Test it

```powershell
echo '{"hook_event_name":"Notification","message":"manual test"}' | powershell -NoProfile -ExecutionPolicy Bypass -File "$HOME/.claude-tools/notify/notify.ps1"
```

```sh
echo '{"hook_event_name":"Notification","message":"manual test"}' | python3 ~/.claude-tools/notify/notify.py
```

## No pop-up?

- Open Notification Center (`Win + N`). If the notification is listed there, banners are being hidden: turn off **Do Not Disturb**, and under Settings → System → Notifications → **Windows PowerShell**, turn on **Show notification banners**.
- Focus sessions and full-screen apps also hide banners.
- On Linux, install `notify-send` (`apt install libnotify-bin`).
