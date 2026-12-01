"""The leader: the one getUpdates poller per bot (holder of PollLock).

poll_once() reads a batch and routes it; sweep() tidies cards whose waiting
hook is gone; BotWorker is the monitor's long-running thread for one bot. The
PermissionRequest hook also calls poll_once() itself when no leader exists.
"""
import secrets
import threading
import time

from . import cards, config, outbox, proc, router, sender, state, waiter
from .fsutil import read_json
from .lock import PollLock
from .telegram_api import Api, TelegramError, bot_id

ALLOWED_UPDATES = ["message", "callback_query"]
ACQUIRE_EVERY = 3
RELOAD_EVERY = 60
BACKOFF = 60
MIN_LOOP = 0.2  # a poll that returns at once (no long-poll) must not spin
PRUNE_EVERY = 60
REMOVED_AFTER = 3  # good loads in a row without the project before a worker gives up
_REMOVED = object()
TERMINAL = "answered at the terminal"

_last_prune = {}


def config_ok(cfg, project):
    """Poll only with a good config: a paired user and this project in it. A failed
    read of projects.json looks like an empty Config, and routing with it would
    ignore (and so lose) every update."""
    try:
        return (router._int(cfg.allowed_user_id) is not None
                and isinstance(cfg.projects, dict) and project.root in cfg.projects)
    except Exception:
        return False


def poll_once(project, cfg, api, lk, st, timeout=25):
    """One getUpdates batch. Returns how many updates were routed."""
    st.use_bot(bot_id(getattr(api, "token", None)))
    updates = api.call("getUpdates", offset=st.get_offset(), timeout=timeout,
                       allowed_updates=ALLOWED_UPDATES)
    routed = 0
    for u in updates if isinstance(updates, list) else []:
        uid = router._int(u.get("update_id")) if isinstance(u, dict) else None
        if uid is None:
            continue
        if not lk.still_leader():  # someone else leads now: they will route this batch
            return routed
        # The seen/ marker is written BEFORE routing, so a crash after routing can
        # never route the update twice (a second tap or text would be a second
        # action). The accepted cost: a crash between mark_seen and route loses
        # that one update. Outputs are also exclusive-create per update id.
        if st.mark_seen(uid):
            try:
                router.route(st, project, cfg, u, api)
                routed += 1
            except Exception:
                pass  # one bad update must not stop the batch
        st.set_offset(uid + 1)
    lk.heartbeat()
    if not lk.still_leader():  # the watchdog handed leadership on: the new leader sweeps
        return routed
    try:
        sweep(st, api, project=project)
    except Exception:
        pass
    return routed


def _edit_terminal(api, card):
    chat, mid, text = card.get("chat_id"), card.get("message_id"), card.get("text")
    if router._int(chat) is None or router._int(mid) is None or not isinstance(text, str):
        return
    router.call(api, "editMessageText", chat_id=chat, message_id=mid,
                text=waiter._outcome_text(text, TERMINAL))


def sweep(st, api, now=None, project=None):
    """Close cards whose waiting hook died (answered at the terminal), release
    held text, end sessions whose claude died, close (and later delete) the
    topics of ended sessions, prune old files."""
    now = time.time() if now is None else now
    for c in st.all_open_cards():
        start = c.get("waiter_start")
        if start is None or proc.is_alive(c.get("waiter_pid"), start):
            continue
        if st.close_card(c["card_id"], TERMINAL):
            _edit_terminal(api, c)
    # held text waits until the session's LAST open main card is closed (decision 14)
    # A session that ended keeps its held text out of inbox/ (orphan_leftovers below).
    for sid in st.held_sessions():
        if st.has_session(sid) and not st.open_cards(sid, main_only=True):
            st.release_held(sid)
    chat = getattr(project, "chat_id", None)
    _orphan_leftovers(st, api, chat, now)
    _offer_orphans(st, api, chat)
    _end_dead_sessions(st, chat, now)
    _close_ended_topics(st, api, chat, now)
    _delete_closed_topics(st, api, project, now)
    key = str(st.dir)
    if now - _last_prune.get(key, 0) >= PRUNE_EVERY:
        _last_prune[key] = now
        st.prune(now)


OFFER_SHOWN = 5  # orphan texts quoted in one offer
OFFER_QUOTE = 300


