"""Bot commands: /new, /continue, /resume, /sessions, /help (/start).

/new writes a job file and opens a terminal tab running launch.py, which cleans
the environment and starts claude under the chosen account (spec §6.7). The
prompt travels in the job file only, never on a command line.

/continue and /resume reopen an earlier conversation under the account that ran
it (§6.7a), with a `mode: resume` job. Text given to /continue goes into the
session's inbox: a resumed session keeps its id, so its monitor delivers it.
"""
import os
import re
import secrets
import shutil
import subprocess
import sys
import time
from pathlib import Path

from . import accounts, cards, router, transcripts

LAUNCH = Path(__file__).resolve().parents[1] / "launch.py"
PROMPT_MAX = 4000
PICKER_AGE = 600
DETACHED_PROCESS = 0x00000008
CREATE_NEW_CONSOLE = 0x00000010
CREATE_NEW_PROCESS_GROUP = 0x00000200
CREATE_BREAKAWAY_FROM_JOB = 0x01000000
PAGE = 5
LABEL_MAX = 60  # router.button leaves a label this long untouched
SYNTHETIC_ID_BASE = 9_000_000_000_000  # above any Telegram update id (as hook.PENDING_ID_BASE)

COMMANDS = ("Commands:\n"
            "/new [prompt] — start a new session (asks which account when there are several)\n"
            "/sessions — list the open sessions\n"
            "/continue [text] — reopen the latest conversation (and send it the text)\n"
            "/resume — pick an earlier conversation to reopen\n"
            "/help — this list")
_NEW_ACTION = re.compile(r"n(0|[1-9][0-9]{0,3})")
_RESUME_ACTION = re.compile(r"r(0|[1-9][0-9]{0,3})")
_last_synthetic = 0


def real_python():
    """The real interpreter, not a venv redirector (as install.py does)."""
    return str(Path(getattr(sys, "_base_executable", None) or sys.executable))


def _key(d):
    return os.path.normcase(os.path.abspath(str(d)))


def _is_home(d):
    return _key(d) == _key(Path.home() / ".claude")


def account_buttons(st):
    """[(config dir, label)]: accounts that have run this project first.
    The caller skips the picker when there is only one."""
    used = [_key(a) for a in st.accounts()]
    dirs = accounts.account_dirs()
    dirs = sorted(dirs, key=lambda d: used.index(_key(d)) if _key(d) in used else len(used))
    out = []
    for d in dirs:
        label = accounts.account_label(d)
        out.append((str(d), "(currently %s)" % label if _is_home(d) else label))
    return out


def handle(st, project, cfg, msg, api):
    text = msg.get("text") if isinstance(msg.get("text"), str) else ""
    parts = text.strip().split(None, 1)
    name = parts[0].split("@")[0].lower() if parts else ""
    rest = parts[1].strip() if len(parts) > 1 else ""
    if name == "/new":
        new_session(st, project, rest, msg, api)
    elif name == "/sessions":
        router.reply(api, msg, sessions_text(st, project))
    elif name in ("/help", "/start"):
        router.reply(api, msg, help_text(project))
    elif name == "/continue":
        continue_cmd(st, project, rest, msg, api)
    elif name == "/resume":
        resume_cmd(st, project, msg, api)
    else:
        router.reply(api, msg, "Unknown command. Send /help for the list.")


def help_text(project):
    return router.HELP % project.name + "\n\n" + COMMANDS


def sessions_text(st, project):
    live = st.live_sessions()
    if not live:
        return "No open sessions for %s." % project.name
    lines = ["Open sessions for %s:" % project.name]
    for s in live:
        where = "topic" if s.get("topic_id") is not None else "no topic"
        lines.append("• %s / %s — %s" % (s.get("account") or "?", router.session_label(s), where))
    return cards._cut("\n".join(lines), 4096)


def new_session(st, project, prompt, msg, api):
    """Starts at once with one account, otherwise asks which one."""
    prompt = (prompt or "")[:PROMPT_MAX]
    choices = account_buttons(st)
    if not choices:
        router.reply(api, msg, "No Claude account folder found on this PC.")
        return
    if len(choices) == 1:
        router.reply(api, msg, start(st, project, choices[0][0], prompt))
        return
    ref = secrets.token_hex(6)
    st.put_record("refs", ref, {"type": "new", "prompt": prompt, "dirs": [d for d, _ in choices],
                                "created": time.time()})
    rows = [router.button(label, ref, "n%d" % i) for i, (_, label) in enumerate(choices)]
    router.reply(api, msg, "Start a new session in %s under which account?" % project.name,
                 {"inline_keyboard": rows})


