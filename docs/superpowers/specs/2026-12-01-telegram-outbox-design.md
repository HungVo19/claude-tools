# Telegram bridge: one sender (outbox) design

Date: 2026-12-01. Changes the bridge described in `2026-11-30-telegram-bridge-design.md` ("the bridge spec"); everything not mentioned here stays as it is.

## Why

The bridge keeps producing bugs, and they are slow to diagnose. The latest: a reply after a 5-minute turn never reached the phone. The Stop hook decided to send it, but its network budget (1.7 s from hook start) ran out during one cold HTTPS round trip to `api.telegram.org`, which takes 0.7–1.1 s from this PC, and nothing recorded the loss. A stopgap raised the budget to 6 s (`hook.py`, `BUDGET`). A later Stop took 2.9 s, so the old budget would have dropped that one too.

The structural cause: three kinds of process talk to Telegram. Short-lived hooks with a tight time budget, the leader monitor, and the permission waiter each create topics, send and edit messages, and write shared state. Every path has its own timing rules and failure modes, and no path logs what it did.

## Goal

Exactly one process per bot talks to Telegram: the leader monitor that already polls it. Everything else writes what it wants sent to a per-project **outbox** and returns at once. Every send attempt is logged.

### Goals

- No hook or waiter makes a Telegram call. Hooks do only local file work and finish in milliseconds. `BUDGET`, `CALL_TIMEOUT`, `_Budgeted`, `_network` and the waiter's `_net` / `poll_fallback` go away.
- Topic creation, reopening and renaming happen in one place (the sender), so the "one creator at a time" marker (`locks/topic-<sid>.creating`, `CREATE_MIN_BUDGET`) goes away.
- A message is never silently lost. It is sent, kept for a later retry, or dropped by a stated rule with a log line.
- `bridge.log` shows each send: what kind, for which session, the outcome, how long it took.
- `tg status` shows, per project: whether a leader is alive, how many items are waiting in the outbox, the oldest one's age, and the last send error.

### Non-goals

- Changing *when* a reply is worth sending (`_finished_wanted`, `_held`, the idle-nudge logic, `_blocked`). Those rules move unchanged: the hook still decides, it only stops sending.
- Changing how a monitor finds its own claude (`find_session`, `CT_MONITOR_SHELL_PID`, ancestors). That code is a separate source of bugs and is untouched.
- A daemon or any new background program (rejected again: the user does not want one; resources were not the reason).
- `tg.py` commands (`add`, `test`, `remove`): they are interactive, not hooks, and keep calling Telegram directly.

### Anti-goals (a failure even if it works)

- A second send path, kept "just in case". The user chose: **when no leader is running, nothing goes to Telegram until one is back** (option (a)). Hooks never fall back to sending themselves.
- Extra messages on the phone. Turns that end while a background agent runs stay silent until the real end (the user decided to keep holding them back: `_blocked` unchanged, no "working in the background…" note).
- Text of messages, or tokens, in `bridge.log`.

## Approaches considered

| Approach | Trade-off | Outcome |
|---|---|---|
| A. One daemon per PC owning every bot | Simplest model, ~18 MB, but a separate background program | Rejected by the user (bridge spec, decision table) |
| B1. Outbox, leader sends; no leader → wait | One send path; when monitors are broken the bridge is fully silent, visible in `bridge.log` / `tg status` | **Chosen** |
| B2. Outbox, hooks send when no leader | Bridge half-works without monitors, but keeps the budget bug in a rarely run path, adds send races (duplicate messages/topics), hides broken monitors | Rejected |
| Status quo + more budget | Smallest change; keeps three senders and all their races | Rejected: the bug stream is the complaint |

## Design

### The outbox

- A folder per project state dir: `<state dir>/outbox/`. One JSON file per item, written with `fsutil`'s atomic write. Name: `<time_ns>-<pid>-<n>.json`, so name order is creation order and two writers never collide.
- Item fields (all required unless noted):
  - `kind`: `finished` | `nudge` | `card` | `card_edit` | `topic` | `notice` (General-chat texts from the leader itself may stay direct; see below).
  - `session_id` (absent for `notice`), `created` (epoch seconds), `attempts` (starts 0), `next_try` (epoch seconds, starts 0).
  - Payload per kind: `text` + `markup` for messages; `ref` / `rest` / `options` for `finished` (the refs record is written by the hook as today, so a tap on "Show more" works the moment the message lands); `card_id` for `card` / `card_edit`; `outcome` for `card_edit`.
