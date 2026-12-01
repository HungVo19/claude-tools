"""Starts a /new or resumed Claude session inside its terminal tab (spec §6.7).

The bot opens a tab running `launch.py --run <job file>`. The tab inherits the
caller's environment (spike S7: CLAUDE_CONFIG_DIR, CLAUDECODE=1), so this
script cleans it and sets the chosen account before starting claude. The
prompt arrives through the job file only and goes to claude as one list
argument: no shell ever parses it. When claude is a .cmd/.bat shim (npm),
Windows would run it through cmd.exe, which parses arguments; then the prompt
goes into a pending file instead, named by CT_PENDING_PROMPT_FILE, and the
SessionStart hook delivers it through the inbox.
"""
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

MAX_AGE = 600  # a job older than 10 minutes never starts a session
PENDING_ENV = "CT_PENDING_PROMPT_FILE"
_PROJECT_ID = re.compile(r"[0-9a-f]{12}")
SID_RE = re.compile(r"^[A-Za-z0-9_-]{1,100}$")  # as hook.py; checked again here


def _same_dir(a, b):
    try:
        a, b = Path(a).resolve(), Path(b).resolve()
    except (OSError, RuntimeError, ValueError):
        a, b = Path(os.path.abspath(a)), Path(os.path.abspath(b))
    return os.path.normcase(str(a)) == os.path.normcase(str(b))


# What a running session sets for its children; a new session must not inherit it.
_SESSION_VARS = ("CLAUDECODE", "CLAUDE_PROJECT_DIR", "CLAUDE_PID", "CLAUDE_EFFORT",
                 "CT_MONITOR_SHELL_PID")


def _persistent_env():
    """{NAME: value} the user set for good (HKCU and system Environment). Such a
    CLAUDE_CODE_* variable (CLAUDE_CODE_GIT_BASH_PATH, CLAUDE_CODE_USE_BEDROCK...)
    is the user's choice and is kept; the rest came from the parent session."""
    out = {}
    try:
        import winreg
    except ImportError:
        return out
    keys = ((winreg.HKEY_LOCAL_MACHINE,
             r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
            (winreg.HKEY_CURRENT_USER, "Environment"))
    for hive, path in keys:  # user values override system ones, as Windows does
        try:
            with winreg.OpenKey(hive, path) as k:
                i = 0
                while True:
                    try:
                        name, value, _ = winreg.EnumValue(k, i)
                    except OSError:
                        break
                    out[name.upper()] = str(value)
                    i += 1
        except OSError:
            continue
    return out


def clean_env(base, config_dir, pending=None, persistent=None):
    keep = _persistent_env() if persistent is None else persistent

    def inherited(k, v):
        u = k.upper()
        if u in ("CLAUDE_CONFIG_DIR", PENDING_ENV):
            return False
        if u in _SESSION_VARS or u.startswith("CLAUDE_CODE_"):
            return keep.get(u) == v  # only what the user set themselves
        return True

    env = {k: v for k, v in base.items() if inherited(k, v)}
    if config_dir is not None and not _same_dir(config_dir, Path.home() / ".claude"):
        env["CLAUDE_CONFIG_DIR"] = str(config_dir)
    if pending is not None:
        env[PENDING_ENV] = str(pending)
    return env


def command_for(job):
    # Never a bare "claude": Windows would look in the project folder first, and a
    # cloned repo could ship its own claude.cmd. main() also stops shutil.which
    # from searching the current directory (NoDefaultCurrentDirectoryInExePath).
    claude = shutil.which("claude")
    if not claude:
        raise ValueError("claude is not on PATH")
    try:
        if Path(claude).resolve().is_relative_to(Path.cwd().resolve()):
            raise ValueError("refusing to run %s from inside the project folder" % claude)
    except (OSError, RuntimeError):
        pass
    mode = job.get("mode")
    if mode == "new":
        prompt = job.get("prompt") or ""
        if not isinstance(prompt, str):
            raise ValueError("bad prompt")
        return [claude, prompt] if prompt else [claude]
    if mode == "resume":
        sid = job.get("session_id")
        # a .cmd claude puts the id on cmd.exe's command line; a leading '-' would read as a flag
        if not isinstance(sid, str) or not SID_RE.fullmatch(sid) or sid.startswith("-"):
            raise ValueError("bad session id")
        return [claude, "--resume", sid]
    raise ValueError("bad mode")


def is_batch(exe):
    return Path(exe).suffix.lower() in (".cmd", ".bat")


def write_pending(job, name):
    """Puts the prompt where the new session's SessionStart hook will find it
    (under the data dir, which is user-only). Returns the path."""
    from bridge import config, fsutil, paths, state
    pid = job.get("project_id")
    if not (isinstance(pid, str) and _PROJECT_ID.fullmatch(pid)):
        project = config.find_project(job["project_dir"])  # the leader's dir, as the hook uses
        if project is not None:
            pid = state.state_for(project).dir.name
        else:
            pid = paths.project_id(paths.project_root(job["project_dir"]))
    p = paths.state_dir(pid) / "pending" / (name + ".txt")
    try:
        p.unlink()
    except OSError:
        pass
    if not fsutil.create_exclusive(p, job["prompt"].encode("utf-8")):
        raise OSError("can't write the prompt file")
    return p


def prepare(job, name):
    """(argv, env) for the job. Never puts the prompt on a batch file's command line."""
    cmd = command_for(job)
    pending = None
    # a prompt starting with '-' would be read as claude flags (--dangerously-skip-permissions)
    if len(cmd) == 2 and job.get("mode") == "new" and (
            is_batch(cmd[0]) or cmd[1].lstrip().startswith("-")):
        pending = write_pending(job, name)
        cmd = cmd[:1]
    return cmd, clean_env(os.environ, job.get("config_dir"), pending)


def _pause():
    try:
        input("Press Enter to close this tab.")
    except Exception:
        pass


def _fail(text):
    print(text)
    _pause()
    return 1


def _read_job(path):
    """The job, or None. The file is deleted either way: a job runs at most once."""
    p = Path(path)
    try:
        job = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        job = None
    try:
        p.unlink()
    except OSError:
        pass
    return job if isinstance(job, dict) else None


def main(argv):
    if len(argv) != 2 or argv[0] != "--run":
        return _fail("usage: launch.py --run <job file>")
    job = _read_job(argv[1])
    if job is None:
        return _fail("This launch request is missing or unreadable.")
    created = job.get("created")
    if isinstance(created, bool) or not isinstance(created, (int, float)) \
            or not -60 <= time.time() - created <= MAX_AGE:
        return _fail("This launch request has expired. Send /new again.")
    os.environ["NoDefaultCurrentDirectoryInExePath"] = "1"  # see command_for
    try:
        os.chdir(job["project_dir"])
        cmd, env = prepare(job, Path(argv[1]).stem)
    except (KeyError, TypeError, ValueError, OSError) as e:
        return _fail("Can't start Claude: %s" % e)
    pending = env.get(PENDING_ENV)
    if pending:
        print("Your Telegram prompt will arrive once the session starts "
              "(saved in %s for 1 h)." % pending, flush=True)
    try:
        signal.signal(signal.SIGINT, signal.SIG_IGN)  # Ctrl+C is for claude, not this wrapper
    except (ValueError, OSError):
        pass
    try:
        rc = subprocess.call(cmd, env=env)
    except OSError as e:
        return _fail("Can't start Claude (%s). Is claude on PATH?" % e)
    if rc != 0:
        print("Claude exited with code %s." % rc)
        _pause()
    return rc


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
