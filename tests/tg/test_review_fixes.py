"""Regression tests for the bugs found in the full review (2026-12-01)."""
import io
import os
import time
import unittest
import unittest.mock

import monitor
from bridge import cards, leader, transcripts
from tests.tg.fakes import FakeApi, temp_data_dir
from tests.tg.test_router import add_card, add_session, held, inbox, setup

OLD = time.time() + 3600  # a sweep "now" well past LEFTOVER_AFTER


class LeftoverTests(unittest.TestCase):
    def test_held_text_of_ended_session_becomes_orphan_not_inbox(self):
        with temp_data_dir():
            project, cfg, st = setup()
            add_session(st, "s1")
            card = add_card(st, "s1")
            st.hold("s1", 5, "delete the build dir")
            st.close_card(card, "session ended")
            st.end_session("s1")
            api = FakeApi()
            leader.sweep(st, api, now=OLD, project=project)
            self.assertEqual(inbox(st, "s1"), [])
            self.assertEqual(held(st, "s1"), [])
            self.assertEqual([o["text"] for o in st.orphans()], ["delete the build dir"])
            sent = [p["text"] for m, p in api.calls if m == "sendMessage"]
            self.assertTrue(any(t.startswith("⚠️ Not delivered") for t in sent), sent)
            self.assertFalse((st.dir / "held" / "s1").exists())

    def test_sent_text_of_ended_session_becomes_orphan(self):
        with temp_data_dir():
            project, cfg, st = setup()
            add_session(st, "s1")
            st.deliver("s1", 7, "ok with your recommendation")
            st.end_session("s1")
            leader.sweep(st, FakeApi(), now=OLD, project=project)
            self.assertEqual([o["text"] for o in st.orphans()], ["ok with your recommendation"])
            self.assertEqual(st.take_inbox("s1"), [])  # a later resume can't replay it

    def test_fresh_leftover_waits_for_migration(self):
        with temp_data_dir():
            project, cfg, st = setup()
            st.deliver("gone", 7, "just arrived")
            self.assertEqual(st.orphan_leftovers(now=time.time()), 0)
            self.assertEqual(st.orphan_leftovers(now=OLD), 1)

    def test_live_session_text_untouched(self):
        with temp_data_dir():
            project, cfg, st = setup()
            add_session(st, "s1")
            st.deliver("s1", 7, "hi")
            self.assertEqual(st.orphan_leftovers(now=OLD), 0)
            self.assertEqual(inbox(st, "s1"), ["hi"])


class MonitorWriteFailureTests(unittest.TestCase):
    def test_failed_write_keeps_text(self):
        with temp_data_dir():
            project, cfg, st = setup()
            add_session(st, "s1")
            s = st.get_session("s1")
            st.update_session("s1", secret="0123456789abcdef")
            st.deliver("s1", 1, "first")
            st.deliver("s1", 2, "second")

            class Broken(io.StringIO):
                def write(self, text):
                    raise OSError("pipe closed")

            with self.assertRaises(OSError):
                monitor._deliver((st, s), cfg, [], None, Broken())
            self.assertEqual(st.take_inbox("s1", now=time.time() + 60), ["first", "second"])


class RedactionTests(unittest.TestCase):
    def test_markdown_around_key_does_not_hide_secret(self):
        for text in ("**password**: hunter2", "`password`=`hunter2`", "**Password:** hunter2"):
            body = cards.finished_parts("x", text)[0]
            self.assertNotIn("hunter2", body, text)

    def test_long_reply_keeps_its_real_end(self):
        text = "a " * 15000 + "Which option?\n1. Foo\n2. Bar"
        self.assertEqual(cards.finished_parts("x", text, "r1")[3], [("1", "Foo"), ("2", "Bar")])

    def test_cut_never_leaves_a_partial_secret(self):
        key = "sk-" + "A" * 60
        text = "x" * (cards.REDACT_INPUT_MAX - 20) + " " + key + " tail"
        self.assertNotIn("AAAAAAAAAA", cards.redact(cards.bound(text)))
        text = key + " " + "y " * cards.REDACT_INPUT_MAX
        self.assertNotIn("AAAAAAAAAA", cards.redact(cards.bound_ends(text)))


