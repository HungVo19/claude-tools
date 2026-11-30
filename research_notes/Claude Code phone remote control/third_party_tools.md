# Third-party and open-source tools for monitoring and controlling Claude Code from a phone (state as of 28 Nov 2026)

Method note for the report writer: facts below come from GitHub READMEs / official docs fetched on 28 Nov 2026 unless marked "(secondary)" or "(search snippet only, page not opened)". GitHub page captures did not expose last-commit or release dates, so "alive" is judged from other dated evidence (issue dates, dated announcements) and is flagged where unknown. Several comparison articles are written by vendors of competing tools; their affiliation is noted each time. Star counts are as displayed on 28 Nov 2026.

## 1. Which tools exist and are actively maintained?

### Takeaway
The category has consolidated around a few large open-source "harness + mobile app" projects (Happy ~24.9k stars, Paseo ~26.1k, HAPI ~5.5k, CloudCLI ~14.8k) plus a long tail of small hook/bot bridges; several names from 2025 guides are dead or pivoted (Omnara pivoted away from phone remote, Crystal deprecated, Vibe Kanban's company shut down, mobilecode archived). No reliable evidence was found for tools named "Kibitz" or "CodeRemote" in this role.

### Cited Findings

Status table (stars / licence / status evidence):

| Tool | Stars | Licence | Status as of Nov 2026 |
|---|---|---|---|
| Happy (slopus/happy) | 24.9k | MIT | Active: open issues dated 3-14 Nov 2026; 5,182 commits; 686 open issues |
| Paseo (getpaseo/paseo) | 26.1k | Apache-2.0 | Appears active (no dates captured) |
| HAPI (tiann/hapi) | 5.5k | AGPL-3.0 | Appears active; 2,007 commits, (c) 2026 footer |
| CloudCLI / claudecodeui (siteboon) | 14.8k | AGPL-3.0-or-later | Appears active; renamed CloudCLI; 940 commits |
| Omnara (omnara-ai/omnara) | 3.5k | Apache-2.0 | Pivoted: now an "agent platform", not a Claude Code phone remote |
| Claude-Code-Remote (JessyTsui) | 1.3k | MIT | Probably stale: 40 commits, latest dated changelog entry 2025-08-02 |
| claude-code-telegram (RichardAtCT, now served under overwirehq) | 2.8k | MIT | Appears active; 259 commits; v1.3.0 mentioned |
| VibeTunnel (amantus-ai) | 4.7k | MIT | Not archived; 2,084 commits; no Windows |
| Vibe Kanban (BloopAI) | 28.8k | Apache-2.0 | "Sunsetting"; company shut down Apr 2026; community-maintained local-only |
| opcode (winfunc, ex-Claudia) | 22.5k | AGPL-3.0 | Desktop GUI only; 220 commits; 266 open issues; no releases published |
| Crystal (stravu) | 3.1k | MIT | Deprecated Feb 2026, replaced by Nimbalyst |
| Kiteline (hon6) | 59 | AGPL-3.0 (desktop only) | New (author joined DEV 3 Nov 2026) |
| amux (mixpeek) | ~540 (Oct 2026, vendor figure) | MIT + Commons Clause | Active, commercial cloud |
| Sled (layercodedev) | 262 | not verified | Status not verified |
| claude-push (coa00) | 8 | MIT | 1 commit only |
| telegram-slack-claude-bridge (nnluongone-debug) | 0 | MIT | 5 commits, no adoption |
| claude-code-discord-bridge (chrismdemian; fork suwa-sh) | 0 (fork) | Apache-2.0 | 112 commits; depends on Channels research preview |
| ccpoke (kaida-palooza) | not captured | MIT | Status not verified |

- Happy: 24.9k stars, 2.1k forks, MIT, monorepo containing `happy-ios` (Swift), `happy-android` (Kotlin), `happy-cli`, `happy-server` ("the relay server for encrypted sync"), `happy-push-server` (Cloudflare Worker delivering APNs/FCM); desktop app and "Happy Agent" runtime live in separate repos — [slopus/happy](https://github.com/slopus/happy)
- Happy open issues dated Nov 2026 (e.g. #2034 on 14 Nov 2026, #2030 "Happy app cannot authenticate" 12 Nov 2026, #2029 "All routes return 404" 12 Nov 2026) show the project is in active use; 686 open issues — [slopus/happy issues](https://github.com/slopus/happy/issues)
- Happy's "original CLI still works but is in maintenance mode" and the project now centres on a desktop app + Happy Agent background runtime (secondary, vendor article by Mixpeek/amux) — [amux guide](https://amux.io/guides/best-phone-apps-for-coding-agents-2026/); same "CLI is in maintenance mode" caveat repeated by a competitor (Pane) — [runpane](https://runpane.com/alternatives/omnara). The happy-cli README itself carries no maintenance-mode statement — [happy-cli README](https://github.com/slopus/happy/tree/main/packages/happy-cli)
- Paseo: 26.1k stars, 3.2k forks, Apache-2.0; clients for iOS, Android, desktop (Electron), web, CLI — [getpaseo/paseo](https://github.com/getpaseo/paseo). One article lists Paseo as AGPL-3.0, which contradicts the repo page — [dev.to hon6](https://dev.to/hon6/controlling-claude-code-from-your-phone-remote-control-vs-happy-vs-omnara-vs-paseo-vs-kiteline-3mmf)
- HAPI: ~5.5k stars, AGPL-3.0, "wraps your AI agent instead of replacing it"; Web/PWA, native iOS/Android apps, Telegram Mini App — [tiann/hapi](https://github.com/tiann/hapi); described as "a local-first alternative to Happy" (secondary) — [amux guide](https://amux.io/guides/best-phone-apps-for-coding-agents-2026/)
- CloudCLI ("aka Claude Code UI"): 14.8k stars, AGPL-3.0-or-later, npm package `@cloudcli-ai/cloudcli`, no native phone app (web UI) — [siteboon/claudecodeui](https://github.com/siteboon/claudecodeui)
- Omnara: the repo now describes an agent platform (API, Postgres, workers, `omnarad` machine daemon, `@omnara/sdk`), self-hostable with Docker Compose, with no description of attaching to Claude Code sessions — [omnara-ai/omnara](https://github.com/omnara-ai/omnara)
- Omnara history (secondary, competitor page by Pane, checked 17 Nov 2026): the Claude Code CLI wrapper was dropped in Nov 2025 because it "became unfeasible to maintain with Claude Code's constant updates" and moved to the Claude Agent SDK; a commit of 5 Aug 2026 "relaunch Omnara as an open-source agent control plane" replaced the product; iOS/Android store listings "return 404" as of 17 Nov 2026 — [runpane](https://runpane.com/alternatives/omnara). Partly contradicted: a web search still surfaced App Store / Google Play listing URLs for "Omnara: Claude & Codex Mobile" (undated index entries, not opened) — [App Store listing](https://apps.apple.com/app/id6748426727)
- Claude-Code-Remote: 1.3k stars, MIT, 40 commits, most recent dated changelog entry "2025-08-02"; Discord listed in About text but still an unchecked TODO — [JessyTsui/Claude-Code-Remote](https://github.com/JessyTsui/Claude-Code-Remote)
- claude-code-telegram: ~2.8k stars, MIT, 259 commits; the RichardAtCT URL now resolves to `overwirehq/claude-code-telegram` — [claude-code-telegram](https://github.com/RichardAtCT/claude-code-telegram)
- VibeTunnel: 4.7k stars, MIT, 2,084 commits, 3 open issues; "Windows is not yet supported." — [amantus-ai/vibetunnel](https://github.com/amantus-ai/vibetunnel)
- Vibe Kanban: 28.8k stars, Apache-2.0, README banner "Vibe Kanban is sunsetting." — [BloopAI/vibe-kanban](https://github.com/BloopAI/vibe-kanban). Bloop announced the shutdown on 10 Apr 2026; remote services ended after 30 days; project "will live on, open source and community maintained" as a fully local tool — [Vibe Kanban shutdown post](https://www.vibekanban.com/blog/shutdown)
- opcode (formerly Claudia): 22.5k stars, AGPL-3.0, desktop GUI; README says "Release Executables Will Be Published Soon"; no mobile/remote/notification feature described — [winfunc/opcode](https://github.com/winfunc/opcode)
- Crystal: 3.1k stars, MIT, "Deprecated: February 2026 ... replaced by Nimbalyst"; no mobile access described — [stravu/crystal](https://github.com/stravu/crystal)
- Kiteline: 59 stars, AGPL-3.0 desktop component; remote-access relay and iOS app shells are closed source — [hon6/kiteline](https://github.com/hon6/kiteline)
- skelpo/mobilecode was archived in Feb 2026 (search snippet only) — [skelpo/mobilecode](https://github.com/skelpo/mobilecode)
- "ccremote" is an ambiguous name covering at least three unrelated projects: generativereality/ccremote (npm; Discord approvals + quota auto-continue via tmux polling every 2 s, v0.2.0 seen), nurikk/ccremote (PyPI; Telegram), GagnDeep/tmuxremote (browser tmux) (search snippets only) — [ccremote npm README](https://unpkg.com/ccremote@0.2.0/README.md), [ccremote PyPI](https://pypi.org/project/ccremote/), [tmuxremote](https://github.com/GagnDeep/tmuxremote)
- Sled (layercodedev): 262 stars; TypeScript web UI that spawns local CLI agents via Agent Client Protocol subprocesses; optional voice via Layercode cloud; Tailscale recommended for remote access (search snippet only) — [Sled summary](https://www.sourcepulse.org/projects/23395926)
- Notification-only tools (one-way): `ccnotify` (foxytanuki; Stop hooks to Discord/ntfy/macOS), `claude-code-ntfy-notification-hook` (PyPI), `claude-watch` (Pushover), `claude-alertr` (search snippets only) — [ccnotify](https://awesome.ecosyste.ms/projects/github.com%2Ffoxytanuki%2Fccnotify), [ntfy hook on PyPI](https://pypi.org/project/claude-code-ntfy-notification-hook/), [claude-watch](https://github.com/scottmatthews7/claude-watch)
- Two-way approval hooks over ntfy: `claude-push`, `claude-ntfy-hook`, `claude-remote-approver` (Approve / Always Approve / Deny buttons) (latter two: search snippets only) — [claude-push](https://github.com/coa00/claude-push), [claude-ntfy-hook](https://adrian-gomez.github.io/claude-ntfy-hook/), [claude-remote-approver](https://github.com/yuuichieguchi/claude-remote-approver)
- Other commercial/closed entries named by a vendor roundup: Cosyra (hosted cloud VM terminal, $20-30/mo), crystl (Mac only), Orca (MIT desktop app, Win/Mac/Linux, mobile "read-mostly companion" in beta), CodeWithPhone (iOS only, $2.99/mo), Halyard (Apple only, SSH+tmux), Pane (AGPL desktop app, Windows native) (secondary, vendor articles) — [amux guide](https://amux.io/guides/best-phone-apps-for-coding-agents-2026/), [runpane](https://runpane.com/alternatives/omnara)

### Inferences
- For a "ready-made phone inbox" in Nov 2026 the realistic third-party candidates are Happy, Paseo, HAPI, Kiteline and (browser-only) CloudCLI; Omnara, Crystal, Vibe Kanban, opcode and Conductor-style desktop orchestrators do not solve the phone-reply problem.
- Old (2025 to early 2026) guides recommending Omnara or Claude-Code-Remote are outdated.

### Gaps
- Exact last-commit and last-release dates could not be read for any repo (GitHub page captures omitted them). Needs `gh api` or the releases pages to confirm.
- Conductor (conductor.build) was not researched; no source collected. Kibitz and CodeRemote: no search results found in this role, existence unverified.
- claude-code-webui (sugyan) was not checked separately from siteboon/claudecodeui.
- Omnara app-store status is conflicting (competitor says 404; search index still lists it); not verified first-hand.

## 2. Architecture: how notifications go out and how replies get back into the session

### Takeaway
There are five distinct mechanisms, and only two of them work with a plain already-running interactive `claude` terminal session: (a) hooks (`PermissionRequest`/`Notification`/`Stop`) for notify + allow/deny, and (b) Anthropic's own Channels plugin protocol (used by third-party bridges and apparently by Kiteline's plugin) for injecting free-form messages and relaying permission verdicts. The big apps (Happy, HAPI, Paseo, CloudCLI, Telegram bots) require the session to be started through their wrapper/daemon, and tmux/PTY-scraping tools are fragile against Claude Code UI changes.

### Cited Findings

Mechanism by tool:

| Tool | Mechanism | Works with normal `claude` session? | Permission prompts | Questions (AskUserQuestion) | Free-form prompts |
|---|---|---|---|---|---|
| Happy CLI | Wrapper (`happy` / `happy claude`) + daemon + relay + native apps | No, start via `happy` | Stated by HAPI/secondary; not described in Happy README | Not documented | Yes |
| HAPI | Wrapper (`hapi claude`) + own hub | No, via `hapi` | Yes, "one tap" | Not documented | Yes |
| Paseo | Local daemon orchestrates agent CLIs | Not stated (runs its own agents) | Plugins can "answer permissions" | Not documented | Yes |
| CloudCLI | Web UI; discovers sessions from `~/.claude`, resumes them | Resume from disk, not live attach (not stated) | Not described | Not described | Yes |
| claude-code-telegram | Agent SDK primary, CLI fallback; own sessions | No | No interactive approval; tool allowlist only | Not described | Yes |
| Claude-Code-Remote | `Stop`/`SubagentStop` hooks out; PTY "smart paste" or tmux injection in | tmux mode: existing tmux session; PTY mode: launched by tool | Not mentioned | Not mentioned | Yes (email/Telegram/LINE reply) |
| telegram-slack-claude-bridge | Spawns `claude --session-id` in a PTY, tails transcript, screen-scrapes prompts | No | Yes, buttons send key presses | Yes, one button per option (screen-detected) | Yes |
| claude-code-discord-bridge | Channels MCP plugin + bridge tailing JSONL transcripts | Yes if started with `claude-dc` alias (adds channel plugin); otherwise read-only | Yes via `claude/channel/permission` capability | Not mentioned | Yes |
| Kiteline | Watcher reads session registry + JSONL; Claude Code plugin receives "messages, approvals and answers inside the session"; tmux for plain-terminal sessions | Claims yes ("finds sessions already running") | Yes (cards) | Yes (multiple choice, plan approvals) | Yes |
| claude-push / ntfy hooks | `PermissionRequest` hook blocks, waits on ntfy SSE | Yes | Allow/Deny only | No | No |
| ccpoke | Hook server -> Telegram/Discord/Slack bot | Not verified | Claimed | Claimed ("answer a question") | Claimed ("send a prompt") |
| VibeTunnel / SSH+tmux | Full terminal mirrored to browser / SSH client | VibeTunnel: via `vt` wrapper; tmux: if started inside tmux | Yes (you type in the TUI) | Yes (TUI) | Yes (TUI) |

- Happy: "The original CLI wraps the Claude Code and Codex harnesses directly in your terminal"; install `npm install -g happy`, run `happy claude` — [slopus/happy](https://github.com/slopus/happy)
- happy-cli: running `happy` will "Start a Claude Code session" and show a QR code; "The daemon is a background service that stays running on your machine" and "starts automatically when you run `happy`"; new sessions can be started remotely while the computer is online; commands include `happy resume <id>`, `happy notify`, `happy doctor`; requires "Node.js >= 20.0.0" and "`claude` CLI installed & logged in"; default relay `https://api.cluster-fluster.com` overridable with `HAPPY_SERVER_URL`; data dir `~/.happy` overridable with `HAPPY_HOME_DIR` — [happy-cli README](https://github.com/slopus/happy/tree/main/packages/happy-cli)
- HAPI: started as `hapi claude` / `hapi codex`; "Approve AI requests from your phone with one tap"; "Work locally, switch to remote when needed, switch back anytime ... No context loss, no session restart"; `hapi runner start --workspace-root <path>` for a workspace browser — [tiann/hapi](https://github.com/tiann/hapi)
- Paseo: "Paseo runs a local server called the daemon that manages your coding agents" (agent process orchestration, WebSocket API, MCP server); "You need at least one agent CLI installed and configured with your credentials"; README does not say whether Claude is driven via Agent SDK, CLI or ACP — [getpaseo/paseo](https://github.com/getpaseo/paseo)
- CloudCLI: "auto-discovers every session from your `~/.claude` folder"; "Resume conversations, manage multiple sessions"; "All Claude Code tools are disabled by default" (enabled in a settings modal); push notifications not mentioned — [siteboon/claudecodeui](https://github.com/siteboon/claudecodeui)
- claude-code-telegram: "Full Claude Code integration with SDK (primary) and CLI (fallback)"; sessions persist per user + project directory and "auto-resume"; permission control is "16 configurable tools with allowlist/disallowlist control" (`CLAUDE_ALLOWED_TOOLS`), no interactive approval flow described — [claude-code-telegram](https://github.com/RichardAtCT/claude-code-telegram)
- Claude-Code-Remote: hooks run `claude-hook-notify.js` (`Stop` = completed, `SubagentStop` = waiting); replies via "Simply reply to notification email with your command" or Telegram `/cmd TOKEN123 your command here`; commands injected "through PTY/smart paste" or into a tmux session; macOS clipboard fallback if injection fails; permission prompts not mentioned — [JessyTsui/Claude-Code-Remote](https://github.com/JessyTsui/Claude-Code-Remote)
- telegram-slack-claude-bridge: a message "starts `claude --session-id <uuid> "<message>"`" in a pseudo-terminal; the bridge "renders the terminal screen to detect permission prompts and questions, and turns them into buttons. A click sends the matching key press"; README warns to "Re-run `make smoke` after upgrades" because detection depends on current UI text; `claude --resume <id>` continues on the laptop — [telegram-slack-claude-bridge](https://github.com/nnluongone-debug/telegram-slack-claude-bridge)
- claude-code-discord-bridge: MCP plugin inside Claude Code + persistent bridge service; session discovery via PID files under `~/.claude/sessions/`; output from JSONL transcripts; input by "inject Discord messages directly into the Claude Code conversation" through Channels; declares `claude/channel/permission` so "verdicts flow back through the relay"; a session without the plugin is "read-only (no channel plugin)"; "this plugin isn't on Anthropic's approved allowlist yet" — [claude-code-discord-bridge](https://github.com/suwa-sh/claude-code-discord-bridge)
- Kiteline: single-file Python watcher `kiteline-watch.py` with "zero third-party dependencies" follows Claude Code's session registry and JSONL transcripts; default reply route is a Claude Code plugin that "receives messages, approvals and answers inside the session" with "No window switching, no simulated keystrokes"; older VS Code sessions use the Accessibility API; "Sessions started in a plain terminal must run in tmux to accept replies from the phone" (per README limitations as summarised) — [hon6/kiteline](https://github.com/hon6/kiteline)
- claude-push: uses "Claude Code's hooks system (`PermissionRequest` event) to intercept permission prompts and route them through ntfy.sh"; default 90 s timeout (`CLAUDE_PUSH_TIMEOUT`) then "Falls back to the interactive terminal prompt"; Allow/Deny only — [claude-push](https://github.com/coa00/claude-push)
- A PermissionRequest hook "gets the tool name and input on stdin, and if it prints a decision, that decision is the answer"; with no output in a `-p` session the result is deny (search snippet of a Slack-approval blog post, not opened) — [samuellawrentz.com](https://samuellawrentz.com/blog/claude-code-approvals-in-slack/)
- ccpoke: "a two-way bridge between your AI coding agents and your phone"; "Need to send a prompt, answer a question, or approve a permission? Do it right from your phone."; Telegram, Discord, Slack; Node.js >= 20; MIT — [ccpoke docs](https://kaida-palooza.github.io/ccpoke/docs)
- VibeTunnel: `vt` is a "terminal forwarding wrapper that allows you to run any command"; browser terminal with web push notifications documented — [amantus-ai/vibetunnel](https://github.com/amantus-ai/vibetunnel)
- SSH + Tailscale + tmux: "works with any terminal agent and costs nothing" but has no notifications or agent overview (secondary, vendor article) — [amux guide](https://amux.io/guides/best-phone-apps-for-coding-agents-2026/)
- Positioning against Anthropic's native features:
  - Native Channels: "A channel is an MCP server that pushes events into your running Claude Code session"; Telegram, Discord, iMessage plugins included; research preview; needs `claude --channels plugin:...` at start and Bun; "Channel servers that declare the permission relay capability can forward these prompts to you so you can approve or deny remotely"; during preview only plugins on an Anthropic-maintained allowlist register unless `--dangerously-load-development-channels` is used — [Channels docs](https://code.claude.com/docs/en/channels)
  - An early article (Channels launch week, Mar 2026) said "permission prompts still pause the session. You can't approve them from your phone" — [dev.to yurukusa](https://dev.to/yurukusa/claude-code-channels-cant-approve-permissions-from-your-phone-heres-what-can-5gb3); superseded: permission relay was added in Claude Code 2.1.81 (search snippet) — [yet-another-changelog](https://www.yet-another-changelog.ai/changelog/claude-code-channels-permission-relay-phone-approval)
  - Native Remote Control: push notifications via `/config` options "Push when Claude decides" and "Push when actions required for permission prompts and questions"; "One remote session per interactive process: outside of server mode, each Claude Code instance supports one remote session at a time"; server mode `--capacity` default 32; Pro/Max/Ultra/Team/Enterprise only, "API keys are not supported" — [Remote Control docs](https://code.claude.com/docs/en/remote-control)
  - Third-party selling points versus native: multi-agent support (Codex, Gemini, OpenCode), open source/self-hosting, one list across machines, starting new sessions from the phone, and attaching to already-running sessions (Kiteline) (secondary, vendor articles) — [dev.to hon6](https://dev.to/hon6/controlling-claude-code-from-your-phone-remote-control-vs-happy-vs-omnara-vs-paseo-vs-kiteline-3mmf), [amux guide](https://amux.io/guides/best-phone-apps-for-coding-agents-2026/)
  - Omnara's maintainers abandoned CLI wrapping as "unfeasible to maintain with Claude Code's constant updates" (secondary) — [runpane](https://runpane.com/alternatives/omnara)

### Inferences
- The only vendor-neutral extension points for an unmodified interactive session are hooks (outbound + allow/deny) and the Channels protocol (inbound messages + permission relay). Everything else either owns the process (wrapper/SDK) or scrapes/injects the terminal (tmux/PTY/Accessibility), which is the class that breaks on Claude Code UI updates.
- Hook-only tools cannot deliver free-form follow-up prompts into a live session; they cover "approve/deny" and "notify" only. Free-form input needs Channels, a wrapper, or terminal injection.
- Kiteline's "plugin that receives messages, approvals and answers inside the session" reads like a Channels-style plugin; if so it would be subject to the Channels allowlist/`--channels` start flag. This is not confirmed by its README.
- AskUserQuestion support is the weakest area: only screen-scraping bridges, Kiteline and ccpoke claim it; the Channels docs describe permission relay but (in the page fetched) not question relay.

### Gaps
- Happy's phone-side permission and question handling is not described in the README or CLI README; Happy's docs site (happy.engineering/docs) was not opened.
- Paseo's Claude integration method (SDK vs CLI vs ACP) and whether approvals/questions surface on the phone are not stated in the README.
- ccpoke's actual mechanism for injecting prompts (tmux?) and its Windows support were not verified from source.
- No source code was read for any tool; all architecture claims are README-level.

## 3. Multi-session, multi-project and multi-account (different CLAUDE_CONFIG_DIR)

### Takeaway
Multi-session/multi-project inboxes exist (Happy, Paseo, HAPI, Kiteline, CloudCLI, the chat bridges), but not one of the READMEs examined mentions `CLAUDE_CONFIG_DIR` or multiple Claude accounts; tools that discover sessions by reading `~/.claude` are the most likely to miss sessions that live under other config dirs.

### Cited Findings
- No mention of `CLAUDE_CONFIG_DIR` or multi-account in: Happy README and happy-cli README — [slopus/happy](https://github.com/slopus/happy), [happy-cli](https://github.com/slopus/happy/tree/main/packages/happy-cli); Paseo — [getpaseo/paseo](https://github.com/getpaseo/paseo); HAPI — [tiann/hapi](https://github.com/tiann/hapi); Kiteline — [hon6/kiteline](https://github.com/hon6/kiteline); CloudCLI ("only references `~/.claude`") — [siteboon/claudecodeui](https://github.com/siteboon/claudecodeui)
- CloudCLI "auto-discovers every session from your `~/.claude` folder" — [siteboon/claudecodeui](https://github.com/siteboon/claudecodeui); a vendor roundup says it handles "one session at a time with no board" — [amux guide](https://amux.io/guides/best-phone-apps-for-coding-agents-2026/)
- claude-code-discord-bridge discovers sessions from PID files under `~/.claude/sessions/` and transcripts under `~/.claude/projects/{encoded-path}/`; "Each session gets its own post"; "The bridge service runs on one PC" — [claude-code-discord-bridge](https://github.com/suwa-sh/claude-code-discord-bridge)
- Kiteline: phone can connect to "several computers running Kiteline" with sessions in one list; "World mode"/"Flow Board" show every session on one screen — [hon6/kiteline](https://github.com/hon6/kiteline)
- Paseo: agents run "on one machine or several"; CLI `--host` for remote daemons — [getpaseo/paseo](https://github.com/getpaseo/paseo)
- telegram-slack-claude-bridge: one chat can host several projects; second session in the same repo "gets its own git worktree automatically"; `MAX_SESSIONS` default 10 — [telegram-slack-claude-bridge](https://github.com/nnluongone-debug/telegram-slack-claude-bridge)
- claude-code-telegram: sessions per user + project directory; `ENABLE_PROJECT_THREADS` "strict topic routing by project" — [claude-code-telegram](https://github.com/RichardAtCT/claude-code-telegram)
- Claude-Code-Remote: "Each token controls only its specific tmux session" — [JessyTsui/Claude-Code-Remote](https://github.com/JessyTsui/Claude-Code-Remote)
- Native Remote Control: each interactive process registers one remote session ("If you run multiple instances, each one gets its own remote session") — [Remote Control docs](https://code.claude.com/docs/en/remote-control)
- Native Channels store the bot token in `~/.claude/channels/telegram/.env` (or env var `TELEGRAM_BOT_TOKEN`) and the Telegram plugin "begins polling for messages from your bot" per session started with `--channels` — [Channels docs](https://code.claude.com/docs/en/channels)
- General multi-account caveat: hooks that hard-code `~/.claude` mix data between accounts and must read `CLAUDE_CONFIG_DIR`; allowlists, project memory and transcripts do not follow the config dir (search snippet) — [dev.to truongandev](https://dev.to/truongandev/claude-code-multiple-accounts-on-one-machine-2026-2497)
- Reported Claude Code bugs around `CLAUDE_CONFIG_DIR` (not honored in some cases; a session whose config dir names a different account than it authenticated with, on Windows 11 / Claude Code 2.1.233) (search snippets of an issue mirror) — [claudeissues 81278](https://claudeissues.com/issue/81278-bug-claude-config-dir-not-honored-critical-data-separation-issue), [claudeissues 87447](https://claudeissues.com/issue/87447-a-sessions-claude-config-dir-names-a-different-account-than-the-one-it-authentic)

### Inferences
- Wrapper tools that spawn the `claude` binary from the user's shell (Happy CLI, HAPI) probably inherit `CLAUDE_CONFIG_DIR` from the environment, so per-account terminals may work; but sessions spawned from the phone are launched by a background daemon whose environment is fixed, so they would all use one account. Untested and undocumented.
- Discovery-based tools (CloudCLI, Kiteline, the Discord bridge) scan `~/.claude` paths and would likely show only the default account's sessions unless they also scan the extra config dirs.
- Hook-based tools are the easiest to make multi-account-safe: the hook must be installed into every config dir's `settings.json` (exactly what this repo's installer already does for its own hooks) and the hook runs inside each session's own environment.
- With many concurrent sessions sharing one Telegram bot token, per-session long polling (native Telegram channel plugin) is likely to conflict, because a bot's updates can only be consumed by one poller; a single shared bridge process (Discord-bridge style, or one hook receiver) avoids this. Not verified from a source.
- Native Remote Control ties each session to the claude.ai account it is logged into, so sessions from different accounts will not appear in one phone inbox unless the Claude app supports account switching; third-party tools with their own relay identity are account-agnostic in principle.

### Gaps
- No first-hand report was found of anyone running Happy, Paseo, HAPI or Kiteline with several `CLAUDE_CONFIG_DIR` accounts at once. This is the user's key requirement and remains unverified for every tool.
- Happy / Paseo upper limits on concurrent sessions and how sessions from many projects are grouped in the app were not documented in the pages read.

## 4. Platform support (Windows 11 native essential; macOS/Linux; phone clients)

### Takeaway
Windows-native support is the main filter: anything tmux-based, VibeTunnel, claude-push and crystl/Halyard are out; Happy (desktop app; CLI/daemon evidently used on Windows), Paseo, Kiteline, Pane, Orca and the ConPTY Telegram/Slack bridge claim Windows, with caveats. Android users are poorly served by Kiteline (WeChat Mini Program only) and by iOS-only apps.

### Cited Findings
- Happy: desktop app for "macOS, Windows, and Linux"; mobile for iOS, Android and web — [slopus/happy](https://github.com/slopus/happy). Windows-specific open issues exist (#2034 "Windows: doctor reports no Happy processes while daemon is running", 14 Nov 2026; #1950 Windows sandbox re-applies deny-read ACLs on every poll and leaks handles, v0.4.111, 3 Nov 2026) — [slopus/happy issues](https://github.com/slopus/happy/issues). The happy-cli README does not mention Windows — [happy-cli](https://github.com/slopus/happy/tree/main/packages/happy-cli)
- Paseo: README shows "windows" only as a topic tag — [getpaseo/paseo](https://github.com/getpaseo/paseo); a competitor's table rates Paseo Windows "Yes", WSL "Partial" — [runpane](https://runpane.com/alternatives/omnara)
- HAPI: Windows not mentioned; build needs Bun 1.4.4 — [tiann/hapi](https://github.com/tiann/hapi)
- Kiteline: Windows host is Python 3.10+, native window in C#/.NET 10 + Avalonia, PowerShell installer and Scoop package; but background sessions are described only for "a Mac or Linux computer" and plain-terminal sessions need tmux to accept replies; clients are iPhone/iPad/Apple Watch native, Android only via a WeChat Mini Program — [hon6/kiteline](https://github.com/hon6/kiteline)
- CloudCLI: needs Node.js v22+; Windows self-host not documented; browser client only — [siteboon/claudecodeui](https://github.com/siteboon/claudecodeui)
- telegram-slack-claude-bridge: "Windows support uses ConPTY and needs Windows 10 1809 or newer"; refuses the npm `claude.cmd` install; Windows support "is newer than macOS and Linux support" — [telegram-slack-claude-bridge](https://github.com/nnluongone-debug/telegram-slack-claude-bridge)
- claude-code-discord-bridge: claims both platforms ("The bridge handles platform differences automatically", `taskkill` on Windows) — [claude-code-discord-bridge](https://github.com/suwa-sh/claude-code-discord-bridge)
- claude-push: "macOS or Linux" with `bash`, `jq`, `curl`; notes the original Windows/PowerShell project was a different approach — [claude-push](https://github.com/coa00/claude-push)
- Claude-Code-Remote: Windows not addressed; setup relies on `.sh` scripts, tmux and macOS clipboard behaviour — [JessyTsui/Claude-Code-Remote](https://github.com/JessyTsui/Claude-Code-Remote)
- VibeTunnel: "Windows is not yet supported."; macOS app Apple Silicon only; npm package for Linux — [amantus-ai/vibetunnel](https://github.com/amantus-ai/vibetunnel)
- opcode: Windows 10/11 supported but desktop-only — [winfunc/opcode](https://github.com/winfunc/opcode)
- Native Channels: all official plugins require Bun; iMessage requires macOS — [Channels docs](https://code.claude.com/docs/en/channels)
- Native Remote Control rated Windows "Partial" by a competitor due to open issues on the Windows desktop app (secondary) — [runpane](https://runpane.com/alternatives/omnara)
- Vendor roundup: crystl "Mac only"; Halyard Apple devices only; CodeWithPhone iPhone/iPad only; Orca desktop on macOS/Windows/Linux — [amux guide](https://amux.io/guides/best-phone-apps-for-coding-agents-2026/)

### Inferences
- tmux has no native Windows build, so every tmux-injection tool (Claude-Code-Remote tmux mode, generativereality/ccremote, Kiteline's plain-terminal route, SSH+tmux+Termius/Blink/Mosh recipes) effectively requires WSL on Windows 11 and cannot reach sessions running in native Windows Terminal/PowerShell.
- On Windows 11 native, the mechanisms that remain viable for an existing interactive session are hooks (PowerShell 5.1 or Python) and Channels plugins (need Bun), plus wrapper apps that explicitly ship Windows builds (Happy, Paseo).

### Gaps
- No first-hand Windows-native test reports were collected for Paseo, HAPI or ccpoke.
- Whether Happy's CLI wrapper (as opposed to the desktop app) is officially supported on native Windows is not stated in its README.
- Termius/Blink/Mosh setups were not researched beyond the vendor roundup line.

## 5. Security model and compatibility with Anthropic's terms

### Takeaway
Most serious tools claim an end-to-end-encrypted relay (Happy, Paseo, HAPI, Kiteline) but none had an independent audit found, Happy's default relay is a vendor-run cloud, and the lightweight hook recipes rely on weak shared secrets (ntfy topic name, 8-character tokens). On terms: Anthropic's legal page permits a user signing into the unmodified Claude Code binary with their own subscription, but forbids third-party developers routing requests through subscription credentials or offering Claude.ai login, which puts Agent-SDK-on-subscription tools in a risky position.

### Cited Findings
- Happy: "what moves between your devices is encrypted"; relay server "for encrypted sync"; `Dockerfile.server` present for self-hosting — [slopus/happy](https://github.com/slopus/happy). Sessions "end-to-end encrypted"; "uses cryptographic key pairs for authentication", "your private key stays on your machine"; default server `https://api.cluster-fluster.com` — [happy-cli](https://github.com/slopus/happy/tree/main/packages/happy-cli)
- Happy security page claims the relay cannot read message contents, keys are shared via QR code and never sent to the server (search snippet) — [happy.engineering/docs/security](https://happy.engineering/docs/security). Docs disagree on the cipher: TweetNaCl in one place, AES-256-GCM for session messages in another (search snippets) — [mintlify encryption](https://www.mintlify.com/slopus/happy/features/encryption), [deepwiki](https://deepwiki.com/slopus/happy-cli/6.5-encryption-architecture)
- Happy known vulnerability: Expo push device tokens logged in plaintext to local debug logs, versions 0.1.5 to 0.11.2, fixed in 0.12.0 (low severity) — [Aikido AIKIDO-2025-10919](https://intel.aikido.dev/cve/AIKIDO-2025-10919). Snyk lists no direct vulnerabilities for the npm package (search snippet) — [Snyk](https://security.snyk.io/package/npm/happy-coder)
- happy-cli note: on macOS a launchd-run daemon may not reach the keychain, so the OAuth token in `~/.claude/.credentials.json` may need to be exported as `CLAUDE_CODE_OAUTH_TOKEN` — [happy-cli](https://github.com/slopus/happy/tree/main/packages/happy-cli)
- Paseo: "Remote access uses an optional end-to-end encrypted relay"; direct TCP/Tailscale/VPN also supported; uses the agent CLI's own credentials — [getpaseo/paseo](https://github.com/getpaseo/paseo); "The project says it has no telemetry" (secondary) — [amux guide](https://amux.io/guides/best-phone-apps-for-coding-agents-2026/)
- HAPI: you run your own hub; `hub --relay`: "The relay uses WireGuard + TLS for end-to-end encryption"; alternatives Cloudflare Tunnel or Tailscale — [tiann/hapi](https://github.com/tiann/hapi)
- Kiteline: push payloads encrypted with Web Push (RFC 8291) on the computer; Live Activities carry plaintext session titles/status; same-network HTTPS pinned to pairing certificate; off-network P2P (iroh) then relay, "the relay can't read it and doesn't store it"; relay component is closed source; usage statistics sent by default every 15 minutes unless disabled; does not sign in to Claude or read API keys (vendor claims) — [hon6/kiteline](https://github.com/hon6/kiteline), [dev.to hon6](https://dev.to/hon6/controlling-claude-code-from-your-phone-remote-control-vs-happy-vs-omnara-vs-paseo-vs-kiteline-3mmf)
- Claude-Code-Remote: `ALLOWED_SENDERS` email whitelist, Telegram bot token + chat ID verification, "8-character alphanumeric tokens for command verification", "Sessions timeout automatically after 24 hours" — [JessyTsui/Claude-Code-Remote](https://github.com/JessyTsui/Claude-Code-Remote)
- claude-push: "The ntfy topic name acts as a shared secret." "Anyone who knows your topic name can send you notifications or respond to your permission requests." — [claude-push](https://github.com/coa00/claude-push)
- telegram-slack-claude-bridge: allowlisted user IDs required; no inbound ports (Slack Socket Mode, Telegram long polling); rejects `--dangerously-skip-permissions`; "The allowlist controls who can send commands, not who can read." — [telegram-slack-claude-bridge](https://github.com/nnluongone-debug/telegram-slack-claude-bridge)
- claude-code-telegram: "Whitelist-based user authentication", directory sandboxing, rate limiting, audit logging; config "API key (optional if using CLI auth)" — [claude-code-telegram](https://github.com/RichardAtCT/claude-code-telegram)
- VibeTunnel: OS-native auth by default, env user/password, SSH keys, or no-auth mode; Tailscale recommended — [amantus-ai/vibetunnel](https://github.com/amantus-ai/vibetunnel)
- Native Channels security: sender allowlist with pairing codes; "Anyone who can reply through the channel can approve or deny tool use in your session, so only allowlist senders you trust with that authority." — [Channels docs](https://code.claude.com/docs/en/channels)
- Anthropic terms (verbatim): "OAuth authentication is intended exclusively for purchasers of Claude Free, Pro, Max, Ultra, Team, and Enterprise subscription plans and is designed to support ordinary use of Claude Code and other native Anthropic applications." "Developers building products or services that interact with Claude's capabilities, including those using the Agent SDK, should use API key authentication ... Anthropic does not permit third-party developers to offer Claude.ai login into their own applications, or to route requests through Free, Pro, Max, or Ultra plan credentials on behalf of their users. Moreover, developers may not collect, store, or intermediate Claude.ai credentials or session tokens." "Nor does it prevent an end user from signing in to the unmodified Claude Code binary with their own Claude subscription". "The Claude Code binary must not be modified." "Anthropic reserves the right to take measures to enforce these restrictions and may do so without prior notice." — [Claude Code legal and compliance](https://code.claude.com/docs/en/legal-and-compliance)
- Enforcement history (secondary news): docs updated 19 Feb 2026 to say subscription OAuth tokens are for Claude Code and Claude.ai only; third-party harness blocking from Jan 2026 and a cutoff on 4 Apr 2026 with OpenClaw the first major tool hit — [The Register](https://www.theregister.com/2026/02/20/anthropic_clarifies_ban_third_party_claude_access), [WinBuzzer](https://winbuzzer.com/2026/02/19/anthropic-bans-claude-subscription-oauth-in-third-party-apps-xcxwbn/). A single unverified source says Agent SDK / `claude -p` / third-party use was restored in mid-2026 on a separate non-rollover credit pool effective 15 Jun 2026 — [tech-insider](https://tech-insider.org/ie/claude-code-agent-pricing-split-2026)

### Inferences
- Low terms risk: hooks, Channels plugins, tmux/PTY bridges and wrappers that launch the unmodified `claude` binary under the user's own login (Happy CLI, HAPI, PTY bridges). Higher risk: tools that drive Claude through the Agent SDK using subscription credentials (claude-code-telegram in SDK mode, the former Omnara SDK build), and anything that copies the OAuth token out of `.credentials.json` (the Happy daemon workaround handles the token directly, though locally).
- With a vendor relay, session content (prompts, code snippets, tool output) transits the vendor's servers; confidentiality rests entirely on the unaudited E2E claim. Self-hosting (Happy server, HAPI hub, Paseo direct/Tailscale) removes the third party but adds maintenance.
- Remote approval turns the chat account or ntfy topic into a credential that can approve shell commands on the PC; public ntfy.sh topics and 8-character tokens are weak for that purpose, so self-hosted ntfy with auth or an allowlisted bot is the minimum sensible bar.

### Gaps
- No independent security audit was found for Happy, Paseo, HAPI or Kiteline. No reported breach was found for any of them, but the search was shallow.
- The June 2026 "separate credit pool" policy is from one secondary source and is not reflected in the legal page text fetched; current Agent SDK subscription rules should be confirmed on Anthropic's own pages.
- Exactly what metadata (project paths, session titles, machine names) each relay sees in plaintext was not determined.

## 6. Cost and setup/maintenance effort

### Takeaway
The open-source options are free apart from self-hosting effort and a few paid native apps/relays (HAPI native apps, Kiteline remote access, CloudCLI Cloud from EUR 7/mo, amux Cloud from $39/mo); none of them bills for Claude usage, they reuse the local Claude login. Setup effort ranges from a single hook script (ntfy recipes) to running a hub/relay.

### Cited Findings
- Happy: MIT, "reuses the subscriptions you already pay for", "adds a harness, not another bill"; a Pricing link exists but no prices on the README — [slopus/happy](https://github.com/slopus/happy); "Free, with in-app purchases" (secondary) — [dev.to hon6](https://dev.to/hon6/controlling-claude-code-from-your-phone-remote-control-vs-happy-vs-omnara-vs-paseo-vs-kiteline-3mmf). Setup: `npm install -g happy`, run `happy`, scan QR — [happy-cli](https://github.com/slopus/happy/tree/main/packages/happy-cli)
- Paseo: no pricing listed; funded through sponsorships — [getpaseo/paseo](https://github.com/getpaseo/paseo)
- HAPI: Web/PWA free; native apps paid — [tiann/hapi](https://github.com/tiann/hapi)
- Kiteline: desktop free and open source; phone free on the same Wi-Fi; remote access needs "Kiteline Pro" ("about the price of a cup of bubble tea a month", no exact price) — [hon6/kiteline](https://github.com/hon6/kiteline)
- CloudCLI: self-hosted "Free, open source"; Cloud "Starts at EUR 7/month" — [siteboon/claudecodeui](https://github.com/siteboon/claudecodeui)
- Omnara: self-host free (Docker Compose); Cloud "has no platform fee"; the old remote app was 10 free sessions/month then $20/month as of Feb 2026 (secondary) — [omnara-ai/omnara](https://github.com/omnara-ai/omnara), [runpane](https://runpane.com/alternatives/omnara)
- amux: self-host free; Cloud Solo $39/mo, Team $69/mo, Max $129/mo; Cosyra $20-30/mo; CodeWithPhone $2.99/mo; Halyard Pro one-time $24.99; crystl Guild $170/yr (vendor roundup) — [amux guide](https://amux.io/guides/best-phone-apps-for-coding-agents-2026/)
- Hook/bot bridges (claude-push, ccpoke, Telegram/Discord bridges) are free MIT/Apache projects needing a bot token or ntfy topic and Node.js >= 20 or bash/jq/curl — [claude-push](https://github.com/coa00/claude-push), [ccpoke docs](https://kaida-palooza.github.io/ccpoke/docs)
- Native baseline for comparison: Remote Control is included with Pro/Max/Ultra/Team/Enterprise; Channels need Bun plus a bot per platform and a `--channels` flag on every session start — [Remote Control docs](https://code.claude.com/docs/en/remote-control), [Channels docs](https://code.claude.com/docs/en/channels)

### Inferences
- For a user who already maintains a hook installer across several config dirs, a hook-based notifier plus an approval path is the lowest ongoing-maintenance third-party route; wrapper apps require changing how every session is launched (`happy`/`hapi` instead of `claude`), which is the highest behavioural cost with many concurrent interactive sessions.

### Gaps
- Exact Happy in-app purchase / pricing tiers and Kiteline Pro price were not found.
- Self-hosting resource requirements for happy-server and the HAPI hub were not read.

## 7. Known problems reported by users

### Takeaway
The recurring failure modes are (1) wrappers and screen-scrapers breaking when Claude Code updates, severe enough that Omnara abandoned the approach, (2) hosted-relay outages and auth failures (Happy, Oct-Nov 2026), and (3) abandonment or pivots of once-popular projects.

### Cited Findings
- Omnara dropped its Claude Code CLI wrapper because it "became unfeasible to maintain with Claude Code's constant updates" (secondary, competitor page citing Omnara's README/commits) — [runpane](https://runpane.com/alternatives/omnara)
- Happy: issues #223 and #441 asked whether the project is still maintained; #149 requested Claude Code 2.0 compatibility; #1866 reports an Oct 2026 outage in which "the hosted server returned 404 on every path" (secondary, author affiliated with competitor Kiteline) — [dev.to hon6](https://dev.to/hon6/controlling-claude-code-from-your-phone-remote-control-vs-happy-vs-omnara-vs-paseo-vs-kiteline-3mmf)
- Happy open issues, Nov 2026: #2029 "All routes return 404" (12 Nov), #2030 "Happy app cannot authenticate" (12 Nov), #1946 interrupted resume drops `claudeSessionId` so the session can no longer be resumed (3 Nov), #1951 new session blocked on a machine showing online with Happy Agent "registered but not running" (4 Nov), #1998 Android app loses the connected machine after restart (8 Nov), #2034 and #1950 Windows daemon/sandbox bugs; 686 open issues in total — [slopus/happy issues](https://github.com/slopus/happy/issues)
- telegram-slack-claude-bridge admits prompt detection depends on Claude Code's current interface text and tells users to "Re-run `make smoke` after upgrades" — [telegram-slack-claude-bridge](https://github.com/nnluongone-debug/telegram-slack-claude-bridge)
- claude-code-discord-bridge depends on the Channels research preview, whose "flag syntax and protocol contract may change", and is not on Anthropic's approved allowlist — [claude-code-discord-bridge](https://github.com/suwa-sh/claude-code-discord-bridge), [Channels docs](https://code.claude.com/docs/en/channels)
- Abandonment/pivots: Crystal deprecated Feb 2026 — [stravu/crystal](https://github.com/stravu/crystal); Vibe Kanban company shut down Apr 2026 — [Vibe Kanban shutdown post](https://www.vibekanban.com/blog/shutdown); mobilecode archived Feb 2026 (search snippet) — [skelpo/mobilecode](https://github.com/skelpo/mobilecode); Claude-Code-Remote's last dated changelog entry is 2025-08-02 — [JessyTsui/Claude-Code-Remote](https://github.com/JessyTsui/Claude-Code-Remote)
- opcode has 266 open issues and still no published release executables — [winfunc/opcode](https://github.com/winfunc/opcode)
- A March 2026 benchmark report concluded that no repository had fully solved "Claude Code remote from mobile" (search snippet; the page returned HTTP 404 when fetched, so the claim is unverified) — [ReCursor research](https://recursivedev.github.io/ReCursor/research/benchmark-repos-mobile-claude-code-2026-03-20)

### Inferences
- Dependence on a vendor-hosted relay is a single point of failure (Happy's 404 episodes); a notification path that also works locally/self-hosted is more robust.
- Tools built on Anthropic's documented extension points (hooks, Channels) should survive Claude Code updates better than wrappers and scrapers, though Channels itself is still a research preview and may change.

### Gaps
- Reddit (r/ClaudeAI, r/ClaudeCode) and Hacker News threads were not opened; user sentiment on lag/reliability comes only from GitHub issue titles and vendor-written comparisons.
- Happy issue bodies were not read, so root causes and whether the Nov 2026 404/auth issues were resolved are unknown.
- No user reports were found for Paseo, HAPI or Kiteline reliability.
