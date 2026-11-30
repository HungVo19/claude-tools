"""projects.json: the allowed Telegram user and the projects that have a bot."""
import os
from dataclasses import dataclass, field

from . import fsutil, paths


@dataclass
class Project:
    root: str
    name: str
    bot_token: str = field(repr=False)
    chat_id: "int | None"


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
            projects[root] = Project(root, p["name"], p["bot_token"], chat)
    return Config(_int_or_none(data.get("allowed_user_id")), projects)


def save(cfg: Config) -> None:
    fsutil.atomic_write_json(_file(), {
        "allowed_user_id": cfg.allowed_user_id,
        "projects": {root: {"name": p.name, "bot_token": p.bot_token, "chat_id": p.chat_id}
                     for root, p in cfg.projects.items()},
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