class SessionSwitchTests(unittest.TestCase):
    def setUp(self):
        from tests.tg.test_topic_lifecycle import setup_project
        self.enterContext(temp_data_dir())
        self.project, self.st = setup_project()

    def test_resume_in_same_process_ends_the_earlier_session(self):
        from tests.tg.test_topic_lifecycle import start
        a = start(self.st, topic=31)
        b = start(self.st, source="resume")
        self.assertIsNone(self.st.get_session(a))
        self.assertIsNotNone(self.st.get_session(b))
        self.assertEqual([r["topic_id"] for r in self.st.ended_topics()], [31])

    def test_clear_drops_the_old_turn_state(self):
        from tests.tg.test_topic_lifecycle import start
        a = start(self.st, topic=31)
        self.st.update_session(a, held_finished={"text": "old reply"}, turn_had_card=True,
                               turn_started_at=1.0, telegram_delivered_at=2.0)
        b = start(self.st, source="clear")
        s = self.st.get_session(b)
        self.assertEqual((s["held_finished"], s["turn_had_card"], s["turn_started_at"],
                          s["telegram_delivered_at"]), (None, False, None, None))
        self.assertEqual(s["topic_id"], 31)

    def test_reply_to_pre_clear_message_goes_to_the_topics_new_session(self):
        from bridge import router
        from tests.tg.test_router import ME, msg
        from tests.tg.test_topic_lifecycle import start
        cfg = __import__("bridge.config", fromlist=["x"]).Config(5, {self.project.root: self.project})
        a = start(self.st, topic=31)
        self.st.put_record("msgmap", 555, {"session_id": a})
        b = start(self.st, source="clear")
        self.st.update_session(b, claude_pid=ME[0], claude_start=ME[1])
        api = FakeApi()
        router.route(self.st, self.project, cfg, msg(9, "go on", user=5, chat=77, thread=31,
                                                     reply_to=555), api)
        self.assertEqual(self.st.take_inbox(b), ["go on"])


class TopicGoneTests(unittest.TestCase):
    def setUp(self):
        from tests.tg.test_topic_lifecycle import setup_project, start
        self.enterContext(temp_data_dir())
        self.project, self.st = setup_project()
        self.sid = start(self.st, topic=31)

    def send(self, error):
        import hook
        from bridge.telegram_api import TelegramError
        api = FakeApi({"sendMessage": [TelegramError(error, 400), {"message_id": 5}],
                       "createForumTopic": [{"message_thread_id": 99}]})
        s = self.st.get_session(self.sid)
        res = hook._send(self.st, self.project, s, api, "hi")
        return res, api, self.st.get_session(self.sid)

    def test_deleted_topic_replaced_and_message_resent(self):
        res, api, s = self.send("Bad Request: message thread not found")
        self.assertEqual(res, {"message_id": 5})
        self.assertEqual(s["topic_id"], 99)
        sends = [p for m, p in api.calls if m == "sendMessage"]
        self.assertEqual([p["message_thread_id"] for p in sends], [31, 99])

    def test_closed_topic_reopened_and_message_resent(self):
        res, api, s = self.send("Bad Request: TOPIC_CLOSED")
        self.assertEqual(res, {"message_id": 5})
        self.assertIn("reopenForumTopic", [m for m, _ in api.calls])
        self.assertEqual(s["topic_id"], 31)

    def test_other_errors_not_retried(self):
        res, api, s = self.send("Bad Request: message is too long")
        self.assertIsNone(res)
        self.assertEqual(len([m for m, _ in api.calls if m == "sendMessage"]), 1)


class ProjectRootTests(unittest.TestCase):
    def test_submodules_are_their_own_projects(self):
        import shutil
        import subprocess
        import tempfile
        from bridge import paths
        if not shutil.which("git"):
            self.skipTest("no git")
        with tempfile.TemporaryDirectory() as d:
            def git(*a, cwd=d):
                subprocess.run(["git", "-c", "protocol.file.allow=always", "-c", "user.name=t",
                                "-c", "user.email=t@t", *a], cwd=cwd, check=True,
                               capture_output=True)
            lib = os.path.join(d, "lib")
            sup = os.path.join(d, "super")
            for r in (lib, sup):
                os.makedirs(r)
                git("init", "-q", cwd=r)
                git("commit", "-q", "--allow-empty", "-m", "x", cwd=r)
            git("submodule", "add", "-q", lib, "a", cwd=sup)
            git("submodule", "add", "-q", lib, "b", cwd=sup)
            ra = paths.project_root(os.path.join(sup, "a"))
            rb = paths.project_root(os.path.join(sup, "b"))
            self.assertNotEqual(ra, rb)
            self.assertTrue(ra.endswith("/super/a"), ra)
            self.assertEqual(paths.project_root(sup), paths._normalise(sup))

    def test_short_and_long_names_give_one_id(self):
        import tempfile
        from bridge import paths
        if os.name != "nt":
            self.skipTest("Windows 8.3 names")
        import ctypes
        with tempfile.TemporaryDirectory() as d:
            long_dir = os.path.join(d, "a long folder name")
            os.makedirs(long_dir)
            buf = ctypes.create_unicode_buffer(32768)
            ctypes.windll.kernel32.GetShortPathNameW(long_dir, buf, len(buf))
            if "~" not in buf.value:
                self.skipTest("8.3 names disabled on this volume")
            self.assertEqual(paths._normalise(buf.value), paths._normalise(long_dir))

    def test_deepest_non_git_root_wins(self):
        import tempfile
        from unittest import mock
        from bridge import config, paths
        with tempfile.TemporaryDirectory() as d:
            outer = paths._normalise(d)
            inner = outer + "/b"
            cfg = config.Config(5, {outer: config.Project(outer, "o", "1:T", 1),
                                    inner: config.Project(inner, "i", "2:T", 1)})
            with mock.patch.object(config, "load", return_value=cfg), \
                    mock.patch.object(paths, "project_root", lambda cwd: inner + "/c"):
                self.assertEqual(config.find_project(inner + "/c").name, "i")


