"""Telegram card rendering, secret redaction and callback data.

All text is plain (no parse_mode) and capped at 4096 characters.
"""
import json
import re

MAX_TEXT = 4096
BODY_LIMIT = 3500
BTN_LIMIT = 60

_REDACTIONS = [
    (re.compile(r"(?i)\b(password|passwd|pwd|token|secret|api[_-]?key)(\s*[=:]\s*)\S+"), r"\1\2***"),
    (re.compile(r"(Authorization:\s*)\S+(\s+\S+)?"), r"\1***"),
    (re.compile(r"sk-[A-Za-z0-9_-]{16,}"), "***"),
    (re.compile(r"ghp_[A-Za-z0-9]{20,}"), "***"),
    (re.compile(r"xox[abpr]-[A-Za-z0-9-]{10,}"), "***"),
    (re.compile(r"bot\d+:[A-Za-z0-9_-]{30,}"), "bot***"),
    (re.compile(r"^([A-Z][A-Z0-9_]{2,}=)\S+$", re.M), r"\1***"),
]

_DEST = {
    "localSettings": " in this project (local)",
    "projectSettings": " in this project",
    "userSettings": " everywhere",
    "session": " for this session",
}


def _clean(text):
    """Replace lone surrogates so the text can be encoded as UTF-8."""
    if not isinstance(text, str):
        text = "" if text is None else str(text)
    return text.encode("utf-16", "surrogatepass").decode("utf-16", "replace")


def redact(text):
    text = _clean(text)
    for rx, repl in _REDACTIONS:
        text = rx.sub(repl, text)
    return text


def truncate(text, limit=BODY_LIMIT):
    text = _clean(text)
    if len(text) <= limit:
        return text, False
    return text[:limit] + "…", True


def _compose(prefix, body):
    """prefix + redacted body, truncated so the whole stays within 4096."""
    prefix = _clean(prefix)
    room = max(0, min(BODY_LIMIT, MAX_TEXT - len(prefix) - 1))
    body, cut = truncate(redact(body), room)
    return prefix + body, cut


def encode_cb(card_id, action):
    return "%s:%s" % (card_id, action)


def decode_cb(data):
    if not isinstance(data, str) or ":" not in data:
        return None
    card_id, action = data.split(":", 1)
    if not card_id or not action:
        return None
    return card_id, action


def _btn(card_id, text, action):
    return [{"text": text, "callback_data": encode_cb(card_id, action)}]


def _more(card_id, rows, cut):
    if cut:
        rows.append(_btn(card_id, "Show more", "m"))


def _label(text):
    text = _clean(text)
    return text if len(text) <= BTN_LIMIT else text[:BTN_LIMIT] + "…"


def _suggestion_label(s):
    kind = s.get("type")
    if kind == "addRules":
        parts = []
        for r in s.get("rules") or []:
            name = r.get("toolName", "?")
            parts.append("%s(%s)" % (name, r["ruleContent"]) if r.get("ruleContent") else name)
        base = "Always allow " + ", ".join(parts)
    elif kind == "setMode":
        base = "Always allow: switch to %s mode" % s.get("mode", "?")
    else:
        base = "Always allow (%s)" % kind
    return _label(base + _DEST.get(s.get("destination"), ""))


def _summary(tool, inp):
    if not isinstance(inp, dict):
        return json.dumps(inp, ensure_ascii=False)
    if tool == "Bash":
        out = str(inp.get("command", ""))
        if inp.get("description"):
            out += "\n\n" + str(inp["description"])
        return out
    if tool in ("Edit", "Write", "MultiEdit"):
        out = str(inp.get("file_path", ""))
        excerpt = inp.get("new_string") or inp.get("content") or ""
        if excerpt:
            out += "\n\n" + str(excerpt)[:300]
        return out
    return json.dumps(inp, ensure_ascii=False, separators=(",", ":"))


def permission_card(card_id, payload):
    tool = _clean(payload.get("tool_name", "?"))[:100]
    text, cut = _compose("🔐 %s\n\n" % tool, _summary(payload.get("tool_name"), payload.get("tool_input")))
    rows = [_btn(card_id, "Allow", "a")]
    for i, s in enumerate(payload.get("permission_suggestions") or []):
        if isinstance(s, dict):
            rows.append(_btn(card_id, _suggestion_label(s), "s%d" % i))
    rows.append(_btn(card_id, "Deny", "d"))
    rows.append(_btn(card_id, "Deny with note", "n"))
    _more(card_id, rows, cut)
    return text, {"inline_keyboard": rows}


def question_card(card_id, payload):
    qs = (payload.get("tool_input") or {}).get("questions") or []
    lines, rows = [], []
    for qi, q in enumerate(qs):
        num = "%d. " % (qi + 1) if len(qs) > 1 else ""
        head = q.get("header")
        lines.append("❓ %s%s%s" % (num, "%s: " % head if head else "", q.get("question", "")))
        for oi, o in enumerate(q.get("options") or []):
            line = "• %s" % o.get("label", "")
            if o.get("description"):
                line += " — %s" % o["description"]
            lines.append(line)
            rows.append(_btn(card_id, _label(o.get("label", "")), "q%d.%d" % (qi, oi)))
        rows.append(_btn(card_id, "✏️ Type an answer", "t%d" % qi))
        lines.append("")
    text, cut = _compose("", "\n".join(lines).rstrip())
    _more(card_id, rows, cut)
    return text, {"inline_keyboard": rows}


def plan_card(card_id, payload):
    plan = (payload.get("tool_input") or {}).get("plan", "")
    text, cut = _compose("📋 Plan ready for approval\n\n", plan)
    rows = [
        _btn(card_id, "Approve (auto mode)", "pa"),
        _btn(card_id, "Approve (manually approve edits)", "pm"),
        _btn(card_id, "Reject with feedback", "pr"),
    ]
    _more(card_id, rows, cut)
    return text, {"inline_keyboard": rows}


def finished_text(label, last_message, card_id=None):
    text, cut = _compose("✅ Finished — %s\n\n" % _clean(label)[:200], last_message)
    markup = None
    if cut and card_id:
        markup = {"inline_keyboard": [_btn(card_id, "Show more", "m")]}
    return text, markup
