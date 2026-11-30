import threading
import time
import unittest
from unittest import mock

from bridge import config, fsutil, leader, lock, router
from bridge.telegram_api import TelegramError
from tests.tg.fakes import FakeApi, temp_data_dir
from tests.tg.test_router import (DEAD, ME, add_card, add_session, held, inbox, msg, setup,
                                  written)


class FakeLock:
    def __init__(self, leader_for=10 ** 9):
        self.left = leader_for
        self.beats = 0

    def still_leader(self):
        self.left -= 1
        return self.left >= 0

    def heartbeat(self):
        self.beats += 1


class PollOnceTests(unittest.TestCase):
    def test_offset_advances_after_routing(self):
        with temp_data_dir():
            project, cfg, st = setup()
            add_session(st, "s1")
            api = FakeApi(responses={"getUpdates": [[msg(10, "a"), msg(11, "b")]]})
            lk = FakeLock()
            n = leader.poll_once(project, cfg, api, lk, st)
            self.assertEqual(n, 2)
            self.assertEqual(api.calls[0], ("getUpdates", {
                "offset": 0, "timeout": 25, "allowed_updates": ["message", "callback_query"]}))
            self.assertEqual(st.get_offset(), 12)
            self.assertEqual(inbox(st, "s1"), ["a", "b"])
            self.assertEqual(lk.beats, 1)

    def test_seen_update_skipped_but_offset_advances(self):
        with temp_data_dir():
            project, cfg, st = setup()
            add_session(st, "s1")
            st.mark_seen(10)
            api = FakeApi(responses={"getUpdates": [[msg(10, "a")]]})
            self.assertEqual(leader.poll_once(project, cfg, api, FakeLock(), st), 0)
            self.assertEqual(inbox(st, "s1"), [])
            self.assertEqual(st.get_offset(), 11)

    def test_lost_leadership_routes_nothing(self):
        with temp_data_dir():
            project, cfg, st = setup()
            add_session(st, "s1")
            lk = lock.PollLock(st.dir)
            self.assertTrue(lk.try_acquire())
            try:
                class BumpApi(FakeApi):
                    def call(self, method, **params):
                        r = super().call(method, **params)
                        fsutil.atomic_write_json(st.dir / "generation", {"n": 999})
                        return r
                api = BumpApi(responses={"getUpdates": [[msg(10, "a")]]})
                before = written(st)
                self.assertEqual(leader.poll_once(project, cfg, api, lk, st), 0)
                self.assertEqual(written(st), before)
                self.assertEqual(st.get_offset(), 0)
                self.assertEqual([c[0] for c in api.calls], ["getUpdates"])
            finally:
                lk.release()

    def test_lost_leadership_mid_batch_routes_nothing_more(self):
        with temp_data_dir():
            project, cfg, st = setup()
            add_session(st, "s1")
            api = FakeApi(responses={"getUpdates": [[msg(10, "a"), msg(11, "b")]]})
            lk = FakeLock(leader_for=1)
            self.assertEqual(leader.poll_once(project, cfg, api, lk, st), 1)
            self.assertEqual(inbox(st, "s1"), ["a"])
            self.assertEqual(st.get_offset(), 11)
            self.assertEqual(lk.beats, 0)

    def test_bad_update_does_not_stop_batch(self):
        with temp_data_dir():
            project, cfg, st = setup()
            add_session(st, "s1")
            api = FakeApi(responses={"getUpdates": [[msg(10, "a"), msg(11, "b")]]})
            real = router.route

            def flaky(st_, p, c, u, a):
                if u["update_id"] == 10:
                    raise RuntimeError("boom")
                return real(st_, p, c, u, a)
            with mock.patch.object(router, "route", flaky):
                leader.poll_once(project, cfg, api, FakeLock(), st)
            self.assertEqual(inbox(st, "s1"), ["b"])
            self.assertEqual(st.get_offset(), 12)