class CleanupTests(unittest.TestCase):
    def test_session_without_start_time_ended_once_its_pid_is_gone(self):
        with temp_data_dir():
            project, cfg, st = setup()
            st.put_session({"session_id": "s1", "claude_pid": 4242, "claude_start": None,
                            "topic_id": 31})
            with unittest.mock.patch.object(leader.proc, "start_time", return_value=None):
                leader._end_dead_sessions(st, 77, 1000.0)
                leader._end_dead_sessions(st, 77, 1000.0 + leader.DEAD_AGAIN_AFTER)
            self.assertIsNone(st.get_session("s1"))

    def test_session_without_start_time_kept_while_pid_exists(self):
        with temp_data_dir():
            project, cfg, st = setup()
            st.put_session({"session_id": "s1", "claude_pid": os.getpid(), "claude_start": None})
            leader._end_dead_sessions(st, 77, 1000.0)
            leader._end_dead_sessions(st, 77, 1000.0 + leader.DEAD_AGAIN_AFTER)
            self.assertIsNotNone(st.get_session("s1"))

    def test_old_claims_pruned(self):
        with temp_data_dir():
            project, cfg, st = setup()
            st.write_claim("c1", {"action": "allow"})
            st.prune(time.time() + 3 * 86400)
            self.assertIsNone(st.read_claim("c1"))


class ConfigWriteTests(unittest.TestCase):
    def test_save_refuses_to_overwrite_unreadable_file(self):
        from bridge import config, paths
        with temp_data_dir():
            f = paths.data_dir() / "projects.json"
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text('{"allowed_user_id": 5, "projects": {"D:/a": {}},}', encoding="utf-8")
            with self.assertRaises(config.ConfigError):
                config.save(config.Config(5, {}))
            self.assertIn('"D:/a"', f.read_text(encoding="utf-8"))  # untouched

    def test_save_keeps_entries_load_skipped(self):
        import json
        from bridge import config, paths
        with temp_data_dir():
            f = paths.data_dir() / "projects.json"
            f.parent.mkdir(parents=True, exist_ok=True)
            bad = {"name": "b", "bot_token": "2:T", "chat_id": "not a number"}
            f.write_text(json.dumps({"allowed_user_id": 5, "projects": {"D:/b": bad}}),
                         encoding="utf-8")
            cfg = config.load()
            self.assertEqual(cfg.projects, {})
            cfg.projects["D:/a"] = config.Project("D:/a", "a", "1:T", 7)
            config.save(cfg)
            saved = json.loads(f.read_text(encoding="utf-8"))["projects"]
            self.assertEqual(saved["D:/b"], bad)
            self.assertEqual(saved["D:/a"]["name"], "a")

    def test_tg_add_refuses_a_token_linked_elsewhere(self):
        import tg
        from bridge import config
        with temp_data_dir():
            config.save(config.Config(5, {"D:/other": config.Project("D:/other", "o", "1:TOK", 7)}))
            out = io.StringIO()
            rc = tg.main(["add"], api_factory=lambda t: FakeApi(), read_secret=lambda _: "1:TOK",
                         wait_seconds=0, cwd=os.getcwd(), out=out)
            self.assertEqual(rc, 1)
            self.assertIn("already linked to o", out.getvalue())


class InstallReplaceTests(unittest.TestCase):
    def test_reinstall_never_removes_hook_and_drops_stale_files(self):
        import tempfile
        from pathlib import Path
        import install
        with tempfile.TemporaryDirectory() as d:
            src, dst = Path(d) / "src", Path(d) / "dst"
            (src / "bridge").mkdir(parents=True)
            (src / "hook.py").write_text("new", encoding="utf-8")
            (src / "bridge" / "a.py").write_text("a", encoding="utf-8")
            (dst / "bridge").mkdir(parents=True)
            (dst / "hook.py").write_text("old", encoding="utf-8")
            (dst / "bridge" / "gone.py").write_text("x", encoding="utf-8")
            (dst / "run-monitor.sh").write_text("kept", encoding="utf-8")
            removed = []
            with unittest.mock.patch.object(install.shutil, "rmtree",
                                            side_effect=lambda *a, **k: removed.append(a)):
                install.replace_tree(src, dst, keep=("run-monitor.sh",))
            self.assertEqual(removed, [])
            got = sorted(p.relative_to(dst).as_posix() for p in dst.rglob("*") if p.is_file())
            self.assertEqual(got, ["bridge/a.py", "hook.py", "run-monitor.sh"])
            self.assertEqual((dst / "hook.py").read_text(encoding="utf-8"), "new")


