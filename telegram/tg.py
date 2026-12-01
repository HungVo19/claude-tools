"""tg: link a project folder to a Telegram bot (add, list, remove, test, status).

Run it inside the project folder. The bot token is asked for at a prompt and is
never taken from argv or printed.
"""
import getpass
import os
import re
import secrets
import shutil
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from bridge import blog, config, fsutil, lock, outbox, paths, proc, state  # noqa: E402
from bridge.telegram_api import Api, TelegramError, bot_id  # noqa: E402

USAGE = """usage: tg <command>

  add      link this project to a Telegram bot (the token is asked for at a prompt)
  list     show linked projects
  remove   unlink this project
  test     send a test message to this project's chat
  status   show, per project, the leader monitor, the outbox, the last send and error
"""

TESTED_VERSION = "2.1.332"  # the newest Claude Code version this bridge was tested with
VERSION_TIMEOUT = 5

TOPICS_NOTE = ("Could not enable topics automatically; enable 'Topics' for the bot in "
               "@BotFather (Bot Settings) or replies will be used instead")


class PairAborted(Exception):
    """Pairing cannot succeed; the message is safe to show (already scrubbed)."""


def _msg(err):
    return getattr(err, "description", None) or str(err)


def _match(update, code, allowed_user_id):
    """Returns (user_id, chat_id, reject) for a message carrying the code."""
    msg = update.get("message")
    if not isinstance(msg, dict):
        return None
    text = msg.get("text")
    chat = msg.get("chat") if isinstance(msg.get("chat"), dict) else {}
    sender = msg.get("from") if isinstance(msg.get("from"), dict) else {}
    if not isinstance(text, str) or text.strip() != code:
        return None
    if chat.get("type") != "private" or not isinstance(sender.get("id"), int) \
            or not isinstance(chat.get("id"), int):
        return None
    reject = allowed_user_id is not None and sender["id"] != allowed_user_id
    return sender["id"], chat["id"], reject


class _MemOffset:
    """An offset kept in memory: pairing a new token must not touch the offset
    file, which a running worker still uses for the old bot."""

    def __init__(self):
        self.n = 0

    def get_offset(self):
        return self.n

    def set_offset(self, n):
        self.n = int(n)


def _pair_direct(api, st, code, deadline, allowed_user_id, clock):
    last_err = None
    while True:
        remaining = deadline - clock()
        if remaining <= 0:
            if last_err is not None:
                raise PairAborted("No code received; last Telegram error: %s" % _msg(last_err))
            return None
        started = clock()
        try:
            updates = api.call("getUpdates", offset=st.get_offset(),
                               timeout=max(0, min(10, int(remaining))),
                               allowed_updates=["message"])
        except TelegramError as e:
            if e.code == 401:
                raise PairAborted("Telegram rejected the token (401); it may have been revoked.")
            if e.code == 409:
                raise PairAborted("Another program is polling this bot, or a webhook is set (409).")
            last_err = e
            delay = e.retry_after if (e.code == 429 and e.retry_after) else 1.0
            time.sleep(min(delay, max(0.0, deadline - clock())))
            continue
        last_err = None
        found = None
        for u in updates if isinstance(updates, list) else []:
            if not isinstance(u, dict) or not isinstance(u.get("update_id"), int):
                continue
            st.set_offset(u["update_id"] + 1)
            m = _match(u, code, allowed_user_id)
            if m is None:
                continue
            if m[2]:
                try:
                    api.call("sendMessage", chat_id=m[1],
                             text="This bot is paired to another user.")
                except TelegramError:
                    pass
            elif found is None:
                found = (m[0], m[1])
        if found:
            return found
        if not updates and clock() - started < 0.5:  # fake or instant server: don't spin
            time.sleep(0.05)


