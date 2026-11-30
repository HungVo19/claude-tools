import json
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from bridge import accounts, commands, router
from tests.tg.fakes import FakeApi, temp_data_dir
from tests.tg.test_router import add_session, answers, cb, msg, sent, setup

HOME_CLAUDE = Path.home() / ".claude"
BREAKAWAY = 0x01000000
FLAGS = 0x00000008 | BREAKAWAY | 0x00000200  # DETACHED_PROCESS | BREAKAWAY | NEW_PROCESS_GROUP
CONSOLE_FLAGS = 0x00000010 | 0x00000200 | BREAKAWAY  # CREATE_NEW_CONSOLE | NEW_PROCESS_GROUP | BREAKAWAY


def jobs(st):
    d = st.dir / "jobs"
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(d.glob("*.json"))] \
        if d.exists() else []


class _Accounts:
    """Patches the account list: ~/.claude (a@x) plus any extra dirs."""

    def __init__(self, test, *extra):
        self.dirs = [HOME_CLAUDE] + [Path(e) for e in extra]
        labels = {os.path.normcase(str(HOME_CLAUDE)): "a@x"}
        for i, e in enumerate(extra):
            labels[os.path.normcase(str(e))] = "%s@x" % "bcd"[i]
        test.enterContext(mock.patch.object(accounts, "account_dirs", return_value=self.dirs))
        test.enterContext(mock.patch.object(
            accounts, "account_label", side_effect=lambda d: labels[os.path.normcase(str(d))]))
        self.tab = test.enterContext(mock.patch.object(commands, "open_tab"))


class NewTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(temp_data_dir())
        self.project, self.cfg, self.st = setup()
        self.other = os.path.join(tempfile.gettempdir(), "ct-acct2")
        self.api = FakeApi()

    def route(self, update):
        router.route(self.st, self.project, self.cfg, update, self.api)

    def test_new_with_one_account_writes_job(self):
        acc = _Accounts(self)
        self.route(msg(1, "/new say hi"))
        [job] = jobs(self.st)
        self.assertEqual(job["mode"], "new")
        self.assertEqual(job["project_dir"], self.project.root)
        self.assertEqual(job["project_id"], self.st.dir.name)
        self.assertIsNone(job["config_dir"])
        self.assertEqual(job["prompt"], "say hi")
        self.assertIsNone(job["session_id"])
        self.assertLess(abs(job["created"] - time.time()), 60)
        acc.tab.assert_called_once()
        path, project = acc.tab.call_args[0]
        self.assertEqual(json.loads(Path(path).read_text(encoding="utf-8")), job)
        self.assertIs(project, self.project)
        self.assertEqual(sent(self.api)[-1]["text"], "▶ Starting a new session in proj (a@x)…")

    def test_new_without_prompt_and_long_prompt(self):
        _Accounts(self)
        self.route(msg(1, "/new"))
        self.route(msg(2, "/new@SomeBot " + "x" * 5000))
        self.assertEqual([j["prompt"] for j in jobs(self.st)].count(""), 1)
        self.assertIn("x" * 4000, [j["prompt"] for j in jobs(self.st)])

    def test_new_keeps_multiline_prompt(self):
        _Accounts(self)
        self.route(msg(1, "/new line one\n  line two"))
        self.assertEqual(jobs(self.st)[0]["prompt"], "line one\n  line two")

    def test_new_with_two_accounts_shows_picker(self):
        acc = _Accounts(self, self.other)
        self.st.add_account(self.other)  # used by this project: listed first
        self.route(msg(1, "/new say hi"))
        acc.tab.assert_not_called()
        self.assertEqual(jobs(self.st), [])
        m = sent(self.api)[-1]
        rows = m["reply_markup"]["inline_keyboard"]
        self.assertEqual([r[0]["text"] for r in rows], ["b@x", "(currently a@x)"])
        ref = rows[0][0]["callback_data"].split(":")[0]
        self.assertEqual([r[0]["callback_data"] for r in rows], [ref + ":n0", ref + ":n1"])
        rec = self.st.get_record("refs", ref)
        created = rec.pop("created")
        self.assertLess(abs(created - time.time()), 60)
        self.assertEqual(rec, {"type": "new", "prompt": "say hi",
                               "dirs": [self.other, str(HOME_CLAUDE)]})

    def picker(self, *extra):
        acc = _Accounts(self, self.other, *extra)
        self.route(msg(1, "/new say hi"))
        return acc, sent(self.api)[-1]["reply_markup"]["inline_keyboard"][0][0]["callback_data"][:12]

    def test_picker_expires_after_ten_minutes(self):
        acc, ref = self.picker()
        rec = self.st.get_record("refs", ref)
        rec["created"] = time.time() - 601
        self.st.put_record("refs", ref, rec)
        self.route(cb(2, ref + ":n0"))
        acc.tab.assert_not_called()
        self.assertEqual(jobs(self.st), [])
        self.assertEqual(answers(self.api)[-1], "Expired — send /new again")
        self.assertIsNone(self.st.get_record("refs", ref))

    def test_picker_refuses_account_no_longer_present(self):
        acc, ref = self.picker()
        acc.dirs.remove(Path(self.other))  # same list object account_dirs() returns
        self.route(cb(2, ref + ":n1"))  # n1 is the other account (none used yet: ~/.claude first)
        acc.tab.assert_not_called()
        self.assertEqual(jobs(self.st), [])
        self.assertIn("no longer", answers(self.api)[-1])

    def test_account_buttons_order(self):
        _Accounts(self, self.other, "D:/acct3")
        self.st.add_account("D:/acct3")
        self.assertEqual([lbl for _, lbl in commands.account_buttons(self.st)],
                         ["c@x", "(currently a@x)", "b@x"])

    def test_picker_ref_round_trips(self):
        acc = _Accounts(self, self.other)
        self.route(msg(1, "/new say hi"))
        ref = sent(self.api)[-1]["reply_markup"]["inline_keyboard"][0][0]["callback_data"][:12]
        self.route(cb(2, ref + ":n1"))
        [job] = jobs(self.st)
        self.assertEqual((job["config_dir"], job["prompt"]), (self.other, "say hi"))
        acc.tab.assert_called_once()
        self.assertIsNone(self.st.get_record("refs", ref))
        texts = [p.get("text") for _, p in self.api.calls if _ in ("sendMessage", "editMessageText")]
        self.assertIn("▶ Starting a new session in proj (b@x)…", texts)
        self.route(cb(3, ref + ":n0"))  # stale picker: nothing more starts
        self.assertEqual(len(jobs(self.st)), 1)

    def test_picker_home_account_and_bad_index(self):
        _Accounts(self, self.other)
        self.route(msg(1, "/new"))
        ref = sent(self.api)[-1]["reply_markup"]["inline_keyboard"][0][0]["callback_data"][:12]
        self.route(cb(2, ref + ":n7"))
        self.assertEqual(jobs(self.st), [])
        self.assertIsNotNone(self.st.get_record("refs", ref))
        self.route(cb(3, ref + ":n0"))
        self.assertIsNone(jobs(self.st)[0]["config_dir"])

    def test_tab_failure_removes_job(self):
        acc = _Accounts(self)
        acc.tab.side_effect = OSError("no terminal")
        self.route(msg(1, "/new hi"))
        self.assertEqual(jobs(self.st), [])
        self.assertIn("Couldn't", sent(self.api)[-1]["text"])

    def test_orphan_start_new_session_uses_orphan_text(self):
        acc = _Accounts(self)
        self.route(msg(1, "lost words"))
        ref = sent(self.api)[0]["reply_markup"]["inline_keyboard"][0][0]["callback_data"][:12]
        self.route(cb(2, ref + ":n"))
        [job] = jobs(self.st)
        self.assertEqual(job["prompt"], "lost words")
        acc.tab.assert_called_once()
        self.assertEqual(self.st.orphans(), [])
        self.assertIsNone(self.st.get_record("refs", ref))

    def test_orphan_start_new_session_with_picker(self):
        _Accounts(self, self.other)
        self.route(msg(1, "lost words"))
        ref = sent(self.api)[0]["reply_markup"]["inline_keyboard"][0][0]["callback_data"][:12]
        self.route(cb(2, ref + ":n"))
        rows = sent(self.api)[-1]["reply_markup"]["inline_keyboard"]
        new_ref = rows[0][0]["callback_data"][:12]
        self.assertEqual(self.st.get_record("refs", new_ref)["prompt"], "lost words")
        self.route(cb(3, new_ref + ":n0"))
        self.assertEqual(jobs(self.st)[0]["prompt"], "lost words")


class SessionsAndHelpTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(temp_data_dir())
        self.project, self.cfg, self.st = setup()
        self.api = FakeApi()

    def route(self, update):
        router.route(self.st, self.project, self.cfg, update, self.api)

    def test_sessions_lists_live_sessions(self):
        add_session(self.st, "s1", topic=10, title="one")
        add_session(self.st, "s2", title="two")
        add_session(self.st, "s3", alive=False, title="dead")
        self.route(msg(1, "/sessions"))
        text = sent(self.api)[-1]["text"]
        self.assertIn("me@x / one", text)
        self.assertIn("me@x / two — no topic", text)
        self.assertNotIn("dead", text)

    def test_sessions_none(self):
        self.route(msg(1, "/sessions"))
        self.assertEqual(sent(self.api)[-1]["text"], "No open sessions for proj.")

    def test_help_and_start(self):
        self.route(msg(1, "/help"))
        self.route(msg(2, "/start"))
        for m in sent(self.api):
            for c in ("/new [prompt]", "/sessions", "/continue", "/resume", "/help"):
                self.assertIn(c, m["text"])
            self.assertIn("coming soon", m["text"])
            self.assertIn("proj", m["text"])

    def test_continue_and_unknown(self):
        self.route(msg(1, "/continue"))
        self.route(msg(2, "/bogus"))
        texts = [m["text"] for m in sent(self.api)]
        self.assertIn("coming soon", texts[0].lower())
        self.assertIn("/help", texts[1])


class OpenTabTests(unittest.TestCase):
    def setUp(self):
        self.project = setup()[0]
        self.job = Path(tempfile.gettempdir()) / "job.json"
        self.calls = []

    def launcher(self, fail=0):
        def run(args, **kw):
            self.calls.append((args, kw))
            if len(self.calls) <= fail:
                raise OSError("breakaway refused")
            return mock.Mock()
        return run

    def tail(self):
        return [commands.real_python(), str(commands.LAUNCH), "--run", str(self.job)]

    def test_wt_args_are_a_list(self):
        with mock.patch("shutil.which", side_effect=lambda n: "C:/wt.exe" if n == "wt.exe" else None):
            commands.open_tab(self.job, self.project, launcher=self.launcher())
        [(args, kw)] = self.calls
        self.assertEqual(args, ["C:/wt.exe", "new-tab", "-d", self.project.root,
                                "--title", "proj"] + self.tail())
        self.assertEqual(kw["creationflags"], FLAGS)
        self.assertNotIn("shell", kw)
        self.assertTrue(commands.LAUNCH.is_absolute())
        self.assertTrue((commands.LAUNCH.parent / "monitor.py").exists())

    def test_breakaway_oserror_retried_without_it(self):
        with mock.patch("shutil.which", return_value="C:/wt.exe"):
            commands.open_tab(self.job, self.project, launcher=self.launcher(fail=1))
        self.assertEqual([kw["creationflags"] for _, kw in self.calls], [FLAGS, FLAGS & ~BREAKAWAY])
        self.assertEqual(self.calls[0][0], self.calls[1][0])

    def test_second_failure_raises(self):
        with mock.patch("shutil.which", return_value="C:/wt.exe"):
            with self.assertRaises(OSError):
                commands.open_tab(self.job, self.project, launcher=self.launcher(fail=2))

    def test_no_wt_opens_new_console_without_cmd(self):
        with mock.patch("shutil.which", return_value=None):
            commands.open_tab(self.job, self.project, launcher=self.launcher())
        [(args, kw)] = self.calls
        self.assertEqual(args, self.tail())
        self.assertEqual(kw["creationflags"], CONSOLE_FLAGS)
        for k in ("stdin", "stdout", "stderr", "shell"):
            self.assertNotIn(k, kw)  # the new console's own handles, never ours

    def test_no_wt_breakaway_oserror_retried_without_it(self):
        with mock.patch("shutil.which", return_value=None):
            commands.open_tab(self.job, self.project, launcher=self.launcher(fail=1))
        self.assertEqual([kw["creationflags"] for _, kw in self.calls],
                         [CONSOLE_FLAGS, CONSOLE_FLAGS & ~BREAKAWAY])

    def test_default_launcher_is_popen_never_real(self):
        with mock.patch("subprocess.Popen") as popen, \
                mock.patch("shutil.which", return_value="C:/wt.exe"):
            commands.open_tab(self.job, self.project)
        popen.assert_called_once()
        self.assertEqual(popen.call_args[1]["stdout"], subprocess.DEVNULL)


if __name__ == "__main__":
    unittest.main()
