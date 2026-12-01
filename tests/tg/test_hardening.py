"""Task 17b: deferred fixes from the reviews (monitor parent lookup, pending
prompt files, transcripts, stale session files, reopen failures, tg add with a
new token, scrubbing)."""
import contextlib
import io
import json
import os
import shutil
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import hook
import launch
import monitor
import tg
from bridge import accounts, blog, commands, config, leader, lock, paths, state, telegram_api, transcripts
from bridge.telegram_api import TelegramError
from tests.tg.fakes import FakeApi, make_payload, temp_data_dir
from tests.tg.test_topic_lifecycle import (drain, due_now, methods, run, setup_project, start,
                                           stop_from_telegram)

TOKEN = "123456789:" + "A" * 35


class ClaudeByNameTests(unittest.TestCase):
    ANC = [(1, 1), (2, 2), (3, 3), (4, 4)]

    def test_skips_shells_and_terminal_hosts(self):
        skipped = ["bash", "sh", "zsh", "dash", "cmd", "powershell", "pwsh", "conhost", "env",
                   "wsl", "git-bash", "mintty"]
        for name in skipped:
            for spelled in (name, name.upper() + ".EXE", name + ".exe"):
                names = {1: spelled, 2: "node.exe", 3: "claude.exe"}
                self.assertEqual(monitor._claude_by_name(self.ANC, lambda: names), (2, 2), spelled)

    def test_npm_claude_runs_as_node(self):
        names = {1: "bash.exe", 2: "Node.exe", 3: "WindowsTerminal.exe"}
        self.assertEqual(monitor._claude_by_name(self.ANC, lambda: names), (2, 2))

    def test_unknown_names_never_guess(self):
        self.assertIsNone(monitor._claude_by_name(self.ANC, lambda: {}))
        names = {2: "bash.exe", 3: "claude.exe"}  # 1 has no name: skipped, not taken
        self.assertEqual(monitor._claude_by_name(self.ANC, lambda: names), (3, 3))
        self.assertIsNone(monitor._claude_by_name(self.ANC, lambda: {1: "sh", 2: "cmd.exe"}))


class PendingPromptTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(temp_data_dir())
        self.project, self.st = setup_project()

    def startup(self, path):
        p = make_payload("SessionStart", source="startup")
        hook.main(json.dumps(p), {"CLAUDE_CONFIG_DIR": os.getcwd(), "CT_PENDING_PROMPT_FILE": str(path)},
                  api_factory=lambda t: FakeApi(), proc_info=(4242, 1000))
        d = self.st.dir / "inbox" / p["session_id"]
        return [f.read_text(encoding="utf-8") for f in sorted(d.glob("*.txt"))] if d.exists() else []

    def put(self, rel, text="phone words"):
        f = paths.data_dir().joinpath(*rel)
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text, encoding="utf-8")
        return f

    def test_other_data_files_are_never_read_or_deleted(self):
        pid = self.st.dir.name
        for rel in (["projects.json"], [pid, "inbox", "x.txt"], [pid, "pending", "deeper", "x.txt"],
                    [pid, "pending", "x.json"], ["x.txt"], [pid, "x.txt"],
                    ["aaaaaaaaaaaa", "pending", "x.txt"]):  # another project's prompt
            f = self.put(rel) if rel != ["projects.json"] else paths.data_dir() / "projects.json"
            before = f.read_bytes()
            self.assertEqual(self.startup(f), [], rel)
            self.assertEqual(f.read_bytes(), before, rel)

    def test_project_pending_file_is_delivered(self):
        f = self.put([self.st.dir.name, "pending", "job1.txt"])
        self.assertEqual(self.startup(f), ["phone words"])
        self.assertFalse(f.exists())


class LaunchNoticeTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(os.chdir, os.getcwd())  # launch.main changes into the project dir
    def test_batch_claude_prints_where_the_prompt_waits(self):
        data = self.enterContext(temp_data_dir())
        tmp = tempfile.mkdtemp(prefix="ct-launch-")
        self.addCleanup(shutil.rmtree, tmp, True)
        job = Path(tmp) / "job.json"
        job.write_text(json.dumps({"mode": "new", "project_dir": tmp, "config_dir": None,
                                   "prompt": "hi", "project_id": "0123456789ab",
                                   "session_id": None, "created": time.time()}), encoding="utf-8")
        out = io.StringIO()
        order = []
        with mock.patch("shutil.which", return_value="C:/npm/claude.cmd"), \
                mock.patch("subprocess.call", side_effect=lambda *a, **k: order.append(out.getvalue()) or 0), \
                mock.patch("signal.signal"), contextlib.redirect_stdout(out):
            self.assertEqual(launch.main(["--run", str(job)]), 0)
        want = data / "0123456789ab" / "pending" / "job.txt"
        line = ("Your Telegram prompt will arrive once the session starts "
                "(saved in %s for 1 h)." % want)
        self.assertIn(line, order[0])  # printed before claude starts

    def test_exe_claude_prints_nothing(self):
        self.enterContext(temp_data_dir())
        tmp = tempfile.mkdtemp(prefix="ct-launch-")
        self.addCleanup(shutil.rmtree, tmp, True)
        job = Path(tmp) / "job.json"
        job.write_text(json.dumps({"mode": "new", "project_dir": tmp, "config_dir": None,
                                   "prompt": "hi", "project_id": "0123456789ab",
                                   "session_id": None, "created": time.time()}), encoding="utf-8")
        out = io.StringIO()
        with mock.patch("shutil.which", return_value="C:/bin/claude.exe"), \
                mock.patch("subprocess.call", return_value=0), mock.patch("signal.signal"), \
                contextlib.redirect_stdout(out):
            launch.main(["--run", str(job)])
        self.assertEqual(out.getvalue(), "")


class TranscriptTests(unittest.TestCase):
    ROOT = "D:/x/proj"

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ct-tr-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.enterContext(mock.patch.object(accounts, "account_dirs", return_value=[self.tmp]))
        self.enterContext(mock.patch.object(accounts, "account_label", return_value="a@x"))
        transcripts.clear_cache()
        self.addCleanup(transcripts.clear_cache)
        self.now = time.time()

    def write(self, sid, cwd, mtime, folder):
        d = self.tmp / "projects" / folder
        d.mkdir(parents=True, exist_ok=True)
        p = d / (sid + ".jsonl")
        rec = {"type": "user", "cwd": cwd, "message": {"role": "user", "content": "hello " + sid}}
        p.write_text(json.dumps(rec) + "\n", encoding="utf-8")
        os.utime(p, (mtime, mtime))

    def roots(self, table, ok=True):
        def checked(cwd):
            return table.get(cwd, cwd.replace("\\", "/")), ok(cwd) if callable(ok) else ok
        return mock.patch.object(paths, "project_root_checked", side_effect=checked)

    def test_folder_shared_by_two_projects_is_not_excluded(self):
        # "D:\x-proj" and "D:\x\proj" both encode to the folder name "D--x-proj"
        self.write("other", "D:\\x-proj", self.now, "D--x-proj")
        self.write("mine", "D:\\x\\proj", self.now - 10, "D--x-proj")
        with self.roots({"D:\\x\\proj": self.ROOT}):
            got = transcripts.list_conversations(self.ROOT)
        self.assertEqual([c.session_id for c in got], ["mine"])

    def test_root_fallback_after_git_failure_is_not_cached(self):
        self.write("mine", "D:\\x\\proj", self.now, "D--x-proj")
        calls = []
        with self.roots({"D:\\x\\proj": self.ROOT}, ok=lambda cwd: calls.append(cwd) or len(calls) > 1):
            first = transcripts.list_conversations(self.ROOT)
            second = transcripts.list_conversations(self.ROOT)
        self.assertEqual([c.session_id for c in first], ["mine"])  # (the table says so either way)
        self.assertEqual([c.session_id for c in second], ["mine"])
        self.assertEqual(len(calls), 2)  # the failed answer was asked again, the good one kept
        with self.roots({"D:\\x\\proj": self.ROOT}, ok=lambda cwd: calls.append(cwd) or True):
            transcripts.list_conversations(self.ROOT)
        self.assertEqual(len(calls), 2)

    def test_expire_tolerates_keys_removed_meanwhile(self):
        class Racy(dict):
            def items(self):
                snap = list(super().items())
                self.clear()  # another thread expired them first
                return snap
        racy = Racy({"a": ("x", -10_000.0)})
        with mock.patch.object(transcripts, "_ROOTS", racy):
            transcripts._expire(time.monotonic())  # no KeyError
        self.assertEqual(dict(racy), {})


