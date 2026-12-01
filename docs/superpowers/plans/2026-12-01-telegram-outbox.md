# Telegram Outbox Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Only the leader monitor talks to Telegram for sessions. Hooks and the permission waiter write outbox items, and every send is logged to `bridge.log`.

**Architecture:** There is a new `outbox/` folder per project state dir. A `Sender` thread inside `BotWorker` runs while the worker holds the bot's PollLock and drains the outbox in per-session order. Topic logic moves from `hook.py` into `bridge/topics.py`, which only the sender uses. `hook.py` and `bridge/waiter.py` lose every network call.

**Tech Stack:** Python 3 standard library only, `unittest`.

**Spec:** `docs/superpowers/specs/2026-12-01-telegram-outbox-design.md` (read it first; this plan argues from it). Background: `docs/superpowers/specs/2026-11-30-telegram-bridge-design.md`.

## Global Constraints

- Python 3 standard library only; code must import cleanly on every platform (`telegram/CLAUDE.md`).
- Hooks always exit 0, swallow errors, print nothing but the SessionStart JSON and a PermissionRequest decision.
- Bot tokens never appear in logs, output or a `repr`; every Telegram call goes through `telegram_api.Api`.
- Shared-state writes go through `fsutil` (atomic JSON, exclusive create) and `state.py`; read-modify-write of one record inside `st.locked(name)`.
- Never recreate a session file that was removed.
- Card text stays plain, ≤ 4096 UTF-16 units, cut with `cards._cut` / `cards.bound`.
- No busy loops: the sender sleeps `SEND_TICK = 0.5` s when idle.
- Spec values: retry backoff 2, 5, 15, 60 s then every 300 s; `nudge` dropped after 30 min; `finished` older than 10 min gets the first line `(delayed, from HH:MM)`; every item dropped after 24 h; waiter `POST_WAIT = 120` s; topic close deferred at most 10 min while the outbox holds that session's items; `bridge.log` capped at 256 KB like `monitor.log` was.
- No fallback sender: with no leader, items wait.
- Tests: `python -m unittest discover -s tests -t . -v`. Use `temp_data_dir()`, `make_payload()` and `FakeApi` from `tests/tg/fakes.py`. Never touch the network or the real home.

## Review Focus

1. **A card that is closed while the sender is posting it.** The waiter closes it at the same moment the sender posts it. The sender must then edit it to its outcome rather than leave live buttons. Test in Task 4: `test_card_closed_after_send_gets_edited`.
2. **A `/clear` between queueing and sending.** The item names the old session id, and the session file now lives under the new id. Expected: the reply goes to the migrated session's topic, and no session file is recreated under the old id. Test in Task 4: `test_cleared_session_uses_migrated_topic`.
3. **A corrupt or half-written outbox file** (crash mid-write, hand edit). Expected: the sender skips it, logs it, deletes it once it's older than 24 h, and doesn't stop the loop. Test in Task 2: `test_unreadable_item_skipped_then_expired`.
4. **Leadership lost mid-drain.** Another monitor took the lock while this sender was working. Expected: this sender stops before its next item, so two senders never post the same item. Test in Task 5: `test_sender_stops_when_leadership_lost`.
5. **A 400 "message thread not found" for a session that has ended.** Expected: the message is sent once to General, no topic is created, and the item is removed. Test in Task 4: `test_gone_session_deleted_topic_goes_to_general`.

---

## File Structure

| File | Responsibility |
|---|---|
| `telegram/bridge/blog.py` (new) | `bridge.log` writer: scrub, cap, one-line append |
| `telegram/bridge/outbox.py` (new) | Outbox item I/O and the pure retry/drop rules |
| `telegram/bridge/topics.py` (new) | Topic create/reopen/rename/send, moved from `hook.py` |
| `telegram/bridge/sender.py` (new) | Drains the outbox: `run_once`, `Sender` thread |
| `telegram/bridge/leader.py` | Start/stop `Sender` with leadership; defer topic close |
| `telegram/bridge/lock.py` | `leader.json` gains `version` |
| `telegram/hook.py` | Stop/Notification queue items; network code removed |
| `telegram/bridge/waiter.py` | Card and edit via outbox; `POST_WAIT`; no network |
| `telegram/monitor.py` | Uses `blog` instead of its own `_log` |
| `telegram/tg.py` | `tg status` |
| `install.py` | Restart-sessions line on telegram upgrade |
| Docs | `telegram/CLAUDE.md`, `telegram/README.md`, `telegram/SETUP-GUIDE.md` |

