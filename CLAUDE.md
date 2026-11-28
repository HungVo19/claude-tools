# claude-tools

Three Claude Code add-ons (`notify/`, `statusline/`, `switch/`) plus one installer, `install.py`. Users install with `install.bat` / `install.sh`, and `build_zip.py` builds `dist/claude-tools.zip`. Each package's README.md covers what it does.

## Rules

- **Python 3 standard library only.** No pip dependencies: the tools must run on a fresh machine that has nothing but Python. The Windows notify hook is PowerShell 5.1 (the version built into Windows), not pwsh.
- **Installed copies are what run.** `install.py` copies tools to `~/.claude-tools/<tool>/` and points settings there. After editing a tool, re-run `python install.py <tool>` to test the real thing.
- **The installer must stay safe to re-run.** It recognises its own settings entries by path markers (`NOTIFY_MARKERS`, `STATUSLINE_MARKERS`): every run removes matching entries, then adds them again, and leaves everything else alone. If you change an install path or command, update the markers so old entries still get replaced rather than duplicated.
- **Config dirs:** `~/.claude`, `$CLAUDE_CONFIG_DIR`, and every dir under `~/.claude-swap-backup/sessions/`. Each changed `settings.json` gets a `settings.json.bak` first.
- **Hooks must never block or fail a session.** Always exit 0, swallow errors, and stay well within the 15 s hook timeout.
- **Line endings** are pinned in `.gitattributes`: `.sh`/`.py` use LF (a CRLF `install.sh` breaks on macOS/Linux), `.bat`/`.ps1` use CRLF.
- Never commit `usage-cache.json`, `backup.json`, `.credentials.json` or anything else holding tokens or account data.

## Testing

Test the installer against a throwaway home so real settings aren't touched. On Windows, `Path.home()` follows `USERPROFILE`:

```sh
T="$TEMP/ct-test"; mkdir -p "$T/.claude"
USERPROFILE="$T" HOME="$T" CLAUDE_CONFIG_DIR= python install.py --all --no-path
USERPROFILE="$T" HOME="$T" CLAUDE_CONFIG_DIR= python install.py --uninstall --no-path
```

Check: a second `--all` reports "no change" everywhere, and unrelated hooks survive both install and uninstall. `--no-path` keeps the test from editing the real user PATH. The `claude-focus:` registry key is still written for real (HKCU); that's harmless and gets overwritten by the next real install.

Each tool can be run by piping in a hook or status-line payload; the package READMEs show the commands.
