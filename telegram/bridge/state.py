"""File-backed per-project state shared by hooks and the monitor leader.

Safe under concurrency: atomic writes, exclusive create, claim-by-rename.
Directories are created lazily; reads of missing paths return empty results.
"""
import contextlib
import json
import os
import secrets
import threading
import time

from . import fsutil, paths, proc

LOCK_WAIT = 2.0  # never longer: a hook must not hang on another process's lock
LOCK_STALE = 10.0  # a lock file this old was left by a crash
_held = threading.local()

HOUR = 3600
DAY = 86400
WEEK = 7 * DAY
STALE_CLAIM = 30  # a monitor prints a claimed text within milliseconds
LEFTOVER_AFTER = 30  # a /clear migration moves its text well within this
LEFTOVER_PER_SWEEP = 50
RECORDS = ("replies", "partial", "refs", "msgmap", "resuming",  # small keyed records kept by the router
           "migrated")  # migrated/<old id>: the id /clear moved a session to (read by the sender)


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


CLOSED_TOPICS_MAX = 1000


def _int(x):
    return x if isinstance(x, int) and not isinstance(x, bool) else None


def _num(x):
    return x if isinstance(x, (int, float)) and not isinstance(x, bool) else 0


def _intkey(k):
    try:
        return int(k)
    except (TypeError, ValueError):
        return None


def _label(s):
    return s.get("topic_name") or s.get("title") or (os.path.basename(str(s.get("cwd") or "").rstrip("/\\"))
                              + " " + str(s.get("session_id", ""))[:6]).strip()


UNSURE_FOR = 300  # a half-written or unparsable session file counts as "in use" this long


def _fresh(p, now):
    """Modified within UNSURE_FOR (a file whose age can't be read counts as fresh)."""
    try:
        return now - p.stat().st_mtime < UNSURE_FOR
    except FileNotFoundError:
        return False  # gone meanwhile: it was a write that has finished
    except OSError:
        return True


def _read_session_file(p):
    """The parsed file, or None when it doesn't parse. A read error raises
    OSError (read_json would hide it as None)."""
    raw = p.read_bytes()
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None


def _mtime(p):
    try:
        return p.stat().st_mtime
    except OSError:
        return float("inf")


