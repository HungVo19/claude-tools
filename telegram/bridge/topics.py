"""Topic handling for the bridge: create, reopen, rename and send into a session's topic.
Moved verbatim out of hook.py so the sender can use it without importing the hook."""
import os
import time

from . import cards, fsutil, transcripts
from .telegram_api import TelegramError

RENAME_EVERY = 180  # at most one topic rename per this many seconds
TOPIC_NAME_MAX = 128  # Telegram's limit, in UTF-16 units


def _label(session):
    return session.get("title") or (
        os.path.basename(str(session.get("cwd") or "").rstrip("/\\"))
        + " " + str(session.get("session_id", ""))[:6])


def _topics_file(st):
    return st.dir / "topics.json"


TOPICS_TTL = 86400
_TOPIC_WORDS = ("not a forum", "topics", "forum", "topic_")


def _topics_unsupported(st, project):
    c = fsutil.read_json(_topics_file(st), {})
    if not isinstance(c, dict) or not c.get("topics_unsupported"):
        return False
    at = c.get("at")
    return (c.get("chat_id") == project.chat_id and isinstance(at, (int, float))
            and 0 <= time.time() - at < TOPICS_TTL)


def _num(x):
    return x if isinstance(x, (int, float)) and not isinstance(x, bool) else None


def topic_name(st, session):
    """`<title>` or, once the project has seen several accounts, `<title> · <account>`.
    The title: the conversation's custom title, its AI title, or a placeholder."""
    title = transcripts.session_title(session.get("transcript_path")) or ""
    title = " ".join(cards.redact(cards.bound(title)).split())
    if not title:
        title = "%s · %s" % (os.path.basename(str(session.get("cwd") or "").rstrip("/\\")),
                             str(session.get("session_id", ""))[:6])
    acct = session.get("account")
    suffix = " · " + cards._clean(acct) if isinstance(acct, str) and acct \
        and len(st.accounts()) > 1 else ""
    room = TOPIC_NAME_MAX - cards._u16(suffix)
    if room < 2:  # an absurdly long account: keep what fits
        return cards._cut(title + suffix, TOPIC_NAME_MAX)
    if cards._u16(title) > room:
        title = cards._cut(title, room - 1) + "…"
    return title + suffix


def _save(st, session, **fields):
    session.update(fields)
    st.update_session(session.get("session_id"), **fields)


_TOPIC_GONE = ("message thread not found", "topic_id_invalid", "topic_deleted")


REOPEN_TRIES = 3  # failed reopens in a row before messages go to General meanwhile
_NO_RIGHTS = ("not enough rights", "chat_admin_required")
GENERAL = "general"


def _no_rights(e):
    code = getattr(e, "code", None)
    desc = str(getattr(e, "description", "") or "").lower()
    return code == 403 or (code == 400 and any(d in desc for d in _NO_RIGHTS))


def _reopen(st, project, session, api):
    """A live session's closed topic: reopen it. True when open again; False
    while it is still closed (the next event tries again, and this event's
    message is dropped); GENERAL when it stays closed but this event's message
    should go to General instead: the bot lacks the rights, or this is the
    REOPEN_TRIES-th failure in a row. The topic and its closed entry are kept."""
    topic = session["topic_id"]
    try:
        api.call("reopenForumTopic", chat_id=project.chat_id, message_thread_id=topic)
    except TelegramError as e:
        desc = str(getattr(e, "description", "") or "").lower()
        if any(d in desc for d in _TOPIC_GONE):
            topic = None  # the topic is gone: a new one is made
        elif "topic_not_modified" not in desc:  # not "already open": retry later
            return _reopen_failed(st, session, _no_rights(e))
    except Exception:
        return _reopen_failed(st, session, False)
    st.discard_closed_topic(session["topic_id"])  # open again: never deleted while in use
    _save(st, session, topic_id=topic, reopen=False, reopen_failures=0)
    return True


def _reopen_failed(st, session, no_rights):
    n = session.get("reopen_failures")
    n = (n if isinstance(n, int) and not isinstance(n, bool) and n > 0 else 0) + 1
    _save(st, session, reopen_failures=n)
    return GENERAL if no_rights or n >= REOPEN_TRIES else False