def pick(st, project, key, ref, action):
    """A tap on the /new account picker. Returns the text to show, or None when
    the action doesn't fit the picker."""
    m = _NEW_ACTION.fullmatch(action)
    dirs = ref.get("dirs") if isinstance(ref.get("dirs"), list) else []
    prompt = ref.get("prompt") if isinstance(ref.get("prompt"), str) else ""
    if not m or int(m.group(1)) >= len(dirs) or not isinstance(dirs[int(m.group(1))], str):
        return None
    created = ref.get("created")
    if isinstance(created, bool) or not isinstance(created, (int, float)) \
            or not 0 <= time.time() - created <= PICKER_AGE:
        st.del_record("refs", key)
        return "Expired — send /new again"
    chosen = dirs[int(m.group(1))]
    if _key(chosen) not in [_key(d) for d in accounts.account_dirs()]:
        return "That account is no longer on this PC — send /new again"
    st.del_record("refs", key)  # first tap wins: the picker can't start two tabs
    return start(st, project, chosen, prompt)


def start(st, project, config_dir, prompt):
    """Writes the job and opens the tab. Returns the text to show the user."""
    job = {"mode": "new", "project_dir": project.root, "project_id": st.dir.name,
           "config_dir": None if _is_home(config_dir) else str(config_dir),
           "prompt": prompt[:PROMPT_MAX], "session_id": None, "created": time.time()}
    path = st.write_job(job)
    try:
        open_tab(path, project)
    except Exception:
        try:
            path.unlink()
        except OSError:
            pass
        return "⚠ Couldn't open a terminal tab for the new session."
    return "▶ Starting a new session in %s (%s)…" % (project.name, accounts.account_label(Path(config_dir)))


# /continue and /resume

def _fresh(ref):
    created = ref.get("created")
    return not isinstance(created, bool) and isinstance(created, (int, float)) \
        and 0 <= time.time() - created <= PICKER_AGE


def _topic_link(project, topic):
    """t.me link to a forum topic; only private supergroups (-100…) have one."""
    chat = str(project.chat_id) if router._int(project.chat_id) is not None else ""
    if chat.startswith("-100") and router._int(topic) is not None:
        return "https://t.me/c/%s/%d" % (chat[4:], topic)
    return None


def _already_open(st, project, sid):
    """The reply when `sid` is open in a terminal now, else None."""
    for s in st.live_sessions():
        if s.get("session_id") == sid:
            text = "Already open — reply in its topic: %s" % router.session_label(s)
            link = _topic_link(project, s.get("topic_id"))
            return text + ("\n" + link if link else "")
    return None


def _title(c):
    return c.title or c.session_id[:8]


def _conv_label(c, now):
    """`<title> · <account> · <age>`, shortening the title first, in UTF-16 units."""
    tail = " · %s · %s" % (cards._cut(cards._clean(c.account), 24), transcripts.age(c.mtime, now))
    title = cards._clean(_title(c))
    room = LABEL_MAX - cards._u16(tail)
    if cards._u16(title) > room:
        title = cards._cut(title, room - 1) + "…"
    return title + tail


def continue_cmd(st, project, text, msg, api):
    convs = transcripts.list_conversations(project.root, limit=1)
    if not convs:
        router.reply(api, msg, "No earlier conversations for %s." % project.name)
        return
    c = convs[0]
    busy = _already_open(st, project, c.session_id)
    if busy:
        router.reply(api, msg, busy)
        return
    ref = secrets.token_hex(6)
    st.put_record("refs", ref, {"type": "continue", "session_id": c.session_id,
                                "config_dir": c.config_dir, "cwd": c.cwd,
                                "text": (text or "")[:PROMPT_MAX], "created": time.time()})
    body = 'Continue "%s" (%s, %s)?' % (_title(c), c.account, transcripts.age(c.mtime, time.time()))
    router.reply(api, msg, cards._cut(cards._clean(body), 4096),
                 {"inline_keyboard": [router.button("Continue", ref, "c"),
                                      router.button("Cancel", ref, "x")]})


def _resume_page(st, project, offset):
    """(text, markup) for one page of /resume, with a new ref; None when empty."""
    convs = transcripts.list_conversations(project.root, limit=PAGE + 1, offset=offset)
    if not convs:
        return None
    page, more = convs[:PAGE], len(convs) > PAGE
    ref = secrets.token_hex(6)
    st.put_record("refs", ref, {"type": "resume", "offset": offset, "created": time.time(),
                                "items": [{"session_id": c.session_id, "config_dir": c.config_dir,
                                           "cwd": c.cwd} for c in page]})
    now = time.time()
    rows = [router.button(_conv_label(c, now), ref, "r%d" % i) for i, c in enumerate(page)]
    if more:
        rows.append(router.button("More ▸", ref, "m"))
    return "Reopen which conversation of %s?" % project.name, {"inline_keyboard": rows}


