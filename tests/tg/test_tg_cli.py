import io
import json
import os
import tempfile
import threading
import time
import unittest
from unittest import mock

import tg
from bridge import config, lock, outbox, paths, proc, state
from bridge.telegram_api import TelegramError
from tests.tg.fakes import FakeApi, temp_data_dir

TOKEN = "123:SECRETTOKEN"


def upd(uid, text, user=42, chat=4242, ctype="private"):
    return {"update_id": uid, "message": {"text": text, "chat": {"id": chat, "type": ctype},
                                          "from": {"id": user}}}


class Base(unittest.TestCase):
    def setUp(self):
        cm = temp_data_dir()
        self.data = cm.__enter__()
        self.addCleanup(cm.__exit__, None, None, None)
        self.cwd = tempfile.mkdtemp(prefix="ct-proj-")
        self.root = paths.project_root(self.cwd)
        self.out = io.StringIO()
        self.api = None
        self.code = "654321"
        orig = tg.secrets.randbelow
        tg.secrets.randbelow = lambda n: int(self.code)
        self.addCleanup(setattr, tg.secrets, "randbelow", orig)
        self.version = "2.1.332"  # never run the real claude
        self.real_claude_version = getattr(tg, "claude_version", None)
        p = mock.patch.object(tg, "claude_version", lambda: self.version, create=True)
        p.start()
        self.addCleanup(p.stop)

    def run_main(self, argv, api=None, secrets_=(TOKEN,), wait=1):
        api = api or FakeApi({"getMe": [{"username": "my_bot"}]})
        self.api = api
        it = iter(secrets_)
        return tg.main(argv, api_factory=lambda t: api, read_secret=lambda p: next(it),
                       wait_seconds=wait, cwd=self.cwd, out=self.out)

    def text(self):
        return self.out.getvalue()


