"""The leader's sender: drains the project outbox into Telegram (outbox spec,
"The sender", "Retry and drop rules", "Items for a session that ended or was
cleared"). `run_once` is one pass; `Sender` is the thread the leader's
BotWorker runs around it while it holds the bot's PollLock.

Items of one session go out in name order: an item that waits or is retried
holds back that session's later items for the rest of the pass, and only those.
"""
import threading
import time

from . import blog, outbox, topics
from .telegram_api import TelegramError
from .waiter import _outcome_text

UNREADABLE_AFTER = 86400.0  # an unreadable item file is removed after this
MIGRATION_HOPS = 5          # /clear chains followed by resolve_session
SEND_TICK = 0.5            # idle wait between passes (no busy loop)
ERROR_MAX = 300             # characters of an error description kept in the log
_THREAD_ERRORS = topics._TOPIC_GONE + ("topic_closed",)
# (state dir, item name) finished (sent or dropped) whose delete failed: never
# processed again, the delete is retried each pass (Windows sharing errors)
_undeleted = set()


class _Drop(Exception):
    """Finish the item without sending: `reason` goes into the log."""

    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


def resolve_session(st, sid):
    """The live session file for `sid`, or for the id `/clear` migrated it to."""
    seen = set()
    for _ in range(MIGRATION_HOPS + 1):
        if not sid or sid in seen:
            return None
        seen.add(sid)
        s = st.get_session(sid)
        if isinstance(s, dict) and s.get("session_id") == sid:
            return s
        sid = st.migrated_to(sid)
    return None


def _num(x):
    return x if isinstance(x, (int, float)) and not isinstance(x, bool) else None


def _mid(res):
    mid = res.get("message_id") if isinstance(res, dict) else None
    return mid if isinstance(mid, int) and not isinstance(mid, bool) else None


def _desc(e):
    return str(getattr(e, "description", "") or e)


def _send_gone(st, project, api, item, text, markup):
    """The session is gone: never create or reopen a topic. Its snapshot topic
    while our state has it open, else General; a thread error falls back once."""
    topic = _num(item.get("topic_id"))
    if topic is not None and (st.topic_closed(topic) or st.topic_deleted(topic)):
        topic = None
    try:
        return api.call("sendMessage", chat_id=project.chat_id, text=text,
                        message_thread_id=topic, reply_markup=markup)
    except TelegramError as e:
        desc = _desc(e).lower()
        if topic is None or getattr(e, "code", None) != 400 \
                or not any(d in desc for d in _THREAD_ERRORS):
            raise
    return api.call("sendMessage", chat_id=project.chat_id, text=text,
                    message_thread_id=None, reply_markup=markup)


def _send(st, project, api, live, item, text):
    markup = item.get("markup")
    if live is not None:
        return topics.send_message(st, project, live, api, text, markup)
    return _send_gone(st, project, api, item, text, markup)


def _quietly(fn):
    """Bookkeeping after a successful send: never turns it into a retry."""
    try:
        fn()
    except Exception as e:
        blog.log("sender: after-send step failed: %s" % type(e).__name__)


def _process(st, project, api, item, now):
    """Do one item's work. Returns normally on success, raises _Drop to finish it
    unsent, raises TelegramError (or anything else) to fail the attempt."""
    kind, sid = item["kind"], item["session_id"]
    if kind == "card_edit":
        card = st.get_card(str(item.get("card_id") or ""))
        if not isinstance(card, dict) or _num(card.get("message_id")) is None:
            raise _Drop("never_sent")
        outcome = str(item.get("outcome") or "closed")
        try:
            api.call("editMessageText", chat_id=card.get("chat_id") or project.chat_id,
                     message_id=card["message_id"],
                     text=_outcome_text(str(card.get("text") or ""), outcome))
        except TelegramError as e:
            if getattr(e, "code", None) != 400 or "not modified" not in _desc(e).lower():
                raise
        return
    live = resolve_session(st, sid)
    if kind == "topic":
        if live is None:
            raise _Drop("gone")
        _, ok = topics.topic(st, project, live, api)
        if not ok:
            raise TelegramError("topic setup failed")
        _quietly(lambda: topics.rename(st, project, live, api, now))
        return
    if kind == "card":
        cid = str(item.get("card_id") or "")
        if not cid or st.is_closed(cid):
            raise _Drop("closed")
    text = str(item.get("text") or "")
    if kind == "finished":
        try:
            created = float(item.get("created"))
        except (TypeError, ValueError):
            created = now
        text = outbox.delayed_text(text, created, now)
    res = _send(st, project, api, live, item, text)
    mid = _mid(res)
    if kind == "finished":
        if mid is not None:
            owner = live.get("session_id") if live is not None else sid
            _quietly(lambda: st.put_record("msgmap", mid, {"session_id": owner}))
        if live is not None:
            _quietly(lambda: topics.rename(st, project, live, api, now))
    elif kind == "card" and mid is not None:
        _quietly(lambda: _card_sent(st, project, api, cid, mid, text))


def _card_sent(st, project, api, cid, mid, text):
    st.update_card(cid, message_id=mid, chat_id=project.chat_id, text=text)
    if st.is_closed(cid):  # answered while it was on its way: show that at once
        card = st.get_card(cid) or {}
        api.call("editMessageText", chat_id=project.chat_id, message_id=mid,
                 text=_outcome_text(text, str(card.get("outcome") or "closed")))


