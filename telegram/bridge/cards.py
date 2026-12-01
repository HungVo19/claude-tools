"""Telegram card rendering, secret redaction and callback data.

All text is plain (no parse_mode) and capped at 4096 UTF-16 units.
"""
import hashlib
import json
import re

MAX_TEXT = 4096
BODY_LIMIT = 3500
BTN_LIMIT = 60
REDACT_INPUT_MAX = 20000

_KEY = r"[A-Za-z0-9_-]{0,40}(?:password|passwd|pwd|token|secret|api[_-]?key)"
_REDACTIONS = [
    (re.compile(r"(?i)(authorization[\"']?[ \t]*[:=][ \t]*[\"']?)"
                r"(?:(?:bearer|basic|digest|token|negotiate)[ \t]+)?[^\s\"',]+"), r"\1***"),
    (re.compile(r"(?i)\bbearer[ \t]+[^\s\"',]+"), "Bearer ***"),
    (re.compile(r"(?i)\b(" + _KEY + r")([\"']?[ \t]*[=:][ \t]*)"
                r"(?:\"[^\"\n]*\"?|'[^'\n]*'?|[^\s\"']\S*)"), r"\1\2***"),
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


def _u16(s):
    return len(s.encode("utf-16-le")) // 2


def _cut(text, limit):
    """Cut to at most `limit` UTF-16 units without splitting a pair."""
    return text.encode("utf-16-le")[: limit * 2].decode("utf-16-le", "ignore")


def redact(text):
    text = _clean(text)
    for rx, repl in _REDACTIONS:
        text = rx.sub(repl, text)
    return text


def truncate(text, limit=BODY_LIMIT):
    text = _clean(text)
    if _u16(text) <= limit:
        return text, False
    return _cut(text, limit) + "…", True


def _compose(prefix, body):
    """prefix + redacted body, truncated so the whole stays within 4096."""
    prefix = _clean(prefix)
    room = max(0, min(BODY_LIMIT, MAX_TEXT - _u16(prefix) - 1))
    body, cut = truncate(redact(_clean(body)[:REDACT_INPUT_MAX]), room)
    return prefix + body, cut


def input_hash(tool_input):
    """Short stable hash of a tool input, used to match a card to its tool call."""
    text = json.dumps(tool_input, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:16]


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
    return text if _u16(text) <= BTN_LIMIT else _cut(text, BTN_LIMIT) + "…"


def _dict(x):
    return x if isinstance(x, dict) else {}


def _list(x):
    return x if isinstance(x, list) else []


def _suggestion_label(s):
    kind = s.get("type")
    if kind == "addRules":
        parts = []
        for r in _list(s.get("rules")):
            if not isinstance(r, dict):
                continue
            name = str(r.get("toolName", "?"))
            parts.append("%s(%s)" % (name, r["ruleContent"]) if r.get("ruleContent") else name)
        base = "Always allow " + ", ".join(parts)
    elif kind == "setMode":
        base = "Always allow: switch to %s mode" % s.get("mode", "?")
    else:
        base = "Always allow (%s)" % kind
    return _label(redact(base + _DEST.get(s.get("destination"), "")))


def _summary(tool, inp):
    if inp is None:
        return "(no input)"
    if not isinstance(inp, dict):
        return json.dumps(inp, ensure_ascii=False, default=str)
    if tool == "Bash":
        out = str(inp.get("command", ""))
        if inp.get("description"):
            out += "\n\n" + str(inp["description"])
        return out
    if tool in ("Edit", "Write", "MultiEdit"):
        out = str(inp.get("file_path", ""))
        excerpt = inp.get("new_string") or inp.get("content") or ""
        if excerpt:
            out += "\n\n" + redact(str(excerpt))[:300]
        return out
    return json.dumps(inp, ensure_ascii=False, separators=(",", ":"), default=str)


def permission_card(card_id, payload, label=""):
    payload = _dict(payload)
    tool = _clean(payload.get("tool_name", "?"))[:100]
    text, cut = _compose(label + "🔐 %s\n\n" % tool, _summary(payload.get("tool_name"), payload.get("tool_input")))
    rows = [_btn(card_id, "Allow", "a")]
    for i, s in enumerate(_list(payload.get("permission_suggestions"))):
        if isinstance(s, dict):
            rows.append(_btn(card_id, _suggestion_label(s), "s%d" % i))
    rows.append(_btn(card_id, "Deny", "d"))
    rows.append(_btn(card_id, "Deny with note", "n"))
    _more(card_id, rows, cut)
    return text, {"inline_keyboard": rows}


def valid_questions(tool_input):
    """[(index, question)] for the questions a card can answer: dicts with a string
    `question`. Each one always gets a "type an answer" path."""
    qs = _list(_dict(tool_input).get("questions"))
    return [(qi, q) for qi, q in enumerate(qs)
            if isinstance(q, dict) and isinstance(q.get("question"), str)]


def question_card(card_id, payload, label=""):
    valid = valid_questions(_dict(payload).get("tool_input"))
    if not valid:
        return "❓ Claude has a question (open the terminal to see it)", {"inline_keyboard": []}
    lines, rows = [], []
    for qi, q in valid:
        num = "%d. " % (qi + 1) if len(valid) > 1 else ""
        head = q.get("header")
        lines.append("❓ %s%s%s" % (num, "%s: " % head if head else "", q["question"]))
        for oi, o in enumerate(_list(q.get("options"))):
            if not isinstance(o, dict):
                continue
            name = str(o.get("label") or "").strip()
            line = "• %s" % name
            if o.get("description"):
                line += " — %s" % o["description"]
            lines.append(line)
            rows.append(_btn(card_id, _label(name) or "Option %d" % (oi + 1), "q%d.%d" % (qi, oi)))
        rows.append(_btn(card_id, "✏️ Type an answer", "t%d" % qi))
        lines.append("")
    text, cut = _compose(label, "\n".join(lines).rstrip())
    _more(card_id, rows, cut)
    return text, {"inline_keyboard": rows}


def plan_card(card_id, payload, label=""):
    plan = _dict(_dict(payload).get("tool_input")).get("plan", "")
    text, cut = _compose(label + "📋 Plan ready for approval\n\n", plan if plan else "(empty plan)")
    rows = [
        _btn(card_id, "Approve (auto mode)", "pa"),
        _btn(card_id, "Approve (manually approve edits)", "pm"),
        _btn(card_id, "Reject with feedback", "pr"),
    ]
    _more(card_id, rows, cut)
    return text, {"inline_keyboard": rows}


def finished_text(label, last_message, card_id=None):
    text, markup, _ = finished_parts(label, last_message, card_id)
    return text, markup


def finished_parts(label, last_message, ref=None):
    """(text, markup, rest): the "Finished" message, and the redacted part of
    the reply it had no room for ("" when it all fits). The "Show more" button
    is added only when there is a rest and a `ref` to keep it under."""
    prefix = _clean("✅ Finished — %s\n\n" % _clean(label)[:200])
    text, cut = _compose(prefix, last_message)
    rest = ""
    if cut:
        full = redact(_clean(last_message)[:REDACT_INPUT_MAX])
        shown = text[len(prefix):-1]  # the body, without its "…"
        rest = full[len(shown):]
    markup = {"inline_keyboard": [_btn(ref, "Show more", "m")]} if rest and ref else None
    return text, markup, rest
