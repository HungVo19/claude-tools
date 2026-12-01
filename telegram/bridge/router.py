"""Routes one Telegram update into state files (spec §6.6).

Only the paired user in the project's chat is heard; anything else is ignored
silently. Pairing is the one exception (a code typed into a private chat while
`tg add` waits). Button taps live in callbacks.py.

Free text goes, by the first rule that matches:
  1. a reply: to a ForceReply prompt (the card's typed answer), to a card, or to
     a "finished" message (msgmap/);
  2. the session whose topic the text was sent in;
  3. the only live session;
  4. a "which session?" keyboard when several are live;
  5. orphan/ plus buttons when none is (decision 10), or when the text was sent
     in the topic of a session that has ended.
Text for a session with an open main-conversation card is held (decision 14).
Every output is named after the update id and created exclusively, so routing
one update twice stores it once.
"""
import os
import secrets
import time

from . import cards, proc, transcripts

HELD = "⏸ Held until you answer the open card"
HELP = ("This bot relays your Claude Code sessions for %s.\n\n"
        "• Send text to reach a session: in its topic, as a reply to its messages, or "
        "here when only one session is open.\n"
        "• Tap the buttons on a card to answer Claude.")


def _d(x):
    return x if isinstance(x, dict) else {}


def _int(x):
    return x if isinstance(x, int) and not isinstance(x, bool) else None


def call(api, method, **params):
    """Best effort: a failed Telegram call never stops routing."""
    try:
        return api.call(method, **params)
    except Exception:
        return None


def send(api, chat_id, thread, text, markup=None):
    return call(api, "sendMessage", chat_id=chat_id, text=text,
                message_thread_id=thread, reply_markup=markup)


def reply(api, m, text, markup=None):
    """Answer in the chat and topic the message came from."""
    return send(api, _d(m.get("chat")).get("id"), _int(m.get("message_thread_id")), text, markup)


def button(text, key, action):
    return [{"text": cards._label(text), "callback_data": cards.encode_cb(key, action)}]


def allowed(cfg, project, user_id, chat_id):
    want_user, want_chat = _int(cfg.allowed_user_id), _int(project.chat_id)
    return (want_user is not None and want_chat is not None
            and _int(user_id) == want_user and _int(chat_id) == want_chat)


def session_label(s):
    return s.get("title") or (os.path.basename(str(s.get("cwd") or "").rstrip("/\\"))
                              + " " + str(s.get("session_id", ""))[:6]).strip()


def _live(s):
    return isinstance(s, dict) and proc.is_alive(s.get("claude_pid"), s.get("claude_start"))


def deliver_text(st, sid, update_id, text):
    """('sent'|'held'|'dup'|'closed', label). 'dup' means this update was stored before."""
    s = st.get_session(sid)
    if not _live(s):
        return "closed", None
    label = session_label(s)
    if st.open_cards(sid, main_only=True):
        return ("held" if st.hold(sid, update_id, text) else "dup"), label
    return ("sent" if st.deliver(sid, update_id, text) else "dup"), label


def outcome_text(res, label):
    return HELD if res == "held" else "📨 Sent to %s" % label


def route(st, project, cfg, update, api):
    if not isinstance(update, dict) or _int(update.get("update_id")) is None:
        return
    uid = update["update_id"]
    m = update.get("message")
    if isinstance(m, dict):
        if _pairing(st, cfg, m, api):
            return
        if allowed(cfg, project, _d(m.get("from")).get("id"), _d(m.get("chat")).get("id")):
            _message(st, project, cfg, uid, m, api)
        return
    cq = update.get("callback_query")
    if isinstance(cq, dict):
        chat = _d(_d(cq.get("message")).get("chat")).get("id")
        if allowed(cfg, project, _d(cq.get("from")).get("id"), chat):
            from . import callbacks
            callbacks.handle(st, project, uid, cq, api)


def _pairing(st, cfg, m, api):
    """`tg add` is waiting for a code while this process leads: hand it the sender."""
    p = st.pairing()
    if not isinstance(p, dict) or p.get("result") is not None:
        return False
    code, expires = p.get("code"), p.get("expires")
    if not (isinstance(code, str) and code and isinstance(expires, (int, float))
            and expires > time.time()):
        return False
    text, chat = m.get("text"), _d(m.get("chat"))
    user, chat_id = _int(_d(m.get("from")).get("id")), _int(chat.get("id"))
    if not isinstance(text, str) or text.strip() != code or chat.get("type") != "private" \
            or user is None or chat_id is None:
        return False
    for want in (p.get("allowed_user_id"), cfg.allowed_user_id):
        if want is not None and want != user:
            return False
    p["result"] = {"user_id": user, "chat_id": chat_id}
    st.set_pairing(p)
    send(api, chat_id, None, "✅ Paired")
    return True


def _command(st, project, cfg, m, api):
    from . import commands
    commands.handle(st, project, cfg, m, api)