def _log(st, name, item, outcome, ms, attempt, error=None):
    sid = str((item or {}).get("session_id") or "?")[:8]
    kind = str((item or {}).get("kind") or "?")
    line = "send %s %s %s %s %s %dms attempt=%d" % (
        st.dir.name, name, kind, sid, outcome, ms, attempt)
    if error:
        line += " " + " ".join(str(error).split())[:ERROR_MAX]
    blog.log(line)


def _save(st, name, item):
    try:
        outbox.save(st, name, item)
    except Exception as e:
        blog.log("sender: saving %s failed: %s" % (name, type(e).__name__))


def _retryable(code):
    """Transport-like failures worth a retry: no code (network), a non-error code
    (an unparsable 200), 401 (a token fixed by re-pairing) or 5xx. The 24 h
    expiry still drops the item in the end; other 4xx drop at once."""
    if not isinstance(code, int) or isinstance(code, bool):
        return True
    return code < 400 or code == 401 or code >= 500


def _finish(st, name):
    """Delete a finished item. False (remembered in `_undeleted`, logged once)
    when the delete failed, so the item is never sent again."""
    if outbox.remove(st, name):
        return True
    key = (str(st.dir), name)
    if key not in _undeleted:
        _undeleted.add(key)
        blog.log("sender: could not delete %s; it will not be sent again" % name)
    return False


def run_once(st, project, api, now, still_leader=lambda: True):
    """One pass over the outbox. Returns the number of items finished (sent or
    dropped) and deleted. Stops as soon as `still_leader()` is false."""
    if getattr(project, "chat_id", None) is None:
        return 0
    done = 0
    held = set()  # sessions with an item waiting or retried in this pass
    items = outbox.pending(st)
    here = str(st.dir)
    names = {n for n, _ in items}
    for key in [k for k in list(_undeleted) if k[0] == here and k[1] not in names]:
        _undeleted.discard(key)  # gone meanwhile
    for name, item in items:
        if not still_leader():
            break
        if (here, name) in _undeleted:
            if outbox.remove(st, name):
                _undeleted.discard((here, name))
            continue
        if item is None:
            try:
                age = time.time() - (st.dir / "outbox" / name).stat().st_mtime
            except OSError:
                continue
            if age > UNREADABLE_AFTER:
                done += _finish(st, name)
                _log(st, name, None, "dropped:unreadable", 0, 0)
            continue
        sid = item.get("session_id")
        if sid in held:
            continue
        attempts = item.get("attempts")
        attempts = attempts if isinstance(attempts, int) and not isinstance(attempts, bool) \
            and attempts >= 0 else 0
        v = outbox.verdict(item, now)
        if v == "wait":
            held.add(sid)
            continue
        if v.startswith("drop:"):
            reason = v[5:]
            done += _finish(st, name)
            _log(st, name, item, "expired" if reason == "expired" else "dropped:" + reason,
                 0, attempts)
            continue
        attempt = attempts + 1
        t0 = time.monotonic()
        error, outcome = None, "ok"
        try:
            _process(st, project, api, item, now)
        except _Drop as d:
            outcome = "dropped:" + d.reason
        except TelegramError as e:
            error = _desc(e)
            code = getattr(e, "code", None)
            wait = _num(getattr(e, "retry_after", None))
            if wait is not None:
                item["next_try"] = now + max(wait, 0)
                outcome = "retry"
            elif _retryable(code):
                item["attempts"] = attempt
                item["next_try"] = now + outbox.backoff(attempt - 1)
                outcome = "retry"
            else:
                outcome = "dropped:error"
        except Exception as e:  # a bug or a state write: retry rather than lose it
            error = type(e).__name__
            item["attempts"] = attempt
            item["next_try"] = now + outbox.backoff(attempt - 1)
            outcome = "retry"
        ms = int((time.monotonic() - t0) * 1000)
        if outcome == "retry":
            held.add(sid)
            _save(st, name, item)
        else:
            done += _finish(st, name)
        _log(st, name, item, outcome, ms, attempt, error)
    return done


class Sender(threading.Thread):
    """Runs `run_once` while `lk` is held and still leads and `stop` is unset;
    waits SEND_TICK after a pass that finished nothing. `project_fn()` returns
    the worker's current Project (a re-paired bot is picked up); the Api is our
    own, rebuilt when the token changes. Never raises."""

    def __init__(self, st, project_fn, api_factory, lk, stop, clock=time.time, wait=None):
        super().__init__(daemon=True, name="tg-sender")
        self.st, self.project_fn, self.api_factory = st, project_fn, api_factory
        self.lk, self.stop, self._clock = lk, stop, clock
        self._wait = wait or stop.wait
        self._api, self._token = None, None

    def _leading(self):
        return self.lk.held and self.lk.still_leader() and not self.stop.is_set()

    def _api_for(self, project):
        token = getattr(project, "bot_token", None)
        if not isinstance(token, str) or not token:
            return None
        if self._api is None or token != self._token:
            self._api, self._token = self.api_factory(token), token
        return self._api

    def run(self):
        try:
            while self._leading():
                done = 0
                try:
                    project = self.project_fn()
                    api = self._api_for(project)
                    if api is not None:
                        done = run_once(self.st, project, api, self._clock(),
                                        still_leader=self._leading)
                except Exception:
                    blog.log_exc("sender")
                if not done:
                    self._wait(SEND_TICK)
        except Exception:
            blog.log_exc("sender")
