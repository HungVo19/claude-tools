# switch

Swaps the Claude account that Claude Code is logged in as. It works by swapping the `claudeAiOauth` entry in `~/.claude/.credentials.json` between saved profiles.

```
switch                      pick a profile from a menu (0 = create new)
switch <profile>            switch to <profile>
switch -n <profile>         save the current login as a new profile and switch to it
switch -s                   save the current login into the current profile
switch --rename <old> <new> rename a profile
```

When you switch, the outgoing profile is saved first if its token changed (for example after a refresh), so you won't lose a refreshed login.

## Files it uses (in `~/.claude/`)

| File | Contents |
|---|---|
| `.credentials.json` | Claude Code's live login. Only `claudeAiOauth` is swapped |
| `backup.json` | Saved profiles: `{ "<name>": <claudeAiOauth>, ... }` |
| `CURRENT.txt` | Name of the active profile |

`backup.json` holds login tokens. Keep it private and never commit it.

## Platforms

Works on Windows and Linux. On macOS, Claude Code stores the login in the Keychain rather than in `.credentials.json`, so `switch` has nothing to swap there.

`install.py` puts it on your PATH: `~/.claude-tools/bin/switch.cmd` on Windows, `~/.local/bin/switch` on macOS/Linux. Restart running Claude Code sessions after switching.
