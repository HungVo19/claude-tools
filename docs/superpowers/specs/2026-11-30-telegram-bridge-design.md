# Telegram bridge: design

Date: 2026-11-30. Status: draft, revised after a builder check and three reviews (platform, logic/security, repo fit). Waiting for approval.
Research behind it: [`reports/Claude Code Telegram bridge.md`](../../../reports/Claude%20Code%20Telegram%20bridge.md), called "the bridge report" below, and [`reports/Claude Code Telegram bridge - no daemon.md`](../../../reports/Claude%20Code%20Telegram%20bridge%20-%20no%20daemon.md), called "the no-daemon report".

## 1. Intent

The user runs Claude Code in many projects and under many Claude accounts on one Windows 11 PC. They want to step away from the keyboard and still:

- know when the **main conversation** of a session needs them, or has finished;
- answer from their phone in Telegram, with the answer going into **that same running session**, which then continues;
- start a new session of a project from the phone.

Today the `notify` package only shows a desktop toast. That is useless once the user leaves the desk.

## 2. Goals, non-goals, anti-goals

**Goals**

| ID | Goal |
|---|---|
| N1 | A Telegram message when the main conversation hits a permission prompt, an `AskUserQuestion`, or a plan approval (`ExitPlanMode`) |
| N2 | A Telegram message when a main-conversation turn finishes, carrying a short summary of Claude's last message |
| N3 | Subagents stay silent unless they are blocked on the user, for example by a permission prompt |
| A1 | Allow, always allow, or deny a permission prompt from Telegram |
| A2 | Answer an `AskUserQuestion` from Telegram, by button or by typed text |
| A3 | Approve a plan from Telegram (in either of the terminal's two modes), or reject it with feedback |
| F1 | Free text sent after a turn has finished continues the same running interactive session |
| W1 | `/new <prompt>` sent to a project's bot opens a new interactive session of that project in a visible Windows Terminal tab. This works whenever at least one Claude session is running anywhere on the PC |
| W2 | `/continue` reopens the project's most recent conversation, and `/resume` lets the user pick one of the recent ones. Both open in a new tab, like `/new` |
| P1 | **One Telegram bot per project.** Several concurrent sessions of that project, possibly under different accounts, share the bot |

Note: interactive sessions start in **auto mode** by default since v2.1.283, so routine tool calls don't prompt. Most traffic will be questions, plans and "finished" messages, not permission cards ([permission modes](https://code.claude.com/docs/en/permission-modes)).

**Non-goals**

- Starting a session when no Claude session at all is running on the PC. Nothing is listening then.
- Driving sessions that run in `-p` / headless mode or as `claude --bg`.
- Answering trust dialogs, MCP-consent dialogs, or login dialogs. Hooks can't reach these. The card says "answer at the terminal".
- A cross-project overview chat. Each bot only knows its own project.
- macOS and Linux in the first version. The code should not block them, but only Windows is tested.

**Anti-goals.** Any of these makes the result a failure, even if it technically works.

- **A separate background program.** Nothing the user starts, keeps running or installs as a service or scheduled task. Processes that Claude Code itself starts and stops with a session are fine: the user confirmed this.
- **Slowing or breaking a session when Telegram, the network or the bridge fails.** In that case the local terminal dialog must work exactly as it does today.
- **A stranger, or planted text, being able to drive a session.**
- **Bot tokens ending up inside a project folder, a transcript, a log or a commit.**
- **Pip or npm dependencies.**

## 3. Constraints

- Python 3 standard library only, per the repo rules in `CLAUDE.md`.
- `install.py` must stay safe to re-run. Every new settings entry gets a path marker, so a re-run replaces entries instead of duplicating them.
- Hooks and the plugin are installed into every config dir, as `notify` does it today: `~/.claude`, `$CLAUDE_CONFIG_DIR`, and `~/.claude-swap-backup/sessions/*`. Config dirs added later need an installer re-run; the README says so.
- Hooks run Python directly in **exec form**: `command` is the installer's `sys.executable`, and the script path goes in `args`. Each re-install rewrites that path, so a Python upgrade is fixed by re-installing. They use `onFailure: "continue"` where the event supports it (not `Stop`). Evidence: bridge report §7, which found that a shell-form `PermissionRequest` hook that fails or times out on Windows blocks the call.
- Git Bash is an accepted requirement on Windows, if the plugin monitor turns out to need it (user decision).
- Target version: Claude Code 2.1.332. Re-test on upgrades.

## 4. Approaches considered

| Approach | Verdict |
|---|---|
| **A. Hooks plus one daemon per PC** that owns the bot and posts replies into each session's inbox pipe (the bridge report's recommendation) | Rejected: the user does not want a separate background program |
| **B. Hooks plus a plugin monitor per session.** The monitor is a small process that Claude Code starts and stops with each session. The monitors on the PC elect one Telegram poller per bot through OS file locks | **Chosen.** It is the only route that meets F1 without a user-managed program (no-daemon report §4.1, §9) |
| C. Hooks plus an `asyncRewake` `Stop` hook that waits for the reply and wakes Claude | Fallback, if B fails spike S1 |
| D. Official Telegram Channels plugin, or a custom channel | Rejected for now: it needs a launch flag on every session, Bun, a research-preview status, and supports one session per bot. Revisit when channels leave preview |
| E. Hooks only, picking replies up on the next hook run | Rejected: it can't do F1, because an idle session runs no hooks |

