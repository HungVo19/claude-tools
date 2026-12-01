import json
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from bridge import accounts, commands, config, router, transcripts
from tests.tg.fakes import FakeApi, temp_data_dir
from tests.tg.test_router import add_session, answers, cb, inbox, msg, sent, setup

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
            self.assertNotIn("coming soon", m["text"])
            self.assertIn("proj", m["text"])

    def test_unknown(self):
        self.route(msg(2, "/bogus"))
        self.assertIn("/help", sent(self.api)[-1]["text"])

def conv(i, cwd, config_dir=None, title=None, ago=3600 * 2):
    return transcripts.Conversation(
        session_id="sid-%d" % i, config_dir=str(config_dir or HOME_CLAUDE), account="b@x" if config_dir else "a@x",
        cwd=cwd, mtime=time.time() - ago - i, title=title if title is not None else "Talk %d" % i)


class ConversationTests(unittest.TestCase):
    """/continue and /resume over a patched conversation list."""

    def setUp(self):
        self.enterContext(temp_data_dir())
        self.project, self.cfg, self.st = setup()
        self.api = FakeApi()
        self.cwd = tempfile.mkdtemp(prefix="ct-conv-")
        self.addCleanup(os.rmdir, self.cwd)
        self.other = os.path.join(tempfile.gettempdir(), "ct-acct2")
        self.acc = _Accounts(self, self.other)
        self.convs = []
        self.listed = self.enterContext(mock.patch.object(
            transcripts, "list_conversations",
            side_effect=lambda root, limit=5, offset=0: self.convs[offset:offset + limit]))

    def route(self, update):
        router.route(self.st, self.project, self.cfg, update, self.api)

    def last_markup(self):
        for m, p in reversed(self.api.calls):
            if p.get("reply_markup"):
                return p["reply_markup"]["inline_keyboard"]
        return None

    def edits(self):
        return [p for m, p in self.api.calls if m == "editMessageText"]

    def test_continue_none(self):
        self.route(msg(1, "/continue"))
        self.assertEqual(sent(self.api)[-1]["text"], "No earlier conversations for proj.")
        self.assertEqual(self.listed.call_args[0][0], self.project.root)

    def test_continue_confirm_then_job(self):
        self.convs = [conv(0, self.cwd, self.other, title="Fix the bug"), conv(1, self.cwd)]
        self.route(msg(1, "/continue"))
        m = sent(self.api)[-1]
        self.assertEqual(m["text"], 'Continue "Fix the bug" (b@x, 2 h ago)?')
        rows = m["reply_markup"]["inline_keyboard"]
        ref = rows[0][0]["callback_data"][:12]
        self.assertEqual([r[0]["text"] for r in rows], ["Continue", "Cancel"])
        self.assertEqual([r[0]["callback_data"] for r in rows], [ref + ":c", ref + ":x"])
        rec = self.st.get_record("refs", ref)
        self.assertLess(abs(rec.pop("created") - time.time()), 60)
        self.assertEqual(rec, {"type": "continue", "session_id": "sid-0", "config_dir": self.other,
                               "cwd": self.cwd, "text": ""})
        self.acc.tab.assert_not_called()
        self.route(cb(2, ref + ":c"))
        [job] = jobs(self.st)
        self.assertEqual(job["mode"], "resume")
        self.assertEqual(job["session_id"], "sid-0")
        self.assertEqual(job["project_dir"], self.cwd)
        self.assertEqual(job["config_dir"], self.other)
        self.assertEqual(job["project_id"], self.st.dir.name)
        self.assertLess(abs(job["created"] - time.time()), 60)
        self.acc.tab.assert_called_once()
        path, project = self.acc.tab.call_args[0]
        self.assertEqual(json.loads(Path(path).read_text(encoding="utf-8")), job)
        self.assertIs(project, self.project)
        self.assertTrue(answers(self.api)[-1].startswith("▶ Resuming"))
        self.assertTrue(self.edits()[-1]["text"].startswith("▶ Resuming"))
        self.assertIsNone(self.st.get_record("refs", ref))
        self.assertEqual(inbox(self.st, "sid-0"), [])
        self.route(cb(3, ref + ":c"))  # second tap: nothing more starts
        self.assertEqual(len(jobs(self.st)), 1)

    def test_continue_home_account_has_no_config_dir(self):
        self.convs = [conv(0, self.cwd)]
        self.route(msg(1, "/continue"))
        self.route(cb(2, self.last_markup()[0][0]["callback_data"]))
        self.assertIsNone(jobs(self.st)[0]["config_dir"])

    def pending_text(self, sid):
        p = self.st.dir / "pending" / ("resume-%s.txt" % sid)
        return p.read_text(encoding="utf-8") if p.exists() else None

    def test_continue_with_text_parks_it_for_session_start(self):
        self.convs = [conv(0, self.cwd)]
        self.route(msg(1, "/continue  and then add tests\nplease"))
        ref = self.last_markup()[0][0]["callback_data"][:12]
        self.assertEqual(self.st.get_record("refs", ref)["text"], "and then add tests\nplease")
        self.assertIsNone(self.pending_text("sid-0"))  # nothing until Continue is tapped
        self.route(cb(2, ref + ":c"))
        self.assertEqual(self.pending_text("sid-0"), "and then add tests\nplease")
        self.assertEqual(inbox(self.st, "sid-0"), [])  # never straight into the inbox
        self.assertEqual(self.st.take_resume_text("sid-0"), "and then add tests\nplease")
        self.assertIsNone(self.st.take_resume_text("sid-0"))

    def test_continue_without_text_drops_stale_text(self):
        self.st.put_resume_text("sid-0", "old words")
        self.convs = [conv(0, self.cwd)]
        self.route(msg(1, "/continue"))
        self.route(cb(2, self.last_markup()[0][0]["callback_data"]))
        self.assertIsNone(self.pending_text("sid-0"))

    def test_continue_skips_open_newest(self):
        add_session(self.st, "sid-0", topic=10)
        self.convs = [conv(0, self.cwd), conv(1, self.cwd, title="Second")]
        self.route(msg(1, "/continue"))
        self.assertTrue(sent(self.api)[-1]["text"].startswith('Continue "Second"'))
        self.assertEqual(self.listed.call_args[1].get("limit"), 10)

    def test_double_resume_refused_while_opening(self):
        self.convs = [conv(0, self.cwd), conv(1, self.cwd)]
        self.route(msg(1, "/resume"))
        rows = self.last_markup()
        self.route(msg(2, "/resume"))
        rows2 = self.last_markup()
        self.route(cb(3, rows[0][0]["callback_data"]))
        self.assertEqual(len(jobs(self.st)), 1)
        self.route(cb(4, rows2[0][0]["callback_data"]))  # the same conversation from another list
        self.assertTrue(answers(self.api)[-1].startswith("Already opening"))
        self.route(msg(5, "/continue"))
        self.assertTrue(sent(self.api)[-1]["text"].startswith("Already opening"))
        self.assertEqual(len(jobs(self.st)), 1)
        rec = self.st.get_record("resuming", "sid-0")
        rec["created"] = time.time() - 61  # a minute later the marker no longer blocks
        self.st.put_record("resuming", "sid-0", rec)
        self.route(cb(6, rows2[0][0]["callback_data"]))
        self.assertEqual(len(jobs(self.st)), 2)

    def test_continue_cancel(self):
        self.convs = [conv(0, self.cwd)]
        self.route(msg(1, "/continue hi"))
        ref = self.last_markup()[0][0]["callback_data"][:12]
        self.route(cb(2, ref + ":x"))
        self.assertEqual(jobs(self.st), [])
        self.assertIsNone(self.st.get_record("refs", ref))
        self.assertEqual(self.edits()[-1]["text"], "Cancelled")
        self.assertEqual(inbox(self.st, "sid-0"), [])

    def test_continue_open_conversation_refused(self):
        add_session(self.st, "sid-0", topic=10, title="the talk")
        self.convs = [conv(0, self.cwd)]
        self.route(msg(1, "/continue"))
        text = sent(self.api)[-1]["text"]
        self.assertTrue(text.startswith("Already open — reply in its topic"), text)
        self.assertIn("the talk", text)
        self.assertIsNone(sent(self.api)[-1].get("reply_markup"))

    def test_already_open_links_topic_in_supergroup(self):
        self.project = config.Project("D:/x/proj", "proj", "123:TOK", -1001234567)
        self.cfg = config.Config(5, {self.project.root: self.project})
        add_session(self.st, "sid-0", topic=10)
        self.convs = [conv(0, self.cwd)]
        commands.handle(self.st, self.project, self.cfg, msg(1, "/continue", chat=-1001234567)["message"],
                        self.api)
        self.assertIn("https://t.me/c/1234567/10", sent(self.api)[-1]["text"])

    def test_resume_open_conversation_refused(self):
        self.convs = [conv(0, self.cwd), conv(1, self.cwd)]
        self.route(msg(1, "/resume"))
        rows = self.last_markup()
        add_session(self.st, "sid-1", topic=10, title="opened meanwhile")
        self.route(cb(2, rows[1][0]["callback_data"]))
        self.assertEqual(jobs(self.st), [])
        self.acc.tab.assert_not_called()
        self.assertTrue(answers(self.api)[-1].startswith("Already open"))

    def test_dead_session_record_is_not_open(self):
        add_session(self.st, "sid-0", alive=False)
        self.convs = [conv(0, self.cwd)]
        self.route(msg(1, "/continue"))
        self.assertTrue(sent(self.api)[-1]["text"].startswith("Continue"))

    def test_resume_lists_five_and_resumes(self):
        self.convs = [conv(i, self.cwd, ago=600) for i in range(5)]
        self.convs[2] = conv(2, self.cwd, self.other, title="T" * 80, ago=600)
        self.route(msg(1, "/resume"))
        rows = self.last_markup()
        self.assertEqual(len(rows), 5)
        ref = rows[0][0]["callback_data"][:12]
        self.assertEqual([r[0]["callback_data"] for r in rows], [ref + ":r%d" % i for i in range(5)])
        self.assertEqual(rows[0][0]["text"], "Talk 0 · a@x · 10 min ago")
        long_label = rows[2][0]["text"]
        self.assertTrue(long_label.endswith(" · b@x · 10 min ago"), long_label)
        self.assertLessEqual(len(long_label.encode("utf-16-le")) // 2, 64)
        rec = self.st.get_record("refs", ref)
        self.assertEqual(rec["type"], "resume")
        self.assertEqual(rec["offset"], 0)
        self.assertEqual(rec["items"][2], {"session_id": "sid-2", "config_dir": self.other,
                                           "cwd": self.cwd})
        self.route(cb(2, ref + ":r2"))
        [job] = jobs(self.st)
        self.assertEqual((job["mode"], job["session_id"], job["config_dir"]),
                         ("resume", "sid-2", self.other))
        self.assertTrue(self.edits()[-1]["text"].startswith("▶ Resuming"))
        self.assertIsNone(self.st.get_record("refs", ref))

    def test_resume_none(self):
        self.route(msg(1, "/resume"))
        self.assertEqual(sent(self.api)[-1]["text"], "No earlier conversations for proj.")

    def test_resume_more_page(self):
        self.convs = [conv(i, self.cwd) for i in range(7)]
        self.route(msg(1, "/resume"))
        rows = self.last_markup()
        self.assertEqual(len(rows), 6)
        ref = rows[0][0]["callback_data"][:12]
        self.assertEqual(rows[5][0], {"text": "More ▸", "callback_data": ref + ":m"})
        self.route(cb(2, ref + ":m"))
        e = self.edits()[-1]
        page2 = e["reply_markup"]["inline_keyboard"]
        self.assertEqual(len(page2), 2)  # no More: nothing after these
        ref2 = page2[0][0]["callback_data"][:12]
        self.assertNotEqual(ref2, ref)
        self.assertIsNone(self.st.get_record("refs", ref))
        rec = self.st.get_record("refs", ref2)
        self.assertEqual(rec["offset"], 5)
        self.assertEqual([i["session_id"] for i in rec["items"]], ["sid-5", "sid-6"])
        self.route(cb(3, ref2 + ":r1"))
        self.assertEqual(jobs(self.st)[0]["session_id"], "sid-6")

    def test_more_when_exactly_five(self):
        self.convs = [conv(i, self.cwd) for i in range(5)]
        self.route(msg(1, "/resume"))
        self.assertEqual(len(self.last_markup()), 5)

    def test_expired_ref_refused(self):
        self.convs = [conv(i, self.cwd) for i in range(7)]
        self.route(msg(1, "/continue"))
        cref = self.last_markup()[0][0]["callback_data"][:12]
        self.route(msg(2, "/resume"))
        rref = self.last_markup()[0][0]["callback_data"][:12]
        for ref in (cref, rref):
            rec = self.st.get_record("refs", ref)
            rec["created"] = time.time() - 601
            self.st.put_record("refs", ref, rec)
        self.route(cb(3, cref + ":c"))
        self.assertIn("Expired", answers(self.api)[-1])
        self.route(cb(4, rref + ":r0"))
        self.assertIn("Expired", answers(self.api)[-1])
        self.assertEqual(jobs(self.st), [])
        self.acc.tab.assert_not_called()
        self.assertIsNone(self.st.get_record("refs", cref))

    def test_expired_more_refused(self):
        self.convs = [conv(i, self.cwd) for i in range(7)]
        self.route(msg(1, "/resume"))
        ref = self.last_markup()[0][0]["callback_data"][:12]
        rec = self.st.get_record("refs", ref)
        rec["created"] = "soon"
        self.st.put_record("refs", ref, rec)
        self.route(cb(2, ref + ":m"))
        self.assertIn("Expired", answers(self.api)[-1])

    def test_bad_actions_not_available(self):
        self.convs = [conv(i, self.cwd) for i in range(2)]
        self.route(msg(1, "/resume"))
        ref = self.last_markup()[0][0]["callback_data"][:12]
        for action in ("r2", "r01", "c", "n0", "rx"):
            self.route(cb(2, ref + ":" + action))
            self.assertEqual(answers(self.api)[-1], "Not available", action)
        self.assertEqual(jobs(self.st), [])
        self.assertIsNotNone(self.st.get_record("refs", ref))

    def test_cwd_falls_back_when_folder_gone(self):
        gone = os.path.join(self.cwd, "deleted-sub")
        self.convs = [conv(0, gone)]
        self.route(msg(1, "/continue"))
        self.route(cb(2, self.last_markup()[0][0]["callback_data"]))
        self.assertEqual(jobs(self.st)[0]["project_dir"], self.project.root)

    def test_account_gone_refused(self):
        self.convs = [conv(0, self.cwd, self.other)]
        self.route(msg(1, "/continue"))
        self.acc.dirs.remove(Path(self.other))
        self.route(cb(2, self.last_markup()[0][0]["callback_data"]))
        self.assertEqual(jobs(self.st), [])
        self.assertIn("no longer", answers(self.api)[-1])

    def test_bad_session_id_in_ref_refused(self):
        self.convs = [conv(0, self.cwd)]
        self.route(msg(1, "/continue"))
        ref = self.last_markup()[0][0]["callback_data"][:12]
        rec = self.st.get_record("refs", ref)
        rec["session_id"] = "a & calc"
        self.st.put_record("refs", ref, rec)
        self.route(cb(2, ref + ":c"))
        self.assertEqual(jobs(self.st), [])
        self.acc.tab.assert_not_called()

    def test_tab_failure_removes_job_and_keeps_text(self):
        self.acc.tab.side_effect = OSError("no terminal")
        self.convs = [conv(0, self.cwd)]
        self.route(msg(1, "/continue hi"))
        self.route(cb(2, self.last_markup()[0][0]["callback_data"]))
        self.assertEqual(jobs(self.st), [])
        self.assertIsNone(self.pending_text("sid-0"))
        self.assertIsNone(self.st.get_record("resuming", "sid-0"))
        self.assertIn("Couldn't", answers(self.api)[-1])

    def test_partial_list_is_marked(self):
        found = transcripts.Found([conv(0, self.cwd)])
        found.partial = True
        self.listed.side_effect = None
        self.listed.return_value = found
        self.route(msg(1, "/resume"))
        self.assertTrue(sent(self.api)[-1]["text"].endswith("(partial list)"))
        empty = transcripts.Found()
        empty.partial = True
        self.listed.return_value = empty
        self.route(msg(2, "/continue"))
        self.assertIn("cut short", sent(self.api)[-1]["text"])

    def partial(self, convs):
        f = transcripts.Found(convs)
        f.partial = True
        return f

    def test_partial_first_page_keeps_more(self):
        lists = {0: self.partial([conv(i, self.cwd) for i in range(3)]),
                 3: self.partial([conv(i, self.cwd) for i in range(3, 5)])}
        self.listed.side_effect = lambda root, limit=5, offset=0: lists.get(offset, self.partial([]))
        self.route(msg(1, "/resume"))
        rows = self.last_markup()
        self.assertEqual(rows[-1][0]["text"], "More ▸")  # the search was cut short: there may be more
        ref = rows[0][0]["callback_data"][:12]
        self.route(cb(2, ref + ":m"))
        e = self.edits()[-1]
        self.assertTrue(e["text"].endswith("(partial list)"))
        rows = e["reply_markup"]["inline_keyboard"]
        self.assertEqual(rows[-1][0]["text"], "More ▸")
        rec = self.st.get_record("refs", rows[0][0]["callback_data"][:12])
        self.assertEqual(rec["offset"], 3)  # right after the three shown: nothing skipped
        self.assertEqual([i["session_id"] for i in rec["items"]], ["sid-3", "sid-4"])
        self.assertEqual(rec["next_offset"], 5)

    def test_later_empty_partial_page_says_so_and_offers_retry(self):
        lists = {0: self.partial([conv(i, self.cwd) for i in range(3)])}
        self.listed.side_effect = lambda root, limit=5, offset=0: lists.get(offset, self.partial([]))
        self.route(msg(1, "/resume"))
        ref = self.last_markup()[0][0]["callback_data"][:12]
        self.route(cb(2, ref + ":m"))
        e = self.edits()[-1]
        self.assertIn("cut short", e["text"])
        rows = e["reply_markup"]["inline_keyboard"]
        self.assertEqual(rows[-1][0]["text"], "More ▸")
        ref2 = rows[-1][0]["callback_data"][:12]
        self.assertEqual(self.st.get_record("refs", ref2)["next_offset"], 3)
        lists[3] = transcripts.Found([conv(3, self.cwd)])
        self.route(cb(3, ref2 + ":m"))  # searched again at the same place
        e = self.edits()[-1]
        rec = self.st.get_record("refs", e["reply_markup"]["inline_keyboard"][0][0]["callback_data"][:12])
        self.assertEqual(rec["offset"], 3)
        self.assertEqual([i["session_id"] for i in rec["items"]], ["sid-3"])
        self.assertTrue(e["text"].endswith("(partial list)"))  # earlier pages were cut short

    def test_untitled_conversation_uses_id(self):
        self.convs = [conv(0, self.cwd, title="")]
        self.route(msg(1, "/continue"))
        self.assertIn('"sid-0"', sent(self.api)[-1]["text"])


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


class ResumeClosedTests(unittest.TestCase):
    """Text for a session that has ended offers to resume that session with it."""
    SID = "11111111-2222-3333-4444-555555555555"

    def setUp(self):
        self.enterContext(temp_data_dir())
        self.project, self.cfg, self.st = setup()
        self.acct = Path(tempfile.mkdtemp(prefix="ct-acct-"))
        self.addCleanup(lambda: __import__("shutil").rmtree(self.acct, True))
        self.cwd = tempfile.mkdtemp(prefix="ct-cwd-")
        self.addCleanup(os.rmdir, self.cwd)
        folder = self.acct / "projects" / "D--x-proj"
        folder.mkdir(parents=True)
        (folder / (self.SID + ".jsonl")).write_text(
            json.dumps({"type": "user", "cwd": self.cwd, "message": {"content": "hi"}}) + "\n",
            encoding="utf-8")
        self.accts = _Accounts(self, self.acct)
        self.api = FakeApi()

    def route(self, update):
        router.route(self.st, self.project, self.cfg, update, self.api)

    def offer(self):
        """(ref key, {action: button text}) of the last keyboard sent."""
        rows = [p for p in sent(self.api) if p.get("reply_markup")][-1]["reply_markup"]["inline_keyboard"]
        btns = {}
        for r in rows:
            key, action = commands.cards.decode_cb(r[0]["callback_data"])
            btns[action] = r[0]["text"]
        return key, btns

    def test_text_in_an_ended_topic_offers_resume(self):
        self.st.record_ended_topic(31, "Fix login", self.SID, 77)
        self.route(msg(1, "carry on", thread=31))
        key, btns = self.offer()
        self.assertEqual(btns["r"], "↩ Resume Fix login")
        self.assertEqual(self.st.get_record("refs", key)["resume_sid"], self.SID)

    def test_reply_to_a_dead_sessions_message_offers_resume(self):
        add_session(self.st, self.SID, alive=False, title="Old work")
        self.st.put_record("msgmap", "555", {"session_id": self.SID})
        self.route(msg(1, "more please", reply_to=555))
        _, btns = self.offer()
        self.assertEqual(btns["r"], "↩ Resume Old work")

    def test_plain_text_with_no_session_has_no_resume(self):
        self.route(msg(1, "hello"))
        _, btns = self.offer()
        self.assertNotIn("r", btns)

    def test_tap_resumes_with_the_text(self):
        self.st.record_ended_topic(31, "Fix login", self.SID, 77)
        self.route(msg(1, "carry on", thread=31))
        key, _ = self.offer()
        self.api = FakeApi()
        self.route(cb(2, key + ":r", thread=31))
        [job] = jobs(self.st)
        self.assertEqual((job["mode"], job["session_id"]), ("resume", self.SID))
        self.assertEqual(job["config_dir"], str(self.acct))
        self.assertEqual(job["project_dir"], self.cwd)
        self.assertEqual(self.st.take_resume_text(self.SID), "carry on")
        self.assertEqual(self.st.orphans(), [])
        self.assertIsNone(self.st.get_record("refs", key))
        edits = [p["text"] for m, p in self.api.calls if m == "editMessageText"]
        self.assertTrue(edits and edits[0].endswith("→ ▶ Resuming 11111111 (b@x)…"), edits)
        self.accts.tab.assert_called_once()

    def test_tap_when_the_transcript_is_gone(self):
        self.st.record_ended_topic(31, "Fix login", self.SID, 77)
        self.route(msg(1, "carry on", thread=31))
        key, _ = self.offer()
        __import__("shutil").rmtree(self.acct / "projects")
        self.api = FakeApi()
        self.route(cb(2, key + ":r"))
        self.assertEqual(answers(self.api), ["That conversation is no longer on this PC"])
        self.assertEqual(jobs(self.st), [])
        self.assertEqual(len(self.st.orphans()), 1)  # the other buttons still work

    def test_tap_when_it_is_open_again(self):
        self.st.record_ended_topic(31, "Fix login", self.SID, 77)
        self.route(msg(1, "carry on", thread=31))
        key, _ = self.offer()
        add_session(self.st, self.SID, topic=31, title="Fix login")
        self.api = FakeApi()
        self.route(cb(2, key + ":r"))
        self.assertEqual(jobs(self.st), [])
        self.assertTrue(answers(self.api)[0].startswith("Already open"))


if __name__ == "__main__":
    unittest.main()