class SweepTests(unittest.TestCase):
    def test_sweep_closes_dead_waiter_card_edits_and_releases(self):
        with temp_data_dir():
            project, cfg, st = setup()
            add_session(st, "s1")
            dead = add_card(st, "s1", waiter=DEAD)
            alive = add_card(st, "s1", waiter=ME)
            unknown = add_card(st, "s1", waiter=(4242, None))
            st.hold("s1", 5, "held text")
            api = FakeApi()
            leader.sweep(st, api)
            self.assertTrue(st.is_closed(dead))
            self.assertEqual(st.get_card(dead)["outcome"], "answered at the terminal")
            self.assertFalse(st.is_closed(alive))
            self.assertFalse(st.is_closed(unknown))
            edits = [p for m, p in api.calls if m == "editMessageText"]
            self.assertEqual(len(edits), 1)
            self.assertEqual(edits[0]["text"], "🔐 Bash\n\nls\n\n→ Answered at the terminal")
            self.assertNotIn("reply_markup", edits[0])
            # two main cards are still open: the text stays held (decision 14)
            self.assertEqual(held(st, "s1"), ["held text"])
            self.assertEqual(inbox(st, "s1"), [])
            st.close_card(alive, "allowed")
            leader.sweep(st, api)
            self.assertEqual(held(st, "s1"), ["held text"])
            st.close_card(unknown, "allowed")
            leader.sweep(st, api)
            self.assertEqual(inbox(st, "s1"), ["held text"])

    def test_sweep_releases_held_once_no_card_is_open(self):
        with temp_data_dir():
            project, cfg, st = setup()
            add_session(st, "s1")
            cid = add_card(st, "s1")
            st.hold("s1", 5, "wait")
            leader.sweep(st, FakeApi())
            self.assertEqual(held(st, "s1"), ["wait"])
            st.close_card(cid, "allowed")
            leader.sweep(st, FakeApi())
            self.assertEqual(inbox(st, "s1"), ["wait"])

    def test_sweep_survives_edit_failure(self):
        with temp_data_dir():
            project, cfg, st = setup()
            add_session(st, "s1")
            cid = add_card(st, "s1", waiter=DEAD)
            leader.sweep(st, FakeApi(fail_with=TelegramError("down")))
            self.assertTrue(st.is_closed(cid))


