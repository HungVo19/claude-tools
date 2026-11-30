# Telegram bridge spikes

Spikes from Task 0, run on 2026-11-30 on Windows 11 with Claude Code 2.1.332 and the throwaway bot `@ct_spike_hung_bot`.

## S6: Telegram Bot API

**Verdict: pass.**

**Topics**
- `setMySettings(has_topics_enabled=true)` works. `getMe.has_topics_enabled` goes from `false` to `true`, and `allows_users_to_create_topics` becomes `true`.
- `createForumTopic(chat_id, name)` in the private chat returns `message_thread_id`.
- `sendMessage(message_thread_id=…)` posts into that topic.

**Surprise: a topic appears automatically.** With topics on, the user's first plain message created an implicit topic named "Hello". Telegram delivers it in two updates:
1. a service message with `forum_topic_created.is_name_implicit = true` and no text;
2. the text message itself.

Consequence: text in a topic that belongs to no session must fall back to the "only live session / which session?" rules. The router already does this. Service messages have no text, so the router ignores them.

**Every message in a topic carries `reply_to_message`.** It points at the topic's creation message. The router only reacts to replies whose target is a card, a reply prompt or a `msgmap` entry, so these implicit replies do nothing.

**Callback taps**
- A tap arrives as `callback_query`. It carries `data = "<card_id>:<action>"`, with `message.chat.id` and `message.message_thread_id` set.
- A tap that gets no `answerCallbackQuery` leaves the spinner running, and the user taps again. The router answers every tap exactly once.

**ForceReply**
- The reply arrives in the same thread.
- `reply_to_message.message_id` is the id of the prompt message.

**Two pollers (409)**
- Two concurrent long polls: the older one gets `409 Conflict: terminated by other getUpdates request`, and the newer one succeeds.
- This matches the tdlib server source.

**Bot's own messages.** The bot's own `forum_topic_created` comes back as an update `from` the bot. The sender check ignores it.

**Token file.** The user's `.env` file had a stray space inside the token. `tg add` rejects such a token with "Telegram rejected the token". A later improvement would be to strip whitespace inside a pasted token.

## S3: PermissionRequest answers

**Verdict: pass.**

The test hook was in exec form in the project's `settings.local.json`: `command` was `C:/Python312/python.exe`, and `args` was the script path.

**`AskUserQuestion`**
- `PermissionRequest` fires in both `default` and `auto` mode.
- The payload has `tool_input.questions[]`, with `question`, `header`, `options[{label, description}]` and `multiSelect`. There are no `permission_suggestions`.
- Returning `allow` with `updatedInput = {...tool_input, "answers": {question: label}}` works. Claude got: `Your questions have been answered: "Which colour…?"="Red"`.
- The terminal shows "Answered Claude's questions … Allowed by PermissionRequest hook".

**`ExitPlanMode`**
- `PermissionRequest` fires with `permission_mode = "plan"`. `tool_input` holds `plan` and `planFilePath`. There are no suggestions.
- Returning `allow` with `updatedInput = tool_input` and `updatedPermissions = [{"type":"setMode","mode":"default","destination":"session"}]` works. Claude got "User has approved your plan".
- The next `Write` asked for permission again, which shows the mode switch to `default` took effect.

**`permission_suggestions` shapes seen**
- On `Write`: `[{"type":"setMode","mode":"acceptEdits","destination":"session"}]`
- On a Bash `touch`: `[{"type":"addDirectories","directories":["D:\\…\\ct-spike"],"destination":"session"}, {"type":"setMode","mode":"acceptEdits","destination":"session"}]`
- No `addRules` entry was seen.
- Returning one suggestion as `updatedPermissions` was accepted, and the tool ran.

**Payload keys**
- Every hook payload has: `cwd`, `effort`, `hook_event_name`, `permission_mode`, `prompt_id`, `scratchpad_dir`, `session_id`, `tool_input`, `tool_name` and `transcript_path`.
- `permission_suggestions` appears only when Claude Code has suggestions.

**No prompt for safe commands.** `echo` never prompts, not even in `default` mode, because it is treated as safe.

## S4: answering at the terminal while the hook waits

**Verdict: pass, with one key fact.**

| Terminal answer | Waiting hook process | Events after |
|---|---|---|
| Yes | **Not** signalled. It kept running until the session exited. | `PostToolUse` for that tool, then `Stop` |
| No | **Killed** within about 1 s | **No** `PostToolUseFailure`, no `Stop`; the next event was the user's next prompt |
| Esc | **Killed** within about 1 s | No events |

What this means for the design:
- **Yes at the terminal:** the card closes through the matching `PostToolUse` (session, agent, tool and input hash). The orphaned waiter then sees "closed" and exits.
- **No / Esc at the terminal:** the card closes through the leader's "waiting hook gone" sweep. This confirms the review finding that `Stop` does not fire after a deny.
- **Late output:** never seen. Allowed waiters ended when the session exited, and denied waiters were killed.