def _offer_orphans(st, api, chat_id):
    """A session registered while text sent for no open session was waiting
    (orphan/): offer that text to it, once, in one message with "send to this
    session" and "discard" buttons (callbacks: the "offer" ref)."""
    chat = router._int(chat_id)
    for s in st.all_sessions():
        sid = s.get("session_id")
        if s.get("offer_orphans") is not True or not isinstance(sid, str):
            continue
        st.update_session(sid, offer_orphans=False)  # once, even when the send fails
        orphans = sorted(st.orphans(), key=lambda o: o["update_id"])
        if chat is None or not orphans or not router._live(s):
            continue
        ref = secrets.token_hex(6)
        st.put_record("refs", ref, {"type": "offer", "session_id": sid,
                                    "update_ids": [o["update_id"] for o in orphans]})
        quotes = ["• " + cards._cut(str(o.get("text") or ""), OFFER_QUOTE) for o in orphans[:OFFER_SHOWN]]
        if len(orphans) > OFFER_SHOWN:
            quotes.append("… and %d more" % (len(orphans) - OFFER_SHOWN))
        label = router.session_label(s)
        text = cards._cut("📬 Sent while no session was open:\n%s\n\nSend %s to %s?" % (
            "\n".join(quotes), "it" if len(orphans) == 1 else "them", label), 4096)
        topic = router._int(s.get("topic_id"))
        if topic is not None and (st.topic_closed(topic) or st.topic_deleted(topic)):
            topic = None  # not reopened yet: General
        rows = [router.button("Send to this session (%s)" % label, ref, "s"),
                router.button("Discard", ref, "x")]
        router.send(api, chat, topic, text, {"inline_keyboard": rows})


LEFTOVER_TEXT = ("⚠️ Not delivered: the session ended before it read this. "
                 "It will be offered to the next session you start here.")


def _orphan_leftovers(st, api, chat_id, now):
    """Text that was "Sent" or "Held" for a session that then ended becomes orphan
    text; tell the user once per sweep that it never arrived."""
    try:
        n = st.orphan_leftovers(now)
    except Exception:
        return
    chat = router._int(chat_id)
    if n and chat is not None:
        router.send(api, chat, None, LEFTOVER_TEXT if n == 1 else
                    LEFTOVER_TEXT.replace("this", "%d messages" % n, 1).replace("It will", "They will"))


ENDED_TEXT = "⏹ Session ended."
TOPICS_PER_SWEEP = 5  # network calls per sweep stay few, even after many sessions ended
RETRY_AFTER = 60
CLOSE_GIVE_UP = 86400
CLOSE_DEFER = 600  # an ended topic waits at most this long for its outbox items
DELETE_GIVE_UP = 7 * 86400


def _num(x):
    return x if isinstance(x, (int, float)) and not isinstance(x, bool) else None


# Telegram's descriptions for a topic that is already closed, already open, or gone.
# Anything else (no rights, flood limits, server errors) is retried.
TOPIC_DONE = ("topic_not_modified", "topic_closed", "message thread not found",
              "topic_id_invalid", "topic_deleted")
DEAD_AGAIN_AFTER = 60  # a second "dead" verdict at least this much later ends the session


def _desc(e):
    return str(getattr(e, "description", "") or e).lower()


def _topic_error(e):
    """True for an error that means the topic is already closed, open or gone."""
    return any(d in _desc(e) for d in TOPIC_DONE)


def _end_dead_sessions(st, chat_id, now):
    """A crashed claude never sends SessionEnd: end its session here, once it has
    been seen dead twice, DEAD_AGAIN_AFTER apart (one wrong verdict costs nothing)."""
    for s in st.all_sessions():
        sid, pid, start = s.get("session_id"), s.get("claude_pid"), s.get("claude_start")
        if not isinstance(sid, str) or not isinstance(pid, int) or isinstance(pid, bool):
            continue
        seen = _num(s.get("dead_seen_at"))
        # No start time (unreadable at registration): only a pid that no longer
        # exists at all counts as dead; one that exists might be the same claude.
        alive = proc.is_alive(pid, start) if start is not None else proc.start_time(pid) is not None
        if alive:
            if s.get("dead_seen_at") is not None:
                st.update_session(sid, dead_seen_at=None)
            continue
        cur = st.get_session(sid)  # a resume may have just re-registered it
        if not isinstance(cur, dict) or (cur.get("claude_pid"), cur.get("claude_start")) != (pid, start):
            continue
        if seen is None or now < seen:
            st.update_session(sid, dead_seen_at=now)
        elif now - seen >= DEAD_AGAIN_AFTER:
            st.end_session(sid, chat_id, now)


