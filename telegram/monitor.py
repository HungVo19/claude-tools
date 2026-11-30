"""Claude Code plugin monitor: one process per session.

Two jobs. As a leader it keeps one BotWorker thread per configured project; the
workers compete for each bot's PollLock and route updates into files. For
delivery it prints its own session's inbox texts, one line each.

Everything printed to stdout reaches Claude as user input, so stdout carries
delivery lines only. Diagnostics go to data_dir()/monitor.log, never to stdout
or stderr. Exits quietly once its claude process is gone.
"""
import os
import re
import sys
import threading
import time
import traceback

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

try:  # a broken or half-written install must still exit 0 silently
    from bridge import config, paths, proc, state
    from bridge.leader import BotWorker
    from bridge.telegram_api import scrub
    _OK = True
except BaseException:
    _OK = False

PREFIX = "Telegram reply from the user [%s]: "
RELOAD_EVERY = 60
RESOLVE_EVERY = 5
RESTART_EVERY = 30
DEAD_AFTER = 2  # failed liveness checks in a row before exiting
LOG_CAP = 256 * 1024
_SECRET_RE = re.compile(r"[0-9a-fA-F]{16}")
_CTRL_RE = re.compile(r"[\x00-\x08\x0a-\x1f\x7f-\x9f]")  # keeps tab (\x09)

_ANCESTORS = None  # our parent chain never changes


_TOKENS = set()  # configured bot tokens, scrubbed from every log line


def _scrub(text):
    text = str(text)
    for tok in _TOKENS:
        if tok:
            text = text.replace(tok, "bot***")
    return scrub(text, None)