---

### Task 1: `bridge.log` writer

**Files:**
- Create: `telegram/bridge/blog.py`
- Modify: `telegram/monitor.py:56-92` (replace `_TOKENS`, `_scrub`, `_log`, `_log_exc` bodies with calls into `blog`)
- Test: `tests/tg/test_blog.py`

**Interfaces:**
- Produces: `blog.LOG_NAME = "bridge.log"`, `blog.LOG_CAP = 256 * 1024`, `blog.set_tokens(tokens: Iterable[str]) -> None`, `blog.log(text: str) -> None`, `blog.log_exc(where: str) -> None`. Line format is exactly the current monitor format: `"%Y-%m-%d %H:%M:%S pid=<pid> <scrubbed text>"`, with text cut to 2000 chars and newlines replaced by `" | "`. Never raises.

- [ ] **Step 1: Write the failing tests**

```python
class BlogTests(unittest.TestCase):
    def test_line_is_scrubbed_and_one_line(self):
        with temp_data_dir() as d:
            blog.set_tokens(["123:SECRET"])
            blog.log("send failed 123:SECRET\nsecond")
            text = (d / "bridge.log").read_text(encoding="utf-8")
            self.assertNotIn("123:SECRET", text)
            self.assertEqual(text.count("\n"), 1)
            self.assertIn(" | second", text)

    def test_cap_restarts_file(self):
        with temp_data_dir() as d:
            (d / "bridge.log").write_text("x" * (blog.LOG_CAP + 1), encoding="utf-8")
            blog.log("fresh")
            self.assertLess((d / "bridge.log").stat().st_size, 200)

    def test_never_raises_when_dir_unwritable(self):
        with unittest.mock.patch.object(blog.paths, "data_dir", side_effect=OSError):
            blog.log("x")  # no exception
```

- [ ] **Step 2: Run them and confirm they fail**

Run: `python -m unittest tests.tg.test_blog -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'bridge.blog'`.

- [ ] **Step 3: Implement `bridge/blog.py`**

Move the monitor's `_scrub` / `_log` / `_log_exc` logic here unchanged, apart from the file name. In `monitor.py`, keep the names `_log` and `_log_exc` as thin wrappers so the existing `test_monitor.py` tests keep passing. Its token collection calls `blog.set_tokens`.

- [ ] **Step 4: Run the tests and confirm they pass**

Run: `python -m unittest tests.tg.test_blog tests.tg.test_monitor -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add telegram/bridge/blog.py telegram/monitor.py tests/tg/test_blog.py
git commit -m "feat(telegram): bridge.log writer shared by every process"
```

---

### Task 2: Outbox items and rules

**Files:**
- Create: `telegram/bridge/outbox.py`
- Test: `tests/tg/test_outbox.py`

**Interfaces:**
- Consumes: `state.ProjectState` (`st.dir`), `fsutil.atomic_write_json`, `fsutil.read_json`.
- Produces:
  - `KINDS = ("finished", "nudge", "card", "card_edit", "topic")`
  - `put(st, kind: str, session_id: str, **fields) -> str | None`: writes `outbox/<time_ns:020d>-<pid>-<n>.json` with `kind`, `session_id`, `created` (time.time()), `attempts=0`, `next_try=0` and `fields`. Returns the file name, or None on failure (never raises).
  - `pending(st) -> list[tuple[str, dict | None]]`: name order; `None` for an unreadable file.
  - `save(st, name: str, item: dict) -> None`, `remove(st, name: str) -> None`
  - `has_for_session(st, sid: str) -> bool`
  - `stats(st) -> tuple[int, float | None]`: (count, oldest `created`), using file mtime for unreadable items.
  - `verdict(item: dict, now: float) -> str`: one of `"send"`, `"wait"`, `"drop:expired"` (> 86400 s), `"drop:stale_nudge"` (nudge > 1800 s), `"drop:bad"` (missing kind/session_id or unknown kind). Checks in this order: bad, expired, stale nudge, `next_try > now` → wait, else send.
  - `backoff(attempts: int) -> float`: 2, 5, 15, 60, then 300.
  - `delayed_text(text: str, created: float, now: float) -> str`: unchanged when `now - created <= 600`; otherwise `"(delayed, from HH:MM)\n" + text`, with HH:MM in local time and the whole thing cut to 4096 UTF-16 units with `cards._cut`.

