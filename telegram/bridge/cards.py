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


_WORD_SLACK = 512  # how far back a cut looks for whitespace before dropping a partial word
_SPACE_RE = re.compile(r"\s")


def _head_words(text, n):
    """First ~n characters, ending at whitespace: a secret cut mid-way would be
    too short for its redaction rule and show in part."""
    head = text[:n]
    if len(text) <= n:
        return head
    ends = [m.start() for m in _SPACE_RE.finditer(head, max(0, n - _WORD_SLACK))]
    i = ends[-1] if ends else -1
    return head[:i] if i >= n - _WORD_SLACK else head[:max(0, n - _WORD_SLACK)]


def _tail_words(text, n):
    """Last ~n characters, starting at whitespace (see _head_words)."""
    if len(text) <= n:
        return text
    tail = text[-n:]
    m = _SPACE_RE.search(tail)
    return tail[m.start():] if m and m.start() <= _WORD_SLACK else tail[_WORD_SLACK:]


def bound(text, limit=REDACT_INPUT_MAX):
    """Text cut to at most `limit` characters for redaction, at a word boundary."""
    return _head_words(_clean(text), limit)


def bound_ends(text, limit=REDACT_INPUT_MAX):
    """Like bound(), but keeps the start and the true end of a long text."""
    text = _clean(text)
    if len(text) <= limit:
        return text
    half = limit // 2
    return _head_words(text, half) + "\n…\n" + _tail_words(text, half)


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
    body, cut = truncate(redact(bound(body)), room)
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


# "Finished": Claude's last message, flattened for a phone

TAIL_MAX = 1200    # UTF-16 units of a long reply's end kept on screen
SNAP = 300         # move a cut to a line end when one is this close
OPTION_MAX = 200   # chars of an option label kept for delivery
OPTIONS_MAX = 8
MARK_OPEN, MARK_CLOSE = "\n\n[… ", " …]\n\n"

_FENCE = re.compile(r"\s*(```|~~~)")
_TABLE_SEP = re.compile(r"\s*\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?\s*")
_LINK = re.compile(r"\[([^\]\n]+)\]\(([^)\s]+)\)")
_BOLD = re.compile(r"(?<!\*)\*\*(?![\s*])(.+?)(?<![\s*])\*\*(?!\*)")
_HEADING = re.compile(r"\s{0,3}#{1,6}\s+")
_BULLET = re.compile(r"(\s*)[-*+]\s+")
_ITEM = re.compile(r"(\d{1,2})[.)]\s+(\S.*)")
_CHOICE = re.compile(r"\b(which|prefer|choose|pick|option|approach|go with)\b", re.I)


def _link(m):
    text, url = m.group(1), m.group(2)
    if not url.startswith(("http://", "https://")) or url == text:
        return text
    return "%s (%s)" % (text, url)


def _inline(s):
    # only real **bold** pairs: a redacted "token=***" keeps its stars
    return _BOLD.sub(r"\1", _LINK.sub(_link, s)).replace("`", "")


def _row(line):
    cells = line.strip().replace("\\|", "\0").strip("|").split("|")
    return " — ".join(c.strip().replace("\0", "|") for c in cells if c.strip())


def _is_row(line):
    return line.lstrip().startswith("|")


def flatten(md):
    """Markdown as plain text that reads well on a phone: no heading marks, bold,
    backticks or link syntax; table rows as lines; code kept verbatim, indented."""
    lines = _clean(md).splitlines()
    out, in_code = [], False
    for i, line in enumerate(lines):
        s = line.rstrip()
        if _FENCE.match(s):
            in_code = not in_code
            continue
        if in_code:
            out.append("  " + s)
        elif _is_row(s) and _TABLE_SEP.fullmatch(s) and "-" in s:
            continue
        elif _is_row(s):
            head = i + 1 < len(lines) and _TABLE_SEP.fullmatch(lines[i + 1].rstrip()) \
                and "-" in lines[i + 1]
            out.append(("" if head else "• ") + _inline(_row(s)))
        else:
            s = _HEADING.sub("", s, count=1) if _HEADING.match(s) else s
            m = _BULLET.match(s)
            if m:
                s = m.group(1) + "• " + s[m.end():]
            out.append(_inline(s))
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip("\n")