def _pair_via_leader(st, code, wait_seconds, allowed_user_id):
    deadline = time.time() + wait_seconds
    st.set_pairing({"code": code, "expires": deadline,
                    "allowed_user_id": allowed_user_id, "result": None})
    try:
        while True:
            p = st.pairing()
            r = p.get("result") if isinstance(p, dict) else None
            if isinstance(r, dict) and isinstance(r.get("user_id"), int) \
                    and isinstance(r.get("chat_id"), int):
                return r["user_id"], r["chat_id"]
            if time.time() >= deadline:
                return None
            time.sleep(min(1.0, max(0.0, deadline - time.time())))
    finally:
        st.set_pairing(None)


def _pair_new_token(api, code, wait_seconds, allowed_user_id, clock):
    """Pairs a replacement token directly. The leader-file protocol can't be used:
    the running worker polls the OLD token and would never see the code. The
    code's update is confirmed at the end, so no worker routes it later."""
    off = _MemOffset()
    res = _pair_direct(api, off, code, clock() + wait_seconds, allowed_user_id, clock)
    if res is not None:
        try:
            api.call("getUpdates", offset=off.get_offset(), timeout=0, allowed_updates=["message"])
        except TelegramError:
            pass
    return res


def pair(project, api, st, code, wait_seconds, allowed_user_id=None, clock=time.monotonic,
         new_token=False):
    """Wait for `code` to arrive from a private chat. Returns (user_id, chat_id) or None."""
    if new_token:
        return _pair_new_token(api, code, wait_seconds, allowed_user_id, clock)
    pl = lock.PollLock(state.state_for(project).dir)
    if pl.try_acquire():
        try:
            st.use_bot(bot_id(project.bot_token))  # this project may have had another bot
            return _pair_direct(api, st, code, clock() + wait_seconds, allowed_user_id, clock)
        finally:
            pl.release()
    return _pair_via_leader(st, code, wait_seconds, allowed_user_id)


def _same(a, b):
    return os.path.normcase(a) == os.path.normcase(b)


def cmd_add(argv, api_factory, read_secret, wait_seconds, cwd, out):
    if argv:
        print(USAGE.rstrip(), file=out)
        print("\n'tg add' takes no arguments: the token is asked for at a prompt.", file=out)
        return 2
    root = paths.project_root(cwd)
    name = os.path.basename(root.rstrip("/\\")) or root
    # every whitespace character goes, also inside: a pasted token can carry a stray space
    token = "".join((read_secret("Bot token (from @BotFather): ") or "").split())
    if not token:
        print("No token given.", file=out)
        return 1
    config.check_writable()  # an unreadable projects.json: stop before the pairing wait
    cfg = config.load()
    existing = next((p for k, p in cfg.projects.items() if _same(k, root)), None)
    other = next((p for k, p in cfg.projects.items() if not _same(k, root) and p.bot_token == token),
                 None)
    if other is not None:  # two leaders on one bot would fight over its updates (409)
        print("This bot is already linked to %s (%s). Each project needs its own bot: "
              "create another in @BotFather, or run 'tg remove' in %s first."
              % (other.name, other.root, other.root), file=out)
        return 1
    new_token = existing is not None and existing.bot_token != token
    if new_token:
        if (read_secret("Project already linked. Type 'yes' to replace: ") or "").strip() != "yes":
            print("Aborted; nothing was changed.", file=out)
            return 1
    api = api_factory(token)
    try:
        me = api.call("getMe")
    except TelegramError as e:
        if e.code in (401, 404):  # 404: Telegram's answer to a malformed token
            print("Telegram rejected the token (%s: %s). Check it in @BotFather and try again."
                  % (e.code, _msg(e)), file=out)
        elif e.code is None:
            print("Could not reach Telegram: %s" % _msg(e), file=out)
        else:
            print("Telegram error (%s: %s). Try again later." % (e.code, _msg(e)), file=out)
        return 1
    username = me.get("username") if isinstance(me, dict) else None
    try:
        api.call("deleteWebhook", drop_pending_updates=False)
    except TelegramError as e:
        print("Could not clear the bot's webhook: %s" % _msg(e), file=out)
        return 1
    try:
        api.call("setMySettings", has_topics_enabled=True)
    except TelegramError:
        print(TOPICS_NOTE, file=out)

    code = "%06d" % secrets.randbelow(10 ** 6)
    print("Send this code to @%s in Telegram: %s" % (username or "your_bot", code), file=out)
    print("Waiting up to %d s..." % wait_seconds, file=out)
    project = config.Project(root, name, token, None)
    st = state.state_for(project)
    if new_token:  # the offset is the OLD bot's: say so, so the first poll with the new one resets it
        st.remember_bot(bot_id(existing.bot_token))
    try:
        res = pair(project, api, st, code, wait_seconds, cfg.allowed_user_id, new_token=new_token)
    except PairAborted as e:
        print("%s Nothing was saved." % e, file=out)
        return 1
    if res is None:
        print("No code received; nothing was saved.", file=out)
        return 1
    user_id, chat_id = res
    cfg = config.load()  # the wait can be long; another tg may have changed the file
    if cfg.allowed_user_id is not None and cfg.allowed_user_id != user_id:
        print("This bot is paired to another user now. Nothing was saved.", file=out)
        return 1
    try:
        api.call("sendMessage", chat_id=chat_id, text="✅ Paired with %s." % name)
    except TelegramError:
        pass
    if cfg.allowed_user_id is None:
        cfg.allowed_user_id = user_id
    project.chat_id = chat_id
    for k in [k for k in cfg.projects if _same(k, root)]:
        old = cfg.projects.pop(k)  # re-linking keeps the project's hand-set overrides
        project.finished_min_seconds = old.finished_min_seconds
        project.topic_delete_after_seconds = old.topic_delete_after_seconds
    cfg.projects[root] = project
    config.save(cfg)
    print("Paired with %s." % name, file=out)
    if new_token:
        print("Running sessions switch to the new bot within a minute.", file=out)
    return 0