def _log(what):
    try:
        p = paths.data_dir() / "monitor.log"
        p.parent.mkdir(parents=True, exist_ok=True)
        mode = "a"
        try:
            if p.stat().st_size > LOG_CAP:
                mode = "w"
        except OSError:
            pass
        with open(p, mode, encoding="utf-8", errors="replace") as f:
            line = _scrub(what)[:2000].replace("\r", " ").replace("\n", " | ")
            f.write("%s pid=%d %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), os.getpid(), line))
    except Exception:
        pass


def _log_exc(where):
    """One line: where, the exception, and the innermost frame."""
    try:
        e = sys.exc_info()[1]
        tb = traceback.extract_tb(e.__traceback__) if e is not None else []
        at = " (%s:%d)" % (os.path.basename(tb[-1].filename), tb[-1].lineno) if tb else ""
        _log("%s: %s: %s%s" % (where, type(e).__name__, e, at))
    except Exception:
        pass


def valid_secret(secret):
    return isinstance(secret, str) and _SECRET_RE.fullmatch(secret) is not None


def format_line(secret, text):
    """One delivery line. Newlines are escaped and other control characters
    dropped, so a message can't fake a second line or a terminal escape."""
    t = str(text).replace("\\", "\\\\").replace("\r", "\\r").replace("\n", "\\n")
    t = t.replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    return PREFIX % secret + _CTRL_RE.sub("", t)


def _own_ancestors():
    global _ANCESTORS
    if not _ANCESTORS:
        _ANCESTORS = list(proc.ancestors(os.getpid()) or [])
    return _ANCESTORS


def _heartbeat(s):
    hb = s.get("heartbeat")
    return hb if isinstance(hb, (int, float)) and not isinstance(hb, bool) else 0


def find_session(cfg, ancestors=None):
    """(ProjectState, session) for the newest session, in any configured project,
    whose claude process is one of our ancestors; None if there is none."""
    anc = _own_ancestors() if ancestors is None else ancestors
    pairs = {(pid, st) for pid, st in anc if st is not None}
    projects = getattr(cfg, "projects", None)
    if not pairs or not isinstance(projects, dict):
        return None
    best = None
    for root in projects:
        st = state.ProjectState(paths.project_id(root))
        for s in st.all_sessions():
            if (s.get("claude_pid"), s.get("claude_start")) not in pairs:
                continue
            if best is None or _heartbeat(s) > _heartbeat(best[1]):
                best = (st, s)
    return best


def _load(cfg_loader):
    """A config, or None when the load failed or came back empty (a missing or
    unreadable projects.json looks like that)."""
    try:
        new = cfg_loader()
    except Exception:
        _log_exc("config load")
        return None
    projects = getattr(new, "projects", None)
    if not isinstance(projects, dict):
        return None
    if not projects and getattr(new, "allowed_user_id", None) is None:
        return None
    for p in projects.values():
        tok = getattr(p, "bot_token", None)
        if isinstance(tok, str):
            _TOKENS.add(tok)
    return new


def _claude_by_name(anc, names_fn):
    """Nearest ancestor whose image name starts with 'claude', or None."""
    try:
        names = names_fn() or {}
        for pid, st in anc:
            if str(names.get(pid, "")).lower().startswith("claude"):
                return (pid, st)
    except Exception:
        _log_exc("names")
    return None


class _Workers:
    def __init__(self, factory, cfg_loader, clock):
        self.factory, self.cfg_loader, self.clock = factory, cfg_loader, clock
        self.running = {}  # root -> (worker, stop event)
        self.started = {}  # root -> clock time of the last start

    def sync(self, cfg):
        projects = getattr(cfg, "projects", None) or {}
        for root in list(self.running):
            if root not in projects:
                self.running.pop(root)[1].set()
                self.started.pop(root, None)
        now = self.clock()
        for root, project in projects.items():
            cur = self.running.get(root)
            try:
                if cur is not None and cur[0].is_alive():
                    continue
                last = self.started.get(root)
                if last is not None and now - last < RESTART_EVERY:
                    continue
                if cur is not None:
                    cur[1].set()
                    self.running.pop(root, None)
                self.started[root] = now
                ev = threading.Event()
                w = self.factory(project, self.cfg_loader, ev)
                self.running[root] = (w, ev)
                w.start()
            except Exception:
                _log_exc("worker " + str(getattr(project, "name", "?")))

    def stop_all(self):
        for _, ev in self.running.values():
            try:
                ev.set()
            except Exception:
                pass


def run(stop, out=sys.stdout, tick=1.0, clock=time.monotonic, cfg_loader=None,
        worker_factory=None, ancestors_fn=None, alive_fn=None, names_fn=None, wait=None):
    """Loop once per tick until `stop` is set or our claude process is gone."""
    cfg_loader = cfg_loader or config.load
    worker_factory = worker_factory or BotWorker
    ancestors_fn = ancestors_fn or proc.ancestors
    alive_fn = alive_fn or proc.is_alive
    names_fn = names_fn or proc.image_names
    wait = wait or stop.wait

    anc = []
    try:
        anc = list(ancestors_fn(os.getpid()) or [])
    except Exception:
        _log_exc("ancestors")
    claude = _claude_by_name(anc, names_fn)  # replaced by the session's pair once found

    workers = _Workers(worker_factory, cfg_loader, clock)
    cfg, loaded, resolved, found, misses = None, None, None, None, 0
    try:
        while not stop.is_set():
            now = clock()
            if loaded is None or now - loaded >= RELOAD_EVERY:
                loaded = now
                cfg = _load(cfg_loader) or cfg
            try:
                workers.sync(cfg)
            except Exception:
                _log_exc("workers")
            try:
                if resolved is None or now - resolved >= RESOLVE_EVERY:
                    resolved = now
                    found = find_session(cfg, anc)
                if found is not None:
                    claude = (found[1].get("claude_pid"), found[1].get("claude_start"))
            except Exception:
                _log_exc("resolve")
            try:
                if claude is not None:
                    misses = 0 if alive_fn(*claude) else misses + 1
                    if misses >= DEAD_AFTER:
                        break  # claude is gone: exit quietly
            except Exception:
                _log_exc("alive")
            try:
                found = _deliver(found, cfg, anc, out)
            except Exception:
                _log_exc("deliver")
            wait(tick)
    finally:
        stop.set()
        workers.stop_all()


def _deliver(found, cfg, anc, out):
    """Print the session's inbox. Reads the secret fresh from the session file;
    re-resolves at once when that file is gone (/clear moved it to a new id).
    Returns the (possibly re-resolved) session."""
    if found is None:
        return None
    st, s = found
    cur = st.get_session(s.get("session_id"))
    if cur is None:
        found = find_session(cfg, anc)
        if found is None:
            return None
        st, cur = found
    if not valid_secret(cur.get("secret")):
        return (st, cur)  # leave the inbox for when a SessionStart sets a secret
    texts = st.take_inbox(cur["session_id"])
    if texts:
        for text in texts:
            out.write(format_line(cur["secret"], text) + "\n")
        out.flush()
    return (st, cur)


if __name__ == "__main__":
    try:
        try:
            sys.stderr = open(os.devnull, "w")  # stderr may be shown to the user too
        except Exception:
            pass
        try:
            sys.stdout.reconfigure(encoding="utf-8", errors="replace", newline="\n",
                                  line_buffering=True)  # LF only: no stray \r in a line
        except Exception:
            pass
        if _OK:
            run(threading.Event())
    except BaseException:
        pass
    finally:
        try:
            sys.stdout.flush()
        except BaseException:
            pass
        os._exit(0)