- Writers: `hook.py` (Stop, Notification), `bridge/waiter.py` (cards and their final edit). Reader: the leader's sender thread only. Items are removed by the sender after success or a drop rule, never by anyone else.

### The sender

- A new thread in `BotWorker`, started while this worker holds the bot's PollLock and stopped when it loses it. It must not share the polling thread's loop: `getUpdates` blocks up to 25 s, and a reply should reach the phone within about a second. It uses its own `Api` instance.
- Loop: list `outbox/` in name order, take items whose `next_try` has passed, process each, sleep `SEND_TICK` (0.5 s) when the folder is empty. No busy loop (`MIN_LOOP` rule).
- Before any session-bound send it runs today's topic logic (`_topic`: reopen closed, replace deleted, create missing, rename at most every `RENAME_EVERY`), moved from `hook.py` into a module the sender owns. Since only the sender creates topics, the creating-marker goes.
- Order: items for the same session go out in name order. An item that must wait for a retry holds back later items **of the same session only**, so one stuck session doesn't block the others and a session's messages never arrive out of order.
- After success: `finished` records `msgmap/<message_id>` (as `_send_finished` does now); `card` writes `message_id`, `chat_id`, `text` into the card (as the waiter does now).

### Items for a session that ended or was cleared *(my call)*

The session may be gone by the time the sender gets to its item (`end_session` removed the file, or `/clear` moved it to a new id). So:

- Each session-bound item carries a snapshot taken by the writer: `topic_id`, the label, and `transcript_path`.
- If the session file still exists (looked up by id, or by the id `/clear` migrated it to), the sender uses it and may create, reopen or rename the topic as today.
- If the session is gone, the sender **never creates or reopens a topic and never writes a session file**. It sends into the snapshot's `topic_id` when that topic is neither closed nor deleted in our state, and to General (no thread) otherwise.
- `_close_ended_topics` skips a topic while the outbox still holds an item for its session, for at most 10 minutes. That way "⏹ Session ended." and the close never overtake the session's last reply.

### Retry and drop rules

| Situation | Action |
|---|---|
| Success | remove item, log `ok` |
| 429 | wait `retry_after`, same item |
| Network error or timeout | retry with backoff 2 s, 5 s, 15 s, 60 s, then every 5 min |
| 400 topic gone / closed | today's recovery (new topic / reopen), then resend once |
| Other 4xx | drop, log the scrubbed description |
| `card` whose card is already closed | drop without sending (answered at the terminal before it went out) |
| `nudge` older than 30 min | drop ("still waiting" is stale) |
| `finished` older than 10 min when finally sent | send with a first line `(delayed, from HH:MM)` |
| any item older than 24 h | drop, log `expired` |

A timeout after the request may have reached Telegram is retried: a rare duplicate is accepted, a lost reply is not (the user's complaint was a loss). *(My call.)*

### Hooks

- Stop: unchanged decisions (`_close_main`, `_blocked`, `_finished_wanted`, `held_finished`, session fields). Instead of `_network(work)`, it writes one `finished` item, or, for a quiet turn, one `topic` item (so a session that did a turn still gets its topic and its rename).
- Notification: unchanged decisions; writes one `nudge` item (or the held `finished`).
- No hook imports `telegram_api` any more. The hook's own runtime should be well under 1 s.

### Waiter (PermissionRequest)

- It adds the card as today, then writes a `card` item and waits. The message id arrives in the card record when the sender has posted it; the waiter already polls the card every `TICK`.
- When it has an answer (or the card expires, or is answered at the terminal), it closes the card exactly as today and writes a `card_edit` item. The decision rules (`close_card` must return True before a decision is emitted; fail open; deadlines; exit 0) are unchanged.
- No leader: the card is never posted, the terminal dialog decides, and the queued `card` item is dropped once the card is closed. `poll_fallback` is deleted.
- **Not posted in time** *(my call)*: if the card still has no `message_id` after `POST_WAIT` (120 s, longer than the ~90 s leader handover), the waiter closes it as "not sent" and returns "". Without this, a subagent's permission prompt would sit for the full `SUBAGENT_DEADLINE` (10 min) before its local dialog appears (bridge spec §6.5), and a main-session hook would linger for up to 23 h.
- The sweep's "waiter died" edit (`_edit_terminal`) already runs in the leader: it may call Telegram directly or write a `card_edit`. *(Builder's call; direct is simpler.)*

