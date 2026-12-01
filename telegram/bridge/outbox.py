"""Per-project outbox: hooks queue messages here, the leader monitor sends them.

One JSON file per item under `<state dir>/outbox/`, named so that name order is
creation order. The rules below (`verdict`, `backoff`, `delayed_text`) are pure.
"""
import itertools
import os
import random
import time
from datetime import datetime

from . import cards, fsutil

KINDS = ("finished", "nudge", "card", "card_edit", "topic")
EXPIRE_AFTER = 86400.0   # every item is dropped after 24 h
NUDGE_AFTER = 1800.0     # a nudge older than 30 min is stale
DELAY_AFTER = 600.0      # text older than 10 min gets a "delayed" line
TEXT_MAX = 4096          # UTF-16 units
_BACKOFF = (2, 5, 15, 60)
_BACKOFF_LAST = 300
_counter = itertools.count()


def _dir(st):
    return st.dir / "outbox"


def put(st, kind, session_id, **fields):
    """Queue one item. Returns its file name, or None on any failure."""
    try:
        d = _dir(st)
        d.mkdir(parents=True, exist_ok=True)
        name = "%020d-%010d-%010d.json" % (time.time_ns(), os.getpid(), next(_counter))
        item = dict(fields)
        item.update(kind=kind, session_id=session_id, created=time.time(),
                    attempts=0, next_try=0)
        fsutil.atomic_write_json(d / name, item)
        return name
    except Exception:
        return None


def pending(st):
    """[(name, item or None)] in name order; None marks an unreadable file."""
    try:
        names = sorted(n for n in os.listdir(_dir(st)) if n.endswith(".json"))
    except OSError:
        return []
    out = []
    for n in names:
        item = fsutil.read_json(_dir(st) / n, None)
        out.append((n, item if isinstance(item, dict) else None))
    return out


def save(st, name, item):
    fsutil.atomic_write_json(_dir(st) / name, item)


def remove(st, name):
    """Delete one item. True once it is gone (or was already); False if the
    delete keeps failing. Retried on PermissionError like `fsutil.replace`:
    Windows refuses a delete while another handle has the file open."""
    path = _dir(st) / name
    for i in range(fsutil.REPLACE_TRIES):
        try:
            os.remove(path)
            return True
        except FileNotFoundError:
            return True
        except PermissionError:
            if i == fsutil.REPLACE_TRIES - 1:
                return False
            time.sleep(random.uniform(0.01, 0.05))
        except OSError:
            return False
    return False


def has_for_session(st, sid):
    return any(i is not None and i.get("session_id") == sid for _, i in pending(st))


def stats(st):
    """(count, oldest created time or None). Unreadable items count by mtime."""
    count, oldest = 0, None
    for name, item in pending(st):
        created = None
        if item is not None:
            try:
                created = float(item.get("created"))
            except (TypeError, ValueError):
                created = None
        if created is None:
            try:
                created = (_dir(st) / name).stat().st_mtime
            except OSError:
                created = None
        count += 1
        if created is not None and (oldest is None or created < oldest):
            oldest = created
    return count, oldest


def verdict(item, now):
    """send, wait, or drop:<why>, checked in that order of precedence."""
    kind, sid = item.get("kind"), item.get("session_id")
    if not sid or kind not in KINDS:
        return "drop:bad"
    try:
        created = float(item.get("created") or 0)
        next_try = float(item.get("next_try") or 0)
    except (TypeError, ValueError):
        return "drop:bad"
    age = now - created
    if age > EXPIRE_AFTER:
        return "drop:expired"
    if kind == "nudge" and age > NUDGE_AFTER:
        return "drop:stale_nudge"
    if next_try > now:
        return "wait"
    return "send"


def backoff(attempts):
    """Seconds to wait after the given number of failed attempts."""
    return float(_BACKOFF[attempts]) if 0 <= attempts < len(_BACKOFF) else float(_BACKOFF_LAST)


def delayed_text(text, created, now):
    if now - created <= DELAY_AFTER:
        return text
    stamp = datetime.fromtimestamp(created).strftime("%H:%M")
    return cards._cut("(delayed, from %s)\n%s" % (stamp, text), TEXT_MAX)
