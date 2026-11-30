# Claude Code native (first-party) capabilities for phone monitoring and response — state as of 2026-11-28

Source vintage: official docs at code.claude.com fetched 2026-11-28; newest Claude Code release at that time was v2.1.332 (2026-11-25) per the [changelog](https://code.claude.com/docs/en/changelog.md). "CHANGELOG" below means the raw [anthropics/claude-code CHANGELOG.md](https://github.com/anthropics/claude-code/blob/main/CHANGELOG.md) (version numbers only, no dates). GitHub issues and news articles are secondary and marked as such.

Quick matrix (details and sources in the sections below):

| Mechanism | (a) Outbound push to phone | (b) Inbound reply resumes the ORIGINAL local session | Status |
| :- | :- | :- | :- |
| Remote Control + Claude mobile app | Yes (native app push, two `/config` toggles) | Yes: messages, permission prompts, `AskUserQuestion` | GA since Aug 2026 |
| Channels (Telegram / Discord / iMessage plugins) | Yes, as chat messages (Claude's `reply` tool; relayed permission prompts) | Yes: chat messages and `yes/no <id>` permission verdicts into the same session | Research preview |
| Cloud sessions (claude.ai/code, `--cloud`) | Push for cloud sessions exists (changelog evidence) | Yes, but it is a cloud session, not the local one | Available on paid plans |
| Agent view (`claude agents`) / background sessions | Local terminal notification + `Notification` hook only; no phone push of its own | Not from phone by itself | Research preview |
| Dispatch (Desktop + mobile) | Yes (push when finished / needs approval) | Spawns Desktop sessions; not for existing CLI sessions | Not available to new users |
| Claude Tag (Slack) | n/a | No: spawns cloud sessions | Team/Enterprise only |

## Remote Control: how it works, what the phone can do, requirements, limits

### Takeaway
Remote Control is the primary first-party answer: it exposes a locally running CLI session in the Claude mobile app's Code tab and at claude.ai/code, where the user can send messages and answer permission prompts and `AskUserQuestion` questions, and the original local session continues. It is out of research preview (Aug 2026), needs a claude.ai subscription login (no API keys), uses outbound HTTPS only, and requires the local `claude` process to stay alive.

### Cited Findings

Starting it
- Three CLI modes: `claude remote-control` (alias `claude rc`, server mode), `claude --remote-control` / `--rc` (interactive session with RC on, optional name), and `/remote-control` / `/rc` inside an existing session ("carries over your current conversation history"). Also available in the VS Code extension and Desktop app via `/remote-control`. — [Remote Control docs](https://code.claude.com/docs/en/remote-control)
- Auto-connect for every interactive session: `/config` → **Enable Remote Control for all sessions** (`on` / `off` / `default`), or `remoteControlAtStartup: true` in user `~/.claude/settings.json` or managed settings. In project/local settings a `false` is honored and a `true` is ignored. — [Remote Control docs](https://code.claude.com/docs/en/remote-control)
- "With this setting on, each interactive Claude Code process registers one remote session. If you run multiple instances, each one gets its own remote session." — [Remote Control docs](https://code.claude.com/docs/en/remote-control)
- Server mode flags: `--name`, `--remote-control-session-name-prefix` (defaults to hostname; env `CLAUDE_REMOTE_CONTROL_SESSION_NAME_PREFIX`), `--spawn same-dir|worktree|session`, `--capacity <N>` (default 32 concurrent sessions), `--continue` / `--session-id` (v2.1.200+), `--permission-mode`, `--settings <file>` (v2.1.321+). — [Remote Control docs](https://code.claude.com/docs/en/remote-control)
- Since week 34 (Aug 17–21, 2026, v2.1.234–v2.1.239): "Any machine running `claude remote-control` now shows up as a device card at the top of the Code tab in the Claude app"; tapping it lets the user pick a directory and start a new session on that machine from the phone. — [What's new, 2026 week 34](https://code.claude.com/docs/en/whats-new/2026-w34.md)
- `disableRemoteControl` setting turns it off entirely. — [Remote Control docs](https://code.claude.com/docs/en/remote-control)

What the phone / web sees and can do
- Sessions appear in the session list at claude.ai/code and under **Code** in the Claude mobile app; "Remote Control sessions show a computer icon with a green status dot when online." Connect by URL, QR code, or picking the session by name. — [Remote Control docs](https://code.claude.com/docs/en/remote-control)
- Conversation, subagent and workflow progress "stay in sync across all connected devices, so you can send messages from your terminal, browser, and phone interchangeably." Images/files can be attached from the phone. — [Remote Control docs](https://code.claude.com/docs/en/remote-control)
- Permission prompts and questions are answerable remotely: "Claude Code keeps permission prompts and `AskUserQuestion` questions open until you answer them." Other forwarded dialogs (for example the model-choice prompt after a safety refusal) expire after five minutes by default, configurable via `dialogExpiry` (v2.1.224+). — [Remote Control docs, Limitations](https://code.claude.com/docs/en/remote-control#limitations)
- The `/config` toggle **Push when actions required** is described as being "for permission prompts and questions". — [Remote Control docs, Mobile push notifications](https://code.claude.com/docs/en/remote-control#mobile-push-notifications)
- Not every prompt is remotely answerable: v2.1.323 "Fixed Remote Control showing a session as running while it waited on a permission prompt that can only be answered in the terminal". — [CHANGELOG](https://github.com/anthropics/claude-code/blob/main/CHANGELOG.md)
- Permission modes selectable from the app for Remote Control sessions: Manual, Accept edits, Plan, Auto. Bypass permissions cannot be selected from the app. — [Claude Code on mobile](https://code.claude.com/docs/en/mobile)
- Local-only commands such as `/plugin` and `/resume` do not work from mobile/web. Working from mobile/web: `/compact`, `/clear`, `/context`, `/usage`, `/exit`, `/recap`, `/model <x>`, `/effort <x>`, `/rename`, `/mcp` (text summary on mobile), `/config key=value` (mobile). A line starting with `!` sent from the phone goes to Claude as a message and does not run in shell mode. — [Remote Control docs](https://code.claude.com/docs/en/remote-control#limitations)
- The diff pane, model picker (v2.1.238+), effort control (v2.1.234+) and stopping background subagents work from connected devices; forking is available from claude.ai/code (v2.1.277+). — [Remote Control docs](https://code.claude.com/docs/en/remote-control)

Requirements
- "Available on Pro, Max, Ultra, Team, and Enterprise plans. API keys are not supported. On Team and Enterprise, an Owner must first enable the Remote Control toggle" (off by default there). Enterprise custom roles need both the cloud sessions permission and the "Claude Code remote control" permission. — [Remote Control docs, Requirements](https://code.claude.com/docs/en/remote-control#requirements)
- Not available with Bedrock, Google Cloud's Agent Platform, Microsoft Foundry, an `ANTHROPIC_BASE_URL` pointing anywhere other than `api.anthropic.com` (LLM gateway/proxy), or a Claude apps gateway sign-in. — [Remote Control docs](https://code.claude.com/docs/en/remote-control#requirements)
- Long-lived tokens from `claude setup-token` / `CLAUDE_CODE_OAUTH_TOKEN` cannot establish Remote Control ("Remote Control requires a full-scope login token"). `ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN` or `apiKeyHelper` taking precedence also blocks it. — [Remote Control docs, Troubleshooting](https://code.claude.com/docs/en/remote-control#troubleshooting)
- Unavailable when `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC` or `CLAUDE_CODE_DISABLE_FEATURE_FLAGS` is set; with only `DISABLE_TELEMETRY` / `DO_NOT_TRACK` it works on v2.1.283+ unless Trusted Devices is required, but sessions then do not auto-connect via the default. — [Remote Control docs](https://code.claude.com/docs/en/remote-control#requirements)
- Organizations with Zero Data Retention or the HIPAA configuration cannot enable Remote Control. — [Remote Control docs](https://code.claude.com/docs/en/remote-control#connection-and-security)
- Optional **Trusted Devices** (off by default; all paid plans): requires an enrolled device plus a sign-in no more than 18 hours old, refreshed by Face ID / Touch ID / Windows Hello / passkey, before viewing or steering Remote Control sessions. — [Remote Control docs, Trusted Devices](https://code.claude.com/docs/en/remote-control#trusted-devices)

Network model and data
- "Your local Claude Code session makes outbound HTTPS requests only and never opens inbound ports on your machine. When you start Remote Control, it registers with the Anthropic API and polls for work." All traffic goes through the Anthropic API over TLS (port 443) with multiple short-lived, single-purpose credentials. — [Remote Control docs, Connection and security](https://code.claude.com/docs/en/remote-control#connection-and-security)
- While connected, "the session transcript, including your messages, Claude's responses, and tool activity, is stored on Anthropic servers." Execution and filesystem access stay local. — [Remote Control docs](https://code.claude.com/docs/en/remote-control#connection-and-security)

Limits, sleep, closing the terminal
- "One remote session per interactive process: outside of server mode, each Claude Code instance supports one remote session at a time." Server mode handles up to `--capacity` (default 32) from one process. — [Remote Control docs, Limitations](https://code.claude.com/docs/en/remote-control#limitations)
- "If you close the terminal, quit the Desktop app or VS Code that runs the session on your machine, or otherwise stop the `claude` process, the session goes offline until you bring it back." — [Remote Control docs, Limitations](https://code.claude.com/docs/en/remote-control#limitations)
- Sleep / network drop: "Claude Code reconnects automatically when your machine comes back online." Awake but offline: server mode gives up after roughly 10 minutes and exits; an interactive session keeps retrying. HTTP 403 refusals are retried for up to three minutes. A failed presence heartbeat for about 30 minutes disconnects an interactive session (`/remote-control` to reconnect). — [Remote Control docs](https://code.claude.com/docs/en/remote-control#limitations)
- After stopping a server, `claude remote-control`, `--continue` or `--session-id <id>` bring sessions back for about four hours. Interactive sessions come back through `claude --continue` / `--resume`, which reconnects the recorded Remote Control session. — [Remote Control docs](https://code.claude.com/docs/en/remote-control#resume-sessions-after-stopping-the-server)
- Resuming the same conversation in a second terminal leaves Remote Control with the first ("Remote Control not started here"). — [Remote Control docs](https://code.claude.com/docs/en/remote-control#resume-sessions-after-stopping-the-server)
- A "Remote Control disconnected" / "Can't reach" message in the app does not say whether Claude is still working on the computer. — [Remote Control docs, Troubleshooting](https://code.claude.com/docs/en/remote-control#troubleshooting)

Versions and status
- v2.1.51: "Added `claude remote-control` subcommand for external builds"; v2.1.58: "Expand Remote Control to more users"; v2.1.79: `/remote-control` added to VS Code. — [CHANGELOG](https://github.com/anthropics/claude-code/blob/main/CHANGELOG.md)
- Announced 2026-02-24/25 as a research preview, initially for Max users (secondary). — [Help Net Security, 2026-02-25](https://www.helpnetsecurity.com/2026/02/25/anthropic-remote-control-claude-code-feature/)
- "Remote Control is also out of research preview." (week of Aug 17–21, 2026, v2.1.234–v2.1.239). — [What's new, 2026 week 34](https://code.claude.com/docs/en/whats-new/2026-w34.md)
- Still under active repair in Nov 2026: v2.1.328–v2.1.332 each carry several Remote Control fixes (session status shown wrongly, repeated disconnect messages, Windows clients showing no steps for a new subagent). — [Changelog](https://code.claude.com/docs/en/changelog.md)

### Inferences
- For the user's setup (many concurrent terminal sessions), setting `remoteControlAtStartup: true` in each config dir's user settings would make every interactive session register itself without a per-session command; each process becomes its own entry in the Code tab.
- Windows is supported for the CLI side: nothing in the requirements excludes it and the changelog has Windows-specific Remote Control fixes (v2.1.331).
- Because the local process must stay alive and the machine awake, Remote Control does not help when the laptop is asleep; pending prompts simply wait until it reconnects.

### Gaps
- No documented cap on how many Remote Control sessions one account can have registered at once (only the per-server `--capacity` of 32 is documented).
- No documented list of which permission prompts are "terminal only" (the v2.1.323 changelog entry confirms the category exists but does not enumerate it). Project trust and MCP server consent are documented as local-only for channels; the Remote Control page does not state the equivalent.
- A community regression report says only one local session per machine could be remote-controlled in v2.1.179–2.1.183 ([mirror of issue #69729](https://claudeissues.com/issue/69729-regression-2-1-179-2-1-183-only-one-local-session-per-machine-can-be-remote-cont)); I did not open it and could not confirm the fix version.

## Multi-account behaviour (several accounts on one machine via CLAUDE_CONFIG_DIR)

### Takeaway
Remote Control is strictly per account: a session appears only in Claude apps signed in to the same claude.ai account (and organization) as the CLI that hosts it, and no first-party cross-account unified view is documented. The Claude mobile apps gained multi-account sign-in with in-app switching in Sept–Oct 2026, which removes the old sign-out/sign-in cycle, but how the Code tab and push notifications behave for the non-active account is undocumented.

### Cited Findings
- "Auto-connect signs in with your own claude.ai account, so a session it starts appears only in your own account's Claude apps and grants no one else access." — [Remote Control docs](https://code.claude.com/docs/en/remote-control#enable-remote-control-for-all-sessions)
- "A connected session appears in the session list at claude.ai/code and in the Claude apps on devices signed in to your claude.ai account." — [Desktop docs](https://code.claude.com/docs/en/desktop.md)
- Mobile setup: "Sign in with the same claude.ai account you use for Claude Code, and the same organization if you belong to one." Push setup repeats it: "Use the same account and organization you use for Claude Code in the terminal." — [Claude Code on mobile](https://code.claude.com/docs/en/mobile); [Remote Control docs](https://code.claude.com/docs/en/remote-control#mobile-push-notifications)
- The CLI enforces the binding: v2.1.176 "Fixed Remote Control sessions not disconnecting when you sign in to a different account"; v2.1.234 "signing this computer in to a different claude.ai account or organization now stops the running session within seconds and says why". — [CHANGELOG](https://github.com/anthropics/claude-code/blob/main/CHANGELOG.md)
- Push toggles are stored per account server-side: v2.1.299 "Fixed `/config` push notification toggles sending your account the previous setting instead of the one you just chose". — [CHANGELOG](https://github.com/anthropics/claude-code/blob/main/CHANGELOG.md)
- Agent view's supervisor is per config dir: "If you set `CLAUDE_CONFIG_DIR`, the supervisor uses that directory instead of `~/.claude` and runs as a separate instance with its own sessions." — [Agent view docs](https://code.claude.com/docs/en/agent-view.md)
- Mobile multi-account switching shipped: GitHub issue #36151 ("Multi-account switching in Claude Mobile app without shared email", opened 2026-03-19) was closed as completed on 2026-11-28 by an Anthropic contributor: "This is now available in the Claude mobile apps, so we're closing this issue." — [anthropics/claude-code#36151](https://github.com/anthropics/claude-code/issues/36151)
- Before that, per the same issue: "The built-in account switcher only works when both accounts share the same email", and switching otherwise meant a full sign-out/sign-in. — [anthropics/claude-code#36151](https://github.com/anthropics/claude-code/issues/36151)
- Community rollout reports in that thread (secondary): working on Android and iOS app version 1.260911.19 from 2026-09-14/16; UI is the initials bubble → settings → a small down arrow next to the email/subscription line opening a "selection or add account" dialog; one user reported having to "log in with paid account first, then you can add your personal account. Not the other way around." — [anthropics/claude-code#36151](https://github.com/anthropics/claude-code/issues/36151)
- News coverage dated 2026-10-29 says the iOS and Android apps can stay signed into more than one account and switch "without signing out", citing a post by @claudeai on X (secondary; I could not open the X post). — [Let's Data Science, 2026-10-29](https://letsdatascience.com/news/claude-adds-carplay-voice-mode-and-account-switching-on-mobi-a9e1f194)
- A March 2026 feature request stated: "The remote UI shows sessions from one account. There's no way to switch between accounts or workspaces." It was auto-closed as "not planned" for inactivity on 2026-04-21 with no Anthropic reply (secondary, and it predates the mobile account switcher). — [anthropics/claude-code#37317](https://github.com/anthropics/claude-code/issues/37317)
- Desktop/macOS account switching was still awaited by a commenter on 2026-09-16; the #36151 closure covers mobile only (secondary). — [anthropics/claude-code#36151](https://github.com/anthropics/claude-code/issues/36151)

### Inferences
- With N accounts in N config dirs, each account's sessions form a separate list. On the phone the user would see one account's Code tab at a time and switch accounts in the app to see the others. Nothing found suggests a merged list.
- In a browser, separate claude.ai/code logins (separate browser profiles) would be the equivalent workaround; this is my inference, not documented.
- Whether push notifications are delivered for accounts that are signed in on the phone but not currently active is the deciding question for this user, and no source answers it. The "No mobile registered" check and per-account push token registration ("open the Claude app on your phone so it can refresh its push token") suggest registration is tied to an account, so it must be tested per account.

### Gaps
- No official help-center or docs page describing the mobile multi-account feature was found: no documented account limit (one blog claims three; unverified), no confirmation that accounts with different emails are supported (the #36151 summary notes no commenter explicitly confirmed different-email switching), and nothing on Code tab / Remote Control / push behaviour per account.
- I found no first-party cross-account or cross-organization unified session view anywhere in the docs.
- Issue #36017 ("Multi-account switching on Claude Mobile") was reported closed 2026-04-17 by a mirror site; I did not open it to see the reason.

## Mobile push notifications from Claude Code

### Takeaway
Native mobile push exists and depends on Remote Control: with Remote Control active and the Claude app signed in to the same account, two `/config` toggles send pushes when Claude decides (task finished, or on request) and when action is required (permission prompts and questions). There is no finer per-event configuration, and pushes are suppressed while the user is at the connected terminal.

### Cited Findings
- "When Remote Control is active, Claude can send push notifications to your phone. A push can arrive when a long-running task finishes or when Claude needs a decision from you. You can also request a push in your prompt, for example `notify me when the tests finish`. Beyond the two on/off toggles below, there is no per-event configuration." — [Remote Control docs, Mobile push notifications](https://code.claude.com/docs/en/remote-control#mobile-push-notifications)
- Setup: install the Claude app, sign in with the same account and organization, allow OS notifications, then "run `/config` and enable **Push when Claude decides** for proactive notifications, **Push when actions required** for permission prompts and questions, or both." — [Remote Control docs](https://code.claude.com/docs/en/remote-control#mobile-push-notifications)
- Shipped in v2.1.110: "Added push notification tool — Claude can send mobile push notifications when Remote Control and "Push when Claude decides" config are enabled". The tool is named `PushNotification` in later entries. — [CHANGELOG](https://github.com/anthropics/claude-code/blob/main/CHANGELOG.md)
- Without Remote Control the tool reports "Mobile push not sent (Remote Control inactive)" (wording quoted in the v2.1.152 and v2.1.293 fix entries). — [CHANGELOG](https://github.com/anthropics/claude-code/blob/main/CHANGELOG.md)
- "Claude Code skips mobile push notifications while you are typing in or focused on the connected terminal." `CLAUDE_CLIENT_PRESENCE_FILE` (added v2.1.181) points at a marker file; pushes are skipped while it exists. — [Remote Control docs](https://code.claude.com/docs/en/remote-control#mobile-push-notifications); [CHANGELOG](https://github.com/anthropics/claude-code/blob/main/CHANGELOG.md)
- Troubleshooting: `/config` showing **No mobile registered** means the app must be opened to refresh its push token; iOS Focus modes / notification summaries and Android battery optimization can suppress or delay delivery. — [Remote Control docs](https://code.claude.com/docs/en/remote-control#mobile-push-notifications)
- There is also a "session ready" push: v2.1.214 "Fixed the Remote Control "session ready" push notification firing for sessions where Remote Control was not explicitly enabled". — [CHANGELOG](https://github.com/anthropics/claude-code/blob/main/CHANGELOG.md)
- v2.1.326 "Improved how secrets are masked in push notifications from Remote Control and cloud sessions" — so push content can include session text, and cloud sessions also push. — [CHANGELOG](https://github.com/anthropics/claude-code/blob/main/CHANGELOG.md)
- The push settings can be hidden, or unavailable when the organization has turned off Remote Control (v2.1.314 fix entry). — [CHANGELOG](https://github.com/anthropics/claude-code/blob/main/CHANGELOG.md)

### Inferences
- "Push when Claude decides" is model-discretionary (Claude calls the `PushNotification` tool), so a finished-task push is not guaranteed; "Push when actions required" is the harness-driven one that matters for blocked sessions.
- Tapping a push presumably opens the session in the Code tab where the prompt can be answered; the docs do not describe the tap target.

### Gaps
- Exact trigger rules for "Push when actions required" (delay before sending, whether idle-waiting-for-next-prompt counts) are not documented.
- The introduction version of the "Push when actions required" toggle was not found in the changelog search.
- Push behaviour with several accounts signed in to one phone is undocumented (see the multi-account section).

## Cloud sessions, `--cloud` / `--remote`, `--teleport`, agent view, background sessions, Dispatch

### Takeaway
Cloud sessions are a real phone-supervisable alternative (they keep running with the laptop off and questions can be answered from the app), but they run in a cloud VM cloned from GitHub rather than in the user's local session, and a local terminal session cannot be pushed to the cloud from the CLI. Agent view / background sessions are local supervision tools with no phone surface of their own; Dispatch is closed to new users and targets the Desktop app.

### Cited Findings

Cloud sessions
- "Cloud sessions are available on Pro, Max, Ultra, and Team plans, and for Enterprise users with premium seats or Chat + Claude Code seats." They count toward plan usage limits; no separate VM charge. — [Use Claude Code in the cloud](https://code.claude.com/docs/en/claude-code-on-the-web)
- Started from claude.ai/code, the mobile app's Code tab, Desktop, or `claude --cloud "<task>"`. "The older `--remote` spelling still works as a deprecated alias for `--cloud`." — [Use Claude Code in the cloud](https://code.claude.com/docs/en/claude-code-on-the-web)
- "The cloud VM clones your current directory's GitHub remote at your current branch, not your local checkout, so push first if you have local commits." Without a usable GitHub remote the repo is bundled and uploaded (under 100 MB; untracked files excluded; on native Windows uncommitted changes to tracked files upload regardless of file name, including sensitive ones). — [Use Claude Code in the cloud](https://code.claude.com/docs/en/claude-code-on-the-web)
- "From the CLI, session handoff is one-way: you can pull cloud sessions into your terminal with `--teleport`, but you can't push an existing terminal session to the cloud." The Desktop app can send a local session in its Code tab to the cloud. — [Use Claude Code in the cloud](https://code.claude.com/docs/en/claude-code-on-the-web)
- Phone interaction: "Open the session on claude.ai or the Claude mobile app to check progress or interact directly. From there you can steer Claude, provide feedback, or answer questions". An idle question can still be answered later "up to environment expiry". — [Use Claude Code in the cloud](https://code.claude.com/docs/en/claude-code-on-the-web)
- "`--cloud` creates cloud sessions. `--remote-control` is unrelated: it lets you monitor and steer a local CLI session". — [Use Claude Code in the cloud](https://code.claude.com/docs/en/claude-code-on-the-web)
- `claude --teleport [<session-id>]` / `/teleport` / `/tp` pulls a cloud session into the terminal; requires the same claude.ai account, the same repository and a clean git state. After teleport "the terminal gets its own copy of the session: new work there stays local... To keep steering from your phone after teleporting, start `/remote-control` in the local session." — [Use Claude Code in the cloud](https://code.claude.com/docs/en/claude-code-on-the-web)
- `claude -p "msg" --cloud <session-id>` queues a follow-up message into a running cloud session from any logged-in machine. — [Use Claude Code in the cloud](https://code.claude.com/docs/en/claude-code-on-the-web)
- Requires claude.ai sign-in (not API key / Console / third-party providers); GitHub is required for cloning and PRs in Anthropic-hosted environments; cloud app permission modes are Accept edits, Plan, Auto. — [Use Claude Code in the cloud](https://code.claude.com/docs/en/claude-code-on-the-web); [Claude Code on mobile](https://code.claude.com/docs/en/mobile)
- Cloud sessions stop after inactivity and the VM is reclaimed; reopening restores conversation history but not running shell commands or subagents. — [Use Claude Code in the cloud](https://code.claude.com/docs/en/claude-code-on-the-web#environment-expired)
- Difference from Remote Control: "Remote Control executes on your machine, so your local MCP servers, tools, and project configuration stay available. A cloud session executes on cloud infrastructure". Projects combine both (threads in the cloud, Remote Control to run a thread on your computer). — [Remote Control docs](https://code.claude.com/docs/en/remote-control#remote-control-vs-cloud-sessions)

Agent view and background sessions
- "Agent view, opened with `claude agents`, is one screen for all your background sessions: what's running, what needs your input, and what's done." Research preview, introduced in v2.1.139. Sessions are moved to the background with `/bg`, `/background`, `←`, or `claude --bg "<prompt>"` and run under a supervisor process without a terminal. — [Agent view docs](https://code.claude.com/docs/en/agent-view.md)
- States include **Needs input**: "Claude is waiting on something only you can provide: an answer to a question, a permission decision, or another prompt only you can answer". — [Agent view docs](https://code.claude.com/docs/en/agent-view.md)
- Notifications are local: "While agent view is open, Claude Code also sends a notification through your configured terminal notification channel when a local background session starts needing your input, finishes, or fails." v2.1.198 also fires the `Notification` hook with `agent_needs_input` / `agent_completed`. — [Agent view docs](https://code.claude.com/docs/en/agent-view.md); [CHANGELOG](https://github.com/anthropics/claude-code/blob/main/CHANGELOG.md)
- Limitations: "Sessions are local: background sessions run on your machine. They are preserved across sleep but stop if the machine shuts down." Each uses subscription quota independently. — [Agent view docs, Limitations](https://code.claude.com/docs/en/agent-view.md)
- The agent view page as fetched does not mention Remote Control, the mobile app or phone access. — [Agent view docs](https://code.claude.com/docs/en/agent-view.md)

Dispatch
- "Dispatch isn't available to new users." It is a persistent conversation in Cowork that can spawn Code sessions in the Desktop app; "You get a push notification on your phone when it finishes or needs your approval." Requires Pro, Max or Ultra; not on Team or Enterprise. — [Desktop docs, Sessions from Dispatch](https://code.claude.com/docs/en/desktop.md#sessions-from-dispatch)

### Inferences
- Cloud sessions answer "supervise from phone with the laptop closed" but do not answer "resume my ORIGINAL local CLI session"; they also lose local MCP servers, uncommitted/untracked state and non-GitHub remotes.
- Agent view is the native desktop-side "which of my many sessions needs me" list, per config dir; combined with auto-connect Remote Control it may also surface those sessions on the phone, but the docs fetched do not state whether background (`--bg`) sessions honour `remoteControlAtStartup`.
- "FleetView" appears only as an internal agent-type label in this environment; I found no public feature by that name. The public names are agent view / `claude agents` and background sessions.

### Gaps
- Whether background sessions under the supervisor register with Remote Control (the auto-connect docs speak of "interactive" sessions) is not stated in the pages read.
- Push-notification settings for plain cloud sessions were not found in the docs read; only changelog entries (v2.1.292 routine push setting, v2.1.326 secret masking) show they exist.
- Cloud environment expiry duration was not captured.

## Channels (research preview): Telegram / Discord / iMessage, `--channels`, permission relay

### Takeaway
Channels are a first-party but research-preview way to chat with an already-running local session from a phone messenger: an MCP plugin on the same machine pushes messages into the session, Claude replies through the plugin, and plugins that declare permission relay can forward tool-approval prompts for a `yes/no <id>` answer. They are opt-in per session via `--channels`, authenticate senders by pairing/allowlist, and do not relay project-trust or MCP-consent dialogs.

### Cited Findings
- "A channel is an MCP server that pushes events into your running Claude Code session... Channels can be two-way: Claude reads the event and replies back through the same channel, like a chat bridge. Events only arrive while the session is open". — [Channels docs](https://code.claude.com/docs/en/channels)
- Status and auth: "Channels are in research preview. They require Anthropic authentication through claude.ai or a Console API key, and are not available on Amazon Bedrock, Google Cloud's Agent Platform, or Microsoft Foundry. Team and Enterprise organizations must explicitly enable them". — [Channels docs](https://code.claude.com/docs/en/channels)
- Versions: v2.1.80 "Added `--channels` (research preview)"; v2.1.81 "Added `--channels` permission relay — channel servers that declare the permission capability can forward tool approval prompts to your phone"; v2.1.128 "`--channels` now works with console (API key) authentication". Secondary sources date the launch to 2026-03-19/20. — [CHANGELOG](https://github.com/anthropics/claude-code/blob/main/CHANGELOG.md)
- Supported plugins: Telegram, Discord, iMessage (macOS only, reads `~/Library/Messages/chat.db`), plus the fakechat localhost demo; each requires Bun. Installed with `/plugin install telegram@claude-plugins-official`, configured with `/telegram:configure <token>` (saved to `~/.claude/channels/telegram/.env`). — [Channels docs](https://code.claude.com/docs/en/channels)
- Per-session opt-in: start with `claude --channels plugin:telegram@claude-plugins-official` (several plugins may be space-separated). "Being in `.mcp.json` isn't enough to push messages: a server also has to be named in `--channels`." "In all cases, no channel runs until a user opts it in for the session with `--channels`." — [Channels docs](https://code.claude.com/docs/en/channels)
- During the preview `--channels` accepts only plugins on an Anthropic-maintained allowlist (the `claude-plugins-official` channel plugins) or an organization's `allowedChannelPlugins`; custom channels need `--dangerously-load-development-channels` with a confirmation dialog, interactive sessions only. Neither flag appears in `claude --help`. — [Channels docs](https://code.claude.com/docs/en/channels#research-preview); [Channels reference](https://code.claude.com/docs/en/channels-reference)
- Sender security: Telegram/Discord pair by DMing the bot for a code, then `/telegram:access pair <code>` and `/telegram:access policy allowlist`; iMessage lets self-chat through and adds others with `/imessage:access allow`. "Anyone who can reply through the channel can approve or deny tool use in your session". — [Channels docs, Security](https://code.claude.com/docs/en/channels#security)
- Org controls: managed settings `channelsEnabled` (master switch; claude.ai Team/Enterprise blocked until an Owner enables it) and `allowedChannelPlugins`. "Pro, Max, and Ultra users without an organization skip these checks entirely". — [Channels docs, Enterprise controls](https://code.claude.com/docs/en/channels#enterprise-controls)
- Network model: the plugin "runs locally and polls the platform's API for new messages... No URL to expose." Claude Code spawns it as a stdio subprocess. — [Channels reference](https://code.claude.com/docs/en/channels-reference)
- Permission relay: "A two-way channel can opt in to receive the same prompt in parallel and relay it to you on another device. Both stay live: you can answer in the terminal or on your phone, and Claude Code applies whichever answer arrives first". — [Channels reference, Relay permission prompts](https://code.claude.com/docs/en/channels-reference#relay-permission-prompts)
- Relay scope: "Relay covers tool-use approvals like `Bash`, `Write`, and `Edit`. Project trust and MCP server consent dialogs don't relay; those only appear in the local terminal." — [Channels reference](https://code.claude.com/docs/en/channels-reference#relay-permission-prompts)
- Relay protocol: Claude Code sends `notifications/claude/channel/permission_request` with `request_id` (five lowercase letters, no `l`), `tool_name`, `description`, `input_preview`; the server answers with `notifications/claude/channel/permission` carrying `request_id` and `behavior` `allow` or `deny`. "Neither verdict affects future calls." Text is sanitized (v2.1.211+) and credentials masked (v2.1.234+). — [Channels reference](https://code.claude.com/docs/en/channels-reference#permission-request-fields)
- If no relay answer comes: "If Claude hits a permission prompt while you're away from the terminal, the session pauses until you respond." — [Channels docs](https://code.claude.com/docs/en/channels)
- Display asymmetry: "you see the inbound message in your terminal but not the reply text"; the reply appears only on the chat platform. — [Channels docs](https://code.claude.com/docs/en/channels)
- Queuing: "Events queue into the session and are processed in order... To process independent event streams concurrently, run separate sessions." Events sent when the session has not loaded the channel are dropped silently. — [Channels reference](https://code.claude.com/docs/en/channels-reference#notification-format)
- Questions: in `-p` mode "tools that need terminal input, such as multiple-choice questions and plan mode approval, are disabled". v2.1.83 had "Disabled `AskUserQuestion` and plan-mode tools when `--channels` is active"; v2.1.126 "Fixed plan-mode tools being unavailable in interactive sessions launched with `--channels`". — [Channels docs](https://code.claude.com/docs/en/channels); [CHANGELOG](https://github.com/anthropics/claude-code/blob/main/CHANGELOG.md)
- Multiple bots on one machine: "To run multiple bots on one machine (different tokens, separate allowlists), point `TELEGRAM_STATE_DIR` at a different directory per instance." — [Telegram plugin README](https://github.com/anthropics/claude-plugins-official/tree/main/external_plugins/telegram)
- Positioning: the docs' comparison lists Remote Control for "Steering an in-progress session while away from your desk" and says channels push "events from non-Claude sources into your already-running local session." — [Channels docs, How channels compare](https://code.claude.com/docs/en/channels#how-channels-compare)

### Inferences
- Channels give (a) outbound and (b) inbound for the original session without the Claude mobile app, and they are not tied to which Claude account the phone is signed in to — relevant for the multi-account case, since one messenger can front sessions from any account.
- The cost is per-session setup: every session must be launched with `--channels`, and N concurrent sessions sharing one Telegram bot token would compete for the same polled updates, so in practice each concurrent session needs its own bot/state dir (inferred from the README's "multiple bots" note; the README does not state the conflict explicitly).
- Outbound "needs attention" messages depend on Claude choosing to call `reply`, or on a permission prompt being relayed; a session that simply finishes and goes idle sends nothing unless Claude was told to report.
- `AskUserQuestion` in interactive `--channels` sessions is unclear: the permission relay is documented for tool-use approvals only, and the v2.1.83 disablement was only documented as reverted for plan-mode tools.

### Gaps
- I did not verify in source that each official plugin (Telegram, Discord, iMessage) currently declares `claude/channel/permission`; the changelog and a secondary guide say Telegram and Discord do.
- No documented way to attach a channel to an already-running session without restarting it with `--channels`.
- No graduation date from research preview; "the `--channels` flag syntax and protocol contract may change".

## Claude in Slack / Claude Tag

### Takeaway
Not relevant to steering local sessions: the old Claude Code in Slack integration is retired, and Claude Tag (Team/Enterprise only) spawns cloud sessions from `@Claude` mentions.

### Cited Findings
- "The earlier Claude Code in Slack is retired." Team and Enterprise use Claude Tag; "Claude Tag isn't available on individual plans" (Pro, Max, Ultra), which are pointed to Projects or cloud sessions. — [Claude Code in Slack](https://code.claude.com/docs/en/slack.md)
- Claude Tag "Spawns a cloud session from an `@Claude` mention in a channel or thread". — [Channels docs, How channels compare](https://code.claude.com/docs/en/channels#how-channels-compare)
- Described as "an organization-managed @Claude in Slack that runs on the same cloud infrastructure". — [Use Claude Code in the cloud](https://code.claude.com/docs/en/claude-code-on-the-web)

### Inferences
- A Slack bridge to a local session would have to be a custom channel plugin (development flag or org allowlist); there is no official Slack channel plugin in the documented set.

### Gaps
- The Claude Tag docs on claude.com were not read; whether it can notify on local session events was not checked, though nothing in the Claude Code docs suggests it.

## Feature timeline and current status

### Takeaway
Remote Control is GA and is the only mechanism with native app push; channels and agent view remain research previews; mobile multi-account switching is weeks to months old and undocumented.

### Cited Findings
- Remote Control: v2.1.51 subcommand added; announced 2026-02-24/25 as research preview; out of research preview week of 2026-08-17 (v2.1.234–v2.1.239) with phone-started sessions via device cards. — [CHANGELOG](https://github.com/anthropics/claude-code/blob/main/CHANGELOG.md); [Help Net Security](https://www.helpnetsecurity.com/2026/02/25/anthropic-remote-control-claude-code-feature/); [What's new w34](https://code.claude.com/docs/en/whats-new/2026-w34.md)
- Push notification tool: v2.1.110; `CLAUDE_CLIENT_PRESENCE_FILE`: v2.1.181; `dialogExpiry`: v2.1.224. — [CHANGELOG](https://github.com/anthropics/claude-code/blob/main/CHANGELOG.md)
- Channels: v2.1.80 (research preview), permission relay v2.1.81, Console API key auth v2.1.128, relay restricted to session-registered channels v2.1.234; still labelled research preview on 2026-11-28. — [CHANGELOG](https://github.com/anthropics/claude-code/blob/main/CHANGELOG.md); [Channels docs](https://code.claude.com/docs/en/channels)
- Agent view: "v2.1.139 | Agent view introduced as a research preview"; still "in research preview". — [Agent view docs](https://code.claude.com/docs/en/agent-view.md)
- Mobile multi-account switching: user reports from 2026-09-14, press coverage 2026-10-29, issue closed as shipped 2026-11-28. — [anthropics/claude-code#36151](https://github.com/anthropics/claude-code/issues/36151); [Let's Data Science](https://letsdatascience.com/news/claude-adds-carplay-voice-mode-and-account-switching-on-mobi-a9e1f194)
- Latest release at research time: v2.1.332, 2026-11-25. — [Changelog](https://code.claude.com/docs/en/changelog.md)

### Inferences
- Release cadence is roughly daily and Remote Control behaviour changed materially within the last three months, so anything here should be re-checked against the installed version (`claude --version`) before being relied on.

### Gaps
- Release dates for individual versions below v2.1.327 were not collected (the raw CHANGELOG has no dates; the docs changelog is too large to scan fully).
- The hooks reference was not read in this pass; `Notification` / `PermissionRequest` hooks as a self-built relay are outside "native push" and are only touched on via the agent view changelog entry.