### Leader-originated messages

Texts the leader already sends itself (router replies like "📨 Sent to …", orphan offers, "⚠️ Not delivered", topic close/delete) are already on the one sender process. They may stay direct calls from the polling thread. Moving them into the outbox is optional and only worth it if the builder finds ordering problems.

### `bridge.log`

- Replaces `monitor.log` (same folder `data_dir()`, same 256 KB cap, same token scrub, same one-line format). README and SETUP-GUIDE troubleshooting point at the new name.
- Writers: the sender (every attempt), hooks (one line per item queued, and any exception they swallow), the waiter, the monitor's existing diagnostics. Each line is one `write` of under 2 KB in append mode, so concurrent writers don't interleave.
- A send line: time, pid, project id, item name, kind, session id (first 8 chars), outcome (`ok` / `retry` / `dropped:<reason>` / `expired`), duration in ms, attempt number, scrubbed error. Never message text.

### `tg status`

New `tg` subcommand. Per configured project: leader alive (from `leader.json`: pid alive and `last_poll` within 90 s), outbox depth and oldest item age, last send outcome and error from the log tail. Exit 0 always. Plain text.

## Rules that change in `telegram/CLAUDE.md`

- "Hooks must never block" stays; the exception list loses nothing (waiter still the only long hook), but hooks no longer have a network budget at all.
- New rule: **only the leader's sender calls Telegram for sessions.** Hooks and the waiter write outbox items. No fallback sender.
- Bot-token rule unchanged (`telegram_api.Api` everywhere).
- Diagnostics go to `bridge.log`.

## Testing

- Unit tests (standard library, `tests/tg/`): outbox write/read/order; per-session ordering with one session stuck in retry; each retry/drop rule (fake clock); card dropped when closed before send; waiter gets `message_id` from the card and never calls an Api; hooks make no Api call at all (the fake Api records zero calls for every hook test).
- The existing hook tests that assert API calls move to sender tests with the same expectations (topic created, then `sendMessage` in it; `msgmap` recorded).
- Manual check after `python install.py telegram`: a long turn's reply arrives; a permission card arrives and its buttons work; killing the leader's session hands sending to another session's monitor within ~90 s and queued items go out; with all monitors gone, items wait and `tg status` shows the depth.

## Known limits

- With no monitor running for a bot, nothing reaches the phone (by choice). Headless `claude -p` sessions may not start plugin monitors; if so, they get Telegram output only while an interactive session of the same bot is leading. **To verify first** (see below).
- A rare duplicate message after an ambiguous timeout.

## Left to the builder

- Verify whether plugin monitors run under `claude -p`, and record the answer in the README's limits.
- Whether `_edit_terminal` and the leader's own texts go through the outbox.
- Module layout (suggested: `bridge/outbox.py` for item I/O and rules, `bridge/sender.py` for the thread and topic logic moved from `hook.py`).

## Upgrading while sessions run (decided: restart sessions)

Monitors are long-running and keep the code they started with, and `install.py` doesn't restart them. After an install, the leader is usually an old-code monitor with no sender, and it keeps the PollLock. Replies queued by new hooks wait in the outbox until a new-code monitor leads. They are late, not lost, as long as that happens within the 24 h expiry.

The user chose to **restart sessions after installing**. No second election, and no killing of monitors:
- `leader.json` gains a `version` field (the sender's protocol version) written by new-code leaders. Old leaders don't write it.
- `install.py telegram` prints a clear line when it upgrades the bridge: restart open Claude Code sessions, or replies queue until you do.
- `tg status` reports "leader is running old code: restart that session" when the outbox has items and the live leader has no `version`.
- README and SETUP-GUIDE get the same one-line note under upgrading.
- Old hooks (still on the previous code until their next run) send directly as before. Mixing them with new hooks during the switch is harmless.
