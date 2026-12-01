"""projects.json: the allowed Telegram user and the projects that have a bot."""
import json
import os
from dataclasses import dataclass, field

from . import fsutil, paths


FINISHED_MIN_SECONDS = 60  # a quicker turn sends no "Finished" (unless a card or Telegram started it)
TOPIC_DELETE_AFTER_SECONDS = 86400  # a closed topic is deleted this long after closing
_UNSET = object()


@dataclass
class Project:
    root: str
    name: str
    bot_token: str = field(repr=False)
    chat_id: "int | None"
    finished_min_seconds: int = FINISHED_MIN_SECONDS
    topic_delete_after_seconds: "int | None" = TOPIC_DELETE_AFTER_SECONDS  # None/negative: never


@dataclass
class Config:
    allowed_user_id: "int | None"
    projects: "dict[str, Project]" = field(default_factory=dict)


def _file():
    return paths.data_dir() / "projects.json"


class ConfigError(Exception):
    """projects.json exists but can't be read: writing it now would wipe it."""


def _raw_for_write():
    """The file's current content for a writer; {} when there is none yet."""
    p = _file()
    if not p.exists():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise ConfigError("%s can't be read (%s). Fix or remove it, then try again; "
                          "nothing was changed." % (p, type(e).__name__))
    if not isinstance(data, dict):
        raise ConfigError("%s is not a JSON object. Fix or remove it, then try again; "
                          "nothing was changed." % p)
    return data


def check_writable():
    """Raise ConfigError now rather than after a long pairing wait."""
    _raw_for_write()


def _valid_entry(p):
    return (isinstance(p, dict) and isinstance(p.get("name"), str)
            and isinstance(p.get("bot_token"), str)
            and (p.get("chat_id") is None or _int_or_none(p.get("chat_id")) is not None))


def _int_or_none(v):
    return v if isinstance(v, int) and not isinstance(v, bool) else None


def load() -> Config:
    data = fsutil.read_json(_file(), None)
    if not isinstance(data, dict):
        return Config(None, {})
    raw = data.get("projects")
    projects = {}
    if isinstance(raw, dict):
        for root, p in raw.items():
            if not _valid_entry(p):
                continue
            chat = p.get("chat_id")
            fin = _int_or_none(p.get("finished_min_seconds"))
            delete = p.get("topic_delete_after_seconds", _UNSET)
            if delete is not None:
                delete = _int_or_none(delete) if delete is not _UNSET else None
                if delete is None:  # missing or not a number: the default
                    delete = TOPIC_DELETE_AFTER_SECONDS
            projects[root] = Project(root, p["name"], p["bot_token"], chat,
                                     fin if fin is not None and fin >= 0 else FINISHED_MIN_SECONDS,
                                     delete)
    return Config(_int_or_none(data.get("allowed_user_id")), projects)


def _entry(p):
    d = {"name": p.name, "bot_token": p.bot_token, "chat_id": p.chat_id}
    if p.finished_min_seconds != FINISHED_MIN_SECONDS:  # only overrides: old files stay as they were
        d["finished_min_seconds"] = p.finished_min_seconds
    if p.topic_delete_after_seconds != TOPIC_DELETE_AFTER_SECONDS:
        d["topic_delete_after_seconds"] = p.topic_delete_after_seconds
    return d


def save(cfg: Config) -> None:
    """Write cfg. Refuses (ConfigError) when the file is there but unreadable, and
    keeps entries load() had to skip (a hand-edit gone wrong), so a save never
    silently drops another project's token."""
    raw = _raw_for_write().get("projects")
    kept = {root: p for root, p in raw.items()
            if root not in cfg.projects and not _valid_entry(p)} if isinstance(raw, dict) else {}
    projects = dict(kept)
    projects.update({root: _entry(p) for root, p in cfg.projects.items()})
    fsutil.atomic_write_json(_file(), {
        "allowed_user_id": cfg.allowed_user_id,
        "projects": projects,
    })


def find_project(cwd: str) -> "Project | None":
    cfg = load()
    if not cfg.projects:
        return None
    root = os.path.normcase(paths.project_root(cwd))
    for key, p in cfg.projects.items():
        if os.path.normcase(key) == root:
            return p
    # Non-git folder inside a saved root: the deepest (most specific) root wins.
    best, best_len = None, -1
    for key, p in cfg.projects.items():
        k = os.path.normcase(key).rstrip("/\\").replace("\\", "/")
        if root.replace("\\", "/").startswith(k + "/") and len(k) > best_len:
            best, best_len = p, len(k)
    return best