def find_options(text):
    """[(number, label)] when the text ends by offering a numbered choice: the
    last numbered list (1..n, 2 <= n <= 8, unindented) with at most two lines
    after it, and either a question just before it or a "which/prefer/…"
    question after it. [] otherwise: a list that is a summary gets no buttons."""
    lines = text.splitlines()
    runs, cur = [], None
    for idx, line in enumerate(lines):
        m = _ITEM.fullmatch(line)
        if m:
            if cur is not None and int(m.group(1)) == len(cur["items"]) + 1:
                cur["items"].append((m.group(1), m.group(2).strip()))
                cur["end"] = idx
            else:
                cur = {"start": idx, "end": idx, "items": [(m.group(1), m.group(2).strip())]}
                runs.append(cur)
        elif line.strip() and line[:1] not in (" ", "\t"):
            cur = None
    if not runs:
        return []
    run = runs[-1]
    items = run["items"]
    if items[0][0] != "1" or not 2 <= len(items) <= OPTIONS_MAX:
        return []
    after = [l for l in lines[run["end"] + 1:] if l.strip() and l[:1] not in (" ", "\t")]
    if len(after) > 2:
        return []
    before = [l for l in lines[:run["start"]] if l.strip()]
    asks = (before and before[-1].rstrip().endswith("?")) or \
        any("?" in l and _CHOICE.search(l) for l in after)
    if not asks:
        return []
    return [(n, label[:OPTION_MAX]) for n, label in items]


def _cut_end(text, limit):
    """The last `limit` UTF-16 units of text, without splitting a pair."""
    if limit <= 0:
        return ""
    return text.encode("utf-16-le")[-limit * 2:].decode("utf-16-le", "ignore")


def _marker(n, ref):
    note = "%s characters not shown: tap Show more" if ref else "%s characters cut"
    return MARK_OPEN + note % format(n, ",") + MARK_CLOSE


def _head_tail(flat, room, ref):
    """(head, middle, tail) of a text longer than room, sized so that
    head + marker + tail fits in room; cuts move to line ends when close."""
    budget = room - _u16(_marker(REDACT_INPUT_MAX * 10, ref))
    tail_n = min(TAIL_MAX, max(0, budget) // 3)
    head = _cut(flat, max(0, budget - tail_n))
    nl = head.rfind("\n")
    if nl > 0 and nl >= len(head) - SNAP:
        head = head[:nl]
    tail = _cut_end(flat, tail_n)
    nl = tail.find("\n")
    if 0 <= nl < SNAP:
        tail = tail[nl + 1:]
    return head, flat[len(head):len(flat) - len(tail)], tail


def finished_text(label, last_message, card_id=None):
    text, markup, _, _ = finished_parts(label, last_message, card_id)
    return text, markup


def finished_parts(label, last_message, ref=None):
    """(text, markup, rest, options) for the "Finished" message.

    The reply is flattened, then redacted (flattening strips the
    Markdown that can hide a "**password**: x" from the rules). When it is too long, the message
    keeps its start and its end (where Claude's conclusion and question are),
    and `rest` is the middle, for "Show more". `options` is find_options() of
    the reply. Buttons (one per option, then "Show more") need a `ref` to be
    kept under."""
    prefix = _clean("💬 Claude replied — %s\n\n" % _clean(label)[:200])
    flat = redact(flatten(bound_ends(last_message)))
    options = find_options(flat)
    room = max(0, min(BODY_LIMIT, MAX_TEXT - _u16(prefix)))
    rest = ""
    if _u16(flat) <= room:
        body = flat
    else:
        head, rest, tail = _head_tail(flat, room, ref)
        body = head + _marker(len(rest), ref) + tail
    rows = []
    if ref:
        rows = [_btn(ref, _label("%s. %s" % (n, lab)), "o" + n) for n, lab in options]
        if rest:
            rows.append(_btn(ref, "Show more", "m"))
    return prefix + body, ({"inline_keyboard": rows} if rows else None), rest, options
