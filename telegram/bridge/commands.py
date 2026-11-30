"""Bot commands: /new, /sessions, /help (/start). /continue and /resume come later.

/new writes a job file and opens a terminal tab running launch.py, which cleans
the environment and starts claude under the chosen account (spec §6.7). The
prompt travels in the job file only, never on a command line.
"""
import os
import re
import secrets
import shutil
import subprocess
import sys
import time
from pathlib import Path

from . import accounts, cards, router

LAUNCH = Path(__file__).resolve().parents[1] / "launch.py"
PROMPT_MAX = 4000
PICKER_AGE = 600
DETACHED_PROCESS = 0x00000008
CREATE_NEW_CONSOLE = 0x00000010
CREATE_NEW_PROCESS_GROUP = 0x00000200
CREATE_BREAKAWAY_FROM_JOB = 0x01000000

COMMANDS = ("Commands:\n"
            "/new [prompt] — start a new session (asks which account when there are several)\n"
            "/sessions — list the open sessions\n"
            "/continue — reopen the latest conversation (coming soon)\n"
            "/resume — pick an earlier conversation to reopen (coming soon)\n"
            "/help — this list")
_NEW_ACTION = re.compile(r"n(0|[1-9][0-9]{0,3})")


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
    elif name in ("/continue", "/resume"):
        router.reply(api, msg, "%s is coming soon." % name)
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