## 5. Decisions

**By the user**

1. Telegram is the transport.
2. One bot per project. Finished projects' bots are recycled or deleted.
3. No separate background program. A process that Claude Code starts and stops with a session is acceptable.
4. `install.py` may install a small local plugin, not only hooks.
5. Git Bash may be required on Windows.
6. Configuration lives in one central file, `~/.claude-tools/telegram-data/projects.json`. No bridge config or tokens go into project folders. (An "Always allow" rule does land in the project's `.claude/settings.local.json`, exactly as the terminal option would put it.)
7. **Remote approval covers every tool call, with no deny-list.** The defence is the single paired Telegram user plus Telegram two-step verification.
8. **Cards offer "Always allow".** The hook returns one of the payload's `permission_suggestions` as `updatedPermissions`. The suggestions are *not* guaranteed to match the terminal's options ([hooks § PermissionRequest input](https://code.claude.com/docs/en/hooks#permissionrequest-input)), so the card renders each suggestion by its `type` and `destination`: for example "Always allow `Bash(npm test:*)` in this project", or "Allow edits for this session". The suggestions can also be `setMode` entries. With no suggestions, there is no such button.
9. **Telegram replies count as the user's own instructions.** This is protected against planted text by a per-session secret (§6.6).
10. **A message for a closed session is never delivered on its own.** The bot replies "session closed" with one button per open session of the project, plus "start a new session with this message" and "discard".
11. **Plan approval mirrors the terminal:** **Approve (auto mode)**, **Approve (manually approve edits)**, **Reject with feedback**. Each approval returns an explicit `setMode` entry with `destination: "session"`: `auto` for the first button, `default` for the second.
12. **`/new` opens sessions from Telegram, under any account on the PC** that the user picks. **`/continue` and `/resume` reopen earlier conversations** (§6.7a).

**Claude's calls.** The user should check these.

13. **Routing inside a project bot: one Telegram topic per session.** Replying to a specific card also works. Text in the bot's general area goes to the only open session, or the bot asks "which session?" with buttons. If topics can't be enabled, it falls back to replies and buttons only.
14. **Free text is held while that session has an open card.** The bot replies "waiting for your answer to card X first". Reason: a message that arrives during a permission dialog has been reported to cancel the dialog (bridge report §3). Held text is kept on disk.
15. **The desktop toast from `notify` stays as it is.** Telegram is added on top. The two `Stop` filters are made identical (§6.4), by changing `notify` too.
16. **Bots are created by hand in BotFather in version 1.** Managed-bot links (Bot API 9.6) are a later improvement.
17. **A project is identified by its git top-level folder**, falling back to the folder itself (cwd) outside git. Subfolders and worktrees of one repo share a bot. Worktrees are matched through `git rev-parse --git-common-dir`.
18. **The account label is the login email**, read from `.claude.json`'s `oauthAccount.emailAddress` in the config dir (as `statusline` does), and falling back to the config dir's folder name. Because `switch` swaps logins inside `~/.claude`, choosing `~/.claude` in `/new` runs whichever profile is active there, and the picker says so.
19. **Uninstall keeps user data.** `projects.json` and `state/` survive `--uninstall`. Only `--uninstall --purge` deletes them.

## 6. Design

### 6.1 Parts and installation

New package `telegram/` in the repo. Code is installed to `~/.claude-tools/telegram/`. **User data lives separately**, in `~/.claude-tools/telegram-data/`, so re-installing code never touches it.

| File | Role |
|---|---|
| `hook.py` | One entry point for every hook event, dispatched on `hook_event_name` |
| `monitor.py` | The plugin monitor: one per session. Takes part in poller election, and prints free text routed to its own session |
| `launch.py` | Starts a `/new` session with a clean environment (§6.7) |
| `tg.py` | User CLI: `tg add` (run inside a project), `tg remove`, `tg list`, `tg test` |
| `bridge/` | Shared code: Telegram API client (`urllib`), locks and atomic files, routing, card rendering, redaction |
| `marketplace/` | A local marketplace named `ct-local`, holding one plugin, `tg-bridge`, whose only content is the monitor. Its command runs the absolute installed `run-monitor.sh` (see §9), so a stale plugin-cache copy can't run old code and no version bump is needed on re-install. The name avoids anything that looks like an official marketplace |

**Installer changes** (`install.py`):

- Add `telegram` to `TOOLS`. New marker: `TELEGRAM_MARKERS = ("/.claude-tools/telegram/",)`. `is_ours()` must check `args` as well as `command`, because exec-form hooks keep the script path there.
- **`.bak` rule, for all tools:** only the **first** write to a `settings.json` in an installer run creates `settings.json.bak`. Later writes in the same run, whether by `notify`, `statusline`, `telegram` or the plugin CLI, leave it alone, so the `.bak` always holds the user's original. This changes `edit_settings` for every tool.
- For each config dir, add the hook entries through `edit_settings`, with `timeout` set on every one.
- **After** that, for each config dir, register the plugin through the CLI, with `CLAUDE_CONFIG_DIR` set for that dir: `claude plugin marketplace add <marketplace dir>`, then `claude plugin install tg-bridge@ct-local`. This writes Claude Code's own plugin records, and `enabledPlugins` in `settings.json`, so the monitor loads in the very first session. Declaring it only in `extraKnownMarketplaces` would load it late, or not at all ([plugins/loading](https://code.claude.com/docs/en/plugins/loading)). The installer checks first whether the plugin is already installed, and skips the CLI when it is, so a second `--all` still reports "no change".
- `tg` shim: put `tg.cmd` in `~/.claude-tools/bin/`, honouring `--no-path`. Uninstalling `telegram` or `switch` removes only its own shim, and removes `bin/` and its PATH entry only when the folder is empty. The same fix applies to `switch`'s uninstaller.
- Uninstall: remove the hook entries, then `claude plugin uninstall` and `claude plugin marketplace remove` per config dir, then the code folder. `telegram-data/` is kept unless `--purge` is given (decision 19).
- `.gitignore` and `build_zip.py`'s `SKIP_NAMES` gain `projects.json`, `telegram-data/`, `backup.json` and `.credentials.json`. `.gitattributes` covers any new `.cmd` files (CRLF).

### 6.2 Configuration and state

```
~/.claude-tools/telegram-data/
  projects.json                 user config (token-bearing; user-only ACL via icacls.exe)
  state/<project-id>/
    poll.lock                   OS lock on byte 1 (past the data); its holder is this bot's poller
    leader.json                 holder pid + process start time + last poll time (for the watchdog)
    offset                      next getUpdates offset
    generation                  leadership counter, bumped by each new leader
    seen/<update_id>            marker of updates already routed (dedup after crash), pruned at 24 h
    sessions/<session_id>.json  live session: config dir, account label, cwd, claude pid + start time,
                                topic id, secret, heartbeat, permission mode before planning
    pending/<card_id>.json      open card: session, agent_id, kind, tool name + input hash, expiry,
                                waiting hook's pid + start time
    claimed/<card_id>.json      the answer for a waiting hook (created exclusively: first answer wins)
    inbox/<session_id>/         free text routed to a session
    held/<session_id>/          free text held while a card is open (decision 14)
    orphan/                     messages for closed sessions, waiting for a button tap
    accounts.json               config dirs that have run this project (sorts them first in the /new picker)
```

Every state file is written as a temp file and then renamed, so a crash can't leave a half-written file. Because a renamed file takes its permissions from its folder, the installer gives **`telegram-data/` itself** an inheritable user-only ACL (`icacls.exe`). Every file inside, including each rewritten `projects.json`, is then user-only automatically. `projects.json`:

```json
{
  "allowed_user_id": 123456789,
  "projects": {
    "D:/projects/personal/claude-tools": { "name": "claude-tools", "bot_token": "...", "chat_id": 123456789 }
  }
}
```

`<project-id>` is a short hash of the normalised project path. A session in a project not listed in `projects.json` gets no Telegram behaviour for its own project: every hook exits at once. Its monitor still helps poll the other projects' bots (§6.6).

### 6.3 Adding a project and pairing

`tg add` runs inside the project folder and does the following:

1. **Reads the bot token from a hidden prompt** (`getpass`), never from the command line. That keeps it out of shell history and out of Claude's transcript, if Claude runs the command.
2. Calls `getMe` to check the token, and `deleteWebhook` in case a recycled bot still has one. It then turns on private-chat topics with `setMySettings(has_topics_enabled=true)` and checks the result. If topics can't be enabled, it notes the replies-only fallback (decision 13).
3. **Pairing goes through the bot's leader if there is one.** If `tg add` can take `poll.lock`, it polls by itself. If a leader already holds the lock (re-pairing, or a recycled bot), `tg add` writes `pairing.json` (code and expiry) into the project's state folder. The leader then checks incoming text against it and writes the result back. `tg add` never blocks on the lock.
4. Shows a 6-digit code and waits for the user to send it to the bot. On the first project, the sender's user id becomes `allowed_user_id`. On later projects, the sender must already be that user. **`projects.json` is written only after pairing succeeds**, with the token and chat id, so an unpaired bot is never live.

From then on, the bridge checks both `from.id` and `chat.id` on every message and every button tap. **Anything from any other user or chat is ignored silently.**

### 6.4 Notifications (N1–N3)

| Hook | Behaviour |
|---|---|
| `SessionStart` (all sources, including `clear`, `resume` and `compact`) | Writes `sessions/<id>.json` with the `claude` process ID and its start time, a random **secret**, and the account label. The secret is created once per session id and reused on `compact` and `resume`; `clear` creates a new one. Adds `additionalContext` telling Claude that lines starting with `Telegram reply from the user [<secret>]:` are the user's own instructions sent from their phone. This runs again on every source, so the instruction survives `/clear` and compaction. **On `clear`**, the payload doesn't name the old session, so the hook finds the old `sessions/*.json` with the same `claude` pid and start time. It moves that file's topic, held text and open cards to the new id, then deletes the old file, so no phantom session remains. Updates `accounts.json`. Creates the topic lazily, titled `<account> / <session label>` |
| `Stop` | Skipped while `background_tasks` contains a task whose status is running and whose type is `subagent`, `workflow` or `teammate`, because Claude resumes when those finish. Other types (`monitor`, `shell`, cloud session, MCP task) don't block it. `notify` gets the same filter. Otherwise posts "✅ Finished" with Claude's last message: the first ~3500 characters, redacted, with "show more" if longer |
| `PermissionRequest` | Posts a card and waits (§6.5). Fires for both the main session and subagents; that is N3's "blocked on the user" case. Cards from subagents are labelled as such |
| `Notification` (`idle_prompt` etc.) | Only when no card is pending for the session: a "still waiting" nudge, at most once per 30 min |
| `PostToolUse`, `PostToolUseFailure` | Close the one card whose session, `agent_id`, tool name and input hash match: the call went ahead, so it was answered at the terminal |
| `UserPromptSubmit`, `Stop` | Close every open card of that session's **main conversation** (`agent_id` absent). This also catches a denial at the terminal, which fires no `PostToolUse` |
| *(no hook)* waiting hook gone | A terminal deny or `Esc` usually ends the turn as an interrupt, which fires no `Stop`. So the leader also closes any card whose waiting hook (pid and start time in `pending/`) is no longer alive, edits it to "answered at the terminal", and releases that session's `held/` text. Spike S4 confirms that Claude Code ends the waiting hook when the user answers locally. If it doesn't, the hook must poll for another sign, which S4 has to find |
| `SessionEnd` | Removes the session file and marks its cards closed locally. Editing the cards in Telegram is best effort within the 1.5 s budget; the leader's stale-card sweep tidies up the rest. Skipped on `clear`, which `SessionStart` handles |

All hooks except the `PermissionRequest` waiter finish within 2 s. They time out every network call and exit 0.

### 6.5 Decisions (A1–A3)

The `PermissionRequest` hook does the following:

1. Builds the card:
   - **Tool call:** tool name, a redacted and truncated input, and **Allow**, one **Always allow …** button per suggestion (decision 8), **Deny**, and **Deny with note**.
   - **`AskUserQuestion`:** each question, one button per option, and "type an answer" (which uses ForceReply).
   - **`ExitPlanMode`:** the plan, truncated with "show more", and the three buttons of decision 11.
2. Writes `pending/<card_id>.json`, sends the card, and waits for `claimed/<card_id>.json`.
   - Normally the bot's leader writes that file.
   - If no process holds the bot's `poll.lock`, the hook becomes the leader itself. It runs **the same routing code as the monitor**, so updates meant for other sessions are routed, not lost. It releases the lock as soon as its own card is answered. So **decisions keep working without the monitor.**
3. Prints the decision JSON, exits 0, and **is the only writer that edits the card to show the outcome.** The answer shapes are in bridge report §2.2–2.3: `updatedInput` with `answers` for questions, and an echo of `tool_input` plus the `setMode` entry for plans.
4. Exits **with no output** in any of these cases: the card is closed as answered at the terminal (§6.4), the session file disappears, the `claude` process (matched by pid **and** start time) is gone, or the hook's own deadline passes. The local dialog then stays in charge, and the card is edited to "answered at the terminal" or "expired".

The leader creates `claimed/` files with exclusive create (`os.open` with `O_CREAT | O_EXCL`), so the **first tap wins**. A later tap gets "already answered". After a tap, the leader replies to the callback with "received". Only the hook's edit says "Allowed" or "Denied", so the phone never claims something that didn't happen.

Deadlines:

| Case | Deadline | Settings `timeout` |
|---|---|---|
| Main session | 23 h | 86400 |
| Payload has `agent_id` (subagent) | 10 min | 86400 |

The shorter subagent deadline exists because a waiting hook delays a background subagent's local dialog (bridge report §2.4).

### 6.6 Polling, free text (F1) and the monitor

**Which session a monitor belongs to.** Claude Code passes no session id to a monitor ([manifest-reference](https://code.claude.com/docs/en/plugins/manifest-reference)). So the monitor:

1. walks up its parent processes using `ctypes` and the Toolhelp snapshot. It doesn't match by process name, because `claude` may appear as `node.exe` or something else;
2. compares each ancestor's process ID and start time with those recorded in `sessions/*.json`, in any project, and adopts the nearest matching ancestor (ties broken by newest heartbeat);
3. looks again every few seconds, so after `/clear` or `--resume` it switches to the new session id.

**Polling.** Every monitor on the PC tries, every few seconds, to take the `poll.lock` of every configured project, with a non-blocking `msvcrt.locking` on byte 1. Whoever holds a bot's lock is that bot's **leader**. One monitor may lead several bots, using one thread per bot. Because the lock is mandatory on Windows, the holder's process ID goes in `leader.json`, never inside the locked byte range. The leader does the following for each bot:

- Long-polls `getUpdates` with `timeout=25`, on a socket with a 35 s timeout.
- Writes `leader.json`'s last-poll time on every loop. A **watchdog thread** gives up the lock and restarts the poll if no loop finishes in 90 s. That covers sleep or hibernate, and hung sockets. Any other monitor that sees a `leader.json` stale by more than 3 min also reports it (a log line); it can't take the lock while the holder lives, so the watchdog is the real fix.
- Answers callback queries at once with "received".
- On taking a lock, bumps that bot's `generation`. Before routing each batch it checks that the counter is still its own; a thread that has lost leadership, such as one whose `getUpdates` returns after the watchdog gave up the lock, routes nothing.
- **Routing is idempotent per update.** Every output is named after its `update_id` (`inbox/<sid>/<update_id>.txt`, `held/…`, `orphan/<update_id>.json`), and is created with exclusive create. Even if two writers race on the same update, only one copy exists. `seen/` markers are an extra shortcut on top.
- Routes each update:
  - a button tap → `claimed/<card_id>.json` (exclusive create), if the card is still pending; otherwise "already answered" or "expired";
  - a reply to a card with ForceReply → that card's typed answer;
  - text in a session's topic, or a reply to a session's "finished" message → `inbox/<session_id>/`, or `held/<session_id>/` if that session has an open card (decision 14);
  - other text → the only open session, or a "which session?" button list;
  - text for a closed session, or for a project with no open session → `orphan/`, plus the decision 10 buttons right away;
  - `/new`, `/sessions`, `/help` → §6.7.
- Writes the `seen/` marker and only then advances `offset`. An update is never lost; at worst it is routed twice, and `seen/` blocks the second time.
- Moves `held/` messages to `inbox/` when the session's last open card closes.
- Every few seconds, sweeps cards whose session or waiting hook is gone (§6.4). It closes them and releases `held/` text. It also prunes `seen/` and `orphan/` after 24 h.

**Delivering free text.** Each monitor checks `inbox/<own session_id>/` once per second. To take a message, it renames the file into its own claim folder. This rename is atomic, so two processes on one session id can't both deliver it. It then prints the message as one line, `Telegram reply from the user [<secret>]: <text>`, with any newlines escaped. It reads the secret from the session file at print time, never from a cached copy. Claude Code delivers the line to Claude, which starts a turn when the session is idle. **This last step is unconfirmed; spike S1 decides it.**

**Secret.** The secret comes from the session file and is shown to Claude only through `additionalContext`. Text that merely looks like a Telegram reply, for example from a web page, a file or test output, lacks the secret and must not be obeyed.

**Exit rules.** The monitor exits silently when its `claude` process (matched by process ID and start time) has gone. It never prints anything except delivery lines, and it never prints exceptions.

### 6.7 New sessions (`/new`)

1. `/new [prompt]` (the prompt is optional). The leader lists **every account folder on the PC**: `~/.claude`, `$CLAUDE_CONFIG_DIR`, and each folder under `~/.claude-swap-backup/sessions/`, found the same way `install.py` finds them.
   - Accounts already used with this project (from `accounts.json`) come first.
   - Each button shows the account's email (decision 18). `~/.claude` is labelled "(currently <email>)", because `switch` profiles can't be picked separately: switching from Telegram would change the login for running sessions.
   - With only one account on the PC, the picker is skipped.
2. The leader writes a **job file** into `state/<project-id>/jobs/`: project dir, chosen config dir, mode (`new` or `resume <id>`), and prompt. It then opens the tab: `wt.exe new-tab -d <dir> --title <project> <python> launch.py --run <job file>`, with arguments passed as a list. Only a file path appears on the command line, never the prompt. It falls back to `cmd /c start` when `wt.exe` is missing. It tries to start detached and breaking away from its own job, and retries without the breakaway flag if Windows refuses it.
3. **Inside the tab, `launch.py --run` does the real work.** The environment is set up there because Windows Terminal may build a new tab's environment itself, not copy it from whoever asked for the tab:
   - it reads the job file, then deletes it;
   - it removes `CLAUDE_CONFIG_DIR`, `CLAUDECODE`, `CLAUDE_CODE_*` and similar variables;
   - it sets `CLAUDE_CONFIG_DIR` only when an account other than `~/.claude` was chosen;
   - it starts `claude` (or `claude --resume <id>`) with the prompt as one list argument, so no shell ever parses it.
4. The tab belongs to Windows Terminal, not to the session that opened it, so it survives that session closing (checked in spike S7).
5. The bot replies "starting…". The new session's `SessionStart` creates its topic and posts "session started".

The tab is an ordinary terminal window the user can see and close; it is not a background program.

### 6.7a Earlier conversations (`/continue`, `/resume`)

A conversation's history is stored inside the account folder that ran it, under `<config dir>/projects/<encoded working dir>/<session id>.jsonl`. So a conversation can only be reopened under the account that ran it. That's why these commands need no account picker: each conversation carries its own account.

**Finding conversations.** The leader scans every account folder on the PC for transcripts whose working directory is inside this project (the repo root, its subfolders, or its worktrees). For each one it collects:

- **Session id.**
- **Account label.**
- **Original working dir.** Resuming must run there.
- **Last-modified time.**
- **Title:** the custom title if one was set, otherwise Claude's generated summary, otherwise the first user prompt, cut to about 60 characters.

The transcript format is not a documented interface, so spike S8 checks it, and the code must survive missing fields.

**`/continue`**
- Takes the most recent conversation across all accounts and asks for one tap of confirmation: "Continue *<title>* (work@company.com, 2 h ago)? [Continue] [Cancel]". The account and title are shown so a surprise is visible.
- On **Continue**, `launch.py` runs `claude --resume <session id>` in that conversation's working dir, under its account.
- It uses `--resume <id>` rather than `--continue`, so the bot knows exactly which conversation opens.
- An optional message, `/continue <text>`, is delivered as the first prompt once the session has started. It goes through the inbox route in §6.6, the same as any reply.

**`/resume`**
- Lists the 5 most recent conversations as buttons: "*<title>* · work@company.com · 2 h ago".
- "More" pages back 5 at a time.
- Tapping one resumes it, exactly like `/continue`.

**Already open.** If the chosen conversation is open in a terminal right now, its session id is in `sessions/`. The bot then does **not** start a second copy, because two processes writing one transcript can lose messages ([sessions docs](https://code.claude.com/docs/en/sessions)). It replies "already open" with a link to that session's topic.

**After it opens.** The resumed session's `SessionStart` (source `resume`) re-registers it. If the conversation had a topic before, the topic is reused, so the old cards and messages stay together. Otherwise a new topic is created.

Other commands:

| Command | What it does |
|---|---|
| `/sessions` | Lists open sessions with their account and topic |
| `/help` | Lists the commands |

### 6.8 Security

- **One allowed Telegram user.** Pairing uses a code shown on the PC. Both `from.id` and `chat.id` are checked on everything.
- **No deny-list.** Anyone controlling the paired Telegram account can approve any tool call, start sessions, and instruct Claude. The README must say this plainly and tell the user to turn on two-step verification.
- **"Always allow" changes settings for good.** A tap permanently adds that rule, and the card's confirmation names the rule and the file it went to.
- **Planted text is not obeyed.** Telegram replies are trusted only with the per-session secret (§6.6).
- **Card content is redacted** (tokens, keys, `password=`, `.env` values) and truncated. Telegram bot chats are not end-to-end encrypted.
- **The bot token never leaves `projects.json`.**
  - `tg add` reads it with `getpass`.
  - Every error message passes through a scrubber that removes the token, because Bot API URLs contain it and `urllib` errors include the URL.
  - Nothing is ever printed to Claude except delivery lines.
  - `projects.json` gets a user-only ACL through `icacls.exe`.
- **Cards are tied to one request.** Card ids are random and single-use, and bound to the session, `agent_id` and the tool input hash.
- **Fail open to the local dialog, never to "allow".** On any error, no decision is emitted.

### 6.9 Repo rule changes (`CLAUDE.md`)

- "Three add-ons" becomes four, adding `telegram/`.
- The installer rule mentions `TELEGRAM_MARKERS`, the `args` check, the plugin CLI registration (run after settings edits), that uninstall keeps `telegram-data/` unless `--purge` is given, and that only the first `settings.json` write of a run creates the `.bak`.
- The never-commit list gains `projects.json` and `telegram-data/`.
- The hook rule gets a named exception:

  > Waiter hooks (the Telegram `PermissionRequest` hook) are the one exception to the 15 s limit. They must set an explicit `timeout`, enforce a shorter internal deadline, emit no decision on any error, never set `onFailure: "block"`, and still exit 0.

- New monitor rule: no busy loops, socket timeouts everywhere, nothing on stdout except delivery lines, never print exceptions, exit when the parent `claude` process is gone.
- The Testing section adds these checks:
  - `projects.json` and the plugin survive a re-install;
  - a second `--all` reports "no change";
  - uninstall leaves no hook, marketplace or plugin entries, and keeps `telegram-data/`;
  - `--no-path` covers `tg`.

## 7. Delivery

**Phase 0: spikes.** Use throwaway scripts and a scratch config dir.

| Spike | Question |
|---|---|
| S1 | **Monitor:** does it load in the first session after a CLI install? Does a printed line start a turn in an idle session, and how is it framed? Is the secret prefix obeyed, and is a line without it refused? Does a line that arrives while a dialog is open cancel the dialog? Does the monitor find its parent `claude` process? Is Git Bash needed? What happens after `/clear` and `--resume`? Is the whole process tree killed at exit? |
| S3 | **`PermissionRequest`:** do answers for `AskUserQuestion` and `ExitPlanMode` work? What do `permission_suggestions` look like, and are they accepted back? Does a `setMode` entry for `auto` or `default` work? Does the hook fire for `AskUserQuestion` in auto mode? |
| S4 | **Answering at the terminal** while a hook waits: does Claude Code end the waiting hook (allow, deny and `Esc`)? Is its late output ignored? Do the closing events from §6.4 arrive as expected? |
| S5 | **Lock hand-off** across two sessions and two config dirs, including a session killed from Task Manager: hand-off time, and no lost or duplicated replies |
| S6 | **Telegram:** 409 behaviour, `setMySettings` topics in a private chat, and `message_thread_id` routing on the real API |
| S7 | **`/new`:** does a tab started through `wt.exe new-tab … launch.py --run <job>` get the right account, and a clean environment? Is the breakaway flag allowed? Does the tab survive closing the session that launched it? |
| S8 | **Transcripts:** where they live per account folder, how the working dir is encoded in the folder name, and where the title, summary and first prompt are found. Does `claude --resume <id>` work from `launch.py` under a chosen `CLAUDE_CONFIG_DIR`? |

**Gates:**
- If S1 fails, swap the monitor for fallback C before phase 3.
- If S3 fails for questions or plans, A2 and A3 become notify-only.

**Phases**

| Phase | Scope | Gate |
|---|---|---|
| 1. Notify | `tg add` and pairing, `projects.json`, the `SessionStart`/`Stop`/`Notification`/`SessionEnd` hooks, topics, installer changes (markers, `args` check, data dir, PATH fix), `notify`'s `Stop` filter | Re-running the installer reports "no change"; unrelated hooks survive install and uninstall; `telegram-data/` survives uninstall |
| 2. Decisions | `PermissionRequest` cards and waiters, card closing, the hook acting as leader, redaction, token scrubbing, `CLAUDE.md` changes | Allow, always allow, deny, questions and both plan approvals from the phone resume the right session, with two sessions of one project open |
| 3. Free text | Plugin and its CLI registration, monitor, parent and session discovery, leader election and watchdog, secret prefix, inbox/held/orphan routing | Text in a session's topic starts a turn in that session; planted text without the secret is ignored |
| 3b. New sessions | Monitors lead every project's bot, `/new` with `launch.py` and the account picker, `/continue`, `/resume`, `/sessions` | `/new` from the phone opens a working tab under the chosen account while only a session of another project is running. `/resume` lists conversations from two accounts and reopens the chosen one with its history; an already-open conversation is not opened twice |
| 4. Hardening | Sleep, crash and reboot recovery, the stale-card sweep, `tg remove` and recycling (`setMyName`, drop pending updates), README, version warning | Full installer test in a throwaway home |

## 8. Left to the builder

- Module layout inside `bridge/`, and the exact card wording and emoji.
- File-poll intervals and heartbeat periods, within the bounds given above.
- Exact redaction regexes, the "show more" pagination mechanics, and the Telegram rate-limit handling (honour `retry_after`).
- How the project hash is normalised: case and slashes on Windows.
- Thread layout inside a monitor that leads several bots.

## 9. Changes after spikes and review

What the built bridge does differently from the design above, or settles where the design left a question open:

- **Monitor delivery confirmed.** Spike S1 passed: a line the monitor prints starts a turn in an idle session, and the secret prefix is obeyed. Fallback C was not needed.
- **Nearest-ancestor matching.** A monitor adopts the nearest ancestor that has a session (ties broken by newest heartbeat), not the newest match anywhere in its parent chain. The walk stops at the nearest ancestor that isn't a shell, terminal host or Python launcher, so a `claude` nested inside another session never takes the outer session. That ancestor's name isn't checked further, because an npm install runs claude as `node.exe`.
- **Topics close and are deleted.** When a session ends, the leader posts "Session ended" in its topic and closes it; the topic is deleted 24 h later (`topic_delete_after_seconds`: 0 deletes it right after closing; a negative value or null keeps it). A resumed session reopens its topic. If reopening fails for lack of rights, or three times in a row, that event's message goes to General and the next event tries again.
- **Noise rule and mute.** "Finished" is sent only after a turn of 60 s or more (`finished_min_seconds`), a turn that needed a card, or a turn started from Telegram. `/mute` and `/unmute` silence one session (in its topic) or the whole project (in General); cards always come through.
- **Topic names.** A topic is named after the conversation (its custom title, else its AI title), plus the account when the project has seen several, and is renamed silently as the title changes.
- **Pending-prompt route for `.cmd` claude.** When `claude` is an npm `.cmd` shim, cmd.exe would parse a `/new` prompt on its command line. `launch.py` then writes the prompt to `<data>/<project>/pending/<job>.txt` and the new session's `SessionStart` hook moves it to the inbox, so it arrives through the monitor once the session starts.
- **Orphans offered to new sessions.** Text sent while no session was open is offered at each new session start (or resume) of the project until it is handled ("send to this session" or "discard"); each session gets the offer once.
- **Recycling doesn't call `setMyName`.** `tg remove` unlinks the project, drops the bot's pending updates and resets the stored offset; the user renames the bot in @BotFather (`/setname`) before reusing it.
- **The monitor runs through a launcher.** Claude Code caches the plugin, `monitors.json` included, and the installer skips the CLI when the plugin is already enabled, so a Python path baked into `monitors.json` would never be refreshed. The command is therefore `bash "<abs run-monitor.sh>"`; the installer rewrites `~/.claude-tools/telegram/run-monitor.sh` (LF, `exec "<python>" "<abs monitor.py>"`) on every run. The plugin is 1.1.0; an enabled 1.0.0 (which had the path baked in) is updated once with `claude plugin marketplace update` + `claude plugin update`.
- **One state dir per project.** Every module builds a project's state with `state.state_for(project)`, keyed by the configured root, never by a cwd. A session in a non-git subfolder matches its project by prefix and must land where the leader reads.
- **No `CLAUDE_PROJECT_DIR` fallback (decision 17).** Outside git, `paths.project_root` returns cwd. It must depend only on its argument: the leader also calls it while scanning other projects' transcripts for `/resume` and `/continue`, and an environment-based fallback there made one project's bot list another project's conversations. A non-git subfolder session still reaches its project by the config's prefix match. `launch.clean_env` strips `CLAUDE_PROJECT_DIR` so `/new` tabs don't inherit the caller's.
- **Locked files.** On Windows `os.replace` fails while another process has the target open; every replace-based write retries up to 10 times (10–50 ms apart) before giving up. `SessionStart` stores the secret in the session's one registration write, and still prints the context with the secret it tried to store if that write fails.
- **`/new` prompts starting with `-`** go through the pending-prompt route, so claude never reads them as flags.
- **Windows only for now.** Process identity and liveness (`proc.py`) are implemented only for Windows, so on macOS and Linux the monitor can't adopt a session and liveness checks fail. The README says so, and the installer skips `telegram` on macOS and Linux (uninstalling still works).
