"""Earlier conversations of a project, found in Claude's transcripts (spec §6.7a).

Transcripts live at <config dir>/projects/<encoded cwd>/<session id>.jsonl
(spike S8). The folder name is never decoded: the cwd comes from the records.
The format is not a documented interface, so every field is optional and a
bad line or file is skipped, never raised.

The scan runs on the leader's poll loop, so it is bounded: only a file's head
(and, for this project's files, its last 64 KB) is read; a file whose cwd is
in another project stops being read once that cwd is known; one file decides
a whole folder (unless the folder's name could belong to this project, since
two cwds can share a folder name, or the folder was seen to be mixed); results
are cached for 10 minutes (a root git could not determine is not); and a call
stops after 3 s with what it has found (`partial`).
"""
import json
import os
import re
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from . import accounts, cards, paths

SID_RE = re.compile(r"^[A-Za-z0-9_-]{1,100}$")
MAX_LINES = 200
MAX_BYTES = 2 * 1024 * 1024
TAIL_BYTES = 64 * 1024
TITLE_MAX = 60
TTL = 600
BUDGET = 3.0

_ROOTS = {}    # cwd -> (normalised project root key, stamp)
_FOLDERS = {}  # projects/<folder> path -> (cwd of a file in it, mixed, stamp); a cache key, never decoded
_FILES = {}    # (path, size, mtime) -> (cwd, title or None when not read, sidechain, stamp)


@dataclass
class Conversation:
    session_id: str
    config_dir: str
    account: str
    cwd: str
    mtime: float
    title: str


class Found(list):
    """A list of Conversation; `partial` is True when the time budget ran out."""
    partial = False


def clear_cache():
    _ROOTS.clear()
    _FOLDERS.clear()
    _FILES.clear()


def _expire(now):
    """Drops stale entries. Safe while another thread uses the caches (the
    leader's poll loop and a hook's fallback poller can both scan)."""
    for cache in (_ROOTS, _FOLDERS, _FILES):
        for k, v in list(cache.items()):
            if not 0 <= now - v[-1] <= TTL:
                cache.pop(k, None)


def valid_session_id(sid):
    """A session id safe to put on a command line: also never looks like a flag."""
    return isinstance(sid, str) and bool(SID_RE.fullmatch(sid)) and not sid.startswith("-")


def _parse_line(raw):
    try:
        r = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):  # deep nesting raises RecursionError
        return None
    return r if isinstance(r, dict) else None


def _text(x):
    return x.strip() if isinstance(x, str) and x.strip() else None


def _prompt(r):
    """A user record's prompt text, or None for meta records, tool results and commands."""
    msg = r.get("message")
    content = _text(msg.get("content") if isinstance(msg, dict) else None)
    if r.get("isMeta") or content is None or content.startswith(("<command-", "<local-command-")):
        return None
    return content


_TITLE_FIELDS = {"custom-title": ("custom", "customTitle"), "ai-title": ("ai", "aiTitle"),
                 "last-prompt": ("last", "lastPrompt")}


def _head(path, matches):
    """(cwd, titles, sidechain) from the head of a transcript. Reading stops as
    soon as the cwd is known not to `match` (titles None then)."""
    cwd, side, seen_user = None, False, False
    titles = {"custom": None, "ai": None, "first": None, "last": None}
    budget = MAX_BYTES
    with open(path, "rb") as f:
        for _ in range(MAX_LINES):
            raw = f.readline(budget)
            if not raw:
                break
            budget -= len(raw)
            r = _parse_line(raw)
            t = r.get("type") if r is not None else None
            if t in ("user", "assistant"):
                if t == "user" and not seen_user:
                    seen_user, side = True, r.get("isSidechain") is True
                if cwd is None:
                    cwd = _text(r.get("cwd"))
                    if cwd is not None and not side and not matches(cwd):
                        return cwd, None, False
                if t == "user" and titles["first"] is None:
                    titles["first"] = _prompt(r)
            elif t in _TITLE_FIELDS:
                name, field = _TITLE_FIELDS[t]
                titles[name] = titles[name] or _text(r.get(field))
            if side:
                return cwd, None, True  # a subagent's transcript
            if (cwd is not None and (titles["custom"] or titles["ai"])) or budget <= 0:
                break
    return cwd, titles, False


def _tail(path, size):
    """The last custom title, AI title and last prompt in the file's last 64 KB."""
    start = max(0, size - TAIL_BYTES)
    with open(path, "rb") as f:
        f.seek(start)
        data = f.read(TAIL_BYTES)
    lines = data.split(b"\n")
    if start > 0:
        lines = lines[1:]  # the first piece is the end of a line cut by the seek
    found = {}
    for raw in lines:
        r = _parse_line(raw) if raw.strip() else None
        t = r.get("type") if r is not None else None
        if t in _TITLE_FIELDS:
            name, field = _TITLE_FIELDS[t]
            found[name] = _text(r.get(field)) or found.get(name)
    return found


