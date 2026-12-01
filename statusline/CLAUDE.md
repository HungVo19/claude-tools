# statusline

- **Stdout is the status line.** Print exactly one line; Claude Code reruns the script on every refresh, so keep it fast with no network calls.
- A missing or malformed payload, `.claude.json` or `usage-cache.json` degrades the line, never raises.
- `usage-cache.json` sits next to the installed script and holds account data; it is gitignored.
