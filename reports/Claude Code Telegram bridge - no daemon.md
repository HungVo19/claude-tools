# Claude Code Telegram bridge: no daemon

Research date: 2026-11-30. Machine: Windows 11, `claude --version` prints `2.1.332 (Claude Code)`, the newest release in the [changelog](https://code.claude.com/docs/en/changelog) (25 November 2026).

This follows [`Claude Code Telegram bridge.md`](Claude%20Code%20Telegram%20bridge.md), "the daemon report", and reuses its verified facts without re-checking them: hook inputs and outputs, the `PermissionRequest` race, `AskUserQuestion`/`ExitPlanMode` answers through `updatedInput`, the inbox pipe, Windows exec-form gotchas, and security. Section numbers like "daemon report §2.3" point there.

**New constraints from the user**

1. One Telegram bot per **project**. Several sessions of the same project share that bot.
2. **No separate background program**: nothing the user keeps running, and no service, scheduled task or detached long-lived process.

Evidence labels: **[D]** official docs or changelog · **[S]** source code · **[R]** secondary report · **[I]** inference · **[U]** unverified, needs a spike.

---

## Summary

- **Notifications and decisions need no listener at all.** Hooks send messages with plain HTTPS calls. A `PermissionRequest` hook is already a waiting process while the prompt is open, so it can collect the Telegram answer itself: allow/deny, question answers and plan approve/reject. This was already the daemon report's design, minus the daemon.
- **Free text into a session that has finished its turn needs something listening while the session is idle.** No hook runs then. *This is the one requirement that cannot be met without a long-lived listener.* The listener can, though, be a process that **Claude Code starts, owns and kills with the session**, which the user never manages:
  - **Plugin monitor** (recommended): a command a plugin declares. It "runs in the background for the whole session", and its output "reaches Claude as notifications" [D] [plugins/components § Monitors](https://code.claude.com/docs/en/plugins/components.md#monitors). It needs no `--channels` flag, has no allowlist, and is not a research preview.
  - `asyncRewake` `Stop` hook (fallback): it waits after each turn and exits 2 to wake Claude [D].
  - A **custom channel** MCP server (later): this is the cleanest protocol, but it still needs `--dangerously-load-development-channels` on every launch [D].
- **Several sessions on one bot** is solved with a **lock-file leader**. Telegram keeps one shared update queue per bot. Only one long poll can be pending at a time, because a newer one aborts the older one with 409 [S]. Confirming an update deletes it for everybody [D]. So exactly one process per project polls and writes updates to a spool directory, and every other process reads the spool. An OS file lock (`msvcrt.locking`) is released automatically when its holder dies, so leadership passes to another session's monitor or hook without stale locks [D] [LockFile](https://learn.microsoft.com/en-us/windows/win32/api/fileapi/nf-fileapi-lockfile) [I].
- **Fetching replies only "when the next hook runs" is not enough.** Telegram's 24 h retention [D] keeps the message, but an idle session runs no hook until the user comes back to the keyboard. At that point the reply is pointless.

**Recommendation:** hooks for notifications and decisions, plus one small plugin monitor per session as the project-scoped poller and free-text inlet, with lock-file leader election and a file spool per project. **The user must decide whether a Claude-owned per-session process counts as "no background program"** (§9 D1). If it does not, the honest result is: everything works except free text into an idle session.

---

## 1. Requirements

| ID | Requirement |
|---|---|
| N1 | Notify on main-conversation decisions: permission prompt, `AskUserQuestion`, plan approval |
| N2 | Notify when a main-conversation turn finishes |
| N3 | Subagents notify only when blocked on the user |
| A1 | Allow/deny a permission prompt from Telegram |
| A2 | Answer `AskUserQuestion` from Telegram |
| A3 | Approve or reject a plan from Telegram |
| F1 | Free-text follow-up after a turn has finished continues the **same running interactive session** |
| P1 | One bot per project, shared by several concurrent sessions |
| X1 | No user-managed background program |

N1–N3 and A1–A3 come straight from the daemon report: the `PermissionRequest` waiter, `agent_id` filtering, the main-session `Stop` filter, and `updatedInput` for questions and plans (daemon report §2.1–2.3). Those depend on spike S3 (does `PermissionRequest` fire for `AskUserQuestion`, and do the answers survive validation). They don't depend on a daemon.

---

## 2. Telegram facts that decide the multi-session design

| Fact | Evidence |
|---|---|
| Updates are kept "until the bot receives them … not … longer than 24 hours" | [D] [Bot API § Getting updates](https://core.telegram.org/bots/api#getting-updates) |
| "An update is considered confirmed as soon as getUpdates is called with an offset higher than its update_id". A negative offset: "All previous updates will be forgotten" | [D] [getUpdates](https://core.telegram.org/bots/api#getupdates) |
| **There is one queue per bot, not one per client.** The Bot API server reads updates from a single `tqueue` per bot. The read with `offset` passes `true` for forgetting earlier events, so **one poller's confirm deletes the updates for every other poller** | [S] [tdlib/telegram-bot-api Client.cpp `do_get_updates`](https://github.com/tdlib/telegram-bot-api/blob/master/telegram-bot-api/Client.cpp); [D] for the "confirmed" wording |
| **409 mechanics:** a long poll (`timeout > 0`) that finds no updates calls `abort_long_poll(false)`. That fails the *previously pending* long poll with `409 Conflict: terminated by other getUpdates request; make sure that only one bot instance is running`. **The newer poll wins and the older one gets 409.** A poll that finds updates returns them immediately and aborts nothing | [S] Client.cpp `abort_long_poll`, `do_get_updates`. That api.telegram.org runs the same logic is [I]. Field reports of the error: [R] [Home Assistant thread](https://community.home-assistant.io/t/telegram-bot-issue-update-none-caused-error-conflict-terminated-by-other-getupdates-request-make-sure-that-only-one-bot-instance-is-running/471804) |
| The server throttles repeat polls: the same `offset` within 3 s raises `timeout` to 3 (so the poll becomes a long poll and can abort others), and the same offset within 0.5 s forces `limit=1` | [S] Client.cpp `process_get_updates_query` |
| `getUpdates` fails with 409 while a webhook is set ("can't use getUpdates method while webhook is active") | [S] Client.cpp; [D] "will not work if an outgoing webhook is set up" |
| The official plugin's view: "Telegram allows exactly one getUpdates consumer per token" | [S] [server.ts](https://github.com/anthropics/claude-plugins-official/blob/main/external_plugins/telegram/server.ts) |
| **Managed bots (Bot API 9.6, 3 Apr 2026):** a manager bot can ask the user to create a bot via `https://t.me/newbot/{manager}/{suggested}`, receive a `managed_bot` update, fetch the token with `getManagedBotToken`, and revoke it with `replaceManagedBotToken` | [D] [API changelog](https://core.telegram.org/bots/api-changelog), [getManagedBotToken](https://core.telegram.org/bots/api#getmanagedbottoken) |
| `setMyName` renames a bot. `setWebhook`/`deleteWebhook` accept `drop_pending_updates` | [D] [setMyName](https://core.telegram.org/bots/api#setmyname), [setWebhook](https://core.telegram.org/bots/api#setwebhook) |

**Consequences [I]:**

- N independent long-pollers on one token cause a 409 storm. Every poll aborts the previous one. Worse, whichever poller happens to receive a reply confirms it on its next call, and **the reply is then gone for the session it was meant for.** Independent polling is not just noisy; it loses replies.
- Non-destructive peeking is possible: `timeout=0` with the *unconfirmed* offset never confirms anything. But somebody still has to confirm eventually, and the 3-second throttle turns frequent peeks into long polls that abort each other. That makes it a worse leader election, not an alternative to one.
- So one project needs exactly **one poller at a time** and a **local hand-off** to everyone else.

---

## 3. Candidate (a): hooks talk to Telegram directly

### 3.1 Waiting `PermissionRequest` hooks long-poll themselves

- With one session and one pending card this works, and it is the minimal design: send the card, long-poll `getUpdates` until the matching `callback_query` arrives, confirm, return the decision. The default hook timeout is 600 s, and no maximum is documented [D] [hooks § Timeouts](https://code.claude.com/docs/en/hooks#timeouts).
- With two waiters on the same bot (two sessions, or a main session plus a background subagent), you get the 409 storm and the lost replies from §2.

### 3.2 Lock-file leader with a spool directory

Per project state lives in `~/.claude-tools/telegram/<project-id>/` (never inside the repo, because it holds the token):

```
bot.json          token, allowed user id, chat id (user-only ACL by profile location)
poll.lock         OS byte-range lock; the holder is the poller
offset            last confirmed update_id + 1
spool/<update_id>.json   every update, written before it is confirmed
pending/<card_id>.json   open cards: session_id, agent_id, kind, expiry
claimed/<card_id>        answer handed to the waiting hook
inbox/<session_id>/      free text routed to a session (used by §4)
```

Algorithm [I]:

1. Every process that needs Telegram input tries a non-blocking `msvcrt.locking(fd, LK_NBLCK, 1)` (`fcntl.flock` on Unix) on `poll.lock`. Windows releases the lock when the process dies: "If a process terminates with a portion of a file locked … the locks are unlocked by the operating system" [D] ([LockFile remarks](https://learn.microsoft.com/en-us/windows/win32/api/fileapi/nf-fileapi-lockfile)). That `msvcrt.locking` ([docs](https://docs.python.org/3/library/msvcrt.html#msvcrt.locking)) sits on this OS lock is [I]. So there are no stale locks and no PID files. That avoids the plugin's `ps`-based stale-poller kill, which doesn't work on Windows [S].
2. The **leader** long-polls with `timeout=25` and `allowed_updates=["message","callback_query"]`. It writes each update to `spool/` (atomic rename), *then* advances `offset`. If it crashes between the two steps, an update is delivered twice, never lost. Consumers de-duplicate by `update_id`.
3. The leader answers `callback_query` right away (`answerCallbackQuery`, so the phone's spinner stops), but it does not interpret the update. Routing is a pure function over the spool: `callback_data` → `card_id` → session.
4. **Followers** watch `spool/` and `pending/` with a 0.5–1 s file poll (stdlib only, no file-change notifications). Each one picks up only answers for its own cards.
5. When the leader's hook returns its decision, it releases the lock. The next waiter takes it within one follower cycle. In-flight long polls just end, and the new leader re-reads `offset`.
6. Clean-up: delete spool entries older than 24 h, matching Telegram's own retention.

**What (a) cannot do:** it has a leader only while some hook is waiting. After `Stop`, nothing in the project waits, so **free text (F1) is not received by anybody** until the next hook runs (§8).

### 3.3 Verdict for (a)

It meets N1–N3 and A1–A3, plus P1 once the lock and spool are in place. It **fails F1**. It does fully meet X1 (hooks are not background programs).

---

## 4. Candidate (b): a per-session process that Claude Code owns

### 4.1 Plugin monitor (new candidate, recommended)

| Fact | Evidence |
|---|---|
| "A monitor is a shell command that runs in the background for the whole session. What it prints reaches Claude as notifications, so Claude can react … without being asked to watch it." Declared in a plugin's `monitors/monitors.json` or `experimental.monitors` | [D] [plugins/components § Monitors](https://code.claude.com/docs/en/plugins/components.md#monitors) |
| `when: "always"` (the default) starts it "at session start and on plugin reload" | [D] [manifest-reference § monitors](https://code.claude.com/docs/en/plugins/manifest-reference.md#monitors) |
| Not started in `-p` mode. If the plugin is disabled mid-session, running monitors "stop when the session ends" | [D] same page |
| Added in v2.1.105. Exit no longer shows the "Background work is running" prompt for plugin monitors (v2.1.317) | [D] [changelog](https://code.claude.com/docs/en/changelog) |
| The 5-minute default and 30-minute maximum deadline apply to "every watch **Claude** starts" with the Monitor tool. Plugin monitors are documented as running "for the whole session" | [D] [tools-reference § Monitor tool](https://code.claude.com/docs/en/tools-reference.md#monitor-tool). That plugin monitors have no deadline is inferred from the wording [I] |
| The Monitor *tool* on Windows "is available only when Git Bash is installed". Plugin monitors run "in a shell" | [D] same pages. Whether plugin monitors also need Git Bash is [U] |
| `allowManagedHooksOnly` blocks monitors from plugins that aren't force-enabled | [D] [settings-reference § allowManagedHooksOnly](https://code.claude.com/docs/en/settings-reference.md#allowmanagedhooksonly) |
| Monitor output can reach the model **before the user's first prompt** (v2.1.141 fixed "session title being derived from plugin monitor notifications before the user's first prompt") | [D] changelog. That an event **starts a turn in an idle session** is [I] from this and the Monitor tool's "react when it changes"; **spike S1** |
| `Stop` hook input lists monitors as `type: "monitor"` in `background_tasks` (v2.1.329) | [D] [hooks § Stop input](https://code.claude.com/docs/en/hooks.md#stop-input), changelog |
| A plugin from a **marketplace added from a local path, listed by relative path**, "loads at session start" with nothing to install. `enabledPlugins` can be set per scope, including the git-ignored `.claude/settings.local.json` | [D] [plugins/loading](https://code.claude.com/docs/en/plugins/loading.md#enabled-in-project-settings-but-not-installed), [settings-reference § enabledPlugins](https://code.claude.com/docs/en/settings-reference.md#enabledplugins) |

**How it fits [I]:**

- Every session of a Telegram-enabled project gets one `tgmonitor.py` process. Each one takes part in the §3.2 lock election, so **exactly one per project polls**. While at least one session of the project is open, a leader exists. `PermissionRequest` waiters become pure followers: they never touch `getUpdates`.
- Free text: the leader routes a message to `inbox/<session_id>/` (routing in §7). The monitor of *that* session prints it as one JSON-escaped line. Each output line is one event [D for the Monitor tool; I for plugin monitors]. Claude receives it as a notification and, if idle, starts a turn [U, S1].
- Lifetime belongs to Claude Code. It starts with the session and stops when the session ends [D]. For Windows hard-kill cases the monitor should also check that its parent `claude` PID is alive, using `ctypes` `OpenProcess` (stdlib) [I].
- Cost: a dormant monitor uses no tokens. Each delivered message is one model turn. That's the same as typing.
- Projects without a bot: enable the plugin only in those projects (`enabledPlugins` in `.claude/settings.local.json`), or let the monitor block silently on a lock forever. Do **not** let it exit, because an exiting watch notifies Claude [D for the Monitor tool, changelog v2.1.221: "a watch that exits without producing any output now says so"] [U for plugin monitors].

**Open questions (spike S1):**

- Does a monitor line start a turn in an idle session, and how is it framed to Claude: as a user instruction or as an event?
- Does a line that arrives while a permission dialog is open cancel the dialog, like the inbox bug in daemon report §3?
- Is Git Bash required on Windows?
- What happens after `/clear` and `--resume`? Background monitors aren't restarted on resume [D] [scheduled-tasks § Limitations](https://code.claude.com/docs/en/scheduled-tasks.md). Plugin monitors are re-armed "at session start" [D], but whether a resume counts as session start is [U].

### 4.2 `asyncRewake` `Stop` hook

| Fact | Evidence |
|---|---|
| `asyncRewake`: "runs in the background and wakes Claude on exit code 2. The hook's stderr, or stdout if stderr is empty, is shown to Claude as a system reminder" | [D] [hooks § command hook fields](https://code.claude.com/docs/en/hooks.md#command-hook-fields) |
| "an `asyncRewake` hook that exits with code 2 wakes Claude immediately even when the session is idle" | [D] [hooks § Limitations](https://code.claude.com/docs/en/hooks.md#limitations) |
| "Claude Code still enforces `timeout` on a hook you run with `asyncRewake`". Plain `async` hooks have **no** enforced timeout | [D] [hooks § Run hooks in the background](https://code.claude.com/docs/en/hooks.md#run-hooks-in-the-background) |
| Async hooks are killed at teardown **only documented for `-p`**. For interactive exit, nothing is stated | [D] same section; interactive is [U] |
| "Each execution creates a separate background process" | [D] |
| Async `Stop` hooks exist (v2.1.290 fixed a loop in "a plugin's async Stop hook"). That `asyncRewake` is honoured on `Stop` is not stated | [D] changelog; [U] |
| No maximum `timeout` is documented | [D, absence] daemon report §2.4 |

**Design [I]:** a `Stop` hook with `asyncRewake: true`, `timeout: 86400`. It becomes a spool follower (or the leader, via the same lock), waits for text routed to its session, writes the text to stderr, and exits 2.

**Problems:**

- (1) The text arrives as a **system reminder framed as a background-hook result**, not as a user turn. Whether Claude treats it as an instruction is [U].
- (2) Each `Stop` starts a new waiter. The previous waiter must exit, using a per-session generation file written by `Stop` and `UserPromptSubmit`. Otherwise a stale waiter wakes Claude later with an old message.
- (3) If the user types at the terminal, the waiter must notice through `UserPromptSubmit` → generation bump and exit 0 silently.
- (4) An orphan after the session ends lives until `timeout`, unless it checks that its parent PID is alive.
- (5) While a turn is running, no waiter exists for that session (the previous one exited when the turn began). That's fine, because free text is only needed after the turn.

**Verdict:** meets F1 if spike S2 passes. It is a Claude-launched process that lives up to `timeout`.

### 4.3 `SessionStart` async hook

- A plain `async` `SessionStart` hook has no enforced timeout [D]. Its output, though, is delivered only "on the next conversation turn. If the session is idle, the response waits until the next user interaction" [D] [hooks § Limitations](https://code.claude.com/docs/en/hooks.md#limitations). **It cannot wake an idle session** and is useless for F1, unless it also posts to the inbox pipe (daemon report §3). A hook-spawned process that lives for the whole session and posts to the pipe is a daemon in all but name, and whether Claude Code kills it at exit is [U].
- An `asyncRewake` `SessionStart` hook can wake Claude exactly once (when it exits). After that, the session has no listener. Only useful for the first message.

### 4.4 A stdio MCP server declared in `.mcp.json` or settings (without channels)

| Fact | Evidence |
|---|---|
| Claude Code spawns stdio servers per session and stops them at disconnect. On Windows it "closes the server's stdin, then ends the server's process tree if the process is still running 300 milliseconds later" | [D] [mcp § How Claude Code stops a stdio server](https://code.claude.com/docs/en/mcp.md#how-claude-code-stops-a-stdio-server) |
| A plain MCP server cannot push into the conversation: "Claude queries it during a task; nothing is pushed to the session" | [D] [channels § How channels compare](https://code.claude.com/docs/en/channels.md#how-channels-compare) |
| `list_changed` only refreshes tool lists. Elicitation opens a *local* dialog | [D] [mcp](https://code.claude.com/docs/en/mcp.md) |
| An MCP tool call in the main conversation that is still running after 2 min "moves to a background task … the result arrives as a task notification when the call settles". It does not survive exit. Limits: `MCP_TOOL_TIMEOUT` (default about 28 h) and the stdio idle timeout of 30 min, which progress notifications reset | [D] [mcp § Automatic backgrounding](https://code.claude.com/docs/en/mcp.md#automatic-backgrounding-of-long-tool-calls), [env-vars](https://code.claude.com/docs/en/env-vars) |
| MCP *tasks* (2026-07-28 revision): "If Claude is idle when the result arrives, Claude starts on it unprompted" | [D] [mcp § MCP tasks](https://code.claude.com/docs/en/mcp.md#mcp-tasks-that-run-on-the-server) |

**Verdict [I]:** a non-channel MCP server can only deliver text if **Claude itself** calls a `wait_for_telegram` tool at the end of every turn, which then backgrounds and wakes Claude when it settles. That depends on the model obeying an instruction every turn and adds a tool call per turn. It is fragile and not recommended. Implementing the 2026-07-28 tasks revision in stdlib Python is too large for this repo. Its only real value is as the **channel** transport (§5).

### 4.5 Does any of this count as "no background program"?

From the user's side, the processes in §4.1, §4.2 and §4.4 are started by Claude Code, appear in `/tasks` or the footer as background work [D for monitors and MCP], and end with the session [D for monitors and stdio MCP; U for `asyncRewake`]. The user never starts, stops or sees them in Task Manager as a separate app. They are, however, long-lived processes. **This is decision D1 for the user** (§9), and this report does not decide it.

---

## 5. Candidate (c): Channels

| Topic | Finding |
|---|---|
| Launch | Every session needs `claude --channels plugin:telegram@claude-plugins-official`. "Being in `.mcp.json` isn't enough to push messages: a server also has to be named in `--channels`" [D] [channels § Security](https://code.claude.com/docs/en/channels.md#security). No settings key or environment variable enables a channel: the 2.1.332 binary has `channelsEnabled`/`allowedChannelPlugins` (org policy) but no per-project switch [D] + [S, local strings]. Both flags are hidden from `claude --help` [D] (confirmed locally) |
| Custom channel | Not on the allowlist, so it needs `--dangerously-load-development-channels server:<name>` plus a full-screen warning dialog. In `-p` the flag is ignored [D] [channels-reference § Test during the research preview](https://code.claude.com/docs/en/channels-reference.md#test-during-the-research-preview). Whether the dialog appears on every launch is [U] |
| Status | Research preview: "flag syntax and protocol contract may change". Pro/Max/Ultra without an org skip the policy checks. Team/Enterprise need `channelsEnabled` [D] [channels](https://code.claude.com/docs/en/channels.md#research-preview) |
| Bun | The official plugins are Bun scripts [D]. The plugin's `.mcp.json` runs `bun run … start`, which runs `bun install` first [S] [plugin .mcp.json / package.json](https://github.com/anthropics/claude-plugins-official/tree/main/external_plugins/telegram) |
| Per-project config | The server can sit in a project's `.mcp.json`. That needs a one-time approval, and a cloned repo cannot approve itself [D] [mcp § Project scope](https://code.claude.com/docs/en/mcp.md#project-scope). The official plugin picks its bot by `TELEGRAM_STATE_DIR` or `$CLAUDE_CONFIG_DIR/channels/telegram`, **not per project** [S]. A per-project bot needs a per-project env var at launch [I] |
| Two sessions, one bot | Official plugin: on start it reads `bot.pid` and SIGTERMs the holder if `ps` shows `server.ts`, so on macOS/Linux **session 2 kills session 1's poller**. On Windows `ps` is missing, so nothing is killed, and both pollers 409 each other. A poller exits after 8 consecutive 409 attempts [S] [server.ts](https://github.com/anthropics/claude-plugins-official/blob/main/external_plugins/telegram/server.ts). Either way, **one live session per bot** |
| What it relays | Inbound chat as `<channel>` events, which start a turn when idle (the walkthrough shows Claude responding to a pushed event) [D]. Permission relay covers "tool-use approvals like `Bash`, `Write`, and `Edit`". Trust and MCP-consent dialogs don't relay [D] [channels-reference § Relay permission prompts](https://code.claude.com/docs/en/channels-reference.md#relay-permission-prompts). `AskUserQuestion` and plan approval are not documented as relayed [U]. There is **no "finished" event**, only whatever Claude chooses to `reply` [D][I] |
| Relay quality | Both sides stay live, and "Claude Code applies whichever answer arrives first and closes the other" [D]. No orphan hook processes |
| Stdlib Python? | The docs say "The only hard requirement is the `@modelcontextprotocol/sdk` package and a Node.js-compatible runtime" [D] [channels-reference § What you need](https://code.claude.com/docs/en/channels-reference.md#what-you-need). The wire contract is plain JSON-RPC over stdio: newline-delimited, no embedded newlines, nothing but MCP on stdout [D] [MCP spec § stdio](https://modelcontextprotocol.io/specification/2025-06-18/basic/transports#stdio). The channel parts are a capability `experimental: {"claude/channel": {}, "claude/channel/permission": {}}`, the notifications `notifications/claude/channel` `{content, meta}` and `notifications/claude/channel/permission` `{request_id, behavior}`, and the inbound `notifications/claude/channel/permission_request` `{request_id, tool_name, description, input_preview}` [D] [channels-reference](https://code.claude.com/docs/en/channels-reference.md#notification-format). **A stdlib server is feasible [I]**, provided it negotiates an *older* protocol revision. A server that negotiates 2026-07-28 "can't deliver channel messages, so Claude Code doesn't register it as a channel" [D] [mcp § Push messages with channels](https://code.claude.com/docs/en/mcp.md#push-messages-with-channels). Answering `initialize` with `protocolVersion: "2025-06-18"` should keep it on the earlier handshake [I]; spike S7 |

**Verdict [I]:**

- The official plugin fails P1 (one session per bot) and X1-adjacent requirements (Bun, a per-launch flag). It covers A1 but not N2, and A2/A3 are [U].
- A **custom stdlib channel** that uses the §3.2 leader election would meet P1 and F1, and A1 with first-answer-wins. It still needs hooks for N2, A2 and A3. It costs the dev flag and dialog on every launch, plus a launcher alias (`claude` → `claude --dangerously-load-development-channels server:tg`), which is user-visible friction. **Keep it as the upgrade path for when custom channels leave preview**, as the daemon report also concluded.

---

## 6. Candidates (d), (e), (f)

### (d) Synchronous `Stop` hook that waits and returns `decision: "block"`

| Fact | Evidence |
|---|---|
| `decision: "block"` + `reason`, or `additionalContext`, makes the conversation continue. `reason` is shown "as a hook error" and `additionalContext` "as hook feedback" | [D] [hooks § Stop decision control](https://code.claude.com/docs/en/hooks.md#stop-decision-control) |
| Loop protection: `stop_hook_active` and an 8-consecutive-continuation cap, `CLAUDE_CODE_STOP_HOOK_BLOCK_CAP` (0 disables) | [D] same, [env-vars](https://code.claude.com/docs/en/env-vars) |
| Command hook default timeout is 600 s, and no maximum is documented | [D] [hooks § Timeouts](https://code.claude.com/docs/en/hooks.md#timeouts) |

**Costs [I]:**

- The turn never ends while the hook waits. The session looks *busy* (in the `claude agents` state, in the notify toast, and in Remote Control), so N2's own "finished" notification has to be sent *before* waiting.
- The local user has to interrupt the hook to type. Whether `Esc` cancels a `Stop` hook cleanly is [U].
- Every phone instruction counts toward the 8-continuation cap unless the cap is disabled.
- Instructions arrive as hook feedback, not as a user message.
- Waiting burns no tokens, but the prompt cache expires while waiting. That is the same for every candidate.

It does meet F1 with **no process outliving the hook**, which makes it the most conservative answer to X1. The UX is the worst of all candidates.

### (e) Telegram webhook to a free serverless relay, polled by hooks

- `setWebhook` makes Telegram POST each update to a URL. `getUpdates` stops working [D] [setWebhook](https://core.telegram.org/bots/api#setwebhook). A small relay that stores updates per bot would let **many readers read without destroying anything**, each keeping its own cursor. That removes the shared-queue problem of §2 entirely [I].
- The relay runs *in the cloud*, not on the PC. Whether that counts as a "background program" is the user's call (D5). It is also a new hosted dependency that holds message content and needs its own auth [I].
- It **does not solve F1**: an idle session still has nothing on the PC polling the relay. You still need §4.1, §4.2 or (d) [I].

### (f) Other first-party options

| Option | Why not, or when |
|---|---|
| **Remote Control** | Meets every requirement natively, including push for prompts and questions and free text into the same session [D] (daemon report §1). It is not Telegram, and it is per claude.ai account. Worth stating as the zero-code alternative |
| Monitor *tool* (Claude-started) | Deadline of at most 30 min, after which "Claude gets one notice, so it can start the watch again" [D] [tools-reference § Monitor tool](https://code.claude.com/docs/en/tools-reference.md#monitor-tool). It needs the model to re-arm it; a plugin monitor is the harness-owned version |
| Background Bash waiter (`run_in_background`) | No time limit in local interactive sessions, and Claude is told when it exits [D] [tools-reference § Background commands](https://code.claude.com/docs/en/tools-reference.md#background-commands). But Claude has to start it after every turn, which is fragile, as in §4.4 |
| Session cron / `/loop` | Minimum interval of 1 minute, and every fire is a model turn [D] [scheduled-tasks](https://code.claude.com/docs/en/scheduled-tasks.md). Polling Telegram this way costs tokens every minute while idle. Not recommended |
| Inbox named pipe | Needs a *writer* process alive when the message arrives. Without a daemon, the writer can only be one of the per-session processes above, which can just as well deliver through their own channel (monitor stdout, rewake, or channel notification) [I] |

---

## 7. Routing several sessions on one project bot

Applies to every candidate that meets P1 [I]:

- **Cards** (permission, question, plan): `callback_data` = random opaque `card_id` (at most 64 bytes [D] daemon report §5), mapped in `pending/` to `(config_dir, session_id, agent_id, input hash)`, single-use, with an expiry. Unambiguous.
- **Free text:**
  - (1) A Telegram reply (`reply_to_message`) to a session's "finished" card goes to that session.
  - (2) Otherwise, if private-chat topics are on (API 9.3/9.4/10.5 `setMySettings` [D] daemon report §5), the topic maps to its session.
  - (3) Otherwise, with exactly one open session, it goes there.
  - (4) Otherwise the leader asks "which session?" with one button per open session.
- **Liveness:** a session counts as open while its monitor holds a heartbeat file, touched every N seconds. A message to a project with no open session gets an immediate "no session open; this message will not be delivered" reply. The leader can send that reply only while some session of the project is open. With none open, nothing polls, and the user gets no feedback (§8).

---

## 8. Is "Telegram keeps updates for 24 h" enough for fetch-on-next-hook?

**No.**

- **Decisions (A1–A3):** these never depend on retention, because the waiting hook is running while the user decides.
- **Free text (F1):** in a fetch-on-next-hook design, after `Stop` the session is idle and no hook fires until the user acts *locally*: `UserPromptSubmit`, or a `SessionStart` on resume [D] [hooks](https://code.claude.com/docs/en/hooks.md). The phone message sits in Telegram, or in the spool if another project session confirmed it.

  The user experience is this. They reply "now run the tests" from the phone and nothing happens. Hours later they sit down and type something. A `UserPromptSubmit` hook could then add the stale phone text as `additionalContext` [D]. That is surprising, and useless for remote work.
- After 24 h even that copy is gone [D].
- If *another* session of the project polled meanwhile, it may already have confirmed the update (§2). Then the message survives only if that poller wrote it to the shared spool.

---

## 9. Candidates × requirements

✓ = meets · ✗ = fails · ~ = partly or with caveats · ? = needs spike

| Candidate | N1 decisions | N2 finished | N3 subagent | A1 allow/deny | A2 question | A3 plan | F1 free text, same session | P1 multi-session on one bot | X1 no user-managed process | Notes |
|---|---|---|---|---|---|---|---|---|---|---|
| (a) hooks, each long-polls | ✓ | ✓ | ✓ | ✓ one waiter / ✗ several | ? S3 | ? S3 | ✗ | ✗ 409 storm, lost replies | ✓ | §3.1 |
| (a) hooks + lock-file leader + spool | ✓ | ✓ | ✓ | ✓ | ? S3 | ? S3 | ✗ (no poller while idle) | ✓ | ✓ | §3.2 |
| (b1) **plugin monitor** + hooks + leader | ✓ | ✓ | ✓ | ✓ | ? S3 | ? S3 | ? S1 (expected ✓) | ✓ | **D1** (Claude-owned, session-long) | Recommended |
| (b2) `asyncRewake` `Stop` + hooks + leader | ✓ | ✓ | ✓ | ✓ | ? S3 | ? S3 | ? S2 (system-reminder framing) | ✓ | **D1** (lives up to `timeout`) | Fallback |
| (b3) `SessionStart` async | ✓ | ✓ | ✓ | n/a | n/a | n/a | ✗ (can't wake idle) | n/a | D1 | §4.3 |
| (b4) plain MCP tool `wait_for_telegram` | ~ | ~ | ~ | ✗ | ✗ | ✗ | ~ (model must call it every turn) | ~ | D1 | §4.4 |
| (c1) official Telegram channel | ~ (tool approvals only) | ✗ | ~ | ✓ first-answer-wins | ? | ? | ✓ | ✗ one session per bot | ✗ per-launch flag, Bun | §5 |
| (c2) custom stdlib channel + hooks + leader | ✓ | ✓ (hooks) | ✓ | ✓ first-answer-wins | ? (hooks, S3) | ? (hooks, S3) | ✓ | ✓ | ~ dev flag and dialog every launch | Upgrade path |
| (d) sync `Stop` wait + block | ✓ | ✓ | ✓ | ✓ | ? S3 | ? S3 | ~ (session shows busy; 8-cap; hook feedback) | ✓ with leader | ✓ (nothing outlives the hook) | §6 (d) |
| (e) webhook relay + hooks | ✓ | ✓ | ✓ | ✓ | ? | ? | ✗ alone | ✓ (non-destructive reads) | D5 (cloud) | §6 (e) |
| Remote Control (not Telegram) | ✓ | ~ | ✓ | ✓ | ✓ | ✓ | ✓ | n/a | ✓ | daemon report §1 |

**What is impossible without a long-lived listener:** **F1**, free text that continues a session *after its turn has finished*. Every route into an idle session needs some process that is alive when the phone message arrives: a monitor, a rewake hook, a channel server, a hook held open by `Stop`, or a daemon. The other requirements are all met by processes that exist only while Claude Code is already waiting on the user.

---

## 10. Recommended design (no daemon)

```
Telegram: one bot per project (private chat; optional topic per session)
      ^ sendMessage / editMessageText          | getUpdates (ONE leader per project)
      |                                         v
~/.claude-tools/telegram/<project-id>/  bot.json  poll.lock  offset  spool/  pending/  inbox/<sid>/
      ^                     ^                                   |
      | (followers read)    | (leader writes)                   v (monitor prints a line)
hooks (settings, every config dir)          tgmonitor.py (plugin monitor, one per session,
  SessionStart  register + heartbeat          lives and dies with the session; competes
  PermissionRequest  card + wait for claim    for poll.lock; leader long-polls; prints
  Stop  "finished" card                       inbox/<own sid> lines -> Claude starts a turn)
  UserPromptSubmit  mark "answered locally"
  SessionEnd  close cards (<1.5 s)
```

1. **Per-project enablement:** a CLI command (`python ~/.claude-tools/telegram/tg.py link <token>`) run in the project writes `bot.json`, and adds `enabledPlugins: {"tgbridge@claude-tools": true}` to the project's **git-ignored** `.claude/settings.local.json` [D]. Hooks live globally (installed by `install.py` like `notify`) and exit within milliseconds when the project has no `bot.json`. The project id is the resolved `CLAUDE_PROJECT_DIR`, or the git toplevel [I]. Several config dirs and accounts using the same project share the bot automatically [I].
2. **Plugin:** `install.py` copies a tiny plugin into `~/.claude-tools/marketplace/` and registers that directory marketplace in each config dir (`extraKnownMarketplaces`, `source: "directory"`). Relative-path plugins in a local marketplace load with no install step [D] [plugins/loading](https://code.claude.com/docs/en/plugins/loading.md#enabled-in-project-settings-but-not-installed). It needs a new installer marker, e.g. `TELEGRAM_MARKERS = ("/.claude-tools/telegram/",)`, removed and re-added on every run as `CLAUDE.md` requires [I].
3. **Decisions:** exactly as in daemon report §10, except that the `PermissionRequest` waiter reads its answer from `claimed/` instead of from a daemon. If no monitor leader exists (monitor blocked, no Git Bash), the waiter takes `poll.lock` itself (§3.2). **Decisions therefore keep working without the monitor.**
4. **Free text:** routing per §7 → `inbox/<sid>/` → that session's monitor prints one line → Claude starts a turn [U, S1]. Never deliver while a card for that session is pending: queue the message and tell the user "waiting for your answer to card X" (this guards against the cancel-on-arrival behaviour seen with the inbox pipe [R], daemon report §3).
5. **Repo rule change:** "hooks always exit 0 within 15 s" gets the named waiter exception from daemon report §8. The monitor is not a hook, but it follows the same spirit: never print anything except deliverable lines, swallow errors, keep stdout clean.
6. **Bot lifecycle:** create the bot with BotFather, or semi-automatically with a manager bot via managed-bot links (Bot API 9.6) [D]. When a project finishes: drop pending updates, `setMyName` to "spare-N", and return the token to a pool for the next project. Or revoke it with `replaceManagedBotToken` for managed bots [D]. Deleting a bot through the Bot API is not documented [D, absence], so deletion stays a BotFather step [I].

### Fallback

If S1 fails (monitor events don't wake an idle session, or Git Bash is mandatory and absent), keep everything above and replace the monitor with the **`asyncRewake` `Stop` waiter** (§4.2): one per session, `timeout` 8–24 h, generation file, parent-PID check. If S2 also fails, fall back to **(d)** for users who accept a busy-looking session, or **ship without F1**: decisions and notifications only, with free text answered "open the terminal or Remote Control". Long term, swap the monitor for a **stdlib custom channel** once channels leave preview (§5).

### What is lost compared with the daemon design [I]

- **F1 depends on a Claude-owned per-session listener** (monitor or rewake). Where those are blocked (`allowManagedHooksOnly`, `-p`, possibly no Git Bash), free text is unavailable. A daemon works for any session that has an inbox.
- **No poller when no session of the project is open.** Messages to that bot get no "no session open" reply and expire after 24 h. A daemon could answer immediately.
- **Leader hand-off gaps** of about 1 s, plus a long-poll restart, when the leader session exits. A daemon is a single stable poller.
- **More moving parts on disk:** lock, spool and claims replace in-memory state, and the monitor and hook code must stay crash-safe and idempotent.
- **One bot per project** (the user's choice): no single cross-project dashboard chat. A `/sessions` overview exists only per bot.
- **Delivery semantics change:** a monitor or rewake message reaches Claude as a notification or system reminder. Neither the daemon's inbox post ("from another Claude session") nor these are a true user turn, so they are roughly equal, but each needs its own trust test [U].

---

## 11. Spikes still needed

| # | Question | Blocks |
|---|---|---|
| S1 | **Plugin monitor on Windows 2.1.332:** does it load from a local directory marketplace with `enabledPlugins` in `settings.local.json`? Is Git Bash required? Does a printed line start a turn in an idle session, and how is it framed? Does a line arriving during an open permission dialog cancel it? Behaviour after `/clear`, `--resume` and compaction? Is the whole process tree, including the `python` child, killed at exit and on terminal close? Does a monitor that blocks silently cost anything? | Recommended design |
| S2 | **`asyncRewake` on `Stop`:** honoured? Is `timeout: 86400` accepted? Killed at interactive exit? Does Claude act on the stderr text as an instruction? Does a rewake fire while the user is typing? | Fallback |
| S3 | (daemon report S3) `PermissionRequest` for `AskUserQuestion`/`ExitPlanMode`: are `updatedInput.answers` and the plan approve/deny-with-message accepted? | A2, A3 |
| S4 | (daemon report S2) main-session race: is an orphaned waiter left when the user answers locally? Is late output ignored? Does `UserPromptSubmit`/`PostToolUse` detection release the waiter? | A1–A3 robustness |
| S5 | **Leader election:** two to three sessions across two config dirs; `msvcrt.locking` hand-off when the leader session is killed (Task Manager, closing the terminal); no lost or duplicated replies; measured hand-off latency | P1 |
| S6 | **api.telegram.org 409 behaviour** matches the tdlib server source (the newer long poll aborts the older one, and confirm is global). Private-chat topics and `reply_to_message` routing | P1, routing |
| S7 | (Upgrade path) A stdlib Python channel answering `initialize` with `protocolVersion "2025-06-18"`: does it register under `--dangerously-load-development-channels server:tg` on 2.1.332? Does the warning dialog appear on every launch? Does `permission_request` fire for `AskUserQuestion`/`ExitPlanMode`? | Channel path |
| S8 | Synchronous `Stop` wait (option d): can the local user type or press `Esc`? What does `claude agents` show? How does the hook-feedback framing work in practice? | Fallback 2 |

---

## 12. Decisions the user must make

| # | Decision | Options and consequence |
|---|---|---|
| **D1** | **Does a process that Claude Code itself starts and kills with the session (plugin monitor, `asyncRewake` hook, MCP or channel server) count as "no background program"?** | **Yes**: the recommended design delivers every requirement. **No**: F1 (free text after a finished turn) is impossible; the alternatives are (d) with a busy-looking session, or dropping F1 |
| D2 | Is it acceptable for `install.py` to install a local **plugin** (marketplace dir + `extraKnownMarketplaces`), not just hooks? | Required for the monitor. Without it, only the `asyncRewake` fallback remains |
| D3 | Can Git Bash be a requirement on Windows, if S1 shows monitors need it? | If not, Windows users without Git Bash get the `asyncRewake` fallback |
| D4 | Where per-project enablement lives: the git-ignored `.claude/settings.local.json` (proposed) or only a central registry in `~/.claude-tools/telegram/` | The central registry alone means the monitor runs (dormant) in every project |
| D5 | Is a cloud webhook relay (§6 e) acceptable as "not a background program on the PC"? | It only helps multi-reader fan-out, not F1. Recommend **no** |
| D6 | Routing UX inside a project bot: topics per session, reply-to-card, or "which session?" buttons | Topics need API 10.5 `setMySettings` and spike S6 |
| D7 | Bot provisioning: manual BotFather per project, or a manager bot with managed-bot links (an extra bot polled only during `link`) | Managed bots also allow token revoke and rotation from code |
| D8 | Use the **channel** path when channels leave preview, accepting a launch alias with a flag? | Gives first-answer-wins relay and no orphan waiters |
| D9 | Whether a Telegram message may be delivered while a card is pending (risking cancel-on-arrival) or must be queued until the card resolves | Proposed: queue |

---

## Sources checked in this pass

- Claude Code docs (downloaded as `.md` on 2026-11-30): [hooks](https://code.claude.com/docs/en/hooks), [channels](https://code.claude.com/docs/en/channels), [channels-reference](https://code.claude.com/docs/en/channels-reference), [mcp](https://code.claude.com/docs/en/mcp), [env-vars](https://code.claude.com/docs/en/env-vars), [settings-reference](https://code.claude.com/docs/en/settings-reference), [tools-reference](https://code.claude.com/docs/en/tools-reference), [plugins/components](https://code.claude.com/docs/en/plugins/components), [plugins/manifest-reference](https://code.claude.com/docs/en/plugins/manifest-reference), [plugins/loading](https://code.claude.com/docs/en/plugins/loading), [scheduled-tasks](https://code.claude.com/docs/en/scheduled-tasks), [changelog](https://code.claude.com/docs/en/changelog).
- [anthropics/claude-plugins-official `external_plugins/telegram`](https://github.com/anthropics/claude-plugins-official/tree/main/external_plugins/telegram): `server.ts`, `.mcp.json`, `package.json`, README. Last change 2026-08-13 ("v0.0.7 reliability rollup").
- [Telegram Bot API](https://core.telegram.org/bots/api) (10.5, 22 Nov 2026), its [changelog](https://core.telegram.org/bots/api-changelog), and [tdlib/telegram-bot-api `Client.cpp`](https://github.com/tdlib/telegram-bot-api/blob/master/telegram-bot-api/Client.cpp).
- [MCP spec 2025-06-18 § transports](https://modelcontextprotocol.io/specification/2025-06-18/basic/transports).
- Local, read-only: `claude --version`, `claude --help` (no channel flags listed), `claude mcp --help`, and a `grep -a` of the 2.1.332 binary for channel settings (`channelsEnabled`, `allowedChannelPlugins`, `dangerouslyLoadDevelopmentChannels`; no channel env var or per-project switch).
