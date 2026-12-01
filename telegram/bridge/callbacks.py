"""Button taps (callback queries) and typed answers to ForceReply prompts.

A tap only ever writes a claim (exclusive create: the first answer wins) or a
small record; the waiting hook turns the claim into a decision and edits the
card. So the phone is told "Received", never "Allowed".
"""
import re

from . import cards, router

CLOSED = "Already answered or closed"
NOT_AVAILABLE = "Not available"
CHUNK = 3500
MAX_CHUNKS = 3

_SUGG = re.compile(r"s(0|[1-9][0-9]{0,3})")
_OPTION = re.compile(r"q(0|[1-9][0-9]{0,3})\.(0|[1-9][0-9]{0,3})")
_TYPED = re.compile(r"t(0|[1-9][0-9]{0,3})")
_PICK = re.compile(r"w(0|[1-9][0-9]{0,3})")
_NEW = re.compile(r"n(0|[1-9][0-9]{0,3})")
_FIN_OPTION = re.compile(r"o([1-9][0-9]?)")
_PROMPTS = {"n": ("n", "Reply with your note:"), "pr": ("pr", "Reply with your feedback:")}


class _Answer:
    """answerCallbackQuery exactly once (Telegram accepts one), best effort."""

    def __init__(self, api, cq_id):
        self.api, self.id, self.done = api, cq_id, False

    def __call__(self, text=None):
        if self.done or not isinstance(self.id, str):
            return
        self.done = True
        router.call(self.api, "answerCallbackQuery", callback_query_id=self.id,
                    text=cards._cut(text, 190) if text else None)


def handle(st, project, uid, cq, api):
    answer = _Answer(api, cq.get("id"))
    try:
        _dispatch(st, project, uid, cq, answer, api)
    finally:
        answer()


def _dispatch(st, project, tap_uid, cq, answer, api):
    parsed = cards.decode_cb(cq.get("data"))
    if parsed is None:
        answer(NOT_AVAILABLE)
        return
    key, action = parsed
    m = router._d(cq.get("message"))
    card = st.get_card(key)
    if isinstance(card, dict):
        _card(st, key, card, action, m, answer, api)
        return
    ref = st.get_record("refs", key)
    if ref is not None:
        _ref(st, project, key, ref, action, m, answer, api, tap_uid)
    elif action in ("x", "m") or _PICK.fullmatch(action) or _NEW.fullmatch(action) \
            or _FIN_OPTION.fullmatch(action):
        answer("Expired")
    else:
        answer(CLOSED)


# cards

def _valid(card):
    return dict(cards.valid_questions(card.get("tool_input")))


def _option_label(card, qi, oi):
    q = _valid(card).get(qi)
    opts = q.get("options") if q else None
    if not isinstance(opts, list) or oi >= len(opts) or not isinstance(opts[oi], dict):
        return None
    label = str(opts[oi].get("label") or "").strip()
    return label or None


def _fits(card, action):
    kind = card.get("kind")
    if action == "m":
        return True
    if kind == "permission":
        if action in ("a", "d", "n"):
            return True
        m = _SUGG.fullmatch(action)
        sugg = card.get("suggestions")
        return bool(m) and isinstance(sugg, list) and int(m.group(1)) < len(sugg) \
            and isinstance(sugg[int(m.group(1))], dict)
    if kind == "plan":
        return action in ("pa", "pm", "pr")
    if kind == "question":
        m = _OPTION.fullmatch(action)
        if m:
            return _option_label(card, int(m.group(1)), int(m.group(2))) is not None
        m = _TYPED.fullmatch(action)
        return bool(m) and int(m.group(1)) in _valid(card)
    return False


def _card(st, key, card, action, m, answer, api):
    if st.is_closed(key) or card.get("status") == "closed":
        answer(CLOSED)
        return
    if not _fits(card, action):
        answer(NOT_AVAILABLE)
        return
    if action == "m":
        answer()
        _show_more(card, m, api)
        return
    if st.read_claim(key) is not None:
        answer("Already answered")
        return
    if action in _PROMPTS or _TYPED.fullmatch(action):
        answer()
        _prompt(st, key, card, action, m, api)
        return
    opt = _OPTION.fullmatch(action)
    if opt:
        qi = int(opt.group(1))
        answer(merge_answer(st, key, card, qi, _option_label(card, qi, int(opt.group(2)))))
        return
    ok = st.write_claim(key, {"action": action, "text": None})
    answer("Received" if ok else "Already answered")


def merge_answer(st, key, card, qi, value):
    """Collects one answer per valid question (keyed by its original index) and
    claims once all are in. Returns the text to show the user."""
    want = {str(i) for i in _valid(card)}
    got = st.get_record("partial", key) or {}
    got = {k: v for k, v in got.items() if k in want and isinstance(v, str)}
    got[str(qi)] = value
    missing = len(want - set(got))
    if missing:
        st.put_record("partial", key, got)
        return "Got it — %d more to answer" % missing
    ok = st.write_claim(key, {"action": "answers", "answers": got})
    st.del_record("partial", key)
    return "Received" if ok else "Already answered"