- [ ] **Step 1: Write the failing tests**

```python
def test_put_then_pending_in_creation_order(self):
    with temp_data_dir():
        st = state.ProjectState("p1")
        a = outbox.put(st, "finished", "s1", text="one")
        b = outbox.put(st, "nudge", "s1", text="two")
        names = [n for n, _ in outbox.pending(st)]
        self.assertEqual(names, [a, b])
        self.assertEqual(outbox.pending(st)[0][1]["attempts"], 0)

def test_verdict_rules(self):
    now = 1_000_000.0
    item = {"kind": "nudge", "session_id": "s", "created": now - 1801, "next_try": 0}
    self.assertEqual(outbox.verdict(item, now), "drop:stale_nudge")
    item = {"kind": "finished", "session_id": "s", "created": now - 86401, "next_try": 0}
    self.assertEqual(outbox.verdict(item, now), "drop:expired")
    item = {"kind": "finished", "session_id": "s", "created": now, "next_try": now + 5}
    self.assertEqual(outbox.verdict(item, now), "wait")
    self.assertEqual(outbox.verdict({"kind": "zzz", "session_id": "s"}, now), "drop:bad")

def test_backoff_sequence(self):
    self.assertEqual([outbox.backoff(n) for n in range(6)], [2, 5, 15, 60, 300, 300])

def test_delayed_text(self):
    self.assertEqual(outbox.delayed_text("hi", 0, 600), "hi")
    self.assertTrue(outbox.delayed_text("hi", 0, 601).startswith("(delayed, from "))

def test_unreadable_item_skipped_then_expired(self):
    with temp_data_dir():
        st = state.ProjectState("p1")
        p = st.dir / "outbox" / "00000000000000000001-1-0.json"
        p.parent.mkdir(parents=True)
        p.write_text("{half", encoding="utf-8")
        self.assertEqual(outbox.pending(st), [(p.name, None)])
        self.assertEqual(outbox.stats(st)[0], 1)
```

- [ ] **Step 2: Run them and confirm they fail**

Run: `python -m unittest tests.tg.test_outbox -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'bridge.outbox'`.

- [ ] **Step 3: Implement `bridge/outbox.py`** with the interfaces above. Keep `n` as a module-level counter so one process never repeats a name.

- [ ] **Step 4: Run the tests and confirm they pass**

Run: `python -m unittest tests.tg.test_outbox -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add telegram/bridge/outbox.py tests/tg/test_outbox.py
git commit -m "feat(telegram): outbox items and retry/drop rules"
```

---

### Task 3: Move topic logic to `bridge/topics.py`

This is a pure move with no behaviour change. It makes the sender possible without importing `hook.py`.

**Files:**
- Create: `telegram/bridge/topics.py`
- Modify: `telegram/hook.py:60-313` (delete the moved code and import it from `bridge.topics`)
- Test: the existing `tests/tg/test_topic_lifecycle.py` and `tests/tg/test_hook_notify.py` must pass unchanged, apart from `unittest.mock.patch.object(hook, ...)` targets that now live in `topics`. Repoint those patches.