class AddTests(Base):
    def test_add_never_takes_token_from_argv(self):
        rc = self.run_main(["add", "123:abc"])
        self.assertEqual(rc, 2)
        self.assertIn("the token is asked for at a prompt", self.text())
        self.assertNotIn("123:abc", self.text())
        self.assertEqual(self.api.calls, [])

    def test_add_writes_config_only_after_pairing(self):
        api = FakeApi({"getMe": [{"username": "my_bot"}],
                       "getUpdates": [[upd(10, "000000"), upd(11, self.code)]]})
        rc = self.run_main(["add"], api)
        self.assertEqual(rc, 0)
        cfg = config.load()
        self.assertEqual(cfg.allowed_user_id, 42)
        p = cfg.projects[self.root]
        self.assertEqual((p.chat_id, p.bot_token), (4242, TOKEN))
        self.assertIn("Send this code to @my_bot in Telegram: " + self.code, self.text())
        self.assertNotIn(TOKEN, self.text())
        methods = [c[0] for c in api.calls]
        self.assertIn("deleteWebhook", methods)
        self.assertIn("setMySettings", methods)
        sent = [c for c in api.calls if c[0] == "sendMessage"]
        self.assertTrue(sent[-1][1]["text"].startswith("✅ Paired with"))
        self.assertEqual(state.ProjectState(paths.project_id(self.root)).get_offset(), 12)

    def test_add_timeout_saves_nothing(self):
        api = FakeApi({"getMe": [{"username": "my_bot"}],
                       "getUpdates": [[upd(1, "000000")]]})
        rc = self.run_main(["add"], api)
        self.assertEqual(rc, 1)
        self.assertIn("No code received; nothing was saved.", self.text())
        self.assertFalse((self.data / "projects.json").exists())

    def test_add_rejects_other_user_after_first_pairing(self):
        config.save(config.Config(7, {}))
        api = FakeApi({"getMe": [{"username": "my_bot"}],
                       "getUpdates": [[upd(1, self.code, user=42)]]})
        rc = self.run_main(["add"], api)
        self.assertEqual(rc, 1)
        self.assertNotIn(self.root, config.load().projects)
        replies = [c for c in api.calls if c[0] == "sendMessage"]
        self.assertEqual(replies[0][1]["text"], "This bot is paired to another user.")

    def test_add_ignores_group_chat(self):
        api = FakeApi({"getMe": [{"username": "my_bot"}],
                       "getUpdates": [[upd(1, self.code, ctype="group")]]})
        self.assertEqual(self.run_main(["add"], api), 1)

    def test_bad_token(self):
        api = FakeApi({"getMe": [TelegramError("nope", 401)]})
        rc = self.run_main(["add"], api)
        self.assertEqual(rc, 1)
        self.assertIn("Telegram rejected the token (401: nope)", self.text())
        self.assertNotIn(TOKEN, self.text())

    def test_getme_network_error_is_not_called_a_bad_token(self):
        api = FakeApi({"getMe": [TelegramError("Request failed: proxy refused")]})
        self.assertEqual(self.run_main(["add"], api), 1)
        self.assertNotIn("rejected the token", self.text())
        self.assertIn("Could not reach Telegram: Request failed: proxy refused", self.text())

    def test_getme_other_api_error_shows_code(self):
        api = FakeApi({"getMe": [TelegramError("Bad Gateway", 502)]})
        self.assertEqual(self.run_main(["add"], api), 1)
        self.assertNotIn("rejected the token", self.text())
        self.assertIn("Telegram error (502: Bad Gateway)", self.text())

    def test_topics_failure_is_a_note_not_an_error(self):
        api = FakeApi({"getMe": [{"username": "b"}], "setMySettings": [TelegramError("bad", 400)],
                       "getUpdates": [[upd(1, self.code)]]})
        self.assertEqual(self.run_main(["add"], api), 0)
        self.assertIn("Could not enable topics automatically", self.text())

    def test_replace_prompt(self):
        config.save(config.Config(42, {self.root: config.Project(self.root, "x", "9:OLD", 1)}))
        rc = self.run_main(["add"], secrets_=(TOKEN, "no"))
        self.assertEqual(rc, 1)
        self.assertEqual(config.load().projects[self.root].bot_token, "9:OLD")
        api = FakeApi({"getMe": [{"username": "b"}], "getUpdates": [[upd(1, self.code)]]})
        rc = self.run_main(["add"], api, secrets_=(TOKEN, "yes"))
        self.assertEqual(rc, 0)
        self.assertEqual(config.load().projects[self.root].bot_token, TOKEN)


    def test_relink_keeps_per_project_overrides(self):
        config.save(config.Config(42, {self.root: config.Project(
            self.root, "x", "9:OLD", 1, finished_min_seconds=15, topic_delete_after_seconds=None)}))
        api = FakeApi({"getMe": [{"username": "b"}], "getUpdates": [[upd(1, self.code)]]})
        self.assertEqual(self.run_main(["add"], api, secrets_=(TOKEN, "yes")), 0)
        p = config.load().projects[self.root]
        self.assertEqual(p.bot_token, TOKEN)
        self.assertEqual((p.finished_min_seconds, p.topic_delete_after_seconds), (15, None))


