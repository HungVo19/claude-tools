"""The leader: the one getUpdates poller per bot (holder of PollLock).

poll_once() reads a batch and routes it; sweep() tidies cards whose waiting
hook is gone; BotWorker is the monitor's long-running thread for one bot. The
PermissionRequest hook also calls poll_once() itself when no leader exists.
"""
import threading
import time

from . import paths, proc, router, state, waiter
from .fsutil import read_json
from .lock import PollLock
from .telegram_api import Api, TelegramError

ALLOWED_UPDATES = ["message", "callback_query"]
ACQUIRE_EVERY = 3
RELOAD_EVERY = 60
BACKOFF = 60
MIN_LOOP = 0.2  # a poll that returns at once (no long-poll) must not spin
PRUNE_EVERY = 60
TERMINAL = "answered at the terminal"

_last_prune = {}


def poll_once(project, cfg, api, lk, st, timeout=25):
    """One getUpdates batch. Returns how many updates were routed."""
    updates = api.call("getUpdates", offset=st.get_offset(), timeout=timeout,
                       allowed_updates=ALLOWED_UPDATES)
    routed = 0
    for u in updates if isinstance(updates, list) else []:
        uid = router._int(u.get("update_id")) if isinstance(u, dict) else None
        if uid is None:
            continue
        if not lk.still_leader():  # someone else leads now: they will route this batch
            return routed
        # The seen/ marker is written BEFORE routing, so a crash after routing can
        # never route the update twice (a second tap or text would be a second
        # action). The accepted cost: a crash between mark_seen and route loses
        # that one update. Outputs are also exclusive-create per update id.
        if st.mark_seen(uid):
            try:
                router.route(st, project, cfg, u, api)
                routed += 1
            except Exception:
                pass  # one bad update must not stop the batch
        st.set_offset(uid + 1)
    lk.heartbeat()
    try:
        sweep(st, api)
    except Exception:
        pass
    return routed


def _edit_terminal(api, card):
    chat, mid, text = card.get("chat_id"), card.get("message_id"), card.get("text")
    if router._int(chat) is None or router._int(mid) is None or not isinstance(text, str):
        return
    router.call(api, "editMessageText", chat_id=chat, message_id=mid,
                text=waiter._outcome_text(text, TERMINAL))


def sweep(st, api, now=None):
    """Close cards whose waiting hook died (answered at the terminal), release
    held text, prune old files. Cheap: one pass over the open cards."""
    for c in st.all_open_cards():
        start = c.get("waiter_start")
        if start is None or proc.is_alive(c.get("waiter_pid"), start):
            continue
        if st.close_card(c["card_id"], TERMINAL):
            _edit_terminal(api, c)
        if isinstance(c.get("session_id"), str):
            st.release_held(c["session_id"])
    for sid in st.held_sessions():  # cards closed by a hook or the waiter itself
        if not st.open_cards(sid, main_only=True):
            st.release_held(sid)
    now = time.time() if now is None else now
    key = str(st.dir)
    if now - _last_prune.get(key, 0) >= PRUNE_EVERY:
        _last_prune[key] = now
        st.prune(now)


class BotWorker(threading.Thread):
    """Leads one bot: acquire the lock (retrying every 3 s), then poll until
    `stop` is set or leadership is lost. A watchdog gives the lock up when no
    poll finished for `watchdog` seconds (sleep, hibernate, a hung socket)."""

    def __init__(self, project, cfg_loader, stop, api_factory=Api, watchdog=90, wait=None,
                 clock=time.monotonic):
        super().__init__(daemon=True, name="tg-bot")
        self.project, self.cfg_loader, self.stop = project, cfg_loader, stop
        self.api_factory, self.watchdog = api_factory, watchdog
        self._wait = wait or stop.wait
        self._clock = clock
        self.st = state.ProjectState(paths.project_id(project.root))
        self.lk = PollLock(self.st.dir)
        self.watchdog_fired = threading.Event()
        self._done = threading.Event()
        self._quiet_until = 0.0

    def run(self):
        dog = threading.Thread(target=self._watch, daemon=True, name="tg-watchdog")
        dog.start()
        try:
            self._loop()
        except BaseException:
            pass
        finally:
            self._done.set()
            self.lk.release()

    def _watch(self):
        step = max(0.01, min(5.0, self.watchdog / 4.0))
        while not self._done.wait(step) and not self.stop.is_set():
            try:
                if not self.lk.held or time.time() < self._quiet_until:
                    continue
                info = read_json(self.lk.dir / "leader.json", {})
                last = info.get("last_poll") if isinstance(info, dict) else None
                if isinstance(last, (int, float)) and time.time() - last > self.watchdog:
                    self.lk.release()
                    self.watchdog_fired.set()
            except Exception:
                pass

    def _pause(self, secs):
        """A deliberate back-off: the watchdog must not count it as a hang."""
        self.lk.heartbeat()
        self._quiet_until = time.time() + secs
        self._wait(secs)
        self._quiet_until = 0.0
        self.lk.heartbeat()

    def _reload(self, cfg, project, api):
        try:
            new = self.cfg_loader()
        except Exception:
            return cfg, project, api
        p = new.projects.get(self.project.root) if new is not None else None
        if p is None:
            return None, None, None  # project removed: stop leading this bot
        if p.bot_token != project.bot_token:
            api = self.api_factory(p.bot_token)
        return new, p, api

    def _loop(self):
        cfg, project = self.cfg_loader(), self.project
        api = self.api_factory(project.bot_token)
        loaded = self._clock()
        while not self.stop.is_set():
            if self._clock() - loaded >= RELOAD_EVERY:
                loaded = self._clock()
                cfg, project, api = self._reload(cfg, project, api)
                if project is None:
                    return
            if not self.lk.held and not self.lk.try_acquire():
                self._wait(ACQUIRE_EVERY)
                continue
            t0 = self._clock()
            try:
                poll_once(project, cfg, api, self.lk, self.st)
            except TelegramError as e:
                if e.retry_after:
                    self._pause(e.retry_after)
                elif e.code in (401, 409):
                    self._pause(BACKOFF)
                else:
                    self._pause(1)
            except Exception:
                self._pause(1)
            else:
                if self._clock() - t0 < MIN_LOOP:
                    self._wait(MIN_LOOP)
            if self.lk.held and not self.lk.still_leader():
                self.lk.release()  # lost leadership: go back to acquiring
