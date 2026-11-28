# statusline

A Claude Code status line that shows the model, the active account, and your subscription usage:

```
Opus 5.5 │ user@example.com (Org) │ 5h 8% ↻13:10 │ 7d 41% ↻Nov 01
```

- **Account:** the `oauthAccount` value from the config dir's `.claude.json`. That's `$CLAUDE_CONFIG_DIR/.claude.json` when the variable is set, otherwise `~/.claude.json`. So it stays correct after switching accounts or config dirs.
- **Usage:** the 5-hour and 7-day windows from Claude Code's `rate_limits` field. Only Pro/Max plans have it, and it appears after the first reply. The percentage turns from green to yellow to red as usage goes up, and `↻` is when the window resets.
- **Cache:** the last values seen for each account are saved in `usage-cache.json` next to the script. A new session shows them straight away, marked with `~`. Windows whose reset time has passed are dropped.

Pure Python 3 standard library, no dependencies.

## Setup

`install.py` adds this to `settings.json`:

```json
"statusLine": { "type": "command", "command": "python \"~/.claude-tools/statusline/statusline.py\"" }
```

Add `--left` to the command to turn off right alignment. Right alignment pads up to `$COLUMNS`.

## Test it

```sh
echo '{"model":{"display_name":"Opus 5.5"}}' | python ~/.claude-tools/statusline/statusline.py
```