## S1: plugin monitor

**Verdict: pass. Phase 3 goes ahead as designed. Fallback C is not needed.**

**Setup**
- A throwaway plugin was loaded with `claude --plugin-dir <dir>`, so nothing was installed.
- `monitors/monitors.json`:
  ```json
  [{"name","command","description"}]
  ```
- The command was `C:/Python312/python.exe "${CLAUDE_PLUGIN_ROOT}/mon.py"`.
- `claude plugin validate` passed.

**How the monitor runs**
- It runs through **Git Bash**. Its parent chain is `bash.exe → bash.exe → bash.exe → claude.exe → …`, and `SHELL` is Git Bash.
- `claude.exe` is the ancestor that matters, so `proc.ancestors()` matched against `sessions/*.json` will find it.
- The monitor inherits `CLAUDE_CONFIG_DIR` from the session.

**Waking an idle session**
- Printing a line at an idle prompt starts a new turn.
- The terminal shows `● Monitor event: <line> · <monitor description>`.
- Claude acted on `Telegram reply from the user [abc123]: reply with exactly the word PINEAPPLE` and answered "PINEAPPLE".
- The status bar shows "1 monitor still running".

**The secret code works**
- A line with the wrong code (`[zzz999]`) was refused. Claude said it did not come from the user.
- The code came from the `SessionStart` hook's `additionalContext`.

**A line during an open permission dialog**
- The dialog was **not** cancelled.
- After the user answered Yes, the tool ran, and Claude then handled the queued line ("BANANA").
- The "hold text while a card is open" rule is kept anyway, for clear ordering.

**`/clear`**
- The same monitor process keeps running and is not restarted.
- After `/clear`, a line with the code was obeyed ("MANGO"). The `SessionStart(clear)` hook re-announced the code.

**Exit**
- The monitor process was killed within about 1 s of `/exit`.
- A monitor started by an earlier failed launch had already died within about 5 s.

## S7: `/new` launch

**Verdict: pass.**

**Breaking away from the session's job**
- `subprocess.Popen(["wt.exe", "new-tab", "-d", <dir>, "--title", <t>, <python>, <launch.py>, "--run", <job>], creationflags=DETACHED_PROCESS | CREATE_BREAKAWAY_FROM_JOB)` works from inside a Claude session.
- Breakaway was **allowed**.
- The tab outlived the launching process.

**The tab inherits the caller's environment**
- It got the caller's `CLAUDE_CONFIG_DIR` (this session's account) and `CLAUDECODE=1`.
- This confirms the design's second stage. `launch.py --run`, running inside the tab, must clean the environment and set the chosen account.

**The prompt survives intact**
- The prompt `a & b "c" ; %PATH%` travelled through the job file unchanged.

## S8: transcripts

**Verdict: pass.**

**Where transcripts live**
- `<config dir>/projects/<encoded cwd>/<sessionId>.jsonl`.
- The encoded folder name replaces `:`, `\` and `/` with `-`. For example, `D:\projects\personal\ct-spike` becomes `D--projects-personal-ct-spike`.
- Don't decode folder names. Read `cwd` from the records instead.

**Record types**
- Each line is one JSON record with a `type` field.
- Records useful for `/resume`:
  - `user` / `assistant`: carry `cwd`, `sessionId`, `timestamp`, `gitBranch`, `isSidechain`.
  - `ai-title`: holds `aiTitle`, the generated title.
  - `last-prompt`: holds `lastPrompt`.
  - `custom-title`: not seen in this sample. It is presumably the `/rename` title. Treat it as optional.

**Title preference:** custom title, then `aiTitle`, then the first user `message.content` string, then `lastPrompt`.

**Timestamp:** use the file's modification time.

**Session id:** the filename stem equals `sessionId`.

**Not tested here:** `claude --resume <id>` under a chosen `CLAUDE_CONFIG_DIR`. It is a documented CLI flag, and the live check for Task 16 covers it.

## Checkpoint verdicts

| Spike | Result | Effect on the plan |
|---|---|---|
| S1 | pass | Tasks 13–14 go ahead as written. The monitor command runs through Git Bash. |
| S3 | pass | Questions and plans are answerable from the phone, in both auto and default modes. |
| S4 | pass | The design already covers both terminal paths: `PostToolUse` on Yes, and waiter death on No/Esc. |
| S5 | not run separately | Covered by `test_lock` (subprocess kill and re-acquire). Measured live during the Phase 3 check. |
| S6 | pass | Topics, callbacks, ForceReply and 409 all behave as designed. |
| S7 | pass | Task 15 follows the design. The second-stage environment cleaning is required. |
| S8 | pass | Task 16 reads `cwd` from the records, `ai-title.aiTitle`, the first user prompt, and mtime. |
