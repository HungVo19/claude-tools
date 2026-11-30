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


def _normalise(p: str) -> str:
    p = os.path.abspath(p).replace("\\", "/")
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
            return _normalise(os.path.dirname(os.path.normpath(out))), True
        sure = "not a git repository" in (r.stderr or "").lower()
    except Exception:
        sure = False
    if sure:
        pd = _project_dir_containing(cwd)
        if pd is not None:
            return pd, True
    return _normalise(cwd), sure


def _project_dir_containing(cwd: str):
    """CLAUDE_PROJECT_DIR (set by Claude Code for hooks and monitors), normalised,
    when it is cwd or one of its parents; else None."""
    pd = os.environ.get("CLAUDE_PROJECT_DIR")
    if not pd:
        return None
    pd, c = _normalise(pd).rstrip("/"), _normalise(cwd).rstrip("/")
    if not pd:
        return None
    a, b = (os.path.normcase(x).replace("\\", "/") for x in (pd, c))
    return pd if b == a or b.startswith(a + "/") else None


def project_root(cwd: str) -> str:
    """Main repo root for any folder or worktree of a git repo. Outside git:
    CLAUDE_PROJECT_DIR when cwd is inside it, else cwd itself."""
    return project_root_checked(cwd)[0]


def project_id(root: str) -> str:
    return hashlib.sha1(os.path.normcase(root).encode("utf-8")).hexdigest()[:12]