def _title(head, tail):
    text = (tail.get("custom") or head["custom"] or tail.get("ai") or head["ai"]
            or head["first"] or tail.get("last") or head["last"] or "")
    text = " ".join(cards.redact(cards.bound(text)).split())
    return cards._cut(text, TITLE_MAX)


def own_transcript(path):
    """The resolved path when `path` is `<account dir>/projects/<folder>/<session id>.jsonl`,
    else None. (A hook payload names it; nothing else is ever read.) No `..` parts,
    no symbolic link."""
    if not isinstance(path, str) or not path:
        return None
    try:
        raw = Path(path)
        if ".." in raw.parts or raw.is_symlink():
            return None
        p = raw.resolve()
        if p.suffix.lower() != ".jsonl" or not valid_session_id(p.stem) or not p.is_file() \
                or p.parent.parent.name.lower() != "projects":
            return None
        acct = os.path.normcase(str(p.parent.parent.parent))
        for d in accounts.account_dirs():
            if os.path.normcase(str(Path(d).resolve())) == acct:
                return p
    except (OSError, RuntimeError, ValueError):
        return None
    return None


def session_title(path):
    """The conversation's latest custom title, else its AI title, else None
    (the same order as _title): the last 64 KB, then the head for a longer file."""
    p = own_transcript(path)
    if p is None:
        return None
    try:
        size = p.stat().st_size
        tail = _tail(p, size)
        if tail.get("custom") or size <= TAIL_BYTES:  # the tail was the whole file
            return tail.get("custom") or tail.get("ai")
        head = _head(p, lambda cwd: True)[1] or {}
    except OSError:
        return None
    return head.get("custom") or tail.get("ai") or head.get("ai")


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
                stat = p.stat()
            except OSError:
                continue
            out.append((stat.st_mtime, stat.st_size, p, d))
    out.sort(key=lambda x: x[0], reverse=True)
    return out


def _key(root):
    return os.path.normcase(os.path.normpath(str(root)))


def _root(cwd, now, memo=None):
    hit = _ROOTS.get(cwd)
    if hit is not None:
        return hit[0]
    if memo is not None and cwd in memo:
        return memo[cwd]
    try:
        root, sure = paths.project_root_checked(cwd)
        key = _key(root)
    except Exception:
        key, sure = None, False
    if sure:
        _ROOTS[cwd] = (key, now)
    elif memo is not None:  # a fallback after a git timeout or failure: this scan only
        memo[cwd] = key
    return key


def _encoded(root):
    """The folder name Claude would use for `root` (non-alphanumerics become '-').
    Only compared, never decoded."""
    return re.sub(r"[^A-Za-z0-9]", "-", str(root)).lower()


def _may_hold(folder, prefix):
    """True when the folder's name could belong to a cwd under this project.
    Different cwds can share a folder name ("a-b" and "a/b"), so such a folder
    is never skipped because of another file's cwd."""
    return bool(prefix) and folder.name.lower().startswith(prefix)


def _file(p, size, mtime, matches, now):
    """(cwd, title or None, sidechain) for one transcript, cached by (path, size, mtime)."""
    key = (str(p), size, mtime)
    hit = _FILES.get(key)
    if hit is not None and (hit[1] is not None or hit[2] or hit[0] is None or not matches(hit[0])):
        return hit[:3]
    cwd, head, side = _head(p, matches)
    title = None
    if head is not None and cwd is not None:
        title = _title(head, _tail(p, size))
    _FILES[key] = (cwd, title, side, now)
    return cwd, title, side


def find_conversation(sid):
    """(account dir, cwd) of conversation `sid`, or None when no account on this
    PC has its transcript (or it names no cwd). One stat per project folder."""
    if not valid_session_id(sid):
        return None
    for d in accounts.account_dirs():
        try:
            folders = [f for f in (Path(d) / "projects").iterdir() if f.is_dir()]
        except OSError:
            continue
        for f in folders:
            p = f / (sid + ".jsonl")
            try:
                if p.is_symlink() or not p.is_file():
                    continue
                cwd = _head(p, lambda c: True)[0]
            except (OSError, ValueError):
                continue
            if cwd:
                return str(d), cwd
    return None


