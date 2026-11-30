# claude-tools

Four small add-ons for Claude Code. Install any or all of them with one installer.

| Tool | What it does | Platforms |
|---|---|---|
| **notify** | Desktop notification when a session finishes or needs you (permission prompt, idle). On Windows, clicking it brings that session's terminal window to the front | Windows, macOS, Linux (needs `notify-send`) |
| **statusline** | Status line: model, active account, 5h / 7d usage | all |
| **switch** | `switch` command to swap Claude accounts (`~/.claude/.credentials.json`) | Windows, Linux (macOS keeps credentials in the Keychain) |
| **telegram** | Telegram bot per project: notifications, and permission, question and plan cards you answer from your phone (`tg` command to set it up) | Windows only for now (its process checks are Windows-only) |

Requires Python 3. Each folder has its own README with details and test commands.

## Install

**From git**

```sh
git clone <repo-url> claude-tools
cd claude-tools
install.bat        # Windows (or double-click it)
./install.sh       # macOS / Linux
```

**From the zip:** unzip `claude-tools.zip`, then run `install.bat` or `./install.sh`.

The menu asks which tools to install. To skip the menu, run:

```sh
python install.py --all
python install.py notify statusline
python install.py --uninstall            # everything
python install.py --uninstall switch
```

## What the installer changes

- It copies the tools to `~/.claude-tools/<tool>/`, so the cloned folder can be moved or deleted afterwards.
- It updates `settings.json` in every Claude config dir it finds: `~/.claude`, `$CLAUDE_CONFIG_DIR` and `~/.claude-swap-backup/sessions/*`. That means the `Stop`/`Notification` hooks for notify and the `statusLine` entry for statusline. Before changing a file it saves a copy as `settings.json.bak`.
- **notify** on Windows also registers a `claude-focus:` link under `HKCU\Software\Classes`, so clicking a notification focuses its session (`focus.pyw`, run with `pythonw`).
- **telegram** adds its hooks (`SessionStart`, `Stop`, `PermissionRequest` and others) and a small Claude Code plugin (`tg-bridge`, its monitor) to each config dir, puts `tg` on your PATH, and keeps your bots and pairing in `~/.claude-tools/telegram-data/`. Uninstalling keeps that folder unless you add `--purge`. On Windows it needs Git Bash. Setup and security notes: [`telegram/README.md`](telegram/README.md).
- **switch** goes on your PATH as `~/.claude-tools/bin/switch.cmd` on Windows and `~/.local/bin/switch` on macOS/Linux.

It is safe to run again, for example to update after a `git pull`: entries get replaced, never duplicated.

Open Claude Code sessions pick up the changes after a restart, or after you run `/hooks` once.

## Release a zip

```sh
python build_zip.py      # -> dist/claude-tools.zip
```