def _message(st, project, cfg, uid, m, api):
    text = m.get("text")
    if not isinstance(text, str) or not text.strip():
        return
    if _prompt_answer(st, text, m, api):  # before commands: "/tmp is wrong" can be a note
        return
    if text.startswith("/"):
        _command(st, project, cfg, m, api)
        return
    sid = _reply_target(st, m)
    if sid is not None and not st.has_session(sid):
        # its session is gone; after a /clear the topic's live session took over
        alt = _topic_target(st, m)
        if alt is None:
            orphan(st, project, uid, text, m, api, ended=sid)
            return
        sid = alt
    if sid is None:
        sid = _topic_target(st, m)
    thread = _int(m.get("message_thread_id"))
    if sid is None and st.topic_ended(thread):  # its session ended: never another session's
        orphan(st, project, uid, text, m, api, ended=_ended_sid(st, thread))
        return
    if sid is None:
        live = st.live_sessions()
        if len(live) > 1:
            _ask_which(st, uid, text, m, live, api)
            return
        sid = live[0]["session_id"] if live else None
    if sid is None:
        orphan(st, project, uid, text, m, api)
        return
    to_session(st, project, sid, uid, text, m, api)


def _prompt_answer(st, text, m, api):
    """True when the text replies to one of our ForceReply prompts (and was applied)."""
    to = _int(_d(m.get("reply_to_message")).get("message_id"))
    rec = st.get_record("replies", to) if to is not None else None
    if rec is None:
        return False
    from . import callbacks
    callbacks.apply_reply(st, rec, text, m, api)
    st.del_record("replies", to)
    return True


def _reply_target(st, m):
    """The session a reply is aimed at (via a card or a finished message), or None."""
    to = _int(_d(m.get("reply_to_message")).get("message_id"))
    if to is None:
        return None
    card = st.card_by_message(_d(m.get("chat")).get("id"), to)
    if card is not None and isinstance(card.get("session_id"), str):
        return card["session_id"]
    mm = st.get_record("msgmap", to)
    if mm is not None and isinstance(mm.get("session_id"), str):
        return mm["session_id"]
    return None


def _topic_target(st, m):
    thread = _int(m.get("message_thread_id"))
    if thread is None:
        return None
    matches = [s for s in st.all_sessions() if s.get("topic_id") == thread
               and isinstance(s.get("session_id"), str)]
    live = [s for s in matches if _live(s)]
    best = live or matches  # a dead session's topic still names it: that text is an orphan
    return best[0]["session_id"] if best else None


def to_session(st, project, sid, uid, text, m, api):
    res, label = deliver_text(st, sid, uid, text)
    if res == "closed":
        orphan(st, project, uid, text, m, api, ended=sid)
    elif res != "dup":
        reply(api, m, outcome_text(res, label))


def _pick_rows(ref, live):
    return [button("%s / %s" % (s.get("account") or "?", session_label(s)), ref, "w%d" % i)
            for i, s in enumerate(live)]


def _ask_which(st, uid, text, m, live, api):
    ref = secrets.token_hex(6)
    st.put_record("refs", ref, {"type": "pick", "update_id": uid, "text": text,
                                "sids": [s["session_id"] for s in live]})
    reply(api, m, "Which session?", {"inline_keyboard": _pick_rows(ref, live)})


def _ended_sid(st, thread):
    """The session an ended topic belonged to, or None."""
    for rec in st.ended_topics():
        if rec.get("topic_id") == thread and isinstance(rec.get("session_id"), str):
            return rec["session_id"]
    sid = st.closed_topics().get(str(thread), {}).get("session_id")
    return sid if isinstance(sid, str) else None


def _ended_label(st, sid):
    s = st.get_session(sid)
    if isinstance(s, dict):
        return session_label(s)
    for rec in st.ended_topics():
        if rec.get("session_id") == sid and isinstance(rec.get("label"), str) and rec["label"]:
            return rec["label"]
    return "this session"


def orphan(st, project, uid, text, m, api, ended=None):
    """Decision 10: never delivered on its own. Offer to resume the session it was
    meant for (`ended`, when known), the open sessions, a new one, or discard."""
    if not st.add_orphan(uid, {"text": text, "date": m.get("date")}):
        return  # this update was already turned into an orphan
    live = st.live_sessions()
    ref = secrets.token_hex(6)
    rec = {"type": "orphan", "update_id": uid, "text": text,
           "sids": [s["session_id"] for s in live]}
    rows = []
    if transcripts.valid_session_id(ended) and ended not in rec["sids"]:
        rec["resume_sid"] = ended
        rows.append(button("↩ Resume " + _ended_label(st, ended), ref, "r"))
    st.put_record("refs", ref, rec)
    rows += _pick_rows(ref, live)
    rows.append(button("Start a new session", ref, "n"))
    rows.append(button("Discard", ref, "x"))
    head = ("That session has closed. Send it to another?" if live
            else "No open session for %s." % project.name)
    reply(api, m, head, {"inline_keyboard": rows})
