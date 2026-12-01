"""PermissionRequest waiter: posts a card, waits for the tapped answer, emits the decision.

Fails open: on any doubt or error it returns "" so Claude Code's local dialog
stays in charge. A decision is emitted only after this process closes the card
itself (close_card returns True), so a terminal answer always wins a tie.
"""
import json
import os
import threading
import time

from . import cards, decisions, proc

MAIN_DEADLINE = 23 * 3600
SUBAGENT_DEADLINE = 600
TICK = 0.5
SESSION_MISSES = 2
SUBAGENT_LABEL = "🤖 Subagent — "
NET_TIMEOUT = 5.0  # wall limit for one Telegram call made by the waiter

_RENDER = {"permission": cards.permission_card, "question": cards.question_card,
           "plan": cards.plan_card}


def _kind(tool_name):
    if tool_name == "AskUserQuestion":
        return "question"
    if tool_name == "ExitPlanMode":
        return "plan"
    return "permission"


def _net(fn):
    """Run fn in a daemon thread for at most NET_TIMEOUT. Returns (ok, result)."""
    box = {}

    def run():
        try:
            box["r"] = fn()
        except BaseException:
            pass
    t = threading.Thread(target=run, daemon=True)
    t.start()
    t.join(NET_TIMEOUT)
    return ("r" in box), box.get("r")


def _short(api):
    if hasattr(api, "timeout"):
        try:
            api.timeout = NET_TIMEOUT - 0.5
        except Exception:
            pass


def _outcome_text(text, outcome):
    tail = "\n\n→ " + outcome[:1].upper() + outcome[1:]
    room = cards.MAX_TEXT - cards._u16(tail)
    if cards._u16(text) > room:
        text = cards._cut(text, room)
    return text + tail


def _edit(api, chat_id, message_id, text, outcome):
    """Best effort: show the outcome and drop the buttons."""
    try:
        _net(lambda: api.call("editMessageText", chat_id=chat_id, message_id=message_id,
                              text=_outcome_text(text, outcome)))
    except BaseException:
        pass


def _close_and_edit(st, card_id, outcome, api, chat_id, message_id, text):
    if not st.close_card(card_id, outcome):  # someone else closed it: show their outcome
        c = st.get_card(card_id)
        outcome = (c.get("outcome") if isinstance(c, dict) else None) or "answered at the terminal"
    _edit(api, chat_id, message_id, text, str(outcome))


def wait_for_answer(st, card_id, deadline, session, poll_fallback,
                    clock=time.monotonic, sleep=time.sleep):
    """The claim dict, or None when the card closed, claude or its session went
    away, or the deadline passed."""
    sid = session.get("session_id")
    pid, start = session.get("claude_pid"), session.get("claude_start")  # read once
    misses = 0
    while True:
        claim = st.read_claim(card_id)
        if claim is not None:
            return claim
        if st.is_closed(card_id):  # marker only: a failed card read is not "closed"
            return None
        if start is not None and not proc.is_alive(pid, start):
            return None
        misses = 0 if st.has_session(sid) else misses + 1
        if misses >= SESSION_MISSES:  # gone on consecutive checks, not one racy stat
            return None
        if clock() >= deadline:
            return None
        if poll_fallback is not None:
            try:
                poll_fallback()
            except Exception:
                pass
        sleep(TICK)


def handle_permission(payload, project, st, session, api, now=time.time, clock=time.monotonic,
                      sleep=time.sleep, poll_fallback=None, topic_fn=None, send_fn=None):
    """Whole PermissionRequest flow. Returns the hook's stdout JSON, or ""."""
    card_id = None
    try:
        tool = payload.get("tool_name")
        chat_id = project.chat_id
        if not isinstance(tool, str) or not tool or chat_id is None:
            return ""
        if poll_fallback is None:
            def poll_fallback():
                return None
        kind = _kind(tool)
        if kind == "question" and not cards.valid_questions(payload.get("tool_input")):
            return ""  # nothing answerable from the phone: leave it to the terminal
        agent = payload.get("agent_id") or None
        span = SUBAGENT_DEADLINE if agent else MAIN_DEADLINE
        deadline = clock() + span
        suggestions = payload.get("permission_suggestions")
        record = {
            "session_id": session.get("session_id"), "agent_id": agent, "kind": kind,
            "tool_name": tool, "tool_input": payload.get("tool_input"),
            "input_hash": cards.input_hash(payload.get("tool_input")),
            "suggestions": suggestions if isinstance(suggestions, list) else [],
            "expiry": now() + span,
            "waiter_pid": os.getpid(), "waiter_start": proc.start_time(os.getpid()),
        }
        card_id = st.add_card(record)
        try:  # a turn that needed an answer always ends with "Finished" (hook.py)
            st.update_session(session.get("session_id"), turn_had_card=True)
        except Exception:
            pass
        text, markup = _RENDER[kind](card_id, payload,
                                     label=SUBAGENT_LABEL if agent else "")

        _short(api)

        # Topic setup (reopen, rename, create: several calls) gets its own time
        # slot, so it can never overrun the card's send: a send still running
        # after _net gave up would post live buttons for a card already closed.
        topic_ok = True
        if topic_fn:
            topic_ok, _ = _net(lambda: topic_fn(st, project, session, api))

        def send():
            if send_fn and topic_ok:  # recovers a topic deleted or closed in the Telegram app
                return send_fn(st, project, session, api, text, markup)
            topic = session.get("topic_id") if topic_ok else None  # slow setup: General
            return api.call("sendMessage", chat_id=chat_id, text=text,
                            message_thread_id=topic, reply_markup=markup)
        ok, res = _net(send)
        mid = res.get("message_id") if ok and isinstance(res, dict) else None
        if not isinstance(mid, int) or isinstance(mid, bool):
            st.close_card(card_id, "send failed")
            return ""
        st.update_card(card_id, message_id=mid, chat_id=chat_id, text=text)

        answer = wait_for_answer(st, card_id, deadline, session, poll_fallback,
                                 clock=clock, sleep=sleep)
        if answer is None:
            outcome = "expired" if clock() >= deadline else "answered at the terminal"
            _close_and_edit(st, card_id, outcome, api, chat_id, mid, text)
            return ""
        decision = decisions.decision_for(record, answer, payload)
        if decision is None:
            _close_and_edit(st, card_id, "unsupported answer", api, chat_id, mid, text)
            return ""
        out = json.dumps(decision, ensure_ascii=True)
        outcome = decisions.outcome_for(answer)
        if not st.close_card(card_id, outcome):  # lost the race, e.g. answered at the terminal
            _close_and_edit(st, card_id, outcome, api, chat_id, mid, text)
            return ""
        _edit(api, chat_id, mid, text, outcome)
        return out
    except BaseException:
        if card_id is not None:
            try:
                st.close_card(card_id, "error")
            except BaseException:
                pass
        return ""
