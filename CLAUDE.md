# claude-tools

Four Claude Code add-ons (`notify/`, `statusline/`, `switch/`, `telegram/`) plus one installer, `install.py`. Users install with `install.bat` / `install.sh`, and `build_zip.py` builds `dist/claude-tools.zip`. Each package's README.md covers what it does.

## Rules

- **Python 3 standard library only.** No pip dependencies: the tools must run on a fresh machine that has nothing but Python. The Windows notify hook is PowerShell 5.1 (the version built into Windows), not pwsh.
- **Installed copies are what run.** `install.py` copies tools to `~/.claude-tools/<tool>/` and points settings there. After editing a tool, re-run `python install.py <tool>` to test the real thing.
- **The installer must stay safe to re-run.** It recognises its own settings entries by path markers (`NOTIFY_MARKERS`, `STATUSLINE_MARKERS`, `TELEGRAM_MARKERS`): every run removes matching entries, then adds them again, and leaves everything else alone. `is_ours` checks `command` and every `args` item, since telegram hooks use exec form (`command` is the interpreter, `args` is `[abs hook.py]`). If you change an install path or command, update the markers so old entries still get replaced rather than duplicated. The telegram monitor ships as a local plugin (`tg-bridge` in the `ct-local` marketplace, copied to `~/.claude-tools/telegram/marketplace/` with its `monitors.json` template filled in). After each config dir's settings edit, `register_plugin` registers it through the CLI (`claude plugin marketplace add` / `install`), skipping the CLI when `claude plugin list` already shows it enabled; `--uninstall` runs `claude plugin uninstall` / `marketplace remove`. A missing `claude` CLI or a failed call only warns. `--uninstall` keeps `~/.claude-tools/telegram-data/` unless `--purge` is given.
- **Config dirs:** `~/.claude`, `$CLAUDE_CONFIG_DIR`, and every dir under `~/.claude-swap-backup/sessions/`. Each changed `settings.json` gets a `settings.json.bak` first, but only the first write of a run creates it.
- **Hooks must never block or fail a session.** Always exit 0, swallow errors, and stay well within the 15 s hook timeout.
- **Waiter hooks.** Waiter hooks (the Telegram `PermissionRequest` hook) are the one exception to the 15 s limit. They must set an explicit `timeout`, enforce a shorter internal deadline, emit no decision on any error, never set `onFailure: "block"`, and still exit 0.
- **Monitor rules.** No busy loops, socket timeouts everywhere, nothing on stdout except delivery lines, never print exceptions, exit when the parent `claude` process is gone.
- **Line endings** are pinned in `.gitattributes`: `.sh`/`.py` use LF (a CRLF `install.sh` breaks on macOS/Linux), `.bat`/`.ps1`/`.cmd` use CRLF. Files the installer writes follow the same rule (`run-monitor.sh` LF, `tg.cmd`/`switch.cmd` CRLF).
- Never commit `usage-cache.json`, `backup.json`, `.credentials.json`, `projects.json`, `telegram-data/`, `*.env` or anything else holding tokens or account data.

## Testing

Test the installer against a throwaway home so real settings aren't touched. On Windows, `Path.home()` follows `USERPROFILE`:

```sh
T="$TEMP/ct-test"; mkdir -p "$T/.claude"
USERPROFILE="$T" HOME="$T" CLAUDE_CONFIG_DIR= CT_SKIP_REGISTRY=1 CT_SKIP_PLUGIN_CLI=1 python install.py --all --no-path
USERPROFILE="$T" HOME="$T" CLAUDE_CONFIG_DIR= CT_SKIP_REGISTRY=1 CT_SKIP_PLUGIN_CLI=1 python install.py --uninstall --no-path
```

Check: a second `--all` reports "no change" everywhere, and unrelated hooks survive both install and uninstall. `--no-path` keeps the test from editing the real user PATH, and it covers the `tg` shim too. `CT_SKIP_REGISTRY=1` makes the `claude-focus:` registry writes no-ops, so the real key isn't repointed at the test home. `CT_SKIP_PLUGIN_CLI=1` makes plugin registration a silent no-op, so the real `claude` CLI never edits plugin records; tests must always set it (the one opt-in test that runs `claude plugin validate` needs `CT_RUN_CLI_TESTS=1`).

Also check:

- `projects.json` and the plugin survive a re-install.
- Uninstall leaves no hook, marketplace or plugin entries, and keeps `telegram-data/`.

Run the unit tests (standard library only) with:

```sh
python -m unittest discover -s tests -t . -v
```

`tests/test_install.py` runs the installer against a temp home with these same variables.

Each tool can be run by piping in a hook or status-line payload; the package READMEs show the commands.