class ResumeTextFailureTests(unittest.TestCase):
    def test_resume_reports_unsaved_text(self):
        self.enterContext(temp_data_dir())
        project, st = setup_project()
        tab = self.enterContext(mock.patch.object(commands, "open_tab"))
        with mock.patch.object(st, "put_resume_text", side_effect=OSError("disk full")):
            text = commands.resume(st, project, "sid-1", str(Path.home() / ".claude"), None, "go on")
        self.assertIn("Couldn't", text)
        tab.assert_not_called()
        self.assertFalse((st.dir / "jobs").exists() and any((st.dir / "jobs").iterdir()))


class StaleSessionFileTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(temp_data_dir())
        self.st = state.ProjectState("p")
        self.st.put_session({"session_id": "a", "topic_id": 5})

    def age(self, p, secs):
        t = time.time() - secs
        os.utime(p, (t, t))

    def test_fresh_tmp_or_unreadable_counts_as_in_use(self):
        d = self.st.dir / "sessions"
        tmp = d / "b.json.tmp-123"
        tmp.write_text("{", encoding="utf-8")
        self.assertTrue(self.st.topic_in_use(9))
        self.age(tmp, 6 * 60)
        self.assertFalse(self.st.topic_in_use(9))
        bad = d / "c.json"
        bad.write_text("{not json", encoding="utf-8")
        self.assertTrue(self.st.topic_in_use(9))
        self.age(bad, 6 * 60)
        self.assertFalse(self.st.topic_in_use(9))
        self.assertTrue(self.st.topic_in_use(5))

    def test_read_error_counts_as_in_use_at_any_age(self):
        bad = self.st.dir / "sessions" / "c.json"
        bad.write_text("{}", encoding="utf-8")
        self.age(bad, 3600)
        real = Path.read_bytes

        def locked(p):
            if p.name == "c.json":
                raise PermissionError("sharing violation")
            return real(p)
        with mock.patch.object(Path, "read_bytes", locked):
            self.assertTrue(self.st.topic_in_use(9))
        self.assertFalse(self.st.topic_in_use(9))

    def test_prune_drops_old_tmp_session_files_only(self):
        d = self.st.dir / "sessions"
        old, new = d / "b.json.tmp-1", d / "c.json.tmp-2"
        for p in (old, new):
            p.write_text("{", encoding="utf-8")
        self.age(old, 2 * 3600)
        self.age(d / "a.json", 3 * 86400)
        self.st.prune(time.time())
        self.assertFalse(old.exists())
        self.assertTrue(new.exists())
        self.assertTrue((d / "a.json").exists())


class ReopenFailureTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(temp_data_dir())
        self.project, self.st = setup_project()
        self.sid = start(self.st, topic=31)
        self.st.set_closed_topic(31, session_id=self.sid, chat_id=77, closed_at=time.time())

    def general(self, api):
        return [p for m, p in api.calls if m == "sendMessage"]

    def test_rights_error_sends_to_general(self):
        for err in (TelegramError("Forbidden: bot is not a member", 403),
                    TelegramError("Bad Request: not enough rights to manage topics", 400),
                    TelegramError("Bad Request: CHAT_ADMIN_REQUIRED", 400)):
            with self.subTest(err=err.description):
                api = stop_from_telegram(self.st, self.sid, FakeApi(responses={"reopenForumTopic": [err]}))
                self.assertEqual(methods(api), ["reopenForumTopic", "sendMessage"])
                self.assertIsNone(self.general(api)[0].get("message_thread_id"))
                self.assertEqual(self.st.get_session(self.sid)["topic_id"], 31)
                self.assertIn("31", self.st.closed_topics())

    def test_three_failures_in_a_row_send_to_general(self):
        # The Finished stays queued after a failed reopen; each retry tries again.
        err = TelegramError("Too Many Requests: retry after 5", 429)
        api = stop_from_telegram(self.st, self.sid, FakeApi(responses={"reopenForumTopic": [err]}))
        self.assertEqual(methods(api), ["reopenForumTopic"])
        self.assertEqual(self.st.get_session(self.sid)["reopen_failures"], 1)
        due_now(self.st)
        api = drain(FakeApi(responses={"reopenForumTopic": [err]}))
        self.assertEqual(methods(api), ["reopenForumTopic"])
        self.assertEqual(self.st.get_session(self.sid)["reopen_failures"], 2)
        due_now(self.st)
        api = drain(FakeApi(responses={"reopenForumTopic": [err]}))
        self.assertEqual(methods(api), ["reopenForumTopic", "sendMessage"])
        self.assertIsNone(self.general(api)[0].get("message_thread_id"))
        self.assertEqual(self.st.get_session(self.sid)["topic_id"], 31)
        self.assertIn("31", self.st.closed_topics())
        api = stop_from_telegram(self.st, self.sid)  # it works again: back in the topic
        self.assertEqual(methods(api), ["reopenForumTopic", "sendMessage"])
        self.assertEqual(self.general(api)[0]["message_thread_id"], 31)
        self.assertEqual(self.st.get_session(self.sid)["reopen_failures"], 0)

    def test_success_resets_the_count(self):
        err = TelegramError("Internal Server Error", 500)
        stop_from_telegram(self.st, self.sid, FakeApi(responses={"reopenForumTopic": [err]}))
        due_now(self.st)
        drain(FakeApi(responses={"reopenForumTopic": [err]}))
        self.assertEqual(self.st.get_session(self.sid)["reopen_failures"], 2)
        due_now(self.st)
        drain()
        self.assertEqual(self.st.get_session(self.sid)["reopen_failures"], 0)


class TgAddNewTokenTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(temp_data_dir())
        self.cwd = tempfile.mkdtemp(prefix="ct-proj-")
        self.addCleanup(shutil.rmtree, self.cwd, True)
        self.root = paths.project_root(self.cwd)
        self.code = "654321"
        self.enterContext(mock.patch.object(tg.secrets, "randbelow", lambda n: int(self.code)))
        self.out = io.StringIO()

    def upd(self, uid, text):
        return {"update_id": uid, "message": {"text": text, "chat": {"id": 4242, "type": "private"},
                                              "from": {"id": 42}}}

    def add(self, api, secrets_):
        it = iter(secrets_)
        tokens = []

        def factory(t):
            tokens.append(t)
            return api
        rc = tg.main(["add"], api_factory=factory, read_secret=lambda p: next(it), wait_seconds=1,
                     cwd=self.cwd, out=self.out)
        return rc, tokens

    def test_new_token_pairs_directly_while_the_old_bot_leads(self):
        config.save(config.Config(42, {self.root: config.Project(self.root, "x", "9:OLD", 4242)}))
        st = state.ProjectState(paths.project_id(self.root))
        st.set_offset(500)  # the old bot's
        held = lock.PollLock(st.dir)
        self.assertTrue(held.try_acquire())  # a worker polls the OLD token
        self.addCleanup(held.release)
        api = FakeApi({"getMe": [{"username": "b"}], "getUpdates": [[self.upd(7, self.code)]]})
        rc, _ = self.add(api, ("123:NEW", "yes"))
        self.assertEqual(rc, 0, self.out.getvalue())
        self.assertEqual(config.load().projects[self.root].bot_token, "123:NEW")
        polls = [p for m, p in api.calls if m == "getUpdates"]
        self.assertEqual(polls[0]["offset"], 0)  # never the old bot's offset
        self.assertEqual(polls[-1]["offset"], 8)  # the code is confirmed, not left for the worker
        self.assertIsNone(st.pairing())

    def test_old_install_without_offset_bot_resets_on_the_new_bot(self):
        config.save(config.Config(42, {self.root: config.Project(self.root, "x", "9:OLD", 4242)}))
        st = state.ProjectState(paths.project_id(self.root))
        st.set_offset(500)  # the old bot's, from before offset_bot was recorded
        api = FakeApi({"getMe": [{"username": "b"}], "getUpdates": [[self.upd(7, self.code)]]})
        rc, _ = self.add(api, ("123:NEW", "yes"))
        self.assertEqual(rc, 0, self.out.getvalue())
        self.assertEqual(st.offset_bot(), "9")  # recorded as the OLD bot's offset
        self.assertEqual(st.get_offset(), 500)  # untouched until the new bot polls

        class Lk:
            def still_leader(self):
                return True

            def heartbeat(self):
                pass
        poll = FakeApi()
        poll.token = "123:NEW"
        project = config.load().projects[self.root]
        leader.poll_once(project, config.load(), poll, Lk(), st)
        self.assertEqual(poll.calls[0][1]["offset"], 0)

    def test_remove_resets_offset_and_its_bot(self):
        config.save(config.Config(42, {self.root: config.Project(self.root, "x", "9:OLD", 4242)}))
        st = state.ProjectState(paths.project_id(self.root))
        st.set_offset(500)
        st.use_bot("9")
        rc = tg.main(["remove"], api_factory=lambda t: FakeApi(), cwd=self.cwd, out=self.out)
        self.assertEqual(rc, 0)
        self.assertEqual(st.get_offset(), 0)
        self.assertIsNone(st.offset_bot())

    def test_token_whitespace_is_removed(self):
        api = FakeApi({"getMe": [{"username": "b"}], "getUpdates": [[self.upd(1, self.code)]]})
        rc, tokens = self.add(api, (" 123:AB C\tD \n",))
        self.assertEqual(rc, 0, self.out.getvalue())
        self.assertEqual(tokens[0], "123:ABCD")
        self.assertEqual(config.load().projects[self.root].bot_token, "123:ABCD")


