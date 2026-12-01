# switch

- **It edits the live login.** Swap only the `claudeAiOauth` key (`KEY_FIELD`) in `~/.claude/.credentials.json`; every other key stays as it is.
- **Save the outgoing profile before switching** when its token changed, so a refreshed login is never lost.
- Print profile names only, never token values. `backup.json` and `.credentials.json` hold tokens and are never committed.
- Test against a throwaway home (`USERPROFILE`/`HOME` pointing at a temp dir), never the real `~/.claude`.