class FailureTests(Base):
    def test_401_ends_early(self):
        api = FakeApi({"getMe": [{"username": "b"}], "getUpdates": [TelegramError("x", 401)]})
        t0 = time.monotonic()
        self.assertEqual(self.run_main(["add"], api, wait=30), 1)
        self.assertLess(time.monotonic() - t0, 5)
        self.assertIn("revoked", self.text())

    def test_409_ends_early(self):
        api = FakeApi({"getMe": [{"username": "b"}], "getUpdates": [TelegramError("x", 409)]})
        self.assertEqual(self.run_main(["add"], api, wait=30), 1)
        self.assertIn("Another program is polling", self.text())

    def test_network_error_shown_on_timeout(self):
        api = FakeApi({"getMe": [{"username": "b"}],
                       "getUpdates": [TelegramError("network down")] * 3})
        self.assertEqual(self.run_main(["add"], api, wait=1), 1)
        self.assertIn("network down", self.text())
        self.assertFalse((self.data / "projects.json").exists())

    def test_reloads_config_after_pairing(self):
        other = config.Project("/other", "other", "9:O", 5)
        test = self

        class Api2(FakeApi):
            def call(self, method, **p):
                if method == "getUpdates":
                    config.save(config.Config(42, {"/other": other}))
                return super().call(method, **p)
        api = Api2({"getMe": [{"username": "b"}], "getUpdates": [[upd(1, self.code)]]})
        self.assertEqual(self.run_main(["add"], api), 0)
        self.assertIn("/other", config.load().projects)
        self.assertIn(self.root, config.load().projects)

    def test_allowed_user_changed_during_wait_aborts(self):
        class Api2(FakeApi):
            def call(self, method, **p):
                if method == "getUpdates":
                    config.save(config.Config(7, {}))
                return super().call(method, **p)
        api = Api2({"getMe": [{"username": "b"}], "getUpdates": [[upd(1, self.code)]]})
        self.assertEqual(self.run_main(["add"], api), 1)
        self.assertNotIn(self.root, config.load().projects)

    def test_ctrl_c_and_unexpected_errors(self):
        def boom(p):
            raise KeyboardInterrupt
        rc = tg.main(["add"], read_secret=boom, cwd=self.cwd, out=self.out)
        self.assertEqual(rc, 1)
        self.assertIn("Cancelled; nothing was saved.", self.text())
        self.out.seek(0)
        self.out.truncate(0)

        def bad(p):
            raise ValueError("secret detail")
        rc = tg.main(["add"], read_secret=bad, cwd=self.cwd, out=self.out)
        self.assertEqual(rc, 1)
        self.assertEqual(self.text().strip(), "Error: ValueError")


class PairLeaderTests(Base):
    def _held(self):
        pid = paths.project_id(self.root)
        st = state.ProjectState(pid)
        holder = lock.PollLock(paths.state_dir(pid))
        self.assertTrue(holder.try_acquire())
        self.addCleanup(holder.release)
        return st

    def test_pair_via_leader_result(self):
        st = self._held()

        def leader():
            for _ in range(100):
                p = st.pairing()
                if p and p.get("code") == "111111":
                    p["result"] = {"user_id": 5, "chat_id": 6}
                    st.set_pairing(p)
                    return
                time.sleep(0.05)
        t = threading.Thread(target=leader)
        t.start()
        proj = config.Project(self.root, "n", TOKEN, None)
        res = tg.pair(proj, FakeApi(), st, "111111", 10)
        t.join()
        self.assertEqual(res, (5, 6))
        self.assertIsNone(st.pairing())

    def test_pair_via_leader_timeout_clears(self):
        st = self._held()
        proj = config.Project(self.root, "n", TOKEN, None)
        self.assertIsNone(tg.pair(proj, FakeApi(), st, "111111", 1.2))
        self.assertIsNone(st.pairing())


