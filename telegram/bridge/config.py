"""projects.json: the allowed Telegram user and the projects that have a bot."""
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
            if not (isinstance(p, dict) and isinstance(p.get("name"), str)
                    and isinstance(p.get("bot_token"), str)):
                continue
            chat = p.get("chat_id")
            if chat is not None and _int_or_none(chat) is None:
                continue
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
    fsutil.atomic_write_json(_file(), {
        "allowed_user_id": cfg.allowed_user_id,
        "projects": {root: _entry(p) for root, p in cfg.projects.items()},
    })


def find_project(cwd: str) -> "Project | None":
    cfg = load()
    if not cfg.projects:
        return None
    root = os.path.normcase(paths.project_root(cwd))
    for key, p in cfg.projects.items():
        if os.path.normcase(key) == root:
            return p
    # Non-git folder inside a saved root.
    for key, p in cfg.projects.items():
        k = os.path.normcase(key).rstrip("/\\")
        if root.replace("\\", "/").startswith(k.replace("\\", "/") + "/"):
            return p
    return None