class OffsetPerBotTests(unittest.TestCase):
    def test_new_bot_starts_from_its_own_updates(self):
        with temp_data_dir():
            st = state.ProjectState("p")
            project = config.Project("D:/x/proj", "proj", "111:OLD", 77)
            cfg = config.Config(5, {project.root: project})

            class Lk:
                def still_leader(self):
                    return True

                def heartbeat(self):
                    pass
            old = FakeApi()
            old.token = "111:OLD"
            leader.poll_once(project, cfg, old, Lk(), st)
            st.set_offset(500)
            leader.poll_once(project, cfg, old, Lk(), st)
            self.assertEqual(old.calls[-1][1]["offset"], 500)  # same bot: offset kept
            new = FakeApi()
            new.token = "222:NEW"
            leader.poll_once(project, cfg, new, Lk(), st)
            self.assertEqual(new.calls[0][1]["offset"], 0)

    def test_worker_rebuilds_api_when_the_token_changes(self):
        import threading
        with temp_data_dir():
            project = config.Project("D:/x/proj", "proj", "111:OLD", 77)
            new_cfg = config.Config(5, {project.root: config.Project(project.root, "proj", "222:NEW", 77)})
            loads = []

            def loader():
                loads.append(1)
                return config.Config(5, {project.root: project}) if len(loads) <= 2 else new_cfg
            stop = threading.Event()
            built = {}

            class Api(FakeApi):
                def call(self, method, **params):
                    if self.token == "222:NEW" or len(self.calls) > 500:
                        stop.set()
                    return super().call(method, **params)

            def factory(tok):
                api = Api()
                api.token = tok
                built[tok] = api
                return api
            t = [0.0]

            def clock():  # every loop reloads the config
                t[0] += 100.0
                return t[0]
            w = leader.BotWorker(project, loader, stop, api_factory=factory, wait=stop.wait,
                                 clock=clock)
            w.start()
            w.join(5)
            stop.set()
            w.join(2)
            self.assertEqual(sorted(built), ["111:OLD", "222:NEW"])
            self.assertEqual(built["222:NEW"].calls[0][0], "getUpdates")


class ScrubTests(unittest.TestCase):
    def test_bot_prefix_is_not_doubled(self):
        self.assertEqual(telegram_api.scrub("url /bot%s/getMe" % TOKEN, TOKEN), "url /bot***/getMe")
        self.assertEqual(telegram_api.scrub("bare %s" % TOKEN, TOKEN), "bare bot***")
        with mock.patch.object(blog, "_TOKENS", {TOKEN}):
            self.assertEqual(blog._scrub("GET /bot%s/x" % TOKEN), "GET /bot***/x")

    def test_no_unused_socket_import(self):
        self.assertFalse(hasattr(telegram_api, "socket"))


if __name__ == "__main__":
    unittest.main()
