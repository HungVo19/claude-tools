"""bridge.log: the one diagnostic log every bridge process appends to (monitor,
hooks, sender). Lines are scrubbed of bot tokens, cut to 2000 chars and kept to
one line. The file restarts once it passes LOG_CAP. Never raises."""
import os
import sys
import time
import traceback

from . import paths
from .telegram_api import scrub

LOG_NAME = "bridge.log"
LOG_CAP = 256 * 1024

_TOKENS = set()  # configured bot tokens, scrubbed from every log line


def set_tokens(tokens):
    """Remember bot tokens so they never reach the log."""
    try:
        for tok in tokens:
            if isinstance(tok, str) and tok:
                _TOKENS.add(tok)
    except Exception:
        pass


def _scrub(text):
    text = str(text)
    for tok in _TOKENS:
        if tok:
            text = scrub(text, tok)
    return scrub(text, None)


def log(text):
    try:
        p = paths.data_dir() / LOG_NAME
        p.parent.mkdir(parents=True, exist_ok=True)
        mode = "a"
        try:
            if p.stat().st_size > LOG_CAP:
                mode = "w"
        except OSError:
            pass
        with open(p, mode, encoding="utf-8", errors="replace") as f:
            line = _scrub(text)[:2000].replace("\r", " ").replace("\n", " | ")
            f.write("%s pid=%d %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), os.getpid(), line))
    except Exception:
        pass


def log_exc(where):
    """One line: where, the exception, and the innermost frame."""
    try:
        e = sys.exc_info()[1]
        tb = traceback.extract_tb(e.__traceback__) if e is not None else []
        at = " (%s:%d)" % (os.path.basename(tb[-1].filename), tb[-1].lineno) if tb else ""
        log("%s: %s: %s%s" % (where, type(e).__name__, e, at))
    except Exception:
        pass