def _topic(st, project, session, api):
    """Returns (topic_id or None, ok). ok is False after a transport failure."""
    topic = session.get("topic_id")
    if topic is not None and st.topic_deleted(topic):
        _save(st, session, topic_id=None, reopen=False)
    elif topic is not None and (session.get("reopen") or st.topic_closed(topic)):
        done = _reopen(st, project, session, api)
        if done == GENERAL:
            return None, True  # sent without a topic; the reopen is tried again next time
        if not done:
            return None, False
        if session.get("topic_id") is not None:
            _rename(st, project, session, api, time.time())
    if session.get("topic_id") is not None:
        return session["topic_id"], True
    if _topics_unsupported(st, project):
        return None, True
    # Another hook of this session (a subagent's card, the Stop thread) may be
    # creating its topic right now: one creator at a time, and re-check after.
    sid = session.get("session_id")
    marker = st.dir / "locks" / ("topic-%s.creating" % sid)
    if not _claim_marker(marker, TOPIC_CREATE_STALE):
        return None, True  # this message goes to General; the next one finds the topic
    try:
        fresh = st.get_session(sid)
        if isinstance(fresh, dict) and fresh.get("topic_id") is not None:
            session["topic_id"] = fresh["topic_id"]
            return fresh["topic_id"], True
        return _create_topic(st, project, session, api)
    finally:
        try:
            marker.unlink()
        except OSError:
            pass


TOPIC_CREATE_STALE = 20  # a creator that died mid-way frees the marker after this


def _claim_marker(path, stale):
    for _ in (0, 1):
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            os.close(os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY))
            return True
        except FileExistsError:
            try:
                if time.time() - path.stat().st_mtime > stale:
                    path.unlink()
                    continue
            except OSError:
                continue
            return False
        except PermissionError:
            return False  # Windows: the other creator's marker is being deleted
        except OSError:
            return True  # can't tell: behave as before
    return False


CREATE_MIN_BUDGET = 1.0  # seconds left that a topic creation needs to see its answer


def _create_topic(st, project, session, api):
    # Telegram can't list a chat's topics: one created but whose answer we never
    # read (the budget ran out, the process exited) is never recorded or closed.
    # So only start a creation that has time to finish; else General this once.
    deadline = getattr(api, "deadline", None)
    if isinstance(deadline, (int, float)) and deadline - time.time() < CREATE_MIN_BUDGET:
        return None, True
    name = topic_name(st, session)
    try:
        topic = api.call("createForumTopic", chat_id=project.chat_id, name=name)["message_thread_id"]
    except TelegramError as e:
        code = getattr(e, "code", None)
        if code is None:
            return None, False
        desc = str(getattr(e, "description", "") or "").lower()
        if any(w in desc for w in _TOPIC_WORDS):  # topics-specific refusal: stop trying for a while
            try:
                fsutil.atomic_write_json(_topics_file(st), {
                    "topics_unsupported": True, "chat_id": project.chat_id, "at": time.time()})
            except Exception:
                pass
        return None, True
    except (KeyError, TypeError):
        return None, True
    _save(st, session, topic_id=topic, topic_name=name)
    return topic, True


def _rename(st, project, session, api, now):
    """Silent: give the topic the conversation's current name, at most once per
    RENAME_EVERY seconds. A failed rename is tried again after the gap."""
    topic = session.get("topic_id")
    last = _num(session.get("topic_renamed_at"))
    if topic is None or (last is not None and 0 <= now - last < RENAME_EVERY) \
            or st.topic_deleted(topic):
        return  # (the throttle first: no transcript read inside the gap)
    name = topic_name(st, session)
    if name == session.get("topic_name"):
        return
    _save(st, session, topic_renamed_at=float(now))
    try:
        api.call("editForumTopic", chat_id=project.chat_id, message_thread_id=topic, name=name)
    except TelegramError as e:
        if "not_modified" not in str(getattr(e, "description", "") or "").lower():
            return
    except Exception:
        return
    _save(st, session, topic_name=name)


def ensure_topic(st, project, session, api):
    return _topic(st, project, session, api)[0]


def send_message(st, project, session, api, text, markup=None):
    """sendMessage in the session's topic; raises on failure. A topic the user
    deleted or closed in the Telegram app (our state still thinks it's open) is
    replaced or reopened, and the message sent again, once."""
    for attempt in (0, 1):
        topic, ok = _topic(st, project, session, api)
        if not ok:
            raise TelegramError("topic setup failed")
        try:
            return api.call("sendMessage", chat_id=project.chat_id, text=text,
                            message_thread_id=topic, reply_markup=markup)
        except TelegramError as e:
            desc = str(getattr(e, "description", "") or "").lower()
            if attempt or topic is None or getattr(e, "code", None) != 400:
                raise
            if any(d in desc for d in _TOPIC_GONE):
                _save(st, session, topic_id=None, reopen=False)  # a new topic next
            elif "topic_closed" in desc:
                _save(st, session, reopen=True)  # reopened next
            else:
                raise


# public names (the private ones stay as defined: `topic` is also a local name above)
label = _label
save = _save
topic = _topic
rename = _rename