def cmd_list(out):
    cfg = config.load()
    if not cfg.projects:
        print("No projects linked yet. Run 'tg add' inside a project folder.", file=out)
        return 0
    for p in cfg.projects.values():
        print("%s  %s  chat:%s" % (p.name, p.root, p.chat_id if p.chat_id is not None else "-"),
              file=out)
    return 0


LEADER_FRESH = 90   # seconds: a leader that polled more recently than this is alive
LOG_TAIL = 64 * 1024


def _last_send(project_id):
    """(last send line, last error line) for the project from the bridge.log tail;
    either is None when the tail has none. The error line is the latest `send`
    line whose outcome is not `ok` (retry, dropped:*, expired). Printed after the
    timestamp and pid prefix; message text is never in them."""
    try:
        with open(paths.data_dir() / blog.LOG_NAME, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - LOG_TAIL))
            tail = f.read().decode("utf-8", "replace")
    except OSError:
        return None, None
    marker = "send %s " % project_id
    last = error = None
    for line in reversed(tail.splitlines()):
        m = re.match(r"^\S+ \S+ pid=\d+ (.*)$", line)
        body = m.group(1) if m else line
        if not body.startswith(marker):
            continue
        body = body.strip()
        if last is None:
            last = body
        fields = body.split()  # send <project> <name> <kind> <sid> <outcome> ...
        if len(fields) > 5 and fields[5] != "ok":
            error = body
            break
    return last, error


def _leader_state(st, now, waiting):
    d = fsutil.read_json(st.dir / "leader.json", None)
    if not isinstance(d, dict):
        return "none"
    try:
        alive = (proc.is_alive(d.get("pid"), d.get("start"))
                 and now - float(d.get("last_poll")) <= LEADER_FRESH)
    except (TypeError, ValueError):
        alive = False
    if not alive:
        return "none"
    if "version" not in d and waiting:
        return "old code: restart that session"
    return "alive"