def _in_use(st, topic, sid):
    """The topic, or the session that owned it, is live again (or we can't tell)."""
    return st.topic_in_use(topic) or (isinstance(sid, str) and st.has_session(sid))


def _close_ended_topics(st, api, chat_id, now):
    ready = []
    for rec in st.ended_topics():
        topic = rec["topic_id"]
        if _in_use(st, topic, rec.get("session_id")):  # resumed meanwhile (or can't tell)
            if now - (_num(rec.get("ended")) or now) >= CLOSE_GIVE_UP:
                st.drop_ended_topic(topic)  # (a registration also drops it: reclaim_topic)
            continue
        ended = _num(rec.get("ended"))
        if (ended is not None and now - ended < CLOSE_DEFER
                and outbox.has_for_session(st, rec.get("session_id"))):
            continue  # its last messages are still on their way: close after them
        rec["_chat"] = rec.get("chat_id") if router._int(rec.get("chat_id")) is not None             else chat_id
        if rec["_chat"] is not None and (_num(rec.get("retry_at")) or 0) <= now:
            ready.append(rec)
    for rec in ready[:TOPICS_PER_SWEEP]:
        topic, chat = rec["topic_id"], rec.pop("_chat")
        ended = _num(rec.get("ended")) or now
        try:
            if not rec.get("posted"):
                api.call("sendMessage", chat_id=chat, message_thread_id=topic, text=ENDED_TEXT)
                rec["posted"] = True
                st.put_ended_topic(rec)
            api.call("closeForumTopic", chat_id=chat, message_thread_id=topic)
        except TelegramError as e:
            if not _topic_error(e):
                if now - ended >= CLOSE_GIVE_UP:
                    st.drop_ended_topic(topic)
                else:
                    rec["retry_at"] = now + RETRY_AFTER
                    st.put_ended_topic(rec)
                continue
        except Exception:
            continue
        st.set_closed_topic(topic, session_id=rec.get("session_id"), chat_id=chat, closed_at=now,
                            claude_pid=rec.get("claude_pid"), claude_start=rec.get("claude_start"))
        st.drop_ended_topic(topic)


def _delete_closed_topics(st, api, project, now):
    after = getattr(project, "topic_delete_after_seconds", None)
    if router._int(after) is None or after < 0:
        return  # never delete
    ready = []
    for key, info in st.closed_topics().items():
        topic = router._int(info.get("topic_id")) or _intkey(key)
        closed_at = _num(info.get("closed_at"))
        chat = info.get("chat_id") if router._int(info.get("chat_id")) is not None             else getattr(project, "chat_id", None)
        if info.get("deleted") or info.get("kept") or topic is None or closed_at is None                 or chat is None or now - closed_at < after or (_num(info.get("retry_at")) or 0) > now:
            continue
        if _in_use(st, topic, info.get("session_id")):  # resumed, not yet reopened
            continue
        ready.append((topic, chat, closed_at, info))
    for topic, chat, closed_at, info in ready[:TOPICS_PER_SWEEP]:
        # deleting is permanent: look again right before it
        if _in_use(st, topic, info.get("session_id")):
            continue
        start = info.get("claude_start")
        if start is not None and proc.is_alive(info.get("claude_pid"), start):
            continue
        try:
            api.call("deleteForumTopic", chat_id=chat, message_thread_id=topic)
        except TelegramError as e:
            if not _topic_error(e):
                if now - closed_at - after >= DELETE_GIVE_UP:
                    st.set_closed_topic(topic, kept=True)  # give up: it stays closed
                else:
                    st.set_closed_topic(topic, retry_at=now + RETRY_AFTER)
                continue
        except Exception:
            continue
        st.set_closed_topic(topic, deleted=True, deleted_at=now)


def _intkey(k):
    try:
        return int(k)
    except (TypeError, ValueError):
        return None


def _config_stamp():
    try:
        st = config._file().stat()
        return (st.st_mtime_ns, st.st_size)
    except Exception:
        return None


