# Telegram bot for your Claude Code projects: step-by-step setup

This guide walks you through giving each of your projects its own Telegram bot. When you're done, your phone will:

- tell you when Claude **finishes** a task or is **waiting** for you,
- show Claude's **permission questions** as messages with buttons (Allow / Deny), so you can answer away from your desk,
- let you **send Claude instructions** and **start new sessions** from Telegram.

No programming knowledge needed. Plan on about 10 minutes the first time, and 2 minutes for each extra project.

> **The idea in one sentence:** one Telegram bot = one project. You create the bot in Telegram, then run `tg add` in the project folder to connect them.

---

## Part 1: Before you start (once per computer)

Check that you have all of these:

| You need | How to check / get it |
|---|---|
| **A Windows PC** | The bridge only works on Windows for now. |
| **Python 3** | Open a terminal and run `python --version`. If it says "not found", install it from [python.org](https://www.python.org/downloads/) and tick **"Add python.exe to PATH"** during setup. |
| **Git for Windows** (includes Git Bash) | Run `git --version`. If missing, install it from [git-scm.com](https://git-scm.com/download/win) with the default options. |
| **Claude Code** | Run `claude --version`. |
| **Telegram** on your phone | From the App Store / Google Play, signed in to your own account. |

### Protect your Telegram account first

Whoever controls your Telegram account can approve actions on your PC through these bots. So before anything else, turn on a Telegram password:

**Telegram → Settings → Privacy and Security → Two-Step Verification → set a password.**

---

## Part 2: Install the tools (once per computer)

1. Get the `claude-tools` folder (unzip `claude-tools.zip`, or clone the repository).
2. Open the folder and **double-click `install.bat`**.
   Or, in a terminal inside that folder, run:

   ```sh
   python install.py telegram
   ```

3. When the menu asks which tools to install, make sure **telegram** is selected.
4. **Close and reopen** any open terminals and Claude Code sessions, so they pick up the changes. This matters most when you are upgrading: sessions that stay open keep the old code, and replies wait until you restart them.
5. Check it worked: open a new terminal and type `tg`. You should see a short list of commands (`add`, `list`, `remove`, `test`, `status`).

---

## Part 3: Set up a bot for a project (repeat for each project)

### Step 1: Create the bot in Telegram

1. In Telegram, search for **@BotFather** (it has a blue check mark) and open it. Press **Start**.
2. Send: `/newbot`
3. BotFather asks for a **name**. This is the display name; anything works.
   Tip: include the project name, e.g. `Claude - my-app`.
4. BotFather asks for a **username**. It must be unique and **end in `bot`**.
   Example: `myapp_claude_bot`. If it's taken, try another.
5. BotFather replies with a **token**, a long line that looks like this:

   ```
   123456789:AAHk3x...the rest of it...
   ```

   Copy it (tap and hold on it → Copy). **Treat it like a password**: don't post it in chats, screenshots or files.

### Step 2: Connect the bot to your project

1. Open a terminal **in your project folder**. For example:

   ```sh
   cd D:\projects\my-app
   ```

   (Any folder inside the project is fine: for a git repository, the whole repository is linked.)
2. Run:

   ```sh
   tg add
   ```

3. It asks: `Bot token (from @BotFather):`
   Paste the token with **Ctrl+V** or **right-click**, then press **Enter**.
   ⚠️ **Nothing appears on screen when you paste. That's normal**: the token is hidden on purpose, like a password.
4. It then shows something like:

   ```
   Send this code to @myapp_claude_bot in Telegram: 482913
   Waiting up to 300 s...
   ```

### Step 3: Pair your phone (within 5 minutes)

1. In Telegram, open your new bot (tap the `@myapp_claude_bot` link BotFather gave you, or search for it).
2. Press **Start**.
3. Send the **6-digit code** from the terminal, e.g. `482913`.
4. The bot replies **"✅ Paired with my-app."** and the terminal says `Paired with my-app.`

Done! 🎉

### Step 4: Test it

In the project folder, run:

```sh
tg test
```

You should get a test message from the bot. Then start Claude in that project (`claude`), give it a task, and watch the messages arrive.

### Next project?

Go back to **Step 1** and create a **new** bot. Every project needs its own bot: don't reuse one bot for two projects.

---

## Part 4: Using it day to day

Each Claude session gets its own **topic** (a thread) inside the bot chat, named after the conversation.

**Answering cards.** When Claude needs permission or asks a question, you get a message with buttons:

| You see | What to tap |
|---|---|
| 🔐 Permission (e.g. "Bash: npm test") | **Allow**, **Deny**, **Deny with note**, or **Always allow …** (careful: that one is permanent, see below) |
| ❓ Question | Tap an option, or **✏️ Type an answer** |
| 📋 Plan | **Approve** (auto or manual edits) or **Reject with feedback** |

Tapping a button is exactly like answering in the terminal. If you answer at the PC instead, the card updates to say so.

**Talking to Claude.** Type a message inside a session's topic and it goes straight to that session as your instruction.

**Commands** (type them in the bot chat):

| Command | What it does |
|---|---|
| `/new fix the login bug` | Opens a new terminal on your PC and starts Claude with that task |
| `/continue` | Reopens your most recent conversation |
| `/resume` | Pick an older conversation to reopen |
| `/sessions` | Lists open sessions |
| `/mute` / `/unmute` | Stops / restarts "Claude replied" and "waiting" messages (permission cards still come) |
| `/help` | Shows the command list |

**When do messages arrive?** "Claude replied" is sent right away for tasks that took 60 seconds or more, needed your answer, or were started from Telegram. For a quick task it is sent only if you leave it unanswered at the terminal for about a minute.

---

## Part 5: Good to know

- **The bot only works while Claude Code is running on your PC.** At least one Claude session (any project) must be open. Messages you send while nothing is running are handled when a session starts (up to 24 hours later), and with no session open for a bot, nothing is sent from the PC until one opens.
- **Only your Telegram account can use the bots.** The first account you pair becomes the only one the bridge listens to, for all projects on that PC. Messages from anyone else are ignored.
- **"Always allow" is permanent.** It adds a rule to Claude Code's settings, just like choosing it at the terminal. To undo it, run `/permissions` in Claude Code.
- **Bot chats aren't end-to-end encrypted.** Secrets like passwords and keys are hidden (`***`) in cards, but don't count on it for very sensitive work.
- **Some things still need the PC:** "Do you trust this folder?" and sign-in prompts can only be answered at the terminal.

---

## Sharing this with someone else

If you send these tools to a friend or colleague, **each person sets up their own**:

- their own install on their own PC (Parts 1–2),
- their own bots from their own Telegram account (Part 3).

Never share your bot tokens, and don't let two PCs use the same bot. Telegram only lets one program read a bot at a time.

---

## Troubleshooting

| Problem | Fix |
|---|---|
| `tg` is "not recognized" | Open a **new** terminal (the installer added it to your PATH). Still missing? Re-run `install.bat`. |
| "Telegram rejected the token" | The token was copied wrong or revoked. Copy it again from @BotFather (`/mybots` → your bot → **API Token**) and re-run `tg add`. |
| "Could not reach Telegram: …" | A network problem, not the token: check your connection, proxy or firewall for `api.telegram.org`, then re-run `tg add`. |
| "No code received; nothing was saved." | The 5 minutes ran out, or the code went to the wrong bot. Run `tg add` again. |
| "This bot is paired to another user" | You sent the code from a different Telegram account than the one you paired first. Use your original account. |
| "Could not enable topics automatically…" | In @BotFather: `/mybots` → your bot → **Bot Settings** → turn on **Topics**. It still works without, using replies instead. |
| No messages arrive | 1) Run `tg test` in the project folder. 2) Run `tg status`: it shows whether a session is leading the bot and how many messages wait. 3) Make sure a Claude session is running. 4) Restart Claude Code sessions after installing. |
| "Another program is polling this bot" (409) | The same bot is in use somewhere else (another PC or program). Create a new bot for this project. |
| Something else | Run `tg status`, then look at the log: `%USERPROFILE%\.claude-tools\telegram-data\bridge.log` (it never contains tokens). |

---

## Removing a bot / a project

- **Unlink a project:** run `tg remove` in its folder. The bot itself is kept and can be reused for another project (rename it in @BotFather with `/setname`, then `tg add` in the new project).
- **Give a project a new bot:** run `tg add` again with the new token and type `yes` when asked to replace.
- **Delete a bot for good:** in @BotFather send `/deletebot`.
- **Token leaked?** In @BotFather send `/revoke`, pick the bot, then run `tg add` in the project with the new token.
- **See all linked projects:** `tg list`.

For full technical details, see [README.md](README.md).
