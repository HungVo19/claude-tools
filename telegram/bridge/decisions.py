"""Turns a Telegram answer (a claim) into the PermissionRequest hook's stdout object.

Anything unexpected returns None, which means "print nothing": the local dialog
stays in charge. Never guess an allow.
"""
import re

_SUGGESTION = re.compile(r"^s(0|[1-9][0-9]{0,3})$")
_OUTCOMES = {"a": "allowed", "d": "denied", "n": "denied", "answers": "answered",
             "pa": "approved", "pm": "approved", "pr": "rejected"}


def _wrap(decision):
    return {"hookSpecificOutput": {"hookEventName": "PermissionRequest", "decision": decision}}


def _text(answer):
    t = answer.get("text")
    return t if isinstance(t, str) and t.strip() else None


def _permission(card, action, answer):
    if action == "a":
        return {"behavior": "allow"}
    if action == "d":
        return {"behavior": "deny", "message": "Denied from Telegram."}
    if action == "n":
        note = _text(answer)
        return {"behavior": "deny",
                "message": "Denied from Telegram: " + note if note else "Denied from Telegram."}
    m = _SUGGESTION.match(action)
    if not m:
        return None
    sugg = card.get("suggestions")
    i = int(m.group(1))
    if not isinstance(sugg, list) or i >= len(sugg) or not isinstance(sugg[i], dict):
        return None
    return {"behavior": "allow", "updatedPermissions": [sugg[i]]}


def _question(card, action, answer):
    if action != "answers":
        return None
    tool_input = card.get("tool_input")
    given = answer.get("answers")
    if not isinstance(tool_input, dict) or not isinstance(given, dict) or not given:
        return None
    qs = tool_input.get("questions")
    if not isinstance(qs, list):
        return None
    wanted = {str(qi): q["question"] for qi, q in enumerate(qs)
              if isinstance(q, dict) and isinstance(q.get("question"), str)}
    # every question answered, nothing extra, every answer a string
    if not wanted or set(given) != set(wanted) or \
            not all(isinstance(v, str) for v in given.values()):
        return None
    answers = {wanted[k]: given[k] for k in sorted(wanted, key=int)}
    return {"behavior": "allow", "updatedInput": dict(tool_input, answers=answers)}


def _plan(card, action, answer):
    tool_input = card.get("tool_input")
    if action in ("pa", "pm"):
        if not isinstance(tool_input, dict):
            return None
        return {"behavior": "allow", "updatedInput": tool_input,
                "updatedPermissions": [{"type": "setMode",
                                        "mode": "auto" if action == "pa" else "default",
                                        "destination": "session"}]}
    if action == "pr":
        return {"behavior": "deny",
                "message": "Plan rejected from Telegram: " + (_text(answer) or "no reason given")}
    return None


_BY_KIND = {"permission": _permission, "question": _question, "plan": _plan}


def decision_for(card, answer, payload):
    """Full hook stdout object for this answer, or None for no decision."""
    if not isinstance(card, dict) or not isinstance(answer, dict):
        return None
    action = answer.get("action")
    handler = _BY_KIND.get(card.get("kind"))
    if not isinstance(action, str) or handler is None:
        return None
    decision = handler(card, action, answer)
    return _wrap(decision) if decision is not None else None


def outcome_for(answer):
    """Short word recorded as the card's outcome once the decision is emitted."""
    action = answer.get("action") if isinstance(answer, dict) else None
    if isinstance(action, str) and _SUGGESTION.match(action):
        return "allowed"
    return _OUTCOMES.get(action, "answered")