class BotWorker(threading.Thread):
    """Leads one bot: acquire the lock (retrying every 3 s), then poll until
    `stop` is set or leadership is lost. A watchdog gives the lock up when no
    poll finished for `watchdog` seconds (sleep, hibernate, a hung socket)."""

    def __init__(self, project, cfg_loader, stop, api_factory=Api, watchdog=90, wait=None,
                 clock=time.monotonic):
        super().__init__(daemon=True, name="tg-bot")
        self.project, self.cfg_loader, self.stop = project, cfg_loader, stop
        self.api_factory, self.watchdog = api_factory, watchdog
        self._wait = wait or stop.wait
        self._clock = clock
        self.st = state.state_for(project)
        self.lk = PollLock(self.st.dir)
        self.watchdog_fired = threading.Event()
        self._done = threading.Event()
        self._quiet_until = 0.0
        self._sender = None
        self._project = project  # the current Project, for the sender

    def _start_sender(self):
        """A Sender runs while we hold the lock: start one when none is alive.
        A stopped one still finishing its item is left to end first (two
        senders must never work the outbox at once); the next tick retries."""
        if self._sender is not None and self._sender.is_alive():
            return
        self._sender = sender.Sender(self.st, lambda: self._project, self.api_factory,
                                     self.lk, threading.Event())
        self._sender.start()

    def _stop_sender(self):
        s = self._sender
        if s is not None:
            s.stop.set()

    def _release(self):
        self._stop_sender()
        self.lk.release()

    def run(self):
        dog = threading.Thread(target=self._watch, daemon=True, name="tg-watchdog")
        dog.start()
        try:
            self._loop()
        except BaseException:
            pass
        finally:
            self._done.set()
            self._release()

    def _watch(self):
        step = max(0.01, min(5.0, self.watchdog / 4.0))
        while not self._done.wait(step) and not self.stop.is_set():
            try:
                if not self.lk.held or time.time() < self._quiet_until:
                    continue
                info = read_json(self.lk.dir / "leader.json", {})
                last = info.get("last_poll") if isinstance(info, dict) else None
                if isinstance(last, (int, float)) and time.time() - last > self.watchdog:
                    self._release()
                    self.watchdog_fired.set()
            except Exception:
                pass

    def _pause(self, secs):
        """A deliberate back-off: the watchdog must not count it as a hang."""
        self.lk.heartbeat()
        self._quiet_until = time.time() + secs
        self._wait(secs)
        self._quiet_until = 0.0
        self.lk.heartbeat()

    def _reload(self):
        """(cfg, project) for a good load; None to keep what we have (a failed or
        partial read); _REMOVED after REMOVED_AFTER good loads without the project."""
        try:
            new = self.cfg_loader()
            projects = getattr(new, "projects", None)
            if router._int(getattr(new, "allowed_user_id", None)) is None \
                    or not isinstance(projects, dict):
                return None
            p = projects.get(self.project.root)
            if p is None:
                self._missing += 1
                return _REMOVED if self._missing >= REMOVED_AFTER else None
            self._missing = 0
            if not isinstance(getattr(p, "bot_token", None), str):
                return None
            return new, p
        except Exception:
            return None

    def _loop(self):
        cfg, project, api, loaded, stamp = None, self.project, None, 0.0, None
        self._missing = 0
        while not self.stop.is_set():
            # also reload at once when projects.json changed (tg add re-paired the
            # bot: a stale chat or user id would drop every update meanwhile)
            now_stamp = _config_stamp()
            if cfg is None or self._clock() - loaded >= RELOAD_EVERY or now_stamp != stamp:
                loaded, stamp = self._clock(), now_stamp
                got = self._reload()
                if got is _REMOVED:
                    return  # project removed from projects.json: stop leading this bot
                if got is not None:
                    if api is None or got[1].bot_token != project.bot_token:
                        api = self.api_factory(got[1].bot_token)
                    cfg, project = got
                    self._project = project
            if cfg is None or not config_ok(cfg, project):
                self._pause(1)  # no good config yet: don't poll, retry the load next tick
                continue
            if not self.lk.held and not self.lk.try_acquire():
                self._wait(ACQUIRE_EVERY)
                continue
            self._start_sender()
            t0 = self._clock()
            try:
                poll_once(project, cfg, api, self.lk, self.st)
            except TelegramError as e:
                if e.retry_after:
                    self._pause(e.retry_after)
                elif e.code in (401, 409):
                    self._pause(BACKOFF)
                else:
                    self._pause(1)
            except Exception:
                self._pause(1)
            else:
                if self._clock() - t0 < MIN_LOOP:
                    self._wait(MIN_LOOP)
            if self.lk.held and not self.lk.still_leader():
                self._release()  # lost leadership: go back to acquiring
        self._stop_sender()