def _prompt(st, key, card, action, m, api):
    if action in _PROMPTS:
        kind, text, qi = _PROMPTS[action][0], _PROMPTS[action][1], None
    else:
        qi = int(action[1:])
        question = cards.truncate(cards.redact(_valid(card)[qi]["question"]), 3000)[0]
        kind, text = "answer", "Reply with your answer to: " + question
    res = router.send(api, router._d(m.get("chat")).get("id"),
                      router._int(m.get("message_thread_id")), text, {"force_reply": True})
    mid = router._int(res.get("message_id")) if isinstance(res, dict) else None
    if mid is not None:
        st.put_record("replies", mid, {"card_id": key, "action": kind, "qi": qi})


def apply_reply(st, rec, text, m, api):
    """A typed reply to one of our ForceReply prompts."""
    key, kind = rec.get("card_id"), rec.get("action")
    card = st.get_card(key) if isinstance(key, str) else None
    if not isinstance(card, dict) or st.is_closed(key) or card.get("status") == "closed":
        router.reply(api, m, CLOSED)
        return
    if st.read_claim(key) is not None:
        router.reply(api, m, "Already answered")
        return
    if kind in ("n", "pr"):
        ok = st.write_claim(key, {"action": kind, "text": text})
        router.reply(api, m, "Received" if ok else "Already answered")
    elif kind == "answer" and router._int(rec.get("qi")) in _valid(card):
        router.reply(api, m, merge_answer(st, key, card, rec["qi"], text))


def _full_text(card):
    ti, kind = card.get("tool_input"), card.get("kind")
    if kind == "plan":
        return str(router._d(ti).get("plan") or "")
    if kind == "question":
        lines = []
        for _, q in cards.valid_questions(ti):
            lines.append(q["question"])
            for o in q.get("options") if isinstance(q.get("options"), list) else []:
                if isinstance(o, dict):
                    lines.append("• %s%s" % (o.get("label") or "",
                                             " — %s" % o["description"] if o.get("description") else ""))
            lines.append("")
        return "\n".join(lines)
    tool = str(card.get("tool_name") or "?")
    return "%s\n\n%s" % (tool, cards._summary(tool, ti))


def _show_more(card, m, api):
    _send_chunks(cards.redact(cards._clean(_full_text(card))[:cards.REDACT_INPUT_MAX]), m, api)


def _send_chunks(rest, m, api):
    """Sends already redacted text as up to MAX_CHUNKS messages in m's chat and topic."""
    chat, thread = router._d(m.get("chat")).get("id"), router._int(m.get("message_thread_id"))
    for i in range(MAX_CHUNKS):
        if not rest:
            break
        piece = cards._cut(rest, CHUNK)
        rest = rest[len(piece):]
        if rest and i == MAX_CHUNKS - 1:
            piece = cards._cut(piece, CHUNK - 1) + "…"
        router.send(api, chat, thread, piece)


# refs: "which session?", orphan and /new account keyboards

def _ref(st, project, key, ref, action, m, answer, api, tap_uid=None):
    kind, uid, text = ref.get("type"), router._int(ref.get("update_id")), ref.get("text")
    chat, mid = router._d(m.get("chat")).get("id"), m.get("message_id")
    if kind in ("finished", "more"):  # a "Finished" message ("more": before option buttons)
        if action == "m" and isinstance(text, str) and text:  # its middle, stored redacted
            answer()
            _send_chunks(text, m, api)
        elif _FIN_OPTION.fullmatch(action) and kind == "finished":
            _finished_option(st, project, key, ref, action[1:], router._int(tap_uid), m, answer, api)
        else:
            answer(NOT_AVAILABLE)
        return
    if kind in ("continue", "resume"):
        from . import commands
        res = commands.conversation_tap(st, project, key, ref, action)
        if res is None:
            answer(NOT_AVAILABLE)
            return
        toast, text, markup = res
        answer(toast)
        router.call(api, "editMessageText", chat_id=chat, message_id=mid, text=text,
                    reply_markup=markup)
        return
    if kind == "new":
        from . import commands
        done = commands.pick(st, project, key, ref, action)
        if done is None:
            answer(NOT_AVAILABLE)
            return
        answer(done)
        router.call(api, "editMessageText", chat_id=chat, message_id=mid, text=done)
        return
    if kind == "offer":
        _offer(st, key, ref, action, m, answer, api)
        return
    if kind == "orphan" and action != "x" and uid is not None and st.get_orphan(uid) is None:
        st.del_record("refs", key)  # sent or discarded from another message already
        answer(CLOSED)
        return
    if action == "x" and kind == "orphan":
        if uid is not None:
            st.remove_orphan(uid)
        st.del_record("refs", key)
        answer("Discarded")
        router.call(api, "editMessageText", chat_id=chat, message_id=mid,
                    text=str(m.get("text") or "") + "\n\n→ Discarded")
        return
    if action == "r" and kind == "orphan":
        _resume_orphan(st, project, key, ref, uid, text, m, answer, api)
        return
    if action == "n" and kind == "orphan":
        if uid is None or not isinstance(text, str):
            answer(NOT_AVAILABLE)
            return
        from . import commands
        st.del_record("refs", key)
        st.remove_orphan(uid)
        answer()
        router.call(api, "editMessageText", chat_id=chat, message_id=mid,
                    text=str(m.get("text") or "") + "\n\n→ New session")
        commands.new_session(st, project, text, m, api)
        return
    pick = _PICK.fullmatch(action)
    sids = ref.get("sids") if isinstance(ref.get("sids"), list) else []
    if not pick or int(pick.group(1)) >= len(sids) or uid is None or not isinstance(text, str):
        answer(NOT_AVAILABLE)
        return
    res, label = router.deliver_text(st, sids[int(pick.group(1))], uid, text)
    if res == "closed":
        answer("That session has closed")
        return
    st.del_record("refs", key)
    if kind == "orphan":
        st.remove_orphan(uid)
    done = router.outcome_text(res, label)
    answer(done)
    router.call(api, "editMessageText", chat_id=chat, message_id=mid, text=done)


