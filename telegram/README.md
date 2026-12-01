# telegram

Runs your Claude Code sessions from your phone. Each project gets its own Telegram bot. The bot tells you when Claude finishes or needs you, and asks permission questions as cards with buttons, so you can answer them away from the PC. You can also send Claude new instructions, start new sessions, and reopen old conversations.

## What it does

- **Notifications:** "Claude replied" when a turn ends (with Claude's last message, whether it reports work done or asks you something), and "still waiting" when a session sits idle at the prompt.
- **Cards:** permission requests, questions and plans arrive as messages with buttons. Your tap answers Claude exactly as if you had answered at the terminal.
- **Free text:** text you send in a session's topic reaches that session as your own instruction, and starts a turn when it is idle.
- **Commands:** start a new session, continue or resume an earlier conversation, list open sessions, mute.

Every session gets its own **topic** in the bot chat, named after the conversation. A topic looks like this:

```
Fix the login redirect                         ← topic name

🔐 Bash

npm test -- --watch=false
  [ Allow ]  [ Always allow Bash(npm test:*) in this project (local) ]
  [ Deny ]  [ Deny with note ]

💬 Claude replied — Fix the login redirect

All 42 tests pass. The redirect now keeps the ?next= parameter…
```

## Setup

New to this? [SETUP-GUIDE.md](SETUP-GUIDE.md) walks through it step by step, for sharing with anyone.

1. **Create a bot.** In Telegram, open [@BotFather](https://t.me/BotFather), send `/newbot`, and pick a name. BotFather replies with a token like `123456789:AA…`. Use one bot per project.
2. **Install.** From this repo:

   ```sh
   python install.py telegram
   ```

   On Windows, **Git Bash is required**: Claude Code runs the bridge's monitor through it. Restart any open Claude Code sessions afterwards: when you upgrade, open sessions keep the old code, and replies wait in the outbox until a restarted session takes over.
3. **Link a project.** In a terminal, go to the project folder and run:

   ```sh
   tg add
   ```

   Paste the token at the prompt. It isn't shown, and it is never taken from the command line.
4. **Pair.** `tg add` prints a 6-digit code. Send it to your bot in Telegram (open the bot, press Start, send the code). You get "✅ Paired", and the project is linked. The first Telegram account you pair becomes the only one the bridge listens to.

Other `tg` commands, run inside the project folder: `tg list` (linked projects), `tg test` (sends a test message), `tg remove` (unlinks the project). `tg status` shows, for every linked project, whether a session is leading the bot, how many messages wait in the outbox, and the last send and the last send error from `bridge.log`.

## Daily use

### Cards

| Card | Buttons |
|---|---|
| 🔐 Permission (a tool call) | **Allow**; **Always allow …** (one button per rule Claude Code suggests); **Deny**; **Deny with note** (asks for a reply, which goes to Claude with the denial) |
| ❓ Question | One button per option, plus **✏️ Type an answer** for your own words |
| 📋 Plan | **Approve (auto mode)**: Claude carries on and makes edits without asking. **Approve (manually approve edits)**: Claude carries on and asks before each edit. **Reject with feedback**: asks for a reply that goes back to Claude |

Long cards are cut at about 3500 characters, with a **Show more** button. A tap shows "Received" and the card is updated once Claude has the answer. If you answer at the terminal instead, the card changes to "answered at the terminal".

While a card is open, text you send to that session is held ("⏸ Held until you answer the open card") and delivered after it.

### Talking to a session

Send text in a session's topic and it goes to that session. You can also reply to one of its messages. Text sent outside a topic goes to the only open session; with several open, the bot asks which one. Text sent when no session is open is kept, with buttons to start a new session with it or discard it. When the text was meant for a session that has ended (sent in its topic, or as a reply to one of its messages), there is also **↩ Resume <session>**: it reopens that conversation on the PC, under the account that ran it, and gives it your text. The next session of the project to start also offers it to you.

### Commands

| Command | What it does |
|---|---|
| `/new [prompt]` | Opens a new terminal tab on the PC and starts Claude in the project, optionally with a first prompt. With several Claude accounts, asks which one to use |
| `/continue [text]` | Finds the newest conversation that isn't open now and asks you to confirm (**Continue** / **Cancel**); then reopens it and sends it the text |
| `/resume` | Lists earlier conversations (five at a time, **More ▸** for the next) and reopens the one you pick, under the account that ran it |
| `/sessions` | Lists the open sessions |
| `/mute` | In a session's topic: no more reply or waiting messages from that session. In General: from every session of the project. Cards still come through |
| `/unmute` | Undoes `/mute` (send it in the same place) |
| `/help` | The command list |

## When messages arrive

- **Claude replied** is sent only when it is worth a look: the turn took 60 s or more, it needed a card, or it was started from Telegram. A quick turn at the terminal stays quiet, but its reply is kept: if Claude Code then reports the session idle (nobody answered at the terminal), that reply is sent instead of "Still waiting". A new prompt at the terminal drops it.
  - Claude's Markdown is turned into plain text that reads well on a phone: tables become lines, heading marks, bold and backticks go, code is indented.
  - A long reply shows its start and its end (where the conclusion and any question are), about 3,500 characters in all. **Show more** sends the part in between (for a day).
  - When the reply ends by offering a numbered choice ("Which approach? 1. … 2. …"), each option gets a button. A tap sends that option to the session, as if you had typed "2. Write-through to disk". The buttons work once; a plain list of what was done gets none.
- **Still waiting** is a nudge when Claude Code reports a session idle at the prompt. At most one every 30 minutes per session, none while a card is open, and none while the session's background agents or shell commands are still running (it will wake up on its own when they finish).
- **One topic per session.** It is created when the session's first turn ends (quietly, with no message), or earlier if a card or message comes first, and named after the conversation (its title, or the AI-generated one), and renamed as the title changes. When the session ends, the topic gets "⏹ Session ended" and is closed. It is deleted 24 h later. Resuming the conversation reopens its topic.

## Settings

`~/.claude-tools/telegram-data/projects.json` holds one entry per project. Two optional keys can be added to a project's entry by hand:

| Key | Default | Meaning |
|---|---|---|
| `finished_min_seconds` | `60` | Shortest turn (in seconds) that sends its reply right away (a shorter one waits for the idle nudge). `0` sends it after every turn |
| `topic_delete_after_seconds` | `86400` | How long a closed topic is kept before it is deleted. `0` deletes it as soon as it is closed; a negative number or `null` never deletes it |

```json
"D:/projects/my-app": {"name": "my-app", "bot_token": "…", "chat_id": 123,
                       "finished_min_seconds": 120, "topic_delete_after_seconds": null}
```

`tg add` keeps these keys when you re-link a project.

## Limits

- **The bot only listens while a Claude session is running on the PC.** The polling runs inside Claude Code sessions (any project's session will do). With no session open, buttons and messages wait on Telegram's side, for up to 24 h, and are handled when one starts. `/new` therefore needs at least one session running somewhere on the PC.
- **With no Claude Code session open for a bot, nothing is sent until one opens.** Replies and cards wait in the outbox (up to 24 h) and go out when a session's monitor starts leading.
- **`--bg` sessions are not covered.** They have no terminal to show cards in and no monitor.
- **Headless `claude -p` runs may not start the monitor; they reach Telegram only while an interactive session for the same bot is open.**
- **Trust and login dialogs are terminal-only.** "Do you trust this folder?" and sign-in prompts don't go through hooks, so they can't be answered from the phone. A session started with `/new` in a folder Claude Code hasn't trusted yet waits at that dialog.
- **A `.cmd`-installed claude** (the npm install on Windows) can't safely take a prompt on its command line, so `/new` saves the prompt to a file and it arrives through the session's inbox once the session has started. The new tab says where it is saved.
- **A card may land in General.** If the bot can't reopen a session's closed topic (no rights, or Telegram is throttling it), that message goes to General instead. A card sent while Telegram is briefly throttling the bot (HTTP 429) can also land there.
- **Multi-select questions:** the option buttons are single-tap, so for a question that takes several answers, type the answer as text instead.
- **Conversations whose project folder was deleted** don't appear in `/resume`.
- **Windows only, for now.** The bridge tells which Claude process a session belongs to, and whether it is still running, through Windows process APIs. On macOS and Linux those checks have no implementation yet, so the monitor never finds its session (replies are never delivered) and sessions can't be told alive from dead. The installer skips it there.

## Security

- **Your Telegram account is the key.** There is no deny-list: whoever controls your Telegram account can approve any tool call Claude asks about, send Claude instructions, and start sessions on your PC. **Turn on two-step verification** in Telegram (Settings → Privacy and Security → Two-Step Verification), and don't pair a shared account.
- **"Always allow" is permanent.** It adds the rule to your Claude Code settings, exactly as the same choice at the terminal does, and future sessions won't ask again. The button says where: "in this project (local)", "in this project" or "everywhere" (only "for this session" ends with the session). Remove a rule with `/permissions` or from `settings.json` if you change your mind.
- **Bot chats are not end-to-end encrypted.** Telegram's servers can read what the bot sends: commands, file paths, Claude's messages. Cards are redacted (tokens, passwords and keys are replaced with `***`), but don't rely on that for anything you must keep secret.
- **A leaked bot token** lets someone read what the bot receives and send messages and fake cards as the bot. It does not let them tap buttons or send text as you: the bridge only acts on your paired Telegram account. If a token leaks, revoke it in @BotFather (`/revoke`, pick the bot) and run `tg add` in the project with the new token.
- **Tokens stay in one place:** `~/.claude-tools/telegram-data/`. On Windows that folder is made readable by you only. Tokens never go on a command line, and never appear in output or logs.
- Only the paired account, in the paired chat, is heard. Anything else is ignored silently.

## Recycling a bot

When you're done with a project, run `tg remove` in its folder. The project is unlinked and the bot's pending updates are dropped. The bot itself is kept, so you can reuse it: rename it in @BotFather (`/setname`), then `tg add` it in another project. To get rid of it for good, use `/deletebot` in @BotFather.

To give a project a different bot, run `tg add` again in its folder with the new token and confirm with `yes`. Pairing uses the new bot right away, and running sessions switch to it within a minute.

## Uninstall

```sh
python install.py --uninstall telegram           # removes the hooks, plugin and code; keeps your data
python install.py --uninstall --purge telegram   # also deletes ~/.claude-tools/telegram-data/
```

Your data (projects, tokens, state) stays in `~/.claude-tools/telegram-data/` unless you use `--purge`, so a reinstall picks up where you left off.

## Troubleshooting

- **No messages at all.**
  - Run `tg test` in the project folder. If that fails, the message says why (a revoked token, for example; then run `tg add` again).
  - Check that a Claude session is running: the bot only listens while one is.
  - Restart your Claude Code sessions after installing or updating. Hooks and the monitor are loaded when a session starts.
  - Run `/hooks` in Claude Code and check the telegram hooks are listed (they point at `~/.claude-tools/telegram/hook.py`).
- **"Another program is polling this bot" (409).** Two programs use the same bot token: another PC running this bridge, a webhook, or a different bot framework. Use one bot per PC and project, or stop the other program.
- **Re-pair.** Run `tg add` again in the project folder with the same token. Only the Telegram account you paired first can pair: the bridge listens to that one account for all projects.
- **Replies don't reach Claude, or cards don't arrive.** Run `tg status`: it shows whether a session is leading the bot, how many messages wait and the last send error. Then look at `~/.claude-tools/telegram-data/bridge.log`. It is capped at 256 KB and never contains tokens. If `tg status` says "old code: restart that session", restart the open Claude Code sessions.
- **`tg test` says Claude Code is newer than the tested version.** The bridge relies on hook and plugin details that a Claude Code update can change. If something misbehaves after an update, check this file and the issues in the repo.
- **`tg` not found.** Open a new terminal: the installer added `~/.claude-tools/bin` (Windows) or `~/.local/bin` to your PATH.

## Testing

Unit tests (they never touch your real data or network):

```sh
python -m unittest discover -s tests -t . -v
```

To try the hook by hand, point it at a throwaway data folder with `CT_TELEGRAM_DATA`, so your real projects are left alone. With no project linked there, the hook does nothing and exits 0; link a test bot in that folder first (`tg add` with the same variable set). The hook never talks to Telegram itself: it only queues messages in that project's outbox (`tg status` counts them). They go out while a Claude Code session started with the same `CT_TELEGRAM_DATA` is open in the project, because its monitor leads the bot and sends them. With no session open, send one pass by hand with the last command below (only then: a leading monitor would send the same items).

```sh
export CT_TELEGRAM_DATA="$TEMP/ct-tg-test"     # PowerShell: $env:CT_TELEGRAM_DATA = "$env:TEMP\ct-tg-test"
H=~/.claude-tools/telegram/hook.py

# a session starts: prints the SessionStart JSON with the secret
echo '{"hook_event_name":"SessionStart","source":"startup","session_id":"test-1","cwd":"'"$PWD"'"}' | python "$H"

# a turn ends (queues Finished when the turn qualifies)
echo '{"hook_event_name":"Stop","session_id":"test-1","cwd":"'"$PWD"'","last_assistant_message":"done"}' | python "$H"

# Claude Code reports the session idle
echo '{"hook_event_name":"Notification","session_id":"test-1","cwd":"'"$PWD"'","message":"Claude is waiting for your input"}' | python "$H"

# the session ends (its topic is closed by the next sweep)
echo '{"hook_event_name":"SessionEnd","session_id":"test-1","cwd":"'"$PWD"'","reason":"logout"}' | python "$H"

# no session open: send what is queued, one sender pass (prints how many items finished)
python -c "import sys, time; sys.path.insert(0, sys.argv[1]); from bridge import config, sender, state, telegram_api; p = config.find_project('.'); print(sender.run_once(state.state_for(p), p, telegram_api.Api(p.bot_token), time.time()))" ~/.claude-tools/telegram
```

The hook always exits 0 and prints nothing except the `SessionStart` JSON and a `PermissionRequest` decision.