class LockingTests(unittest.TestCase):
    def test_update_never_brings_back_an_ended_session(self):
        with temp_data_dir():
            project, cfg, st = setup()
            add_session(st, "s1")
            st.end_session("s1")
            self.assertFalse(st.update_session("s1", telegram_delivered_at=1.0))
            self.assertIsNone(st.get_session("s1"))

    def test_concurrent_updates_keep_every_field(self):
        import threading
        with temp_data_dir():
            project, cfg, st = setup()
            add_session(st, "s1")
            threads = [threading.Thread(target=st.update_session, args=("s1",),
                                        kwargs={"f%d" % i: i}) for i in range(20)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
            s = st.get_session("s1")
            self.assertEqual([s.get("f%d" % i) for i in range(20)], list(range(20)))

    def test_lock_fails_open_and_clears_stale(self):
        with temp_data_dir():
            project, cfg, st = setup()
            lock = st.dir / "locks" / "x.lock"
            lock.parent.mkdir(parents=True)
            lock.write_text("")
            os.utime(lock, (1000, 1000))  # left by a crash
            t0 = time.monotonic()
            with st.locked("x"):
                pass
            self.assertLess(time.monotonic() - t0, 1.0)
            self.assertFalse(lock.exists())

    def test_second_creator_does_not_make_another_topic(self):
        import hook
        from tests.tg.test_topic_lifecycle import setup_project, start
        self.enterContext(temp_data_dir())  # setup_project writes projects.json
        project, st = setup_project()
        sid = start(st)
        marker = st.dir / "locks" / ("topic-%s.creating" % sid)
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text("")  # another hook of this session is creating it now
        api = FakeApi({"createForumTopic": [{"message_thread_id": 99}]})
        self.assertEqual(hook._topic(st, project, st.get_session(sid), api), (None, True))
        self.assertNotIn("createForumTopic", [m for m, _ in api.calls])


class LeftoverRiskTests(unittest.TestCase):
    def test_slow_topic_setup_still_posts_the_card_in_general(self):
        import threading
        import hook
        from bridge import waiter
        from tests.tg.test_hook_waiter import (Ticker, claim_on, fixture, run_waiter,
                                                sent_api, setup as wsetup)
        release = threading.Event()

        def slow_topic(st, project, session, api):
            release.wait(5)  # reopen/rename/create taking longer than the slot
            return 31

        with temp_data_dir(), unittest.mock.patch.object(waiter, "NET_TIMEOUT", 0.3):
            project, st, session = wsetup()
            api = sent_api()
            out = run_waiter(fixture("permission_bash.json"), project, st, session, api,
                             Ticker(claim_on(st, 1, {"action": "a", "text": None})),
                             topic_fn=slow_topic, send_fn=hook.send_message)
            release.set()
            sends = [p for m, p in api.calls if m == "sendMessage"]
            self.assertEqual(len(sends), 1)
            self.assertIsNone(sends[0]["message_thread_id"])
            self.assertTrue(out)  # answered: the card went out and was used

    def test_one_completion_closes_one_card(self):
        import hook
        with temp_data_dir():
            project, cfg, st = setup()
            add_session(st, "s1")
            h = hook.input_hash({"command": "ls"})
            a = add_card(st, "s1", input_hash=h)
            b = add_card(st, "s1", input_hash=h)
            card = st.get_card(a)
            hook._tool_done(st, {"tool_name": card["tool_name"], "tool_input": card["tool_input"],
                                 "agent_id": None}, "s1")
            self.assertEqual(sum(st.is_closed(c) for c in (a, b)), 1)

    def test_topic_not_created_without_budget_to_see_the_answer(self):
        import hook
        from tests.tg.test_topic_lifecycle import setup_project, start
        self.enterContext(temp_data_dir())
        project, st = setup_project()
        sid = start(st)
        api = hook._Budgeted(FakeApi({"createForumTopic": [{"message_thread_id": 9}]}),
                             time.time() + 0.5)
        self.assertEqual(hook._topic(st, project, st.get_session(sid), api), (None, True))
        self.assertNotIn("createForumTopic", [m for m, _ in api.api.calls])


class TranscriptTests(unittest.TestCase):
    def test_deep_nesting_is_a_bad_line_not_a_crash(self):
        self.assertIsNone(transcripts._parse_line(b"[" * 100000))


if __name__ == "__main__":
    unittest.main()