**Interfaces:**
- Produces, in `bridge.topics`, with the same signatures and behaviour as today in `hook.py`: `label(session)`, `topic_name(st, session)`, `save(st, session, **fields)`, `topic(st, project, session, api) -> (topic_id | None, ok: bool)` (was `_topic`), `rename(st, project, session, api, now)`, `send_message(st, project, session, api, text, markup=None)`, plus the constants `RENAME_EVERY`, `TOPIC_NAME_MAX`, `REOPEN_TRIES`, `TOPICS_TTL`, `TOPIC_CREATE_STALE`, `CREATE_MIN_BUDGET`, `GENERAL`.

- [ ] **Step 1: Move the code.** `hook.py` imports the names it still uses (`from bridge.topics import ...` inside the existing `try` import block).

- [ ] **Step 2: Run the suite and confirm nothing changed**

Run: `python -m unittest discover -s tests -t .`
Expected: `OK` (the same count as before the move, 636 tests plus Tasks 1–2's new ones).

- [ ] **Step 3: Commit**

```bash
git add telegram/bridge/topics.py telegram/hook.py tests/tg
git commit -m "refactor(telegram): move topic logic out of hook.py"
```

---

### Task 4: The sender's drain (`run_once`)

**Files:**
- Create: `telegram/bridge/sender.py`
- Test: `tests/tg/test_sender.py`

**Interfaces:**
- Consumes: `outbox.*` (Task 2), `topics.topic`, `topics.rename`, `topics.send_message` (Task 3), `blog.log` (Task 1), `st.get_session`, `st.get_card`, `st.update_card`, `st.is_closed`, `st.put_record`, `st.topic_closed`, `st.topic_deleted`, `waiter._outcome_text`.
- Produces: `run_once(st, project, api, now: float, still_leader=lambda: True) -> int` (the number of items finished: sent or dropped). Also `resolve_session(st, sid) -> dict | None`: the live session file for `sid`, or for the id `/clear` migrated it to. Read `state.migrate_session` to see how the old id maps to the new one. If no lookup exists, add `st.migrated_to(old) -> str | None` that reads a small `migrated/<old>.json` record written by `migrate_session`.

**Behaviour** (the spec's "The sender", "Retry and drop rules" and "Items for a session that ended or was cleared"):
- Walk `outbox.pending(st)` in order and check `still_leader()` before each item. Skip every later item of a session after one of its items returned `wait` or was retried in this pass.
- `None` items (unreadable): skip, and remove once the file's mtime is older than 24 h.
- Use `outbox.verdict`. Drops are logged and removed.
- Session-bound kinds: if `resolve_session` finds the session, use `topics.topic` / `topics.send_message` as hooks do today. If not, never call `topics.topic`. Send with `message_thread_id` = the snapshot `topic_id` when it's neither `st.topic_closed` nor `st.topic_deleted`, else `None`. On a 400 thread error, resend once with `None`.
- `finished`: text through `outbox.delayed_text`. On success write `msgmap/<message_id>` = `{"session_id": sid}`, then `topics.rename` when the session is live.
- `nudge`: send the text.
- `topic`: `topics.topic` then `topics.rename`. Live session only; drop it otherwise.
- `card`: if `st.is_closed(card_id)`, drop it. Otherwise send and `st.update_card(card_id, message_id=, chat_id=, text=)`. If the card is closed after the send, edit it straight away with `waiter._outcome_text(text, card["outcome"] or "closed")`.
- `card_edit`: if the card has no `message_id`, drop (`drop:never_sent`). Otherwise `editMessageText` with `waiter._outcome_text(card["text"], item["outcome"])`. A 400 "message is not modified" counts as success.
- Errors: `TelegramError` with `retry_after` sets `next_try = now + retry_after`. Network errors (`code is None`) and 5xx get `attempts += 1` and `next_try = now + outbox.backoff(attempts-1)`, then a save. Any other code: drop it.
- One `blog.log` line per attempt: `send <project id> <item name> <kind> <sid[:8]> <outcome> <ms>ms attempt=<n> [<scrubbed error>]`.

- [ ] **Step 1: Write the failing tests** (`setup_project` as in `test_hook_notify.py`, the session registered with `st.put_session`)

```python
def test_finished_sent_into_topic_and_recorded(self):
    # session with topic_id=31; item finished text="all done"
    api = FakeApi(responses={"sendMessage": [{"message_id": 556}]})
    self.assertEqual(sender.run_once(st, project, api, now), 1)
    self.assertEqual(api.calls[0][0], "sendMessage")
    self.assertEqual(api.calls[0][1]["message_thread_id"], 31)
    self.assertEqual(st.get_record("msgmap", "556"), {"session_id": sid})
    self.assertEqual(outbox.pending(st), [])

def test_network_error_keeps_item_with_backoff(self):
    api = FakeApi(fail_with=TelegramError("net"))
    sender.run_once(st, project, api, now)
    (_, item), = outbox.pending(st)
    self.assertEqual((item["attempts"], item["next_try"]), (1, now + 2))

def test_retrying_item_holds_back_same_session_only(self):
    # s1: finished (fails), then nudge; s2: finished (ok)
    # expect: s1's nudge not attempted; s2 sent; 2 items left
    ...

def test_closed_card_dropped_without_sending(self): ...
def test_card_closed_after_send_gets_edited(self):
    # FakeApi whose sendMessage closes the card (st.close_card) before returning {"message_id": 9}
    # expect calls: sendMessage, editMessageText with "→ Answered at the terminal" in text
    ...
def test_card_edit_without_message_id_dropped(self): ...
def test_gone_session_never_creates_topic(self):
    # no session file; item snapshot topic_id=31 open → sendMessage thread 31, no createForumTopic
    ...
def test_gone_session_deleted_topic_goes_to_general(self):
    # snapshot topic 31; FakeApi: first sendMessage raises TelegramError("Bad Request: message thread not found", 400)
    # expect: second sendMessage with message_thread_id None; no createForumTopic; item removed
    ...
def test_cleared_session_uses_migrated_topic(self):
    # st.migrate_session(old, new) with topic 44; item for old → thread 44; st.get_session(old) is None afterwards
    ...
def test_finished_older_than_ten_minutes_marked_delayed(self): ...
def test_stops_when_no_longer_leader(self):
    self.assertEqual(sender.run_once(st, project, FakeApi(), now, still_leader=lambda: False), 0)
```

Write each `...` test in full, following the comment above it.

- [ ] **Step 2: Run them and confirm they fail**

Run: `python -m unittest tests.tg.test_sender -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'bridge.sender'`.

- [ ] **Step 3: Implement `run_once` and `resolve_session` in `bridge/sender.py`** (plus `st.migrated_to` if needed, with a test in `tests/tg/test_state.py`: `test_migrated_to_after_migrate_session`).

- [ ] **Step 4: Run the tests and confirm they pass**

Run: `python -m unittest tests.tg.test_sender tests.tg.test_state -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add telegram/bridge/sender.py telegram/bridge/state.py tests/tg/test_sender.py tests/tg/test_state.py
git commit -m "feat(telegram): sender drains the outbox in per-session order"
```

---

### Task 5: Run the sender inside the leader

**Files:**
- Modify: `telegram/bridge/sender.py` (add the thread), `telegram/bridge/leader.py` (`BotWorker._loop`, `_close_ended_topics`), `telegram/bridge/lock.py:75-80`
- Test: `tests/tg/test_leader.py`, `tests/tg/test_lock.py`, `tests/tg/test_sender.py`

**Interfaces:**
- Produces:
  - `sender.SEND_TICK = 0.5`
  - `class Sender(threading.Thread)`, constructed as `Sender(st, project_fn, api_factory, lk, stop: threading.Event, clock=time.time, wait=None)`. `project_fn()` returns the worker's current `(project)`, so a re-paired bot is picked up. The loop runs `run_once(..., still_leader=lk.still_leader)` while `lk.held and lk.still_leader() and not stop.is_set()`. It waits `SEND_TICK` when `run_once` returned 0, exits when leadership is gone, swallows and `blog.log_exc`s every exception, and uses its own `api_factory(token)` instance.
  - `lock.SENDER_VERSION = 1`; `_write_leader` adds `"version": SENDER_VERSION`.
  - `BotWorker` starts a `Sender` right after it acquires the lock (no Sender alive), and sets that Sender's own stop event when it releases the lock or `stop` is set.
  - `leader.CLOSE_DEFER = 600`: `_close_ended_topics` skips a record while `outbox.has_for_session(st, rec["session_id"])` and `now - rec["ended"] < CLOSE_DEFER`.

- [ ] **Step 1: Write the failing tests**

```python
# test_lock.py
def test_leader_json_has_version(self):
    # acquire; read leader.json
    self.assertEqual(read_json(lk.dir / "leader.json")["version"], lock.SENDER_VERSION)

# test_sender.py
def test_sender_stops_when_leadership_lost(self):
    # fake lk with held=True, still_leader returning False after first call; item queued
    # Sender(...).run() returns; FakeApi.calls == []
    ...

# test_leader.py
def test_worker_starts_sender_after_acquiring(self):
    # BotWorker with FakeApi, outbox item queued, run until FakeApi saw a sendMessage (deadline 5 s), then stop
    ...
def test_ended_topic_close_waits_for_outbox(self):
    # ended topic for s1 ended 60 s ago + outbox item for s1 → sweep makes no closeForumTopic call
    # same with ended 601 s ago → closeForumTopic called
    ...
```

- [ ] **Step 2: Run them and confirm they fail**

Run: `python -m unittest tests.tg.test_lock tests.tg.test_sender tests.tg.test_leader -v`
Expected: the four new tests FAIL.

- [ ] **Step 3: Implement** the interfaces above.

- [ ] **Step 4: Run the tests and confirm they pass, then run the full suite**

Run: `python -m unittest discover -s tests -t .`
Expected: `OK`.

- [ ] **Step 5: Commit**

```bash
git add telegram/bridge tests/tg
git commit -m "feat(telegram): leader runs the sender while it holds the poll lock"
```

---

### Task 6: Hooks queue instead of sending

**Files:**
- Modify: `telegram/hook.py` (`_notify`, `_send_finished`, `_send`, `_network`, `_Budgeted`, `BUDGET`, `CALL_TIMEOUT`, `_default_api`, imports), `telegram/bridge/topics.py` (delete the creating-marker code: `_claim_marker`, `TOPIC_CREATE_STALE`, `CREATE_MIN_BUDGET`, the marker block in `topic`, because only the sender creates topics now)
- Test: `tests/tg/test_hook_notify.py`, `tests/tg/test_topic_lifecycle.py`, `tests/tg/test_background_tasks.py`, `tests/tg/test_review_fixes.py`, `tests/tg/test_final_fixes.py`, `tests/tg/test_hardening.py`

**Interfaces:**
- Consumes: `outbox.put` (Task 2), `topics.label` (Task 3).
- Produces: hooks write, for Stop with `finished` true, `outbox.put(st, "finished", sid, text=, markup=, topic_id=s.get("topic_id"), label=, transcript_path=)`. For Stop with `finished` false, they write `outbox.put(st, "topic", sid, topic_id=..., label=..., transcript_path=...)`, but only when the session has no `topic_id` or its topic is closed or due a rename (`now - topic_renamed_at >= RENAME_EVERY`), so quiet turns don't flood the outbox. For Notification they write `"nudge"` (`text=`), or `"finished"` for the held reply. Every decision field written to the session file today (`last_stop_at`, `held_finished`, `last_nudge`, refs records) stays the same. One `blog.log` line per queued item: `queued <kind> <sid[:8]> <item name>`. `main()`'s `except BaseException` calls `blog.log_exc("hook <event>")` before it returns "" (that call is itself guarded).

- [ ] **Step 1: Rewrite the tests first.** For each test that asserted `api.calls` from a Stop or Notification hook:
  - assert the queued item instead (`outbox.pending(st)` holds one item of the expected kind and `text`, containing the same substrings as before);
  - move the "how it's sent" expectations (topic created then sendMessage; `msgmap` recorded; topic recovery; topics unsupported) to `tests/tg/test_sender.py`, with the same assertions, run through `sender.run_once`.

  Delete `test_slow_round_trip_still_delivers_finished` and `test_slow_network_stays_under_budget`. Add:

```python
def test_hooks_make_no_api_calls(self):
    # SessionStart, UserPromptSubmit, Stop (finished), Notification (idle, held), Stop (quiet), SessionEnd
    # each run with a FakeApi; every FakeApi.calls == []
    ...
def test_quiet_stop_with_open_topic_queues_nothing(self): ...
```

- [ ] **Step 2: Run them and confirm they fail**

Run: `python -m unittest tests.tg.test_hook_notify tests.tg.test_topic_lifecycle -v`
Expected: the rewritten tests FAIL (the hook still calls the API).

- [ ] **Step 3: Implement.** `_notify` ends after writing its item. No thread, no Api. `main()` no longer takes `api_factory` for Stop/Notification. Keep the parameter, because `_permission` still passes it on until Task 7.

- [ ] **Step 4: Run the full suite and confirm it passes**

Run: `python -m unittest discover -s tests -t .`
Expected: `OK`.

- [ ] **Step 5: Commit**

```bash
git add telegram/hook.py telegram/bridge/topics.py tests/tg
git commit -m "feat(telegram): Stop and Notification hooks queue to the outbox"
```

---

### Task 7: The waiter goes through the outbox

**Files:**
- Modify: `telegram/bridge/waiter.py` (`handle_permission`, `wait_for_answer`, `_close_and_edit`, `_edit`, remove `_net`, `_short`, `NET_TIMEOUT`), `telegram/hook.py` (`_permission`: delete `poll_fallback`, `FALLBACK_TIMEOUT`, `FALLBACK_SLACK`, and the `leader`/`lock` imports if unused), `telegram/bridge/leader.py` (module docstring: drop "The PermissionRequest hook also calls poll_once()")
- Test: `tests/tg/test_hook_waiter.py`

**Interfaces:**
- Consumes: `outbox.put` (Task 2).
- Produces: `waiter.POST_WAIT = 120`. The new signature is `handle_permission(payload, project, st, session, now=time.time, clock=time.monotonic, sleep=time.sleep) -> str` (no `api`, `poll_fallback`, `topic_fn` or `send_fn`). After `st.add_card` and rendering, it calls `outbox.put(st, "card", sid, card_id=, text=, markup=, topic_id=session.get("topic_id"), label=, transcript_path=)`. `wait_for_answer(st, card_id, deadline, session, clock, sleep, post_wait_until)` returns None with the outcome `"not sent"` when `post_wait_until` passes and the card still has no `message_id`. Every close (answer, expiry, terminal, unsupported, not sent) is followed by `outbox.put(st, "card_edit", sid, card_id=, outcome=)`, except "not sent", which has nothing to edit. The decision rules stay as they are: emit only after `st.close_card` returns True.

- [ ] **Step 1: Write the failing tests**

```python
def test_card_is_queued_not_sent(self):
    # run PermissionRequest hook in a thread; within 2 s the outbox holds one "card" item with the card_id;
    # write a claim (allow) and set the card's message_id → hook returns the allow decision;
    # outbox then holds a "card_edit" with outcome "allowed" (match decisions.outcome_for)
    ...
def test_card_not_posted_in_time_falls_back_to_terminal(self):
    # clock patched so POST_WAIT passes, no message_id ever set → returns "", card closed "not sent",
    # no card_edit queued
    ...
def test_waiter_makes_no_api_calls(self):
    # api_factory that raises if called; full allow flow still works
    ...
```

Rewrite the existing `test_hook_waiter.py` tests that drove `poll_fallback` or asserted `sendMessage`/`editMessageText` calls so they assert the queued items instead. Delete the fallback-poll tests, because the spec removes that feature.

- [ ] **Step 2: Run them and confirm they fail**

Run: `python -m unittest tests.tg.test_hook_waiter -v`
Expected: the new tests FAIL.

- [ ] **Step 3: Implement** the interfaces above.

- [ ] **Step 4: Run the full suite and confirm it passes**

Run: `python -m unittest discover -s tests -t .`
Expected: `OK`. `grep -n "telegram_api\|api.call\|Api(" telegram/hook.py telegram/bridge/waiter.py` prints nothing.

- [ ] **Step 5: Commit**

```bash
git add telegram/hook.py telegram/bridge/waiter.py telegram/bridge/leader.py tests/tg
git commit -m "feat(telegram): permission cards go through the outbox; no hook network calls"
```

---

### Task 8: `tg status`, install note, docs

**Files:**
- Modify: `telegram/tg.py` (`USAGE`, `_run`, new `cmd_status(out, now=None)`), `install.py` (the telegram install step), `telegram/CLAUDE.md`, `telegram/README.md`, `telegram/SETUP-GUIDE.md`
- Test: `tests/tg/test_tg_cli.py`, `tests/test_install.py`

**Interfaces:**
- Consumes: `outbox.stats` (Task 2), `lock.SENDER_VERSION` (Task 5), `proc.is_alive`, `fsutil.read_json`, `blog.LOG_NAME`.
- Produces: `cmd_status(out, now=None) -> int` (always 0). For each project in `projects.json` it prints:

```
<name>: leader <alive|none|old code: restart that session>, outbox <n> waiting[, oldest <m> min], last send: <outcome line or "none">
```

  - **alive:** `leader.json` pid is alive per `proc.is_alive(pid, start)` and `last_poll` is within 90 s.
  - **old code:** alive, but no `version` key. Shown only when the outbox count > 0, otherwise "alive".
  - **last send:** the last `send <project id> ` line in `bridge.log`, read from the tail, at most the last 64 KB.
- `install.py`: when the telegram tool was already installed and its files changed, print `"  ! telegram: restart open Claude Code sessions; until then replies wait in the outbox"`.

- [ ] **Step 1: Write the failing tests**

```python
def test_status_old_leader_with_waiting_items(self):
    # leader.json for a live pid (os.getpid(), proc.start_time(os.getpid())) without "version", last_poll now;
    # one outbox item → output contains "old code: restart that session" and "outbox 1 waiting"
    ...
def test_status_no_leader(self): ...  # no leader.json → "leader none"
def test_install_prints_restart_note_on_upgrade(self):
    # install telegram twice into a temp home after touching a source file between runs → second run's output has the note
    ...
```

- [ ] **Step 2: Run them and confirm they fail**

Run: `python -m unittest tests.tg.test_tg_cli tests.test_install -v`
Expected: the new tests FAIL.

- [ ] **Step 3: Implement**, then update the docs:
  - `telegram/CLAUDE.md`: add the rule "Only the leader's sender (`bridge/sender.py`) calls Telegram for sessions; hooks and the waiter write outbox items (`bridge/outbox.py`); there is no fallback sender." Change `monitor.log` → `bridge.log`, and delete the hook-budget wording.
  - `README.md` / `SETUP-GUIDE.md`:
    - troubleshooting points at `bridge.log` and `tg status`;
    - the upgrade note: "restart open sessions after installing";
    - a limit: "With no Claude Code session open for a bot, nothing is sent until one opens."
  - Record whether plugin monitors run under `claude -p`. Check it by starting `claude -p "say hi"` in a linked folder and looking for a `monitor.py` process with `tasklist` / `Get-CimInstance`. Write the result into the README limits.

- [ ] **Step 4: Run the full suite and confirm it passes**

Run: `python -m unittest discover -s tests -t .`
Expected: `OK`.

- [ ] **Step 5: Install and check by hand**

Run: `python install.py telegram`, restart the open sessions, then check each of these:
- a reply to a turn longer than 60 s arrives;
- a permission card arrives and its button works;
- `tg status` shows `leader alive, outbox 0 waiting`;
- `bridge.log` has `send ... ok` lines.

- [ ] **Step 6: Commit**

```bash
git add telegram/tg.py install.py telegram/*.md tests
git commit -m "feat(telegram): tg status, upgrade note, docs for the outbox"
```