def resume_cmd(st, project, msg, api):
    page = _resume_page(st, project, 0)
    if page is None:
        router.reply(api, msg, "No earlier conversations for %s." % project.name)
        return
    router.reply(api, msg, page[0], page[1])


def conversation_tap(st, project, key, ref, action):
    """A tap on a /continue or /resume ref. Returns (toast, new text, markup), or
    None when the action doesn't fit the ref."""
    kind = ref.get("type")
    items = ref.get("items") if isinstance(ref.get("items"), list) else []
    if kind == "continue" and action in ("c", "x"):
        item = ref
    elif kind == "resume" and action == "m":
        item = None
    elif kind == "resume" and _RESUME_ACTION.fullmatch(action) \
            and int(action[1:]) < len(items) and isinstance(items[int(action[1:])], dict):
        item = items[int(action[1:])]
    else:
        return None
    if action == "x":
        st.del_record("refs", key)
        return "Cancelled", "Cancelled", None
    if not _fresh(ref):
        st.del_record("refs", key)
        done = "Expired — send /%s again" % kind
        return done, done, None
    if action == "m":
        offset = ref.get("offset") if router._int(ref.get("offset")) is not None else 0
        page = _resume_page(st, project, max(0, offset) + PAGE)
        st.del_record("refs", key)
        if page is None:
            return "No more conversations", "No more conversations.", None
        return None, page[0], page[1]
    sid, config_dir = item.get("session_id"), item.get("config_dir")
    if not transcripts.valid_session_id(sid) or not isinstance(config_dir, str):
        return None
    busy = _already_open(st, project, sid)
    if busy:
        return busy, busy, None
    if _key(config_dir) not in [_key(d) for d in accounts.account_dirs()]:
        return "That account is no longer on this PC", \
            "That account is no longer on this PC — its conversations can't be reopened.", None
    st.del_record("refs", key)  # first tap wins: never two tabs on one transcript
    text = ref.get("text") if kind == "continue" and isinstance(ref.get("text"), str) else ""
    done = resume(st, project, sid, config_dir, item.get("cwd"), text)
    return done, done, None


def _synthetic_id():
    """An inbox name above any Telegram update id, unique within this process."""
    global _last_synthetic
    _last_synthetic = max(SYNTHETIC_ID_BASE + int(time.time()), _last_synthetic + 1)
    return _last_synthetic


def resume(st, project, sid, config_dir, cwd, text=""):
    """Writes a resume job and opens the tab; then parks `text` in the session's
    inbox. Returns the text to show the user."""
    if not (isinstance(cwd, str) and cwd and os.path.isdir(cwd)):
        cwd = project.root  # the conversation's folder is gone
    job = {"mode": "resume", "project_dir": cwd, "project_id": st.dir.name,
           "config_dir": None if _is_home(config_dir) else str(config_dir),
           "prompt": "", "session_id": sid, "created": time.time()}
    path = st.write_job(job)
    try:
        open_tab(path, project)
    except Exception:
        try:
            path.unlink()
        except OSError:
            pass
        return "⚠ Couldn't open a terminal tab to resume the conversation."
    if text:
        for _ in range(100):
            if st.deliver(sid, _synthetic_id(), text[:PROMPT_MAX]):
                break
    return "▶ Resuming %s (%s)…" % (sid[:8], accounts.account_label(Path(config_dir)))


def _wt_arg(a):
    return str(a).replace(";", "\\;")  # wt.exe splits its command line on bare ';'


def open_tab(job_path, project, launcher=None):
    """Opens a terminal tab running launch.py --run <job>. Arguments go as a list;
    the tab breaks away from our job object so it outlives this session."""
    launcher = launcher or subprocess.Popen
    tail = [real_python(), str(LAUNCH), "--run", str(job_path)]
    wt = shutil.which("wt.exe")
    if wt:
        args = [wt, "new-tab", "-d", _wt_arg(project.root), "--title", _wt_arg(project.name)] \
            + [_wt_arg(a) for a in tail]
        flags = DETACHED_PROCESS | CREATE_BREAKAWAY_FROM_JOB | CREATE_NEW_PROCESS_GROUP
        # wt.exe never writes to them; keeps the monitor's stdout (Claude's input) clean
        io = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    else:  # no Windows Terminal: launch.py in its own console window, no cmd.exe in between
        args = tail
        flags = CREATE_NEW_CONSOLE | CREATE_NEW_PROCESS_GROUP | CREATE_BREAKAWAY_FROM_JOB
        io = {}  # the new console's own handles
    try:
        launcher(args, creationflags=flags, **io)
    except OSError:
        launcher(args, creationflags=flags & ~CREATE_BREAKAWAY_FROM_JOB, **io)