def cmd_status(out, now=None):
    now = time.time() if now is None else now
    cfg = config.load()
    if not cfg.projects:
        print("No projects linked yet. Run 'tg add' inside a project folder.", file=out)
        return 0
    for p in cfg.projects.values():
        try:
            st = state.state_for(p)
            count, oldest = outbox.stats(st)
            leader = _leader_state(st, now, count)
            box = "outbox %d waiting" % count
            if count and oldest is not None:
                box += ", oldest %d min" % max(0, int((now - oldest) // 60))
            last, error = _last_send(st.dir.name)
        except Exception:
            print("%s: status unavailable" % p.name, file=out)
            continue
        print("%s: leader %s, %s, last send: %s, last error: %s"
              % (p.name, leader, box, last or "none", error or "none"), file=out)
    return 0


def cmd_remove(api_factory, cwd, out):
    p = config.find_project(cwd)
    if p is None:
        print("This folder is not linked to a bot.", file=out)
        return 1
    try:
        api_factory(p.bot_token).call("deleteWebhook", drop_pending_updates=True)
    except Exception:
        pass
    cfg = config.load()
    for k in [k for k in cfg.projects if _same(k, p.root)]:
        del cfg.projects[k]
    config.save(cfg)
    try:  # a bot linked here later starts from its own updates
        state.state_for(p).reset_offset()
    except OSError:
        pass
    print("Removed %s." % p.name, file=out)
    print("Bot kept for reuse; rename it in @BotFather with /setname if you recycle it.", file=out)
    return 0


def _version_tuple(v):
    return tuple(int(x) for x in v.split("."))


def claude_version():
    """Claude Code's version ("2.1.345") from `claude --version`, or None."""
    try:
        os.environ["NoDefaultCurrentDirectoryInExePath"] = "1"  # never a claude.cmd in the project
        exe = shutil.which("claude")
        if not exe:
            return None
        r = subprocess.run([exe, "--version"], capture_output=True, text=True,
                           timeout=VERSION_TIMEOUT, stdin=subprocess.DEVNULL)
        m = re.search(r"(?<![\d.])(\d+)\.(\d+)\.(\d+)(?![\d.])", r.stdout or "")
        return ".".join(m.groups()) if m else None
    except Exception:
        return None


def version_note():
    """A line when the installed Claude Code is newer than the tested one, else None."""
    v = claude_version()
    try:
        if v and _version_tuple(v) > _version_tuple(TESTED_VERSION):
            return ("Note: Claude Code %s is newer than the tested %s. If cards or replies "
                    "misbehave, see telegram/README.md (Troubleshooting)." % (v, TESTED_VERSION))
    except ValueError:
        pass
    return None


def cmd_test(api_factory, cwd, out):
    p = config.find_project(cwd)
    if p is None or p.chat_id is None:
        print("This folder is not linked to a bot. Run 'tg add'.", file=out)
        return 1
    try:
        api_factory(p.bot_token).call("sendMessage", chat_id=p.chat_id,
                                      text="\U0001F514 Test message from claude-tools")
    except TelegramError as e:
        print("Test failed: %s" % _msg(e), file=out)
        return 1
    print("Test message sent.", file=out)
    note = version_note()
    if note:
        print(note, file=out)
    return 0


def main(argv, api_factory=Api, read_secret=getpass.getpass, wait_seconds=300,
         cwd=None, out=sys.stdout):
    try:
        return _run(argv, api_factory, read_secret, wait_seconds, cwd, out)
    except KeyboardInterrupt:
        print("Cancelled; nothing was saved.", file=out)
        return 1
    except config.ConfigError as e:
        print("Error: %s" % e, file=out)
        return 1
    except Exception as e:
        print("Error: %s" % (str(e) if isinstance(e, OSError) else type(e).__name__), file=out)
        return 1


def _run(argv, api_factory, read_secret, wait_seconds, cwd, out):
    cwd = cwd or os.getcwd()
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(USAGE.rstrip(), file=out)
        return 2 if not argv else 0
    cmd, rest = argv[0], argv[1:]
    if cmd == "add":
        return cmd_add(rest, api_factory, read_secret, wait_seconds, cwd, out)
    if rest and cmd in ("list", "remove", "test", "status"):
        print(USAGE.rstrip(), file=out)
        return 2
    if cmd == "list":
        return cmd_list(out)
    if cmd == "status":
        return cmd_status(out)
    if cmd == "remove":
        return cmd_remove(api_factory, cwd, out)
    if cmd == "test":
        return cmd_test(api_factory, cwd, out)
    print(USAGE.rstrip(), file=out)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
