"""Claude Code config dirs (one per account) and their display labels."""
import os
from pathlib import Path

from . import fsutil


def account_dirs() -> "list[Path]":
    home = Path.home()
    dirs = [home / ".claude"]
    if os.environ.get("CLAUDE_CONFIG_DIR"):
        dirs.append(Path(os.environ["CLAUDE_CONFIG_DIR"]))
    swap = home / ".claude-swap-backup" / "sessions"
    if swap.is_dir():
        dirs += sorted(p for p in swap.iterdir() if p.is_dir())
    seen, out = set(), []
    for d in dirs:
        key = os.path.normcase(str(d.resolve()))
        if d.is_dir() and key not in seen:
            seen.add(key)
            out.append(d)
    return out


def account_label(config_dir: Path) -> str:
    config_dir = Path(config_dir)
    candidates = [config_dir / ".claude.json"]
    if os.path.normcase(str(config_dir)) == os.path.normcase(str(Path.home() / ".claude")):
        candidates.insert(0, Path.home() / ".claude.json")
    for f in candidates:
        data = fsutil.read_json(f, None)
        acct = data.get("oauthAccount") if isinstance(data, dict) else None
        email = acct.get("emailAddress") if isinstance(acct, dict) else None
        if isinstance(email, str) and email:
            return email
    return config_dir.name


def current_config_dir() -> Path:
    env = os.environ.get("CLAUDE_CONFIG_DIR")
    return Path(env) if env else Path.home() / ".claude"