def _resume_orphan(st, project, key, ref, uid, text, m, answer, api):
    """"Resume <session>" on an orphan: reopen the ended session with the text."""
    sid = ref.get("resume_sid")
    if uid is None or not isinstance(text, str) or not isinstance(sid, str):
        answer(NOT_AVAILABLE)
        return
    from . import commands
    ok, done = commands.resume_closed(st, project, sid, text)
    if not ok:
        answer(done)  # the other buttons still work
        return
    st.del_record("refs", key)
    st.remove_orphan(uid)
    answer("Resuming")
    router.call(api, "editMessageText", chat_id=router._d(m.get("chat")).get("id"),
                message_id=m.get("message_id"), text=str(m.get("text") or "") + "\n\n→ " + done)


def _finished_option(st, project, key, ref, num, uid, m, answer, api):
    """A tap on a numbered choice of a "Finished" message: the option goes to the
    session as if typed ("2. label"). One tap per message, then the buttons go."""
    raw = ref.get("options") if isinstance(ref.get("options"), list) else []
    opts = {o[0]: o[1] for o in raw if isinstance(o, list) and len(o) == 2
            and isinstance(o[0], str) and isinstance(o[1], str)}
    sid = ref.get("session_id")
    if not opts:
        answer(CLOSED)
        return
    if num not in opts or not isinstance(sid, str) or uid is None:
        answer(NOT_AVAILABLE)
        return
    rest = ref.get("text") if isinstance(ref.get("text"), str) else ""
    st.put_record("refs", key, dict(ref, options=[]))
    answer()
    rows = [router.button("Show more", key, "m")] if rest else []
    router.call(api, "editMessageReplyMarkup", chat_id=router._d(m.get("chat")).get("id"),
                message_id=m.get("message_id"), reply_markup={"inline_keyboard": rows})
    router.to_session(st, project, sid, uid, "%s. %s" % (num, opts[num]), m, api)


def _offer(st, key, ref, action, m, answer, api):
    """A tap on the orphan offer a new session got (leader._offer_orphans)."""
    chat, mid = router._d(m.get("chat")).get("id"), m.get("message_id")
    raw = ref.get("update_ids") if isinstance(ref.get("update_ids"), list) else []
    uids = sorted(u for u in (router._int(x) for x in raw) if u is not None)
    sid = ref.get("session_id")
    if action == "x":
        for u in uids:
            st.remove_orphan(u)
        st.del_record("refs", key)
        answer("Discarded")
        router.call(api, "editMessageText", chat_id=chat, message_id=mid,
                    text=str(m.get("text") or "") + "\n\n→ Discarded")
        return
    if action != "s" or not isinstance(sid, str):
        answer(NOT_AVAILABLE)
        return
    waiting = [(u, st.get_orphan(u)) for u in uids]
    waiting = [(u, o["text"]) for u, o in waiting if o is not None and isinstance(o.get("text"), str)]
    if not waiting:
        st.del_record("refs", key)
        answer(CLOSED)
        return
    results, label = [], None
    for u, text in waiting:
        res, label = router.deliver_text(st, sid, u, text)
        if res == "closed":
            answer("That session has closed")
            return
        st.remove_orphan(u)
        results.append(res)
    st.del_record("refs", key)
    done = router.outcome_text("held" if "held" in results else "sent", label)
    answer(done)
    router.call(api, "editMessageText", chat_id=chat, message_id=mid, text=done)