class BotWorkerTests(unittest.TestCase):
    def wait_until(self, cond, limit=3.0):
        end = time.time() + limit
        while time.time() < end:
            if cond():
                return True
            time.sleep(0.01)
        return False

    def test_stops_cleanly_and_releases_lock(self):
        with temp_data_dir():
            project, cfg, st = setup()
            add_session(st, "s1")
            api = FakeApi(responses={"getUpdates": [[msg(10, "a")]]})
            stop = threading.Event()
            w = leader.BotWorker(project, lambda: cfg, stop, api_factory=lambda t: api,
                                 watchdog=5)
            w.start()
            self.assertTrue(self.wait_until(lambda: inbox(st, "s1") == ["a"]))
            stop.set()
            w.join(3)
            self.assertFalse(w.is_alive())
            other = lock.PollLock(st.dir)
            self.assertTrue(other.try_acquire())
            other.release()

    def test_waits_while_another_leader_holds(self):
        with temp_data_dir():
            project, cfg, st = setup()
            other = lock.PollLock(st.dir)
            self.assertTrue(other.try_acquire())
            try:
                api = FakeApi()
                stop = threading.Event()
                w = leader.BotWorker(project, lambda: cfg, stop, api_factory=lambda t: api)
                w.start()
                time.sleep(0.1)
                stop.set()
                w.join(3)
                self.assertFalse(w.is_alive())
                self.assertEqual(api.calls, [])
            finally:
                other.release()

    def test_backoff_on_409_and_retry_after(self):
        with temp_data_dir():
            project, cfg, st = setup()
            stop = threading.Event()
            waits = []
            api = FakeApi(responses={"getUpdates": [TelegramError("conflict", 409),
                                                    TelegramError("slow", 429, 7)]})

            def fake_wait(s):
                waits.append(s)
                if len([x for x in waits if x >= 1]) >= 2:
                    stop.set()
                return stop.is_set()
            w = leader.BotWorker(project, lambda: cfg, stop, api_factory=lambda t: api,
                                 wait=fake_wait)
            w.start()
            w.join(3)
            self.assertFalse(w.is_alive())
            self.assertEqual([x for x in waits if x >= 1][:2], [60, 7])

    def run_worker(self, project, loader, api, ticks=40, until=None):
        """Runs a worker with a fake clock (every tick is a config reload) and a
        fake wait; stops after `ticks` waits or once until() holds."""
        stop = threading.Event()
        t = [0.0]

        def clock():
            t[0] += 100.0
            return t[0]
        waits = []

        def fake_wait(s):
            waits.append(s)
            if len(waits) >= ticks or (until and until()):
                stop.set()
            return stop.is_set()
        w = leader.BotWorker(project, loader, stop, api_factory=lambda tok: api,
                             wait=fake_wait, clock=clock)
        w.start()
        w.join(5)
        stop.set()
        w.join(2)
        self.assertFalse(w.is_alive())
        return waits

    def test_bad_config_at_start_skips_polling_and_loses_nothing(self):
        with temp_data_dir():
            project, cfg, st = setup()
            add_session(st, "s1")
            seq = [config.Config(None, {}), RuntimeError("sharing violation"),
                   config.Config(None, {})]

            def loader():
                if seq:
                    item = seq.pop(0)
                    if isinstance(item, Exception):
                        raise item
                    return item
                return cfg
            api = FakeApi(responses={"getUpdates": [[msg(10, "a")]]})
            polled_while_bad = []
            real = api.call

            def call(method, **params):
                if method == "getUpdates" and seq:
                    polled_while_bad.append(params)
                return real(method, **params)
            api.call = call
            self.run_worker(project, loader, api, until=lambda: inbox(st, "s1") == ["a"])
            self.assertEqual(polled_while_bad, [])
            self.assertEqual(inbox(st, "s1"), ["a"])

    def test_transient_bad_reload_keeps_leading(self):
        with temp_data_dir():
            project, cfg, st = setup()
            add_session(st, "s1")
            seq = [cfg, config.Config(None, {}), RuntimeError("busy"), config.Config(None, {}),
                   config.Config(None, {})]

            def loader():
                item = seq.pop(0) if seq else cfg
                if isinstance(item, Exception):
                    raise item
                return item
            batches = [[]] * 6 + [[msg(10, "late")]]
            api = FakeApi(responses={"getUpdates": batches})
            self.run_worker(project, loader, api, ticks=200,
                            until=lambda: inbox(st, "s1") == ["late"])
            self.assertEqual(inbox(st, "s1"), ["late"])

    def test_project_removed_only_after_three_good_loads_without_it(self):
        with temp_data_dir():
            project, cfg, st = setup()
            gone = config.Config(5, {})
            calls = []

            def loader():
                calls.append(1)
                return cfg if len(calls) in (1, 3) else gone  # good, gone, good, gone x3
            waits = self.run_worker(project, loader, FakeApi(), ticks=500)
            self.assertLess(len(waits), 500)  # the worker ended by itself
            self.assertEqual(len(calls), 6)

    def test_watchdog_releases_hung_poll(self):
        with temp_data_dir():
            project, cfg, st = setup()
            gate = threading.Event()

            class HangApi(FakeApi):
                def call(self, method, **params):
                    if method == "getUpdates":
                        gate.wait(3)
                    return super().call(method, **params)
            api = HangApi()
            stop = threading.Event()
            w = leader.BotWorker(project, lambda: cfg, stop, api_factory=lambda t: api,
                                 watchdog=0.2)
            w.start()
            try:
                self.assertTrue(self.wait_until(w.watchdog_fired.is_set))
                other = lock.PollLock(st.dir)
                self.assertTrue(other.try_acquire())  # the hung worker gave up the lock
                other.release()
            finally:
                stop.set()
                gate.set()
                w.join(3)
            self.assertFalse(w.is_alive())


if __name__ == "__main__":
    unittest.main()