class OtherCommands(Base):
    def test_list_without_config_is_friendly(self):
        self.assertEqual(self.run_main(["list"]), 0)
        self.assertIn("No projects linked yet", self.text())

    def test_list_hides_token(self):
        config.save(config.Config(42, {self.root: config.Project(self.root, "proj", TOKEN, None)}))
        self.assertEqual(self.run_main(["list"]), 0)
        self.assertIn("proj", self.text())
        self.assertIn("chat:-", self.text())
        self.assertNotIn(TOKEN, self.text())

    def test_remove(self):
        config.save(config.Config(42, {self.root: config.Project(self.root, "proj", TOKEN, 1)}))
        api = FakeApi()
        self.assertEqual(self.run_main(["remove"], api), 0)
        self.assertEqual(config.load().projects, {})
        self.assertIn(("deleteWebhook", {"drop_pending_updates": True}), api.calls)
        self.assertIn("/setname", self.text())

    def test_remove_unlinked(self):
        self.assertEqual(self.run_main(["remove"]), 1)

    def test_test_command(self):
        config.save(config.Config(42, {self.root: config.Project(self.root, "proj", TOKEN, 99)}))
        api = FakeApi()
        self.assertEqual(self.run_main(["test"], api), 0)
        self.assertEqual(api.calls[0][1]["chat_id"], 99)
        self.assertEqual(api.calls[0][1]["text"], "\U0001F514 Test message from claude-tools")
        api = FakeApi(fail_with=TelegramError("x", 400))
        self.assertEqual(self.run_main(["test"], api), 1)

    def test_version_warning(self):
        config.save(config.Config(42, {self.root: config.Project(self.root, "proj", TOKEN, 99)}))
        self.assertEqual(tg.TESTED_VERSION, "2.1.332")
        self.version = "2.1.400"
        self.assertEqual(self.run_main(["test"], FakeApi()), 0)
        self.assertIn("newer than the tested 2.1.332", self.text())
        self.out = io.StringIO()
        for v in ("2.1.332", "2.0.999", None):
            self.version = v
            self.assertEqual(self.run_main(["test"], FakeApi()), 0)
        self.assertNotIn("newer", self.text())

    def test_claude_version_parses_with_timeout(self):
        calls = []

        def fake_run(argv, **kw):
            calls.append((argv, kw))
            return mock.Mock(returncode=0, stdout="2.1.345 (Claude Code)\n", stderr="")
        with mock.patch.object(tg.subprocess, "run", fake_run), \
                mock.patch.object(tg.shutil, "which", return_value="C:/bin/claude.exe"):
            self.assertEqual(self.real_claude_version(), "2.1.345")
        self.assertEqual(calls[0][0], ["C:/bin/claude.exe", "--version"])
        self.assertEqual(calls[0][1]["timeout"], 5)
        with mock.patch.object(tg.subprocess, "run", side_effect=OSError("gone")):
            self.assertIsNone(self.real_claude_version())

    def test_usage(self):
        self.assertEqual(self.run_main([]), 2)
        self.assertEqual(self.run_main(["bogus"]), 2)


