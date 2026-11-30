# Claude Code Telegram bridge

Research date: 2026-11-30. Machine: Windows 11, `claude --version` prints `2.1.332 (Claude Code)`, which is also the newest release in the changelog (25 November 2026) ([changelog](https://code.claude.com/docs/en/changelog)).

## Summary

Nothing first-party does the whole job. The best fit is a small bridge built from the standard library and owned by this repo. A `PermissionRequest` hook answers permission prompts, `AskUserQuestion` and plan approval from Telegram. A `Stop` hook reports finished turns. One local daemon owns the Telegram bot. It posts free-text replies into the original session's **inbox named pipe**, which starts a new turn in that session. Every part of this is a documented extension point except three behaviours that still need hands-on spikes on Windows:

1. posting to the named pipe from Python;
2. what happens to a pending prompt when the hook and the local dialog race;
3. whether `PermissionRequest` carries `AskUserQuestion` answers.

The official Telegram **Channels** plugin is not the whole answer. It has to be launched per session with `--channels`, it needs Bun, it is a research preview, and only one session per bot can poll. Its permission-relay protocol is the cleanest design available, though, and worth adopting once channels leave preview.

Evidence labels: **[D]** official docs or changelog · **[S]** source code (the plugin repo, or strings in the installed `claude.exe` 2.1.332 binary) · **[R]** secondary reports (issues, third-party repos) · **[I]** inference · **[U]** unverified, needs a spike.

---

## 1. Which mechanisms reach a running interactive session

| Mechanism | Outbound notify | Inbound reply | Lands in the ORIGINAL session | Notes |
|---|---|---|---|---|
| `PermissionRequest` hook (waiter) | Yes | Allow/deny, deny-with-message, `updatedInput` (question answers, plan approval) | Yes | Races the local dialog in the main session [R][S]; see §2.4 |
| `Stop` hook | Yes ("finished") | Only via `decision:"block"` + `reason` (holds the turn open) | Yes | `reason` reaches Claude as hook feedback, not as a user prompt [D] [hooks](https://code.claude.com/docs/en/hooks#stop-decision-control) |
| `Notification` hook | Yes, but delayed (~6 s / ~60 s) | No: "can't block or modify notifications" [D] | n/a | Fallback for prompts with no `PermissionRequest` (sandbox network prompts) [D] [hooks](https://code.claude.com/docs/en/hooks#notification) |
| `SessionStart` / `SessionEnd` hooks | Registration only | No | n/a | `SessionStart` sees the inbox socket and token env vars [D] [cross-session](https://code.claude.com/docs/en/cross-session-messaging#the-sessions-inbox-socket) |
| `PreToolUse` hook | Possible | Allow + `updatedInput` answers `AskUserQuestion`/`ExitPlanMode` [D] | Yes | Blocking: no local dialog while it waits [I]. Only useful for headless or `defer` [D] [hooks](https://code.claude.com/docs/en/hooks#tools-that-require-user-interaction) |
| `asyncRewake` hook | Yes | Exit 2 → stderr shown to Claude as a system reminder, wakes an idle session [D] | Yes | `timeout` still enforced; needs exit 2 [D] [hooks](https://code.claude.com/docs/en/hooks#run-hooks-in-the-background). Honoured on `Stop`? [U] |
| **Inbox socket / named pipe** | No | Free text; starts a new turn if idle, read between tool calls if busy [D] | **Yes** | "can't answer a pending permission prompt" [D] [cross-session](https://code.claude.com/docs/en/cross-session-messaging#how-a-session-treats-an-incoming-message) |
| Remote Control + Claude mobile app | Native push ("Push when actions required" for prompts and questions) [D] | Messages, permission prompts, `AskUserQuestion` [D] | Yes | **Per claude.ai account**; subscription only; transcript stored on Anthropic servers [D] [remote-control](https://code.claude.com/docs/en/remote-control) |
| Channels (official Telegram plugin) | Claude's own replies + relayed tool approvals | Chat text, Allow/Deny buttons, `yes <id>` | Yes, if launched with `--channels` | Research preview; one poller per bot (§4) [D][S] |
| Agent SDK / `claude -p` (`canUseTool`, `--permission-prompt-tool`, `defer`) | Yes | Yes | **No**: only sessions the wrapper starts. `defer` is ignored in interactive sessions [D] [hooks](https://code.claude.com/docs/en/hooks#defer-a-tool-call-for-later) | Resuming a session that is also open interactively is unsafe [D] [sessions](https://code.claude.com/docs/en/sessions) |
| Wrappers (Happy, HAPI, ccgram PTY injection) | Yes | Yes | Only sessions started through the wrapper | [R] [slopus/happy](https://github.com/slopus/happy), [tiann/hapi](https://github.com/tiann/hapi), [jsayubi/ccgram](https://github.com/jsayubi/ccgram) ("keystroke injection") |
| `claude agents --json` | State only (`state`, `status`, `waitingFor`) | No | n/a | "the supported way to read session state from outside Claude Code" [D] [agent-view](https://code.claude.com/docs/en/agent-view); per config dir [D] |

Only three rows pass all three tests for an unmodified interactive session: hooks plus the inbox, Remote Control, and Channels. Hooks plus the inbox is the only one that is independent of both the claude.ai account and the launch command [I].

---

## 2. Hook facts the design depends on

### 2.1 Identifying the main conversation, subagents and background tasks

- `agent_id` is the "Unique identifier for the subagent or in-process teammate the hook fires in". `agent_type` is also present for `--agent` sessions, so filter on `agent_id`, not on `agent_type` [D] [hooks § common input](https://code.claude.com/docs/en/hooks#common-input-fields).
- Tool events (`PreToolUse`, `PermissionRequest`, …) inside subagents fire the same hooks and carry `agent_id`/`agent_type` [D] [hooks § locations](https://code.claude.com/docs/en/hooks#hook-locations). A measured `PermissionRequest` from a background subagent carried `agent_id` [R] [#82150](https://github.com/anthropics/claude-code/issues/82150).
- `Stop` "Runs when the main Claude Code agent has finished responding" and does **not** run after a user interrupt. API errors fire `StopFailure` instead [D] [hooks § Stop](https://code.claude.com/docs/en/hooks#stop). Subagents fire `SubagentStop` [D].
- `Stop` input carries `background_tasks[]` with `type` in {`shell`, `subagent`, `monitor`, `workflow`, `teammate`, `cloud session`, `MCP task`}, plus `status`, `description`, and `session_crons[]`, so a hook can tell "done" from "paused waiting for background work" [D] [hooks § Stop input](https://code.claude.com/docs/en/hooks#stop-input). The repo's filter (skip when a `subagent` task is `running`) matches this. **[I]** Consider also skipping `workflow` and `teammate` tasks that are running, because Claude resumes when they finish.
- `idle_prompt` is not sent while a background subagent is still running [D] [hooks § Notification](https://code.claude.com/docs/en/hooks#notification).

**Rule for the bridge [I]:** notify on main-session `Stop` with no running subagent, workflow or teammate tasks, and on every `PermissionRequest`, including those with `agent_id`, since a subagent's `PermissionRequest` means it is blocked on the user. Label subagent cards with `agent_type`.

### 2.2 PermissionRequest input and output

- Input: common fields plus `tool_name`, `tool_input`, an optional `permission_suggestions[]` and, for MCP tools, `mcp_server`. There is no `tool_use_id` [D] [hooks § PermissionRequest input](https://code.claude.com/docs/en/hooks#permissionrequest-input).
- Output: `hookSpecificOutput.decision` = `{behavior: "allow"|"deny", updatedInput?, updatedPermissions?, message? (deny), interrupt? (deny)}`. Exit code 2 is not a decision here [D] [hooks § decision control](https://code.claude.com/docs/en/hooks#permissionrequest-decision-control).
- Since v2.1.300, `updatedInput` "is now validated like Claude's own input: unknown keys are dropped, and input the tool rejects denies the call" [D] [changelog](https://code.claude.com/docs/en/changelog).
- It fires only when a dialog would appear, not for a sandboxed command's network request (use `permission_prompt` for that) [D].
- `Notification`/`permission_prompt` waits about 6 s, and each keystroke defers it. `PermissionRequest` fires immediately [D].

### 2.3 Answering AskUserQuestion and ExitPlanMode

- `AskUserQuestion` input is `questions[]` (`question`, `header`, `options[{label, description}]`, `multiSelect`). The answer is `answers: {"<question text>": "<label>"}`, with multi-select labels joined by commas. "Claude doesn't set this field; supply it via `updatedInput`" [D] [hooks § AskUserQuestion](https://code.claude.com/docs/en/hooks#askuserquestion). Free text as the value is documented for the SDK callback [D] [SDK user input](https://code.claude.com/docs/en/agent-sdk/user-input). For hooks it is [I].
- "Returning `allow` alone is not sufficient for these tools". Echo `questions` and add `answers` [D] [hooks § tools that require user interaction](https://code.claude.com/docs/en/hooks#tools-that-require-user-interaction). The verbatim example uses `PreToolUse`. `PermissionRequest`'s `updatedInput` row says "`AskUserQuestion` and `ExitPlanMode` need this field" [D].
- `ExitPlanMode`: Claude Code injects `plan` and `planFilePath` into `tool_input` [D]. The official `PermissionRequest` example approves it with `updatedInput: .tool_input`. "The hook path always keeps the current conversation: it can't clear context … the way the dialog can" [D] [hooks guide](https://code.claude.com/docs/en/hooks-guide). To reject with feedback, return `deny` + `message` [I].
- `AskUserQuestion` is in the list of actions no mode auto-approves, so questions still reach the user in `auto`/`bypassPermissions` [D] [permission modes](https://code.claude.com/docs/en/permission-modes#actions-no-mode-auto-approves).
- That `PermissionRequest` fires for `AskUserQuestion` in interactive sessions is [R]: the repro in [#15433](https://github.com/anthropics/claude-code/issues/15433) and the third-party [claude-remote-approver](https://github.com/yuuichieguchi/claude-remote-approver) rely on it. **Spike S3.**

### 2.4 Timeouts, the race, and orphans

- Default `timeout` is **600 s** for command/http/mcp_tool hooks. On timeout "discarding the hook's output … a timed-out hook renders no decision" [D] [hooks § timeouts](https://code.claude.com/docs/en/hooks#timeouts). **No maximum is documented** [D, absence]. A third party runs `timeout: 86400` [R] [#82150](https://github.com/anthropics/claude-code/issues/82150). The default rose from 60 s to 10 min in v2.1.3 [D].
- **Main session: the hook races the dialog.** An Anthropic contributor wrote: "We asynchronously execute the `PermissionRequest` hook and display the UI to the user while the hook runs. This allows … the hook to send a Slack notification and wait for the user to approve … via either the CLI or a Slack response" [R, maintainer] [#12176](https://github.com/anthropics/claude-code/issues/12176). The official docs state "whichever decides first applies" only for `--permission-prompt-tool`/`canUseTool` hosts [D] [hooks § PermissionRequest](https://code.claude.com/docs/en/hooks#permissionrequest).
- **Background subagents: the hook is awaited before the dialog**, so a waiting hook hides the local prompt [R] [#82150](https://github.com/anthropics/claude-code/issues/82150) (open). The flag it names, `awaitAutomatedChecksBeforeDialog`, is still present in the 2.1.332 binary [S, local strings]. Foreground subagents are [U].
- A local answer does **not** terminate the waiting hook process. The issue was closed as not planned [R] [#15433](https://github.com/anthropics/claude-code/issues/15433). There is no "permission resolved" event [I].
- `onFailure: "block"` on `PermissionRequest` turns a failure or timeout into a deny. Never set it [D] [hooks § block on failure](https://code.claude.com/docs/en/hooks#block-the-action-when-a-hook-fails).
- `SessionEnd` has a shared 1.5 s budget [D]. `SessionStart` runs in the background on interactive start, and the first response waits for it [D] [hooks § SessionStart](https://code.claude.com/docs/en/hooks#sessionstart).
- `asyncRewake`: "Claude Code still enforces `timeout` on a hook you run with `asyncRewake`". Exit 2 "wakes Claude immediately even when the session is idle" [D] [hooks § async](https://code.claude.com/docs/en/hooks#run-hooks-in-the-background).
- `Stop` block: 8-continuation cap (`CLAUDE_CODE_STOP_HOOK_BLOCK_CAP`). `additionalContext` is an alternative to `decision:block` [D] [hooks § Stop decision](https://code.claude.com/docs/en/hooks#stop-decision-control).

---

## 3. The inbox socket (named pipe on Windows)

| Fact | Evidence |
|---|---|
| Every session binds an inbox with nothing to enable (native Windows ≥ v2.1.234). `-p` sessions bind one too; `--bare` sessions do not | [D] [cross-session](https://code.claude.com/docs/en/cross-session-messaging) |
| The path and token reach hooks as `CLAUDE_CODE_MESSAGING_SOCKET` / `CLAUDE_CODE_MESSAGING_TOKEN`, exported before `SessionStart`. Each session exports its own; settings `env` can't set them | [D] [env-vars](https://code.claude.com/docs/en/env-vars) |
| First line `{"type":"auth","token":"<token>"}` is **required on native Windows**; otherwise the connection is closed | [D] [cross-session § inbox](https://code.claude.com/docs/en/cross-session-messaging#the-sessions-inbox-socket) |
| **Frame format:** newline-delimited JSON. After the auth line, `{"type":"user","message":{"role":"user","content":"<text>"}}`. The binary's own debug recipe: `c.write(JSON.stringify({type:'auth',token:…})+'\n'+JSON.stringify({type:'user',message:{role:'user',content:'hello'}})+'\n')` | [S] (2.1.332 strings); [R] [#93720](https://github.com/anthropics/claude-code/issues/93720) |
| Windows pipe path form: `\\.\pipe\LOCAL\cc-msg-<32 hex>`. Each config dir's `sessions/<pid>.json` lists `messagingSocketPath`, `sessionId`, `cwd`, `status` (`idle`/`busy`), `name` | [S]/local observation; undocumented, don't depend on it [U] |
| A connection must send a complete line within 30 s (since v2.1.243) | [D] |
| **Own-child delivery:** with no `crossSessionInbound` value set, a message verified as coming from the session's own children is delivered, even in bypass mode. "On native Windows, that token is the only way Claude Code verifies an own-child message", so a daemon that saved the token from `SessionStart` qualifies [D] (the doc defines verification by token, not by process) | [D]; behaviour after `/clear` [U] |
| `crossSessionInbound: hold`/`refuse` overrides this. Held messages show an approval dialog (v2.1.332 added "Always deliver") | [D] [changelog](https://code.claude.com/docs/en/changelog) |
| Limits: about 1 M characters per message; bursts refused; repeated identical messages dropped; at most 50 queued; plain text only; slash commands are not executed | [D] |
| Cannot answer a pending permission prompt; cannot change config | [D] |
| Claude sees it as "Another Claude session sent a message: … This came from another Claude session — not typed by your user …". In the terminal and the Remote Control app the full boilerplate renders | [S] strings; [R] [#93720](https://github.com/anthropics/claude-code/issues/93720) |
| **A post that arrives while a permission prompt is open cancels the prompt**, and the tool result reads as a user rejection | [R] [#93720 comment](https://github.com/anthropics/claude-code/issues/93720) (v2.1.270, macOS) |
| `CLAUDE_CODE_SUBPROCESS_ENV_SCRUB=1` probably strips the token from hooks: the name is in the binary's scrub list | [S]/[I] |
| WSL 2 and native Windows sessions can't reach each other | [D] |

**[I]** Python 3 on Windows can probably write to the pipe with `open(r'\\.\pipe\LOCAL\cc-msg-…', 'r+b', buffering=0)`. It is untested here, because posting into a live session would change the user's real conversation. **Spike S1.**

---

## 4. The Channels Telegram plugin

Sources: [channels](https://code.claude.com/docs/en/channels), [channels reference](https://code.claude.com/docs/en/channels-reference), [plugin README](https://github.com/anthropics/claude-plugins-official/tree/main/external_plugins/telegram), [server.ts](https://github.com/anthropics/claude-plugins-official/blob/main/external_plugins/telegram/server.ts) (last change 2026-08-13, "v0.0.7 reliability rollup").

| Topic | Finding |
|---|---|
| Covers | Inbound DMs into the session as `<channel>` events; `reply`/`react`/`edit_message` tools; photo download; **permission relay** with inline **See more / Allow / Deny** buttons and `yes <id>` text [S] |
| Relay semantics | Terminal and phone both live; "Claude Code applies whichever answer arrives first and closes the other". Covers tool-use approvals only; "Project trust and MCP server consent dialogs don't relay". The 5-letter IDs skip `l` [D] |
| Questions and plans | Not documented as relayed. In `-p` mode "multiple-choice questions and plan mode approval are disabled" [D]. Interactive [U] |
| "Finished" notification | None. Claude only messages Telegram if it decides to call `reply` [D][I] |
| Launch | Every session needs `claude --channels plugin:telegram@claude-plugins-official`. Bun required. Research preview, and "flag syntax and protocol contract may change". Team/Enterprise need `channelsEnabled` [D] |
| Concurrency | "Telegram allows exactly one getUpdates consumer per token" [S]. A second session gets 409 and retries; after 8 attempts it stops polling [S]. Its stale-poller kill uses `ps -p`, which is absent on native Windows [S, I]. **One bot per concurrent session.** README: "point `TELEGRAM_STATE_DIR` at a different directory per instance" [D] |
| Multi-account | State dir = `$TELEGRAM_STATE_DIR` or `$CLAUDE_CONFIG_DIR/channels/telegram`, so token, pairing and allowlist are kept per config dir [S]. Telegram itself is account-independent [I] |
| Custom channel | Needs `--dangerously-load-development-channels` during the preview [D] |

**Verdict [I]:** not the whole answer (per-launch flag, Bun, one bot per session, no "finished" event, no question or plan relay). It does make a good **base for later**: a small stdlib-Python channel server per session that forwards to the shared daemon would get first-answer-wins relay, with Claude Code closing the losing side and no orphan hooks. That only becomes practical when custom channels no longer need the development flag.

---

## 5. Telegram Bot API facts (API 10.5, 22 Nov 2026)

| Fact | Source |
|---|---|
| `getUpdates` long polling: `timeout` in seconds; `offset` confirms updates; "recalculate offset after each server response"; doesn't work while a webhook is set | [D] [Bot API § getUpdates](https://core.telegram.org/bots/api#getupdates) |
| Updates are kept up to **24 hours** | [D] [Bot API § getting updates](https://core.telegram.org/bots/api#getting-updates) |
| One poller per token: a second gets **409 Conflict**. Not stated in the API page | [S] [plugin server.ts](https://github.com/anthropics/claude-plugins-official/blob/main/external_plugins/telegram/server.ts) |
| `callback_data` is **1–64 bytes**; clients show a spinner until `answerCallbackQuery` | [D] [InlineKeyboardButton](https://core.telegram.org/bots/api#inlinekeyboardbutton) |
| Message text is **1–4096 characters** after entity parsing | [D] [sendMessage](https://core.telegram.org/bots/api#sendmessage) |
| `ForceReply` opens a reply box; the reply carries `reply_to_message` | [D] [ForceReply](https://core.telegram.org/bots/api#forcereply) |
| **Topics in private chats**: 9.3 (31 Dec 2025) added `message_thread_id` in private chats; 9.4 (9 Feb 2026) lets bots `createForumTopic` there. **10.5 adds `setMySettings`** to switch private-chat topic mode, a topic sidebar and `callback_query_mode` from the API | [D] [API changelog](https://core.telegram.org/bots/api-changelog) |
| Rate limits: avoid more than 1 msg/s per chat (429 beyond); 20/min in groups; ~30/s broadcast | [D] [Bots FAQ](https://core.telegram.org/bots/faq#my-bot-is-hitting-limits-how-do-i-avoid-this) |
| File send limit 50 MB | [D] [Bots FAQ](https://core.telegram.org/bots/faq) |

---

## 6. Multiple accounts

- Nothing first-party merges sessions across claude.ai accounts. Remote Control: "a session it starts appears only in your own account's Claude apps" [D] [remote-control](https://code.claude.com/docs/en/remote-control#enable-remote-control-for-all-sessions). Agent view runs one supervisor per config dir [D] [agent-view](https://code.claude.com/docs/en/agent-view). `CLAUDE_CONFIG_DIR` is documented for "running multiple accounts side by side" [D] [env-vars](https://code.claude.com/docs/en/env-vars).
- The mobile app now switches between accounts. An Anthropic contributor closed [#36151](https://github.com/anthropics/claude-code/issues/36151) on 2026-11-28 ("now available in the Claude mobile apps") [R]. No official doc covers push delivery for the non-active account [U].
- Cross-session messaging on one machine is per OS user, not per account [I from [cross-session](https://code.claude.com/docs/en/cross-session-messaging)]. The listing shows "Your other local sessions … on the same machine" [D]. Whether sessions of different config dirs list each other is [U].
- The bridge is account-agnostic by construction: hooks are installed into every config dir by `install.py`, and one bot and one daemon serve them all [I].

---

## 7. Windows-specific gotchas

1. **Exec form.** On Windows, exec form needs `command` to be a real `.exe` [D] [hooks § exec form](https://code.claude.com/docs/en/hooks#exec-form-and-shell-form). Write `sys.executable` (absolute `python.exe`) as `command`, and pass the script and config dir in `args`. `install.py`'s `PY = "python"` / `"py -3"` would fail in exec form [I].
2. **Without Git Bash**, a shell-form `PermissionRequest` hook that fails or **times out** blocks the call [D] [hooks § Windows without Git Bash](https://code.claude.com/docs/en/hooks#failed-hooks-on-windows-without-git-bash). Use exec form plus `"onFailure": "continue"`. Git Bash is installed on this PC, but users of the zip may not have it.
3. The pipe needs the auth line, and there is no process-based own-child check [D].
4. Python's stdout is not UTF-8 by default when piped on Windows. Emit ASCII-escaped JSON (`json.dumps(..., ensure_ascii=True)`) or reconfigure stdout [I].
5. The plugin's stale-poller cleanup uses `ps` [S], and the official plugins need Bun [D].
6. File modes: `chmod 600` means little on NTFS. Keep secrets under the user profile, whose ACL is already per user [I].
7. A background process started by a hook must have its stdio redirected, or the hook takes up to 10 s to finish [D] [hooks § background process](https://code.claude.com/docs/en/hooks#hooks-that-start-a-background-process). Spawn the daemon with `DETACHED_PROCESS` and devnull handles [I].
8. Sleep or hibernate suspends hooks and the daemon. Telegram keeps taps for 24 h [D], but hooks past their timeout are gone [I].
9. PowerShell 5.1 startup is slow, and the existing `notify.ps1` takes about 1–2 s to walk the process tree [I]. A Python bridge hook is a new Windows-side Python hook. This departs from the repo's "Windows hook = PowerShell" convention, though Python is already required.

---

## 8. Conflicts with the repo rule "Hooks always exit 0 within 15 s"

| Hook | Conflict | Proposed handling |
|---|---|---|
| `PermissionRequest` waiter | Must wait minutes to hours, so its `timeout` has to be far above 15 s | Explicit `timeout` (e.g. 3600), an internal deadline below it, always exit 0, print nothing on error, `onFailure: "continue"`. In the main session the local dialog stays usable [R][S] |
| `PermissionRequest` with `agent_id` (background subagent) | Waiting hides the local dialog [R] | Short wait (e.g. 120 s), then exit 0 with no decision so the dialog appears. The card says "answer at terminal" |
| `asyncRewake` fallback (only if S1 fails) | Requires **exit 2** and a long life | Avoid. Prefer the inbox pipe |
| All other bridge hooks | none | Fire and forget in under 2 s. `SessionEnd` under 1.5 s [D] |

Suggested rule text: "Notification-class hooks exit 0 within 15 s. Waiter hooks are a named exception: explicit `timeout`, own shorter deadline, exit 0, never emit a decision on error, never set `onFailure: block`."

---

## 9. Security

- **The Telegram account becomes a keyboard on the PC.** Anthropic's own wording: "Anyone who can reply through the channel can approve or deny tool use in your session" [D] [channels § security](https://code.claude.com/docs/en/channels#security). Allowlist exactly one numeric user id, captured with a PC-initiated pairing code. Turn on Telegram two-step verification [I].
- Bot chats are cloud chats, not end-to-end encrypted [D] [Telegram FAQ](https://telegram.org/faq). Send minimal content and redact secrets. Claude Code's own relay masks credentials since v2.1.234 [D] [channels-reference](https://code.claude.com/docs/en/channels-reference#permission-request-fields), and the bridge should do the same [I].
- `callback_data` should be opaque random ids that map to a pending record bound to `(config_dir, session_id, agent_id, hash(tool_name+input))`. Make ids single-use with expiry, because the 24 h retention means stale taps arrive [I].
- No remote "always allow" for `Bash`/`PowerShell`. Keep a deny-list of patterns that stay terminal-only [I].
- The inbox token is a capability to inject prompts. Keep it in the daemon's memory or a user-only file and never log it [I]. Text injected through the inbox is labelled as from another session, and Claude is instructed it cannot approve anything [D]. That limits the damage from a spoofed message, but it also weakens real instructions [I].
- The daemon's loopback API should bind to 127.0.0.1 with a shared secret [I].
- Org accounts: `allowManagedHooksOnly` blocks user hooks [D] [settings](https://code.claude.com/docs/en/settings-reference#allowmanagedhooksonly), and `crossSessionInbound: refuse` blocks injection [D].

---

## 10. Recommended architecture

```
 Telegram app (one private chat with the bot; one topic per session)
        ^ push                 | taps / text replies
        |                      v           (HTTPS, outbound only)
 +---------------------------- PC ----------------------------------+
 | tgbridge daemon (Python stdlib, one per PC, auto-spawned)         |
 |  - getUpdates long-poll loop + rate-limited sender                |
 |  - 127.0.0.1 HTTP API (shared secret)                             |
 |  - state: sessions, pending cards, offset (sqlite3/json)          |
 |       ^ register / wait                 | free text              |
 |       |                                 v                        |
 | hook.py (exec form, every config dir)   session inbox named pipe |
 |       ^ stdin JSON + env                (auth line + user frame)  |
 | claude sessions: any project, any account                        |
 +-------------------------------------------------------------------+
```

| Event | Mode | Action |
|---|---|---|
| `SessionStart` | fire and forget | Register `(config_dir, session_id, cwd, pid, socket, token, title)`; re-key on `clear`/`resume`/`fork` |
| `PermissionRequest` `*` | waiter | Send a card: Allow / Deny / Deny with note. For `AskUserQuestion`: one button per option, plus "type an answer" via ForceReply. For `ExitPlanMode`: plan excerpt plus `.md` document, with Approve / Reject with feedback. Return a `decision` |
| `Stop` | fire and forget | Main session only (no `agent_id`, no running subagent/workflow/teammate): "finished" card with an excerpt of `last_assistant_message` |
| `Notification` `permission_prompt`, `elicitation_dialog`, `elicitation_url_dialog` | fire and forget | Notify-only fallback ("answer at terminal or Remote Control") when no matching `PermissionRequest` card exists |
| `PostToolUse`, `PermissionDenied`, `UserPromptSubmit`, `Stop` | fire and forget | Evidence that a pending card was resolved locally: release the waiter, edit the card to "answered at terminal" |
| `SessionEnd` | under 1.5 s | Close the topic's cards |

**Reply routing:** button tap → pending id. ForceReply answer → `reply_to_message` → pending id. Plain text in a session topic → if a card is pending, a deny with `message` (Claude sees it "why") [I]; otherwise post it to that session's inbox, which starts a new turn [D]. Never post to the inbox while a permission card is pending, because of the cancel bug [R].

---

## 11. Phased plan

| Phase | Scope | Gate |
|---|---|---|
| 0 Spikes | S1–S8 below, run with throwaway scripts against a test session | Go/no-go per mechanism |
| 1 One-way feed | Daemon + pairing + topics; `SessionStart`/`Stop`/`Notification`/`SessionEnd`; installer markers `REMOTE_MARKERS`; all under 15 s | Labelled message per waiting state, all accounts; second install reports "no change" |
| 2 Approvals | `PermissionRequest` waiter, cards, single-use ids, local-resolution detection, subagent short wait; amend the CLAUDE.md rule | Allow/deny from the phone resume the right session; local answer still wins; no orphan processes |
| 3 Questions + plans | `AskUserQuestion` answers, `ExitPlanMode` approve/reject | Answers land in the originating session |
| 4 Free text | Inbox posting, hold-while-pending | Text in a topic starts a turn in that session, idle or busy |
| 5 Hardening | Redaction, risk tiers, rate limiting, sleep recovery, uninstall, version-tested warning | Installer test in a throwaway home passes |

### Spikes still needed

| # | Question |
|---|---|
| S1 | Can stdlib Python write auth line + `{"type":"user",…}` to `\\.\pipe\LOCAL\cc-msg-…` on 2.1.332? Is the token still valid after `/clear`, `/resume`, compaction? Bypass mode? Does a post during an open prompt still cancel it? |
| S2 | Main-session race on Windows: does a local answer leave the hook process orphaned? Is late hook output ignored? Is `timeout: 3600` accepted? |
| S3 | Does `PermissionRequest` fire for `AskUserQuestion`, and does `updatedInput.answers` (single, multi, free text) survive the v2.1.300 validation? `ExitPlanMode` approve and deny-with-message |
| S4 | Subagents: foreground vs background ordering; is `agent_id` present on `Notification`? |
| S5 | Telegram: private-chat topics via `setMySettings`, ForceReply inside topics, callback queries in topics, push latency |
| S6 | Remote Control + hook in the same session: does a hook-approved prompt clear on the phone? |
| S7 | Does the inbox listing see sessions of other config dirs, and does the token from a different account's session work? |
| S8 | (Fallback only) Is `asyncRewake` honoured on `Stop`? |

---

## 12. Feature suggestions

1. **Session dashboard command** (`/sessions` in the bot): merge `claude agents --json` per config dir [D] with the daemon registry. Show account, project, state and `waitingFor`.
2. **Quick-reply buttons** on "finished" cards: "continue", "run tests", "commit", "summarize diff". Each posts canned text to the inbox.
3. **Usage alerts**: reuse `statusline`'s 5h/7d usage cache. Forward the `quota_auto_resume_*` notifications [D] and `StopFailure` (API errors) [D].
4. **Presence-aware muting**: skip Telegram while the PC has recent input (`GetLastInputInfo` via `ctypes`, stdlib) [I]. This mirrors `CLAUDE_CLIENT_PRESENCE_FILE` for Remote Control [D]. Escalate a card if it is still unanswered after N minutes.
5. **Diff and file attachments**: `git diff --stat`, or the plan file, sent as a document on Stop or plan approval (50 MB limit) [D].
6. **Per-session mute / DND**, and a "terminal-only" policy per project.
7. **Session naming**: a `SessionStart` hook can set `sessionTitle` [D], so topics, Remote Control and `/list-agents` share one readable name.
8. **Audit log** of every remote decision, with the hash of the input.
9. **Remote Control as a companion** on accounts where it is allowed. `remoteControlAtStartup: true` [D] covers what Telegram can't: interrupting a turn, trust and consent dialogs, full transcripts.
10. Later, when channels are GA: swap the hook waiter for a **custom channel relay**, which gives first-answer-wins with Claude Code closing the losing side.

---

## Changes vs. prior report

| Prior claim | Now |
|---|---|
| Inbox frame format known only from a user report [R] | **Upgraded to [S]**: the 2.1.332 binary's own debug recipe shows auth line + `{"type":"user","message":{"role":"user","content":…}}` |
| "Whether a daemon posting later with a saved token counts as own child" [U] | **Answered by docs [D]**: on native Windows the token in the auth line is the only own-child check, so a later poster with the token qualifies (unless `crossSessionInbound` is set). The token's lifetime across `/clear` is still [U] |
| Pipe path untested | **New**: `\\.\pipe\LOCAL\cc-msg-<32hex>`, listed in `<config>/sessions/<pid>.json` (observed, undocumented) |
| Race is by design [R] | **Confirmed** (maintainer comment). The background-subagent await flag is **still present in 2.1.332** [S]. #82150 remains open |
| `PermissionRequest` timeout: no max documented | Confirmed; default 600 s [D] |
| Not covered | **New [D]**: on Windows without Git Bash, a shell-form `PermissionRequest` timeout or failure *blocks*. Use exec form + `onFailure: "continue"` |
| Not covered | **New [D]**: since v2.1.300, `updatedInput` is schema-validated and unknown keys are dropped |
| Socket post cancels an open prompt [R] | Still only [R] (v2.1.270); re-test on 2.1.332 |
| Not covered | **New [S]/[R]**: injected text is framed to Claude as "from another Claude session — not typed by your user", with verbose rendering in the terminal and app |
| Channels relay is `yes/no <id>` text | **Updated [S]**: the plugin also sends inline See more/Allow/Deny buttons |
| Channels: "probably one bot per session" [I] | **Confirmed [S]**: one poller per token; 409 retried 8 times, then the session stops polling; stale-poller kill uses `ps`, which doesn't work on Windows. State dir follows `CLAUDE_CONFIG_DIR` (per account) |
| One poller per token [R] (Home Assistant thread) | Upgraded to [S] (official plugin source comment) |
| Telegram message length [U] | **[D] 4096 characters** |
| Private topics via BotFather (API 9.3/9.4) | **Updated [D]**: API 10.5 (22 Nov 2026) adds `setMySettings` to toggle private-chat topic mode, sidebar and callback-query mode from code |
| Mobile multi-account [R] | **Upgraded**: closed as completed by an Anthropic contributor on 2026-11-28. Push for the non-active account is still [U] |
| RC terminal-only prompt fix in v2.1.323 | Also fixed again in **v2.1.326** [D] |
| RC out of research preview, week 34 | Confirmed [D] [what's new 2026-w34](https://code.claude.com/docs/en/whats-new/2026-w34) |
| Hybrid with Remote Control as the primary step | **Changed emphasis**: the user's requirement is Telegram, so the bridge is primary and Remote Control is an optional companion |
| Third-party projects (ccgram, claude-remote-approver, claude-push, Happy, HAPI) | Existence re-checked via the GitHub API. Feature claims not re-verified [R] |
