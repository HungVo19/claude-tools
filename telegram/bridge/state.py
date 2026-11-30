"""File-backed per-project state shared by hooks and the monitor leader.

Safe under concurrency: atomic writes, exclusive create, claim-by-rename.
Directories are created lazily; reads of missing paths return empty results.
"""
import json
import os
import secrets
import time

from . import fsutil, paths, proc

HOUR = 3600
DAY = 86400
WEEK = 7 * DAY
RECORDS = ("replies", "partial", "refs", "msgmap", "resuming")  # small keyed records kept by the router


def _uname(update_id, ext):
    return "%012d%s" % (int(update_id), ext)


def _unlink(p):
    try:
        p.unlink()
    except OSError:
        pass


def _bad(*ids):
    for i in ids:
        if not isinstance(i, str) or not i or "/" in i or "\\" in i or ".." in i:
            return True
    return False


def _mtime(p):
    try:
        return p.stat().st_mtime
    except OSError:
        return float("inf")


class ProjectState:
    def __init__(self, project_id):
        self.dir = paths.state_dir(project_id)

    def _glob(self, sub, pattern):
        try:
            return sorted((self.dir / sub).glob(pattern))
        except OSError:
            return []

    def _dicts(self, sub):
        out = []
        for p in self._glob(sub, "*.json"):
            d = fsutil.read_json(p)
            if isinstance(d, dict):
                out.append(d)
        return out

    # sessions
    def put_session(self, info):
        if _bad(info.get("session_id")):
            return
        fsutil.atomic_write_json(self.dir / "sessions" / (info["session_id"] + ".json"), info)

    def get_session(self, sid):
        if _bad(sid):
            return None
        return fsutil.read_json(self.dir / "sessions" / (sid + ".json"))

    def has_session(self, sid):
        """True while the session file exists, readable or not (a read can fail
        transiently while another writer replaces it)."""
        if _bad(sid):
            return False
        try:
            return (self.dir / "sessions" / (sid + ".json")).exists()
        except OSError:
            return True  # unknown is not "gone"

    def remove_session(self, sid):
        if _bad(sid):
            return
        _unlink(self.dir / "sessions" / (sid + ".json"))

    def all_sessions(self):
        return self._dicts("sessions")

    def live_sessions(self):
        return [s for s in self._dicts("sessions")
                if proc.is_alive(s.get("claude_pid"), s.get("claude_start"))]

    def session_by_proc(self, pid, start):
        for s in self._dicts("sessions"):
            if s.get("claude_pid") == pid and s.get("claude_start") == start:
                return s
        return None

    def migrate_session(self, old, new, **overrides):
        """Move a session to a new id (/clear): its record, held and inbox text,
        and open cards. `overrides` go into the new record's very first write
        (the hook passes the new secret, so the new id never carries the old one)."""
        o = self.get_session(old)
        if o is None or old == new or _bad(new):
            return
        n = self.get_session(new) or {}
        merged = dict(o)
        merged.update(n)
        merged["session_id"] = new
        merged["topic_id"] = n["topic_id"] if n.get("topic_id") is not None else o.get("topic_id")
        merged.update(overrides)
        self.put_session(merged)
        self._move_files(self._glob("held/" + old, "*.txt"), self.dir / "held" / new)
        self._move_files(self._glob("inbox/" + old, "*.txt"), self.dir / "inbox" / new)
        for c in self._cards():
            if c.get("session_id") == old and not self._closed(c["card_id"]):
                c["session_id"] = new
                fsutil.atomic_write_json(self.dir / "cards" / (c["card_id"] + ".json"), c)
        self.remove_session(old)

    # cards
    def _closed(self, card_id):
        return (self.dir / "closed" / card_id).exists()

    def is_closed(self, card_id):
        """Closed per the marker alone, the source of truth."""
        if _bad(card_id):
            return False
        return self._closed(card_id)

    def _cards(self):
        out = []
        for c in self._dicts("cards"):
            cid = c.get("card_id")
            if _bad(cid):
                continue
            if self._closed(cid):  # the marker is the source of truth
                c["status"] = "closed"
            out.append(c)
        return out

    def add_card(self, card):
        cid = secrets.token_hex(6)
        card = dict(card, card_id=cid, status="open", created=time.time())
        fsutil.atomic_write_json(self.dir / "cards" / (cid + ".json"), card)
        return cid

    def get_card(self, card_id):
        if _bad(card_id):
            return None
        c = fsutil.read_json(self.dir / "cards" / (card_id + ".json"))
        if isinstance(c, dict) and self._closed(card_id):
            c["status"] = "closed"
        return c

    def update_card(self, card_id, **fields):
        """Merge fields into a card record. The closed marker stays authoritative."""
        if _bad(card_id):
            return False
        p = self.dir / "cards" / (card_id + ".json")
        c = fsutil.read_json(p)
        if not isinstance(c, dict):
            return False
        c.update(fields)
        fsutil.atomic_write_json(p, c)
        return True

    def all_open_cards(self):
        return [c for c in self._cards() if c.get("status") == "open"]

    def card_by_message(self, chat_id, message_id):
        for c in self._cards():
            if c.get("message_id") == message_id and c.get("chat_id") == chat_id:
                return c
        return None

    def open_cards(self, session_id, main_only=False):
        return [c for c in self._cards()
                if c.get("status") == "open" and c.get("session_id") == session_id
                and not (main_only and c.get("agent_id"))]

    def close_card(self, card_id, outcome):
        if _bad(card_id):
            return False
        if not fsutil.create_exclusive(self.dir / "closed" / card_id, b""):
            return False
        c = self.get_card(card_id)
        if c is not None:
            c.update(status="closed", outcome=outcome)
            fsutil.atomic_write_json(self.dir / "cards" / (card_id + ".json"), c)
        return True

    # answers
    def write_claim(self, card_id, answer):
        if _bad(card_id):
            return False
        return fsutil.create_exclusive(self.dir / "claimed" / (card_id + ".json"),
                                       json.dumps(answer).encode("utf-8"))

    def read_claim(self, card_id):
        if _bad(card_id):
            return None
        return fsutil.read_json(self.dir / "claimed" / (card_id + ".json"))

    # text
    def deliver(self, sid, update_id, text):
        if _bad(sid):
            return False
        return fsutil.create_exclusive(self.dir / "inbox" / sid / _uname(update_id, ".txt"),
                                       text.encode("utf-8"))

    def hold(self, sid, update_id, text):
        if _bad(sid):
            return False
        return fsutil.create_exclusive(self.dir / "held" / sid / _uname(update_id, ".txt"),
                                       text.encode("utf-8"))

    @staticmethod
    def _move_files(files, dest_dir):
        n = 0
        if files:
            dest_dir.mkdir(parents=True, exist_ok=True)
        for f in files:
            target = dest_dir / f.name
            if target.exists():
                _unlink(f)
                continue
            try:
                os.rename(f, target)
                n += 1
            except OSError:
                pass
        return n

    def held_sessions(self):
        try:
            return sorted(p.name for p in (self.dir / "held").iterdir()
                          if p.is_dir() and any(p.glob("*.txt")))
        except OSError:
            return []

    def release_held(self, sid):
        if _bad(sid):
            return 0
        return self._move_files(self._glob("held/" + sid, "*.txt"), self.dir / "inbox" / sid)

    def take_inbox(self, sid):
        """Texts in update-id order. Also re-adopts files stranded in taken/
        by a crash (the claimed name keeps the update-id prefix)."""
        if _bad(sid):
            return []
        taken = self.dir / "taken" / sid
        mine = []
        for f in self._glob("taken/" + sid, "*.txt.*"):
            got = fsutil.claim(f, taken)
            if got is not None:
                mine.append(got)
        for f in self._glob("inbox/" + sid, "*.txt"):
            got = fsutil.claim(f, taken)
            if got is not None:
                mine.append(got)
        out = []
        for f in sorted(mine, key=lambda p: p.name):
            try:
                out.append(f.read_text(encoding="utf-8"))
            except OSError:
                continue  # leave it in taken/ for the next call
            _unlink(f)
        return out

    def add_orphan(self, update_id, msg):
        return fsutil.create_exclusive(self.dir / "orphan" / _uname(update_id, ".json"),
                                       json.dumps(msg).encode("utf-8"))

    def remove_orphan(self, update_id):
        _unlink(self.dir / "orphan" / _uname(update_id, ".json"))

    def orphans(self):
        out = []
        for p in self._glob("orphan", "*.json"):
            d = fsutil.read_json(p)
            if isinstance(d, dict):
                d["update_id"] = int(p.stem)
                out.append(d)
        return out

    # updates
    def mark_seen(self, update_id):
        return fsutil.create_exclusive(self.dir / "seen" / str(int(update_id)), b"")

    def get_offset(self):
        try:
            return int((self.dir / "offset").read_text(encoding="utf-8").strip())
        except (OSError, ValueError):
            return 0

    def set_offset(self, n):
        fsutil.atomic_write_json(self.dir / "offset", int(n))

    # accounts
    def accounts(self):
        d = fsutil.read_json(self.dir / "accounts.json", [])
        out = []
        for a in d if isinstance(d, list) else []:
            if isinstance(a, str) and a not in out:
                out.append(a)
        return out

    def add_account(self, config_dir):
        accts = self.accounts()
        if config_dir not in accts:
            accts.append(config_dir)
            fsutil.atomic_write_json(self.dir / "accounts.json", accts)

    # /continue text, parked until the resumed session's SessionStart (pruned after 1 h)
    def _resume_text_path(self, sid):
        return None if _bad(sid) else self.dir / "pending" / ("resume-%s.txt" % sid)

    def put_resume_text(self, sid, text):
        p = self._resume_text_path(sid)
        if p is None:
            return False
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(p.name + ".tmp-%d" % os.getpid())
        try:
            tmp.write_bytes(text.encode("utf-8"))
            os.replace(tmp, p)
        finally:
            _unlink(tmp)
        return True

    def drop_resume_text(self, sid):
        p = self._resume_text_path(sid)
        if p is not None:
            _unlink(p)

    def take_resume_text(self, sid, limit=64 * 1024):
        """The parked text, at most once (claimed by rename), or None."""
        p = self._resume_text_path(sid)
        if p is None:
            return None
        got = p.with_name(p.name + ".taken-" + secrets.token_hex(4))
        try:
            os.rename(p, got)
        except OSError:
            return None
        try:
            with open(got, "rb") as f:
                return f.read(limit).decode("utf-8", errors="replace")
        except OSError:
            return None
        finally:
            _unlink(got)

    # jobs and pairing
    def write_job(self, job):
        p = self.dir / "jobs" / (secrets.token_hex(6) + ".json")
        fsutil.atomic_write_json(p, job)
        return p

    def pairing(self):
        return fsutil.read_json(self.dir / "pairing.json")

    def set_pairing(self, d):
        if d is None:
            _unlink(self.dir / "pairing.json")
        else:
            fsutil.atomic_write_json(self.dir / "pairing.json", d)

    # keyed records: replies/<prompt id>, partial/<card id>, refs/<ref>, msgmap/<message id>
    def _record(self, kind, key):
        key = str(key)
        if kind not in RECORDS or _bad(key):
            return None
        return self.dir / kind / (key + ".json")

    def put_record(self, kind, key, obj):
        p = self._record(kind, key)
        if p is None:
            return False
        fsutil.atomic_write_json(p, obj)
        return True

    def get_record(self, kind, key):
        p = self._record(kind, key)
        if p is None:
            return None
        d = fsutil.read_json(p)
        return d if isinstance(d, dict) else None

    def del_record(self, kind, key):
        p = self._record(kind, key)
        if p is not None:
            _unlink(p)

    # maintenance (never touches taken/)
    def prune(self, now):
        cutoff = now - DAY
        # cards first: a closed card is recognised by its marker, which goes last
        for c in self._cards():
            p = self.dir / "cards" / (c["card_id"] + ".json")
            if c.get("status") == "closed" and _mtime(p) < cutoff:
                _unlink(p)
        ages = [(sub, cutoff) for sub in ("seen", "orphan", "closed", "replies", "partial", "refs")]
        ages.append(("msgmap", now - WEEK))
        ages += [("jobs", now - HOUR), ("pending", now - HOUR),  # launch requests and their prompts
                 ("resuming", now - HOUR)]
        for sub, limit in ages:
            try:
                entries = list((self.dir / sub).iterdir())
            except OSError:
                continue
            for p in entries:
                if p.is_file() and _mtime(p) < limit:
                    _unlink(p)
