"""Earlier conversations of a project, found in Claude's transcripts (spec §6.7a).

Transcripts live at <config dir>/projects/<encoded cwd>/<session id>.jsonl
(spike S8). The folder name is never decoded: the cwd comes from the records.
The format is not a documented interface, so every field is optional and a
bad line or file is skipped, never raised. Only the head of each file is read.
"""
import json
import os
import re
from dataclasses import dataclass
from pathlib import Path

from . import accounts, cards, paths

SID_RE = re.compile(r"^[A-Za-z0-9_-]{1,100}$")
MAX_LINES = 200
MAX_BYTES = 2 * 1024 * 1024
TITLE_MAX = 60


@dataclass
class Conversation:
    session_id: str
    config_dir: str
    account: str
    cwd: str
    mtime: float
    title: str


def valid_session_id(sid):
    """A session id safe to put on a command line: also never looks like a flag."""
    return isinstance(sid, str) and bool(SID_RE.fullmatch(sid)) and not sid.startswith("-")


def _parse_line(raw):
    try:
        r = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None
    return r if isinstance(r, dict) else None


def _text(x):
    return x.strip() if isinstance(x, str) and x.strip() else None


def _head(path):
    """(cwd, title) from the head of a transcript; cwd None when unusable."""
    cwd = custom = ai = first = last = None
    seen_user = False
    budget = MAX_BYTES
    with open(path, "rb") as f:
        for _ in range(MAX_LINES):
            raw = f.readline(budget)
            if not raw:
                break
            budget -= len(raw)
            r = _parse_line(raw)
            if r is not None:
                t = r.get("type")
                if t == "user":
                    if not seen_user and r.get("isSidechain") is True:
                        return None, None  # a subagent's transcript
                    seen_user = True
                    cwd = cwd or _text(r.get("cwd"))
                    msg = r.get("message")
                    content = msg.get("content") if isinstance(msg, dict) else None
                    if first is None and not r.get("isMeta") and _text(content) \
                            and not content.lstrip().startswith(("<command-", "<local-command-")):
                        first = _text(content)
                elif t == "assistant":
                    cwd = cwd or _text(r.get("cwd"))
                elif t == "custom-title":
                    custom = custom or _text(r.get("customTitle"))
                elif t == "ai-title":
                    ai = ai or _text(r.get("aiTitle"))
                elif t == "last-prompt":
                    last = last or _text(r.get("lastPrompt"))
            if cwd is not None and (custom or ai):
                break
            if budget <= 0:
                break
    return cwd, custom or ai or first or last or ""


def _title(text):
    text = " ".join(cards.redact(text[:cards.REDACT_INPUT_MAX]).split())
    return cards._cut(text, TITLE_MAX)


def _candidates():
    out = []
    for d in accounts.account_dirs():
        try:
            files = list((Path(d) / "projects").glob("*/*.jsonl"))
        except OSError:
            continue
        for p in files:
            if not valid_session_id(p.stem):
                continue
            try:
                out.append((p.stat().st_mtime, p, d))
            except OSError:
                continue
    out.sort(key=lambda x: x[0], reverse=True)
    return out


def _key(root):
    return os.path.normcase(os.path.normpath(str(root)))


def list_conversations(project_root, limit=5, offset=0):
    """This project's conversations, newest first. Reads files newest first and
    stops once `offset + limit` are found."""
    want, roots, out, labels = _key(project_root), {}, [], {}
    for mtime, p, d in _candidates():
        if len(out) >= offset + limit:
            break
        try:
            cwd, title = _head(p)
        except (OSError, ValueError):
            continue
        if cwd is None:
            continue
        if cwd not in roots:
            try:
                roots[cwd] = _key(paths.project_root(cwd))
            except Exception:
                roots[cwd] = None
        if roots[cwd] != want:
            continue
        if str(d) not in labels:
            labels[str(d)] = accounts.account_label(Path(d))
        out.append(Conversation(p.stem, str(d), labels[str(d)], cwd, mtime, _title(title)))
    return out[offset:offset + limit]


def age(mtime, now):
    s = now - mtime
    if s < 60:
        return "just now"
    if s < 3600:
        return "%d min ago" % (s // 60)
    if s < 86400:
        return "%d h ago" % (s // 3600)
    return "%d d ago" % (s // 86400)
