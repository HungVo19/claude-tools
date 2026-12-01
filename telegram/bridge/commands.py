"""Bot commands: /new, /continue, /resume, /sessions, /mute, /unmute, /help (/start).

/new writes a job file and opens a terminal tab running launch.py, which cleans
the environment and starts claude under the chosen account (spec §6.7). The
prompt travels in the job file only, never on a command line.

/continue and /resume reopen an earlier conversation under the account that ran
it (§6.7a), with a `mode: resume` job. Text given to /continue goes into the
session's pending/ folder; the resumed session's SessionStart hook moves it to
its inbox (a resumed session keeps its id).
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
CONTINUE_CANDIDATES = 10
OPENING_AGE = 60  # a resume tab opened this recently is still starting

COMMANDS = ("Commands:\n"
            "/new [prompt] — start a new session (asks which account when there are several)\n"
            "/sessions — list the open sessions\n"
            "/continue [text] — reopen the latest conversation (and send it the text)\n"
            "/resume — pick an earlier conversation to reopen\n"
            "/mute — in a session's topic: silence its Finished and waiting messages; "
            "in General: silence every session (cards still come through)\n"
            "/unmute — undo /mute (send it in the same place)\n"
            "/help — this list")
_NEW_ACTION = re.compile(r"n(0|[1-9][0-9]{0,3})")
_RESUME_ACTION = re.compile(r"r(0|[1-9][0-9]{0,3})")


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
    elif name in ("/mute", "/unmute"):
        router.reply(api, msg, mute_cmd(st, project, msg, name == "/mute"))
    else:
        router.reply(api, msg, "Unknown command. Send /help for the list.")


def mute_cmd(st, project, msg, muted):
    """In a topic: that session's `muted`; in General: the whole project's."""
    thread = router._int(msg.get("message_thread_id"))
    if thread is None:
        st.set_project_muted(muted)
        return "🔕 Muted all sessions of %s" % project.name if muted else "🔔 Unmuted"
    matches = [s for s in st.all_sessions() if s.get("topic_id") == thread
               and isinstance(s.get("session_id"), str)]
    live = [s for s in matches if router._live(s)]
    target = (live or matches or [None])[0]
    if target is None or not st.update_session(target["session_id"], muted=muted):
        return "This topic has no open session."
    if muted:
        return "🔕 Muted this session (cards still come through)"
    if st.project_muted():
        return "🔔 Unmuted (but all of %s is still muted: send /unmute in General)" % project.name
    return "🔔 Unmuted"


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


def _live_by_id(st):
    return {s.get("session_id"): s for s in st.live_sessions()}


def _open_text(project, s):
    text = "Already open — reply in its topic: %s" % router.session_label(s)
    link = _topic_link(project, s.get("topic_id"))
    return text + ("\n" + link if link else "")


def _opening(st, sid):
    """True while a resume tab for `sid` opened less than a minute ago."""
    rec = st.get_record("resuming", sid)
    created = rec.get("created") if rec else None
    return not isinstance(created, bool) and isinstance(created, (int, float)) \
        and 0 <= time.time() - created <= OPENING_AGE


def _busy(st, project, sid):
    """Why `sid` can't be resumed now (open, or opening), else None."""
    s = _live_by_id(st).get(sid)
    if s is not None:
        return _open_text(project, s)
    if _opening(st, sid):
        return "Already opening — its tab was opened less than a minute ago"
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


def _none_text(project, convs):
    if getattr(convs, "partial", False):
        return "No earlier conversations found yet for %s (the search was cut short) — " \
               "send the command again." % project.name
    return "No earlier conversations for %s." % project.name


def continue_cmd(st, project, text, msg, api):
    """Offers the newest conversation that isn't open in a terminal."""
    convs = transcripts.list_conversations(project.root, limit=CONTINUE_CANDIDATES)
    if not convs:
        router.reply(api, msg, _none_text(project, convs))
        return
    live = _live_by_id(st)
    closed = [c for c in convs if c.session_id not in live]
    if not closed:
        router.reply(api, msg, _open_text(project, live[convs[0].session_id]))
        return
    c = closed[0]
    if _opening(st, c.session_id):
        router.reply(api, msg, _busy(st, project, c.session_id))
        return
    ref = secrets.token_hex(6)
    st.put_record("refs", ref, {"type": "continue", "session_id": c.session_id,
                                "config_dir": c.config_dir, "cwd": c.cwd,
                                "text": (text or "")[:PROMPT_MAX], "created": time.time()})
    body = 'Continue "%s" (%s, %s)?' % (_title(c), c.account, transcripts.age(c.mtime, time.time()))
    router.reply(api, msg, cards._cut(cards._clean(body), 4096),
                 {"inline_keyboard": [router.button("Continue", ref, "c"),
                                      router.button("Cancel", ref, "x")]})


