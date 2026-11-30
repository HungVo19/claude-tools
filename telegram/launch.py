"""Starts a /new or resumed Claude session inside its terminal tab (spec §6.7).

The bot opens a tab running `launch.py --run <job file>`. The tab inherits the
caller's environment (spike S7: CLAUDE_CONFIG_DIR, CLAUDECODE=1), so this
script cleans it and sets the chosen account before starting claude. The
prompt arrives through the job file only and goes to claude as one list
argument: no shell ever parses it.
"""
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

MAX_AGE = 600  # a job older than 10 minutes never starts a session


def _same_dir(a, b):
    try:
        a, b = Path(a).resolve(), Path(b).resolve()
    except (OSError, RuntimeError, ValueError):
        a, b = Path(os.path.abspath(a)), Path(os.path.abspath(b))
    return os.path.normcase(str(a)) == os.path.normcase(str(b))


def clean_env(base, config_dir):
    env = {k: v for k, v in base.items()
           if k.upper() not in ("CLAUDE_CONFIG_DIR", "CLAUDECODE")
           and not k.upper().startswith("CLAUDE_CODE_")}
    if config_dir is not None and not _same_dir(config_dir, Path.home() / ".claude"):
        env["CLAUDE_CONFIG_DIR"] = str(config_dir)
    return env


def command_for(job):
    claude = shutil.which("claude") or "claude"
    mode = job.get("mode")
    if mode == "new":
        prompt = job.get("prompt") or ""
        if not isinstance(prompt, str):
            raise ValueError("bad prompt")
        return [claude, prompt] if prompt else [claude]
    if mode == "resume":
        sid = job.get("session_id")
        if not isinstance(sid, str) or not sid:
            raise ValueError("bad session id")
        return [claude, "--resume", sid]
    raise ValueError("bad mode")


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
    try:
        cmd = command_for(job)
        os.chdir(job["project_dir"])
        env = clean_env(os.environ, job.get("config_dir"))
    except (KeyError, TypeError, ValueError, OSError) as e:
        return _fail("Can't start Claude: %s" % e)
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