class StatusCommand(Base):
    def setUp(self):
        super().setUp()
        config.save(config.Config(42, {self.root: config.Project(self.root, "proj", TOKEN, 1)}))
        self.st = state.state_for(config.load().projects[self.root])

    def leader(self, **over):
        d = {"pid": os.getpid(), "start": proc.start_time(os.getpid()),
             "generation": 1, "last_poll": time.time(), "version": 1}
        d.update(over)
        d = {k: v for k, v in d.items() if v is not None}
        self.st.dir.mkdir(parents=True, exist_ok=True)
        (self.st.dir / "leader.json").write_text(json.dumps(d), encoding="utf-8")

    def status(self, now=None):
        out = io.StringIO()
        self.assertEqual(tg.cmd_status(out, now), 0)
        return out.getvalue()

    def test_status_no_leader(self):
        text = self.status()
        self.assertIn("proj: leader none", text)
        self.assertIn("outbox 0 waiting", text)
        self.assertIn("last send: none, last error: none", text)
        self.assertNotIn(TOKEN, text)

    @unittest.skipUnless(proc.start_time(os.getpid()) is not None, "needs process info (Windows)")
    def test_status_old_leader_with_waiting_items(self):
        self.leader(version=None)
        outbox.put(self.st, "finished", "s1", text="x")
        text = self.status()
        self.assertIn("old code: restart that session", text)
        self.assertIn("outbox 1 waiting", text)

    @unittest.skipUnless(proc.start_time(os.getpid()) is not None, "needs process info (Windows)")
    def test_status_old_leader_without_items_is_alive(self):
        self.leader(version=None)
        text = self.status()
        self.assertIn("leader alive", text)
        self.assertNotIn("old code", text)

    @unittest.skipUnless(proc.start_time(os.getpid()) is not None, "needs process info (Windows)")
    def test_status_alive_with_oldest_age(self):
        self.leader(last_poll=time.time() + 600)
        outbox.put(self.st, "finished", "s1", text="x")
        text = self.status(now=time.time() + 600)
        self.assertIn("leader alive", text)
        self.assertIn("outbox 1 waiting, oldest 10 min", text)

    @unittest.skipUnless(proc.start_time(os.getpid()) is not None, "needs process info (Windows)")
    def test_status_stale_poll_is_none(self):
        self.leader(last_poll=time.time() - 500)
        self.assertIn("leader none", self.status())

    def test_status_last_send_from_log(self):
        log = paths.data_dir() / "bridge.log"
        pid = self.st.dir.name
        log.write_text(
            "2026-12-01 10:00:00 pid=7 send %s a.json finished abcd1234 ok 5ms attempt=1\n"
            "2026-12-01 10:00:01 pid=7 send other-id b.json finished abcd1234 ok 5ms attempt=1\n"
            "2026-12-01 10:00:02 pid=7 send %s c.json nudge abcd1234 retry 9ms attempt=2 boom\n"
            "2026-12-01 10:00:03 pid=7 something else\n" % (pid, pid), encoding="utf-8")
        text = self.status()
        self.assertIn("last send: send %s c.json nudge abcd1234 retry 9ms attempt=2 boom, "
                      "last error: send %s c.json nudge abcd1234 retry 9ms attempt=2 boom"
                      % (pid, pid), text)
        self.assertNotIn("a.json", text)

    def test_status_last_error_is_latest_not_ok_line(self):
        log = paths.data_dir() / "bridge.log"
        pid = self.st.dir.name
        log.write_text(
            "2026-12-01 10:00:00 pid=7 send %s a.json card abcd1234 retry 5ms attempt=1 net\n"
            "2026-12-01 10:00:01 pid=7 send %s b.json finished abcd1234 dropped:error 5ms"
            " attempt=1 Bad Request: chat not found\n"
            "2026-12-01 10:00:02 pid=7 send other-id x.json nudge abcd1234 expired 0ms attempt=0\n"
            "2026-12-01 10:00:03 pid=7 send %s c.json nudge abcd1234 ok 9ms attempt=1\n"
            % (pid, pid, pid), encoding="utf-8")
        text = self.status()
        self.assertIn("last send: send %s c.json nudge abcd1234 ok 9ms attempt=1, "
                      "last error: send %s b.json finished abcd1234 dropped:error 5ms attempt=1"
                      " Bad Request: chat not found" % (pid, pid), text)
        self.assertNotIn("x.json", text)

    def test_status_ok_only_log_has_no_last_error(self):
        log = paths.data_dir() / "bridge.log"
        pid = self.st.dir.name
        log.write_text("2026-12-01 10:00:03 pid=7 send %s c.json nudge abcd1234 ok 9ms"
                       " attempt=1\n" % pid, encoding="utf-8")
        self.assertIn("attempt=1, last error: none", self.status())

    def test_status_dispatch_and_usage(self):
        self.assertEqual(self.run_main(["status"]), 0)
        self.assertIn("proj:", self.text())
        self.assertEqual(self.run_main(["status", "x"]), 2)
        self.assertIn("status", tg.USAGE)

    def test_status_corrupt_leader_still_prints(self):
        self.st.dir.mkdir(parents=True, exist_ok=True)
        leader = self.st.dir / "leader.json"
        for body in ("[1, 2]", "{not json", json.dumps({"pid": os.getpid(), "start": 1,
                                                       "last_poll": "garbage"})):
            leader.write_text(body, encoding="utf-8")
            self.assertIn("proj: leader none", self.status())

    def test_status_no_projects(self):
        config.save(config.Config(42, {}))
        self.assertIn("No projects linked yet", self.status())


if __name__ == "__main__":
    unittest.main()
