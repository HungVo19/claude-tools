"""PermissionRequest waiter: queues a card, waits for the tapped answer, emits the decision.

It never calls Telegram: the card goes out as an outbox item that the leader's
sender posts (setting the card's message_id), and the outcome goes back as a
`card_edit` item. Fails open: on any doubt or error it returns "" so Claude
Code's local dialog stays in charge. A decision is emitted only after this
process closes the card itself (close_card returns True), so a terminal answer
always wins a tie.
"""
import json
import os
import time

from . import blog, cards, decisions, outbox, proc, topics

MAIN_DEADLINE = 23 * 3600
SUBAGENT_DEADLINE = 600
POST_WAIT = 120  # no message_id by then: no leader posted it, the terminal decides
TICK = 0.5
SESSION_MISSES = 2
SUBAGENT_LABEL = "🤖 Subagent — "

_RENDER = {"permission": cards.permission_card, "question": cards.question_card,
           "plan": cards.plan_card}


def _kind(tool_name):
    if tool_name == "AskUserQuestion":
        return "question"
    if tool_name == "ExitPlanMode":
        return "plan"
    return "permission"


def _put(st, kind, sid, **fields):
    """Queue one item for the leader's sender (never raises). Returns its name or None."""
    name = None
    try:
        name = outbox.put(st, kind, sid, **fields)
        blog.log(("queued %s %s %s" % (kind, str(sid)[:8], name)) if name
                 else ("queue failed %s %s" % (kind, str(sid)[:8])))
    except BaseException:
        pass
    return name


def _outcome_text(text, outcome):
    tail = "\n\n→ " + outcome[:1].upper() + outcome[1:]
    room = cards.MAX_TEXT - cards._u16(tail)
    if cards._u16(text) > room:
        text = cards._cut(text, room)
    return text + tail


def _close_and_edit(st, sid, card_id, outcome):
    if not st.close_card(card_id, outcome):  # someone else closed it: show their outcome
        c = st.get_card(card_id)
        outcome = (c.get("outcome") if isinstance(c, dict) else None) or "answered at the terminal"
    _put(st, "card_edit", sid, card_id=card_id, outcome=str(outcome))


def wait_for_answer(st, card_id, deadline, session, clock=time.monotonic, sleep=time.sleep,
                    post_wait_until=None):
    """The claim dict, or None when the card closed, claude or its session went
    away, the deadline passed, or `post_wait_until` passed with the card still
    not posted (no message_id: "not sent")."""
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
        now = clock()
        if now >= deadline:
            return None
        if post_wait_until is not None and now >= post_wait_until:
            c = st.get_card(card_id)
            if isinstance(c, dict):  # a failed read decides nothing: check next tick
                if c.get("message_id") is None:
                    return None
                post_wait_until = None  # posted: no need to read the card again
        sleep(TICK)


def handle_permission(payload, project, st, session, now=time.time, clock=time.monotonic,
                      sleep=time.sleep):
    """Whole PermissionRequest flow. Returns the hook's stdout JSON, or ""."""
    card_id = None
    try:
        tool = payload.get("tool_name")
        if not isinstance(tool, str) or not tool or project.chat_id is None:
            return ""
        kind = _kind(tool)
        if kind == "question" and not cards.valid_questions(payload.get("tool_input")):
            return ""  # nothing answerable from the phone: leave it to the terminal
        sid = session.get("session_id")
        agent = payload.get("agent_id") or None
        span = SUBAGENT_DEADLINE if agent else MAIN_DEADLINE
        deadline = clock() + span
        suggestions = payload.get("permission_suggestions")
        record = {
            "session_id": sid, "agent_id": agent, "kind": kind,
            "tool_name": tool, "tool_input": payload.get("tool_input"),
            "input_hash": cards.input_hash(payload.get("tool_input")),
            "suggestions": suggestions if isinstance(suggestions, list) else [],
            "expiry": now() + span,
            "waiter_pid": os.getpid(), "waiter_start": proc.start_time(os.getpid()),
        }
        card_id = st.add_card(record)
        try:  # a turn that needed an answer always ends with "Finished" (hook.py)
            st.update_session(sid, turn_had_card=True)
        except Exception:
            pass
        text, markup = _RENDER[kind](card_id, payload,
                                     label=SUBAGENT_LABEL if agent else "")
        # The leader's sender posts it (creating the topic if needed) and sets
        # the card's message_id; a gone session's card uses the snapshot below.
        if not _put(st, "card", sid, card_id=card_id, text=text, markup=markup,
                    topic_id=session.get("topic_id"), label=topics.label(session),
                    transcript_path=session.get("transcript_path")):
            st.close_card(card_id, "not sent")
            return ""
        post_wait_until = clock() + POST_WAIT

        while True:
            answer = wait_for_answer(st, card_id, deadline, session, clock=clock, sleep=sleep,
                                     post_wait_until=post_wait_until)
            if (answer is not None or post_wait_until is None or clock() < post_wait_until
                    or st.is_closed(card_id)):
                break
            c = st.get_card(card_id)
            if not isinstance(c, dict):
                break  # unreadable: the usual outcomes below
            if c.get("message_id") is not None:
                post_wait_until = None  # posted just after the check: wait on, no limit
                continue
            if not st.close_card(card_id, "not sent"):  # closed meanwhile: show that
                _close_and_edit(st, sid, card_id, "answered at the terminal")
                return ""
            # The sender writes message_id, then checks is_closed; we closed, then
            # read: whichever order they ran in, one side sees the other.
            c = st.get_card(card_id)
            if isinstance(c, dict) and c.get("message_id") is not None:
                _put(st, "card_edit", sid, card_id=card_id, outcome="not sent")
            return ""  # otherwise nothing was posted, nothing to edit
        if answer is None:
            outcome = "expired" if clock() >= deadline else "answered at the terminal"
            _close_and_edit(st, sid, card_id, outcome)
            return ""
        decision = decisions.decision_for(record, answer, payload)
        if decision is None:
            _close_and_edit(st, sid, card_id, "unsupported answer")
            return ""
        out = json.dumps(decision, ensure_ascii=True)
        outcome = decisions.outcome_for(answer)
        if not st.close_card(card_id, outcome):  # lost the race, e.g. answered at the terminal
            _close_and_edit(st, sid, card_id, outcome)
            return ""
        _put(st, "card_edit", sid, card_id=card_id, outcome=outcome)
        return out
    except BaseException:
        if card_id is not None:
            try:
                st.close_card(card_id, "error")
            except BaseException:
                pass
        return ""
