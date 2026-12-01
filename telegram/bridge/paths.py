"""Where things live, and how a working directory maps to a project."""
import hashlib
import os
import subprocess
from pathlib import Path


def data_dir() -> Path:
    env = os.environ.get("CT_TELEGRAM_DATA")
    if env:
        return Path(env)
    return Path.home() / ".claude-tools" / "telegram-data"


def state_dir(project_id: str) -> Path:
    return data_dir() / project_id


def _long_path(p: str) -> str:
    """Expand 8.3 short names (C:/Users/VOTRAN~1): the same folder must always
    give the same project id. Only touches paths that have a "~"."""
    if os.name != "nt" or "~" not in p:
        return p
    try:
        import ctypes
        buf = ctypes.create_unicode_buffer(32768)
        n = ctypes.windll.kernel32.GetLongPathNameW(p, buf, len(buf))
        return buf.value if 0 < n < len(buf) else p
    except Exception:
        return p


def _normalise(p: str) -> str:
    p = _long_path(os.path.abspath(p)).replace("\\", "/")
    if len(p) >= 2 and p[1] == ":":
        p = p[0].upper() + p[1:]
    return p


def project_root_checked(cwd: str):
    """(root, sure). `sure` is False when git timed out or failed in some other
    way than "not a git repository": the cwd fallback may then be wrong, and a
    cache must not keep it."""
    try:
        r = subprocess.run(
            ["git", "rev-parse", "--path-format=absolute", "--git-common-dir"],
            cwd=cwd, capture_output=True, text=True, timeout=3)
        out = r.stdout.strip()
        if r.returncode == 0 and out:
            common = os.path.normpath(out)
            if os.path.basename(common).lower() == ".git":  # main repo or a worktree of it
                return _normalise(os.path.dirname(common)), True
            # a submodule (<super>/.git/modules/<name>) or a --separate-git-dir repo
            t = subprocess.run(["git", "rev-parse", "--show-toplevel"],
                               cwd=cwd, capture_output=True, text=True, timeout=3)
            top = t.stdout.strip()
            if t.returncode == 0 and top:
                return _normalise(top), True
            return _normalise(cwd), False
        sure = "not a git repository" in (r.stderr or "").lower()
    except Exception:
        sure = False
    return _normalise(cwd), sure


def project_root(cwd: str) -> str:
    """Main repo root for any folder or worktree of a git repo; outside git, cwd itself.
    Depends only on cwd (never on environment), because the leader also calls it
    for other projects' transcript folders."""
    return project_root_checked(cwd)[0]


def project_id(root: str) -> str:
    return hashlib.sha1(os.path.normcase(root).encode("utf-8")).hexdigest()[:12]
