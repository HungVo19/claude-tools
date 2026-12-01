# telegram

The bridge between Claude Code sessions and a per-project Telegram bot. `hook.py` (session lifecycle hooks), `monitor.py` (plugin monitor, one per session), `tg.py` (CLI), and `launch.py` (starts `/new` and resumed sessions) share the `bridge/` package. The design is `docs/superpowers/specs/2026-11-30-telegram-bridge-design.md`; "spec §N", "decision N" and "spike SN" in comments point there and at the spikes file next to it.

## Rules

- **Only the leader's sender calls Telegram for sessions.** `bridge/sender.py` drains the outbox; hooks and the waiter write outbox items (`bridge/outbox.py`) and make no Telegram call. There is no fallback sender: with no leader, items wait. Diagnostics from every process go to `bridge.log`; `tg status` reads it.
- **Waiter hooks.** The `PermissionRequest` hook (`bridge/waiter.py`) is the one exception to the 15 s hook limit. It must set an explicit `timeout`, enforce a shorter internal deadline (`MAIN_DEADLINE`, `SUBAGENT_DEADLINE`), emit no decision on any error, never set `onFailure: "block"`, and still exit 0.
- **Fail open.** When in doubt, print nothing so Claude Code's local dialog stays in charge. `decisions.py` returns `None` for anything unexpected and never guesses an allow. The waiter emits a decision only after it has closed the card itself, so a terminal answer wins any tie.
- **Monitor.** No busy loops (`MIN_LOOP`), socket timeouts everywhere, nothing on stdout except delivery lines (stdout reaches Claude as user input), never print exceptions, exit when the parent `claude` process is gone. Diagnostics go to `data_dir()/bridge.log`.
- **Hook stdout** carries only the `SessionStart` JSON and a `PermissionRequest` decision. `hook.py` imports `bridge` inside a `try` so a half-written install still exits 0 silently; new imports go inside that block.
- **Bot tokens** are never on a command line, in output, in logs or in a `repr`. Route every Telegram call through `telegram_api.Api`, which scrubs errors; `Project.bot_token` is `repr=False`.
- **Card text** is plain (no `parse_mode`), capped at 4096 UTF-16 units, and passed through `cards.redact` after cutting to `REDACT_INPUT_MAX` with `cards.bound`.
- **Shared state** is files written concurrently by hooks and monitors. Write through `fsutil` (atomic JSON writes, exclusive create, claim-by-rename) and `state.py`; `fsutil.replace` retries because Windows refuses a rename over a file another process has open. Name outputs after the update id so routing an update twice stores it once. A read-modify-write of one record (a session file, `closed_topics.json`) goes inside `st.locked(name)`, a short cross-process lock that fails open after 2 s; never let an update recreate a session file that was removed meanwhile.
- **Text is never lost or replayed.** The monitor drops an inbox file only after printing it (`claim_inbox` / `finish_taken`). Text left for a session that ended becomes orphan text (`orphan_leftovers`), offered to the next session and reported on Telegram, never delivered on its own when that session is resumed later.
- **Redact after flattening**: Markdown such as `**password**:` hides a secret from the rules until it is stripped. Cut long text with `cards.bound` / `cards.bound_ends` (word boundaries, real ending kept), never a bare `[:REDACT_INPUT_MAX]`.
- **The monitor finds its claude through `CT_MONITOR_SHELL_PID`** when Git Bash cuts its Windows parent chain (`run-monitor.sh` sets it from `/proc/$PPID/winpid`).
- **Transcripts** (`<config dir>/projects/*/<session>.jsonl`) are not a documented format: treat every field as optional, skip bad lines and files, and keep scans bounded since they run on the leader's poll loop.
- **Windows only, for now.** `bridge/proc.py` returns `None` / `[]` elsewhere, and the installer skips telegram on macOS/Linux. Code must still import cleanly on every platform.
- **Prompts for new sessions** travel in a job file, never on a command line; a `.cmd` claude shim gets the prompt through `CT_PENDING_PROMPT_FILE` and the session inbox instead.

## Testing

Point `CT_TELEGRAM_DATA` at a throwaway folder to keep real `projects.json` and tokens untouched. Unit tests live in `tests/tg/`; see `tests/CLAUDE.md`.