class ProjectState:
    def __init__(self, project_id):
        self.dir = paths.state_dir(project_id)

    @contextlib.contextmanager
    def locked(self, name):
        """Short cross-process lock around a read-modify-write of one record, so
        two writers don't undo each other. Re-entrant within a thread. Fails open:
        after LOCK_WAIT it goes ahead without the lock rather than block a hook."""
        held = getattr(_held, "names", None)
        if held is None:
            held = _held.names = set()
        key = (str(self.dir), name)
        if key in held:
            yield
            return
        path = self.dir / "locks" / (name + ".lock")
        got = False
        deadline = time.monotonic() + LOCK_WAIT
        while True:
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                os.close(os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY))
                got = True
                break
            except FileExistsError:
                if time.time() - _mtime(path) > LOCK_STALE:
                    _unlink(path)
                    continue
            except PermissionError:
                pass  # Windows: the previous holder's delete is still pending; retry
            except OSError:
                break  # can't lock at all: go ahead unlocked
            if time.monotonic() >= deadline:
                break
            time.sleep(0.01)
        held.add(key)
        try:
            yield
        finally:
            held.discard(key)
            if got:
                _unlink(path)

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
        """Drops the file only (a /clear migration uses this). A session that
        ended goes through end_session, which also records its topic."""
        if _bad(sid):
            return
        _unlink(self.dir / "sessions" / (sid + ".json"))

    def update_session(self, sid, **fields):
        """Merge fields into the current session file (re-read, so a write by
        another process in the meantime isn't undone). False when it's gone."""
        if _bad(sid):
            return False
        with self.locked("session-" + sid):
            s = self.get_session(sid)
            for _ in range(10):  # a read can fail for a moment (antivirus, a writer's replace)
                if isinstance(s, dict) or not self.has_session(sid):
                    break
                time.sleep(0.02)
                s = self.get_session(sid)
            if not isinstance(s, dict) or not self.has_session(sid):
                return False  # never brings back a session that just ended
            s.update(fields)
            self.put_session(s)
            return True

    def end_session(self, sid, chat_id=None, now=None):
        """The session is over: record its topic for the leader to close, then
        drop the file. Local only (SessionEnd has no network budget)."""
        if _bad(sid):
            return
        with self.locked("session-" + sid):
            s = self.get_session(sid)
            topic = s.get("topic_id") if isinstance(s, dict) else None
            if _int(topic) is not None:
                self.record_ended_topic(topic, _label(s), sid, chat_id, now,
                                        claude_pid=s.get("claude_pid"),
                                        claude_start=s.get("claude_start"))
            self.remove_session(sid)

    def topic_in_use(self, topic_id):
        """True when a session file names this topic, or when a session file
        can't be read or is being replaced: unknown is never "free". Such a file
        counts only while it is fresh (UNSURE_FOR): one left behind by a crash
        must not keep every ended topic open forever."""
        try:
            files = list((self.dir / "sessions").iterdir())
        except FileNotFoundError:
            return False
        except OSError:
            return True
        now = time.time()
        for f in files:
            if f.name.endswith(".json"):
                try:
                    d = _read_session_file(f)
                except FileNotFoundError:
                    continue  # removed meanwhile: that session is gone
                except OSError:
                    return True  # can't read it now (locked, no access): unknown, at any age
                if isinstance(d, dict):
                    if d.get("topic_id") == topic_id:
                        return True
                elif _fresh(f, now):  # won't parse: half-written if fresh, else junk
                    return True
            elif ".tmp-" in f.name and _fresh(f, now):
                return True
        return False

    # topics of ended sessions: ended_topics/<id>.json until closed, then
    # closed_topics.json until deleted (a deleted one stays there, marked)
    def record_ended_topic(self, topic_id, label, sid, chat_id=None, now=None,
                           claude_pid=None, claude_start=None):
        rec = {"topic_id": topic_id, "label": label, "session_id": sid, "chat_id": chat_id,
               "ended": float(time.time() if now is None else now),
               "claude_pid": claude_pid, "claude_start": claude_start}
        return fsutil.create_exclusive(self.dir / "ended_topics" / ("%d.json" % topic_id),
                                       json.dumps(rec).encode("utf-8"))

    def ended_topics(self):
        return [d for d in self._dicts("ended_topics") if _int(d.get("topic_id")) is not None]

    def put_ended_topic(self, rec):
        fsutil.atomic_write_json(self.dir / "ended_topics" / ("%d.json" % rec["topic_id"]), rec)

    def drop_ended_topic(self, topic_id):
        if _int(topic_id) is not None:
            _unlink(self.dir / "ended_topics" / ("%d.json" % topic_id))

    def _closed_file(self):
        return self.dir / "closed_topics.json"

    def closed_topics(self):
        """{str(topic id): {"session_id", "chat_id", "closed_at", ["deleted"]}}."""
        d = fsutil.read_json(self._closed_file(), {})
        return {k: v for k, v in d.items() if isinstance(v, dict)} if isinstance(d, dict) else {}

    def _write_closed(self, d):
        if len(d) > CLOSED_TOPICS_MAX:  # oldest first out
            keep = sorted(d.items(), key=lambda kv: _num(kv[1].get("closed_at")))
            d = dict(keep[-CLOSED_TOPICS_MAX:])
        fsutil.atomic_write_json(self._closed_file(), d)

    def set_closed_topic(self, topic_id, **fields):
        with self.locked("closed_topics"):
            d = self.closed_topics()
            d[str(topic_id)] = dict(d.get(str(topic_id), {}), **fields)
            self._write_closed(d)

    def discard_closed_topic(self, topic_id):
        with self.locked("closed_topics"):
            d = self.closed_topics()
            if d.pop(str(topic_id), None) is not None:
                self._write_closed(d)

    def topic_closed(self, topic_id):
        """Closed by the sweep and not deleted: a live session must reopen it."""
        info = self.closed_topics().get(str(topic_id))
        return info is not None and not info.get("deleted")

    def topic_deleted(self, topic_id):
        return bool(self.closed_topics().get(str(topic_id), {}).get("deleted"))

    def topic_ended(self, topic_id):
        """True for a topic whose session ended (closing, closed or deleted)."""
        if _int(topic_id) is None:
            return False
        return (self.dir / "ended_topics" / ("%d.json" % topic_id)).exists()             or str(topic_id) in self.closed_topics()

    def reclaim_topic(self, sid, topic_id=None):
        """A resumed session takes its old topic back: (topic id or None, closed).
        A close not yet done is cancelled; a deleted topic is not returned."""
        if topic_id is None:
            for rec in self.ended_topics():
                if rec.get("session_id") == sid:
                    topic_id = rec["topic_id"]
                    break
        if topic_id is None:
            for k, v in self.closed_topics().items():
                if v.get("session_id") == sid and _int(_intkey(k)) is not None:
                    topic_id = _intkey(k)
                    break
        if topic_id is None:
            return None, False
        self.drop_ended_topic(topic_id)
        info = self.closed_topics().get(str(topic_id))
        if info is not None and info.get("deleted"):
            return None, False
        return topic_id, info is not None

    # project-wide flags (state/<pid>/project.json)
    def project_muted(self):
        d = fsutil.read_json(self.dir / "project.json", {})
        return isinstance(d, dict) and d.get("muted") is True

    def set_project_muted(self, muted):
        d = fsutil.read_json(self.dir / "project.json", {})
        d = d if isinstance(d, dict) else {}
        d["muted"] = bool(muted)
        fsutil.atomic_write_json(self.dir / "project.json", d)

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
        if _bad(old) or _bad(new) or old == new:
            return
        with self.locked("session-" + old), self.locked("session-" + new):
            self._migrate(old, new, overrides)

    def _migrate(self, old, new, overrides):
        o = self.get_session(old)
        if o is None:
            return
        n = self.get_session(new) or {}
        merged = dict(o)
        merged.update(n)
        merged["session_id"] = new
        merged["topic_id"] = n["topic_id"] if n.get("topic_id") is not None else o.get("topic_id")
        merged.update(overrides)
        self.put_session(merged)
        try:  # lets the sender find the new id for items queued under the old one
            self.put_record("migrated", old, {"session_id": new, "at": time.time()})
        except Exception:
            pass
        self._move_files(self._glob("held/" + old, "*.txt"), self.dir / "held" / new)
        self._move_files(self._glob("inbox/" + old, "*.txt"), self.dir / "inbox" / new)
        for c in self._cards():
            cid = c["card_id"]
            if c.get("session_id") != old or self._closed(cid):
                continue
            with self.locked("card-" + cid):
                p = self.dir / "cards" / (cid + ".json")
                cur = fsutil.read_json(p)
                if isinstance(cur, dict) and cur.get("session_id") == old                         and not self._closed(cid):
                    cur["session_id"] = new
                    fsutil.atomic_write_json(p, cur)
        self.remove_session(old)
        # text a router stored for `old` while this ran (it checked the session
        # before we removed it) follows too; anything later becomes orphan text
        self._move_files(self._glob("held/" + old, "*.txt"), self.dir / "held" / new)
        self._move_files(self._glob("inbox/" + old, "*.txt"), self.dir / "inbox" / new)

    def migrated_to(self, old):
        """The id /clear moved session `old` to, or None (records age out after a day)."""
        rec = self.get_record("migrated", old)
        new = rec.get("session_id") if rec else None
        return new if isinstance(new, str) and new and not _bad(new) else None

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
        with self.locked("card-" + card_id):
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
        with self.locked("card-" + card_id):  # the marker above decided the race
            c = self.get_card(card_id)
            if isinstance(c, dict):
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

    def take_inbox(self, sid, now=None):
        """Texts in update-id order, removed from the store at once. A caller
        that must not lose text on a failed write uses claim_inbox/finish_taken."""
        got = self.claim_inbox(sid, now)
        self.finish_taken([p for p, _ in got])
        return [t for _, t in got]

    def claim_inbox(self, sid, now=None):
        """[(claimed path, text)] in update-id order, moved to taken/. The text
        stays there until finish_taken(); a claim older than STALE_CLAIM (its
        claimer crashed or failed to print it) is re-adopted. A fresh claim
        belongs to another monitor that is printing it right now."""
        if _bad(sid):
            return []
        now = time.time() if now is None else now
        taken = self.dir / "taken" / sid
        mine = []
        for f in self._glob("taken/" + sid, "*.txt.*"):
            if now - _mtime(f) >= STALE_CLAIM:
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
                os.utime(f, (now, now))  # the claim's age, for re-adoption
            except OSError:
                pass
            try:
                out.append((f, f.read_text(encoding="utf-8")))
            except OSError:
                continue  # leave it in taken/ for a later call
        return out

    @staticmethod
    def finish_taken(paths):
        for p in paths:
            _unlink(p)

    def orphan_leftovers(self, now=None, limit=LEFTOVER_PER_SWEEP):
        """Text left in inbox/, held/ or taken/ for a session that no longer has a
        session file (it ended, crashed, or /clear moved it while text arrived)
        becomes orphan text: offered to the next session, never delivered on its
        own (decision 10). Files younger than LEFTOVER_AFTER are left alone, so a
        /clear migration in progress can finish moving them. Empty per-session
        dirs of such sessions are removed. Returns how many became orphans."""
        now = time.time() if now is None else now
        n = 0
        for sub, pattern in (("held", "*.txt"), ("inbox", "*.txt"), ("taken", "*.txt.*")):
            try:
                dirs = [p for p in (self.dir / sub).iterdir() if p.is_dir()]
            except OSError:
                continue
            for d in dirs:
                if _bad(d.name) or self.has_session(d.name):
                    continue
                for f in sorted(d.glob(pattern), key=lambda p: p.name):
                    if n >= limit:
                        return n
                    if now - _mtime(f) < LEFTOVER_AFTER:
                        continue
                    got = fsutil.claim(f, self.dir / "leftover")
                    if got is None:
                        continue
                    try:
                        uid = int(f.name[:12])
                        text = got.read_text(encoding="utf-8")
                    except (ValueError, OSError):
                        _unlink(got)
                        continue
                    self.add_orphan(uid, {"text": text, "date": int(now)})
                    _unlink(got)
                    n += 1
                try:
                    d.rmdir()  # only succeeds when empty
                except OSError:
                    pass
        return n

    def add_orphan(self, update_id, msg):
        return fsutil.create_exclusive(self.dir / "orphan" / _uname(update_id, ".json"),
                                       json.dumps(msg).encode("utf-8"))

    def get_orphan(self, update_id):
        d = fsutil.read_json(self.dir / "orphan" / _uname(update_id, ".json"))
        return d if isinstance(d, dict) else None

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

    def offset_bot(self):
        """The bot id the offset belongs to, or None when not recorded yet."""
        return fsutil.read_json(self.dir / "offset_bot")

    def remember_bot(self, bot_id):
        """Record the offset's bot only when none is recorded (an install from
        before offset_bot existed); never resets anything."""
        if bot_id and self.offset_bot() is None:
            fsutil.atomic_write_json(self.dir / "offset_bot", bot_id)

    def reset_offset(self):
        """Forget the offset and its bot (tg remove): the next bot starts clean."""
        self.set_offset(0)
        _unlink(self.dir / "offset_bot")

    def use_bot(self, bot_id):
        """The offset belongs to one bot. When the project now uses another one
        (tg add with a new token), start over at 0: the new bot's update ids are
        unrelated, and the old offset could confirm, and so drop, its updates.
        A first call only records the bot."""
        if not bot_id:
            return
        cur = self.offset_bot()
        if cur == bot_id:
            return
        if cur is not None:
            self.set_offset(0)
        fsutil.atomic_write_json(self.dir / "offset_bot", bot_id)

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
        tmp = fsutil.tmp_path(p)
        try:
            tmp.write_bytes(text.encode("utf-8"))
            fsutil.replace(tmp, p)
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
        ages = [(sub, cutoff) for sub in ("seen", "orphan", "closed", "replies", "partial", "refs",
                                             "migrated")]
        # an answered card's claim, once its card is gone (the card goes after a day)
        ages.append(("claimed", now - 2 * DAY))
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
        # temp files a crash left behind mid-write (never a session file itself)
        for p in self._glob("sessions", "*.tmp-*"):
            if p.is_file() and _mtime(p) < now - HOUR:
                _unlink(p)


def state_for(project):
    """The one state dir of a configured project, keyed by its configured root.
    Every module goes through this, never through a cwd: a session in a non-git
    subfolder matches its project by prefix, and must land where the leader reads."""
    return ProjectState(paths.project_id(project.root))