def _resume_page(st, project, offset, was_partial=False):
    """(text, markup) for one page of /resume with a new ref, or (text, None) when
    empty. A scan cut short (this one, or an earlier page's) marks the list as
    partial and keeps "More ▸", since more may exist; an empty later page that
    was cut short offers "More ▸" to search the same place again."""
    convs = transcripts.list_conversations(project.root, limit=PAGE + 1, offset=offset)
    cut = getattr(convs, "partial", False)
    partial = cut or was_partial
    if not convs and (offset == 0 or not cut):
        return _none_text(project, convs) if offset == 0 else "No more conversations.", None
    page, more = convs[:PAGE], len(convs) > PAGE or cut
    ref = secrets.token_hex(6)
    # "More" continues right after what this page showed (a cut-short page can hold
    # fewer than PAGE); an empty cut-short page searches the same place again
    st.put_record("refs", ref, {"type": "resume", "offset": offset,
                                "next_offset": offset + len(page),
                                "partial": partial, "created": time.time(),
                                "items": [{"session_id": c.session_id, "config_dir": c.config_dir,
                                           "cwd": c.cwd} for c in page]})
    now = time.time()
    rows = [router.button(_conv_label(c, now), ref, "r%d" % i) for i, c in enumerate(page)]
    if more:
        rows.append(router.button("More ▸", ref, "m"))
    if not page:
        return "No more conversations found yet (the search was cut short) — tap More ▸ " \
               "to search again.", {"inline_keyboard": rows}
    text = "Reopen which conversation of %s?" % project.name
    if partial:
        text += " (partial list)"
    return text, {"inline_keyboard": rows}


def resume_cmd(st, project, msg, api):
    text, markup = _resume_page(st, project, 0)
    router.reply(api, msg, text, markup)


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
        nxt = router._int(ref.get("next_offset"))
        if nxt is None:  # a ref from before next_offset existed
            offset = router._int(ref.get("offset"))
            nxt = (offset if offset is not None else 0) + PAGE
        text, markup = _resume_page(st, project, max(0, nxt), ref.get("partial") is True)
        st.del_record("refs", key)
        return (None if markup else text), text, markup
    sid, config_dir = item.get("session_id"), item.get("config_dir")
    if not transcripts.valid_session_id(sid) or not isinstance(config_dir, str):
        return None
    busy = _busy(st, project, sid)
    if busy:
        return busy, busy, None
    if _key(config_dir) not in [_key(d) for d in accounts.account_dirs()]:
        return "That account is no longer on this PC", \
            "That account is no longer on this PC — its conversations can't be reopened.", None
    st.del_record("refs", key)  # first tap wins: never two tabs on one transcript
    text = ref.get("text") if kind == "continue" and isinstance(ref.get("text"), str) else ""
    done = resume(st, project, sid, config_dir, item.get("cwd"), text)
    return done, done, None


def resume_closed(st, project, sid, text):
    """Reopens the ended session `sid` with `text` (an orphan's "Resume" button).
    Returns (started, text to show)."""
    busy = _busy(st, project, sid) if transcripts.valid_session_id(sid) else None
    if busy:
        return False, busy
    found = transcripts.find_conversation(sid)
    if found is None:
        return False, "That conversation is no longer on this PC"
    done = resume(st, project, sid, found[0], found[1], text)
    return done.startswith("▶"), done


def resume(st, project, sid, config_dir, cwd, text=""):
    """Parks `text` for the resumed session's SessionStart hook, writes a resume
    job, opens the tab and marks the session as opening. Returns the text to show."""
    if not (isinstance(cwd, str) and cwd and os.path.isdir(cwd)):
        cwd = project.root  # the conversation's folder is gone
    job = {"mode": "resume", "project_dir": cwd, "project_id": st.dir.name,
           "config_dir": None if _is_home(config_dir) else str(config_dir),
           "prompt": "", "session_id": sid, "created": time.time()}
    if text:
        try:
            st.put_resume_text(sid, text[:PROMPT_MAX])
        except OSError:
            return "⚠ Couldn't save your text for the resumed session, so it wasn't reopened. " \
                   "Try /continue again."
    else:
        st.drop_resume_text(sid)  # never deliver an older, unclaimed text instead
    path = st.write_job(job)
    try:
        open_tab(path, project)
    except Exception:
        try:
            path.unlink()
        except OSError:
            pass
        st.drop_resume_text(sid)
        return "⚠ Couldn't open a terminal tab to resume the conversation."
    st.put_record("resuming", sid, {"created": time.time()})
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