def list_conversations(project_root, limit=5, offset=0, clock=time.monotonic):
    """This project's conversations, newest first, one per session id. Files
    are read newest first until `offset + limit` are found or the budget ends."""
    now = clock()
    _expire(now)
    want, out, seen, labels = _key(project_root), Found(), set(), {}
    prefix, memo = _encoded(project_root), {}

    def matches(cwd):
        return _root(cwd, now, memo) == want

    for mtime, size, p, d in _candidates():
        if len(out) >= offset + limit:
            break
        if clock() - now > BUDGET:
            out.partial = True
            break
        if p.stem in seen:
            continue  # the same conversation in another account folder: keep the newest
        folder = _FOLDERS.get(str(p.parent))
        if folder is not None and not folder[1] and not matches(folder[0]) \
                and not _may_hold(p.parent, prefix):
            continue
        try:
            cwd, title, side = _file(p, size, mtime, matches, now)
        except (OSError, ValueError):
            continue
        if cwd is None:
            continue
        if folder is None:
            _FOLDERS[str(p.parent)] = (cwd, False, now)
        elif not folder[1] and _root(cwd, now, memo) != _root(folder[0], now, memo):
            _FOLDERS[str(p.parent)] = (folder[0], True, now)  # mixed: never skipped again
        if side or title is None or not matches(cwd):
            continue
        seen.add(p.stem)
        if str(d) not in labels:
            labels[str(d)] = accounts.account_label(Path(d))
        out.append(Conversation(p.stem, str(d), labels[str(d)], cwd, mtime, title))
    page = Found(out[offset:offset + limit])
    page.partial = out.partial
    return page


def age(mtime, now):
    s = now - mtime
    if s < 60:
        return "just now"
    if s < 3600:
        return "%d min ago" % (s // 60)
    if s < 86400:
        return "%d h ago" % (s // 3600)
    return "%d d ago" % (s // 86400)


# ---------- background tasks (the idle nudge) ----------

BG_TAIL_BYTES = 4 * 1024 * 1024
_FINAL = {"completed", "failed", "killed", "stopped"}
_NOTE_RE = re.compile(r"<task-notification>(.*?)</task-notification>", re.S)
_ID_RE = re.compile(r"<task-id>\s*([^<\s]+)\s*</task-id>")
_STATUS_RE = re.compile(r"<status>\s*(\w+)\s*</status>")
# An agent that stops while its own background work runs notifies "completed"
# with this in its note, then notifies again when it really finishes.
_STOPPED = "Successfully stopped task"  # TaskStop's result message
_INTERIM_RE = re.compile(r"background work of its own still running|waiting on its own background", re.I)


def _stopped(r):
    """The task id a TaskStop tool result stopped, or None. A stopped task gets
    no <task-notification>, only this result."""
    res = r.get("toolUseResult")
    if not isinstance(res, dict):
        return None
    tid, msg = res.get("task_id"), res.get("message")
    if isinstance(tid, str) and tid and isinstance(msg, str) and msg.startswith(_STOPPED):
        return tid
    return None


def _launched(r, since):
    """The background task id a transcript record launched, or None."""
    res = r.get("toolUseResult")
    if not isinstance(res, dict):
        return None
    if res.get("status") == "async_launched":
        tid = res.get("agentId")
    else:
        tid = res.get("backgroundTaskId")
    if not isinstance(tid, str) or not tid:
        return None
    if since is not None:
        ts = r.get("timestamp")
        try:
            if datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp() < since:
                return None  # launched by an earlier claude process, which took it down
        except (AttributeError, TypeError, ValueError):
            pass
    return tid


def background_running(path, since=None):
    """True when the transcript's last BG_TAIL_BYTES show a background agent or
    shell launched (at or after `since`, unix seconds) with no final
    <task-notification> and no TaskStop yet: the session is idle at the prompt but not done.
    A launch before the window is missed (the nudge is sent, as before); any
    error is False."""
    if not isinstance(path, str) or not path:
        return False
    try:
        size = os.path.getsize(path)
        start = max(0, size - BG_TAIL_BYTES)
        with open(path, "rb") as f:
            f.seek(start)
            data = f.read(BG_TAIL_BYTES)
    except (OSError, ValueError):
        return False
    lines = data.split(b"\n")
    if start > 0:
        lines = lines[1:]
    launched, running = set(), set()
    for raw in lines:
        if b"async_launched" in raw or b"backgroundTaskId" in raw:
            r = _parse_line(raw)
            tid = _launched(r, since) if r is not None else None
            if tid:
                launched.add(tid)
                running.add(tid)
        if launched and _STOPPED.encode() in raw:
            r = _parse_line(raw)
            tid = _stopped(r) if r is not None else None
            if tid:
                running.discard(tid)
        if launched and b"<task-notification>" in raw:
            text = raw.decode("utf-8", "replace").replace("\n", "\n")
            for note in _NOTE_RE.findall(text):
                tid, status = _ID_RE.search(note), _STATUS_RE.search(note)
                if not tid or tid.group(1) not in launched:
                    continue
                if status and status.group(1) in _FINAL and not _INTERIM_RE.search(note):
                    running.discard(tid.group(1))
                else:
                    running.add(tid.group(1))  # paused, or a progress report
    return bool(running)
