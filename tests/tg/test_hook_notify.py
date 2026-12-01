import json
import os
import time
import unittest
import unittest.mock

import hook
from bridge import blog, cards, config, outbox, paths, sender, state
from bridge.telegram_api import TelegramError
from tests.tg.fakes import FakeApi, make_payload, temp_data_dir

PROC = (4242, 1000)


def setup_project(chat_id=77):
    cwd = os.getcwd()
    root = paths.project_root(cwd)
    config.save(config.Config(5, {root: config.Project(root, "p", "123:TOK", chat_id)}))
    return state.ProjectState(paths.project_id(root))


def run(payload, api=None, env=None, proc=PROC):
    api = api or FakeApi()
    text = payload if isinstance(payload, str) else json.dumps(payload)
    out = hook.main(text, env if env is not None else {"CLAUDE_CONFIG_DIR": os.getcwd()},
                    api_factory=lambda token: api, proc_info=proc)
    return out, api


def queued(st, kind=None):
    """The outbox items, oldest first (optionally only one kind)."""
    return [i for _, i in outbox.pending(st) if kind is None or i["kind"] == kind]


class _AlwaysFinished(unittest.TestCase):
    """These tests are about what "Finished" holds, not when: every Stop queues it
    (test_topic_lifecycle.FinishedRuleTests covers the rule). How queued items
    reach Telegram: test_sender."""

    def setUp(self):
        self.enterContext(unittest.mock.patch.object(hook, "_finished_wanted",
                                                     return_value=True))


class HookTests(_AlwaysFinished):
    def test_session_start_registers_and_returns_context(self):
        with temp_data_dir():
            st = setup_project()
            p = make_payload("SessionStart", source="startup")
            out, api = run(p)
            sess = st.get_session(p["session_id"])
            ctx = json.loads(out)["hookSpecificOutput"]
            self.assertEqual(ctx["hookEventName"], "SessionStart")
            self.assertIn("Telegram reply from the user [", ctx["additionalContext"])
            self.assertIn(sess["secret"], ctx["additionalContext"])
            self.assertEqual(len(sess["secret"]), 16)
            self.assertEqual(sess["claude_pid"], 4242)
            self.assertEqual(api.calls, [])

    def pending(self, st, text="hello from phone"):
        f = paths.data_dir() / st.dir.name / "pending" / "job1.txt"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text, encoding="utf-8")
        return f

    def inbox(self, st, sid):
        d = st.dir / "inbox" / sid
        return [p.read_text(encoding="utf-8") for p in sorted(d.glob("*.txt"))] if d.exists() else []

    def test_pending_prompt_delivered_once_on_startup(self):
        with temp_data_dir():
            st = setup_project()
            f = self.pending(st, 'x"&calc&" %PATH%')
            env = {"CLAUDE_CONFIG_DIR": os.getcwd(), "CT_PENDING_PROMPT_FILE": str(f)}
            p = make_payload("SessionStart", source="startup")
            run(p, env=env)
            self.assertEqual(self.inbox(st, p["session_id"]), ['x"&calc&" %PATH%'])
            self.assertFalse(f.exists())
            self.assertIsNotNone(st.get_session(p["session_id"]))
            run(p, env=env)  # a second startup (same env) finds nothing to deliver
            self.assertEqual(len(self.inbox(st, p["session_id"])), 1)
            name = next((st.dir / "inbox" / p["session_id"]).glob("*.txt")).stem
            self.assertGreaterEqual(int(name), 9_000_000_000_000)

    def test_pending_prompt_ignored_unless_startup(self):
        with temp_data_dir():
            st = setup_project()
            f = self.pending(st)
            env = {"CLAUDE_CONFIG_DIR": os.getcwd(), "CT_PENDING_PROMPT_FILE": str(f)}
            for source in ("resume", "clear", "compact"):
                p = make_payload("SessionStart", source=source)
                run(p, env=env)
                self.assertEqual(self.inbox(st, p["session_id"]), [])
            self.assertTrue(f.exists())

    def test_resume_text_delivered_on_resume_only(self):
        with temp_data_dir():
            st = setup_project()
            p = make_payload("SessionStart", source="resume")
            sid = p["session_id"]
            st.put_resume_text(sid, 'go on "&calc"')
            st.deliver(sid, 9_000_000_000_000 + int(time.time()), "taken name")
            for source in ("startup", "clear", "compact"):
                run(dict(p, source=source))
                self.assertEqual(self.inbox(st, sid), ["taken name"], source)
            run(p)
            self.assertEqual(sorted(self.inbox(st, sid)), sorted(["taken name", 'go on "&calc"']))
            self.assertFalse((st.dir / "pending" / ("resume-%s.txt" % sid)).exists())
            self.assertEqual(list((st.dir / "pending").iterdir()), [])
            run(p)  # resumed again later: nothing more to deliver
            self.assertEqual(len(self.inbox(st, sid)), 2)
            other = make_payload("SessionStart", source="resume")
            run(other)
            self.assertEqual(self.inbox(st, other["session_id"]), [])

    def test_pending_prompt_outside_data_dir_ignored(self):
        import tempfile
        with temp_data_dir():
            st = setup_project()
            outside = tempfile.mkdtemp(prefix="ct-out-")
            f = os.path.join(outside, "secret.txt")
            with open(f, "w", encoding="utf-8") as fh:
                fh.write("not yours")
            for path in (f, str(paths.data_dir() / ".." / os.path.basename(outside) / "secret.txt")):
                p = make_payload("SessionStart", source="startup")
                run(p, env={"CLAUDE_CONFIG_DIR": os.getcwd(), "CT_PENDING_PROMPT_FILE": path})
                self.assertEqual(self.inbox(st, p["session_id"]), [])
            self.assertTrue(os.path.exists(f))

    def test_secret_stable_on_compact_new_on_clear(self):
        with temp_data_dir():
            st = setup_project()
            p = make_payload("SessionStart", source="startup")
            run(p)
            s1 = st.get_session(p["session_id"])["secret"]
            run(dict(p, source="compact"))
            self.assertEqual(st.get_session(p["session_id"])["secret"], s1)
            run(dict(p, source="resume"))
            self.assertEqual(st.get_session(p["session_id"])["secret"], s1)
            p2 = make_payload("SessionStart", source="clear")
            run(p2)
            self.assertNotEqual(st.get_session(p2["session_id"])["secret"], s1)

    def test_clear_migrates_old_session(self):
        with temp_data_dir():
            st = setup_project()
            p = make_payload("SessionStart", source="startup")
            run(p)
            old = st.get_session(p["session_id"])
            old["topic_id"] = 99
            st.put_session(old)
            p2 = make_payload("SessionStart", source="clear")
            run(p2)
            self.assertIsNone(st.get_session(p["session_id"]))
            self.assertEqual(st.get_session(p2["session_id"])["topic_id"], 99)

    def test_clear_never_writes_new_sid_with_old_secret(self):
        with temp_data_dir():
            st = setup_project()
            p = make_payload("SessionStart", source="startup")
            run(p)
            old_secret = st.get_session(p["session_id"])["secret"]
            st.deliver(p["session_id"], 8, "sent before clear")
            p2 = make_payload("SessionStart", source="clear")
            writes = []
            orig = state.ProjectState.put_session

            def spy(self_, info):
                writes.append((info.get("session_id"), info.get("secret")))
                return orig(self_, info)

            with unittest.mock.patch.object(state.ProjectState, "put_session", spy):
                out, _ = run(p2)
            new_secret = st.get_session(p2["session_id"])["secret"]
            self.assertNotEqual(new_secret, old_secret)
            self.assertIn(new_secret, out)
            self.assertNotIn((p2["session_id"], old_secret), writes)
            self.assertTrue(writes)
            self.assertEqual(st.take_inbox(p2["session_id"]), ["sent before clear"])

    def test_bad_session_id_ignored(self):
        with temp_data_dir():
            setup_project()
            out, api = run(make_payload("SessionStart", session_id="../x"))
            self.assertEqual(out, "")

    def test_stop_queues_finished(self):
        with temp_data_dir():
            st = setup_project()
            p = make_payload("SessionStart", source="startup", transcript_path="C:/t/a.jsonl")
            run(p)
            st.update_session(p["session_id"], topic_id=31)
            out, api = run(make_payload("Stop", session_id=p["session_id"],
                                        last_assistant_message="all done",
                                        transcript_path="C:/t/a.jsonl"))
            self.assertEqual(out, "")
            self.assertEqual(api.calls, [])
            item, = queued(st)
            self.assertEqual(item["kind"], "finished")
            self.assertEqual(item["session_id"], p["session_id"])
            self.assertIn("all done", item["text"])
            self.assertIsNone(item["markup"])
            self.assertEqual(item["topic_id"], 31)
            self.assertEqual(item["label"], hook._label(st.get_session(p["session_id"])))
            self.assertEqual(item["transcript_path"], "C:/t/a.jsonl")
            self.assertIsInstance(st.get_session(p["session_id"])["last_stop_at"], float)

    def test_long_finished_gets_show_more_with_the_rest(self):
        with temp_data_dir():
            st = setup_project()
            p = make_payload("SessionStart", source="startup")
            run(p)
            body = "a" * 3000 + "MIDDLE" + "b" * 3000 + " token=hunter2 END"
            run(make_payload("Stop", session_id=p["session_id"], last_assistant_message=body))
            params, = queued(st, "finished")
            key, action = cards.decode_cb(
                params["markup"]["inline_keyboard"][0][0]["callback_data"])
            self.assertEqual(action, "m")
            rec = st.get_record("refs", key)
            rest = rec["text"]
            self.assertEqual(rec["type"], "finished")
            self.assertEqual(rec["session_id"], p["session_id"])
            shown = params["text"].split("\n\n", 1)[1]
            head, after = shown.split(cards.MARK_OPEN, 1)
            tail = after.split(cards.MARK_CLOSE, 1)[1]
            self.assertEqual(head + rest + tail, cards.redact(body))
            self.assertTrue(tail.endswith("END"))
            self.assertIn("MIDDLE", rest)
            self.assertNotIn("hunter2", params["text"] + rest)

    def test_finished_with_a_choice_gets_option_buttons(self):
        with temp_data_dir():
            st = setup_project()
            p = make_payload("SessionStart", source="startup")
            run(p)
            run(make_payload("Stop", session_id=p["session_id"],
                             last_assistant_message="Which one?\n\n1. **Alpha**\n2. Beta"))
            params, = queued(st, "finished")
            rows = params["markup"]["inline_keyboard"]
            parsed = [cards.decode_cb(r[0]["callback_data"]) for r in rows]
            self.assertEqual([a for _, a in parsed], ["o1", "o2"])
            self.assertEqual(rows[0][0]["text"], "1. Alpha")
            rec = st.get_record("refs", parsed[0][0])
            self.assertEqual(rec, {"type": "finished", "session_id": p["session_id"], "text": "",
                                   "options": [["1", "Alpha"], ["2", "Beta"]]})

    def test_short_finished_has_no_button(self):
        with temp_data_dir():
            st = setup_project()
            p = make_payload("SessionStart", source="startup")
            run(p)
            run(make_payload("Stop", session_id=p["session_id"],
                             last_assistant_message="all done"))
            params, = queued(st, "finished")
            self.assertIsNone(params.get("markup"))

    def test_notification_queues_a_nudge_not_a_finished(self):
        with temp_data_dir():
            st = setup_project()
            p = make_payload("SessionStart", source="startup")
            run(p)
            st.update_session(p["session_id"], topic_id=31)
            _, api = run(make_payload("Notification", session_id=p["session_id"], message="hi"))
            self.assertEqual(api.calls, [])
            item, = queued(st)
            self.assertEqual((item["kind"], item["topic_id"]), ("nudge", 31))
            self.assertIn("hi", item["text"])
            self.assertEqual(item["label"], hook._label(st.get_session(p["session_id"])))

    def test_stop_skipped_for_running_subagent_not_for_monitor(self):
        with temp_data_dir():
            st = setup_project()
            p = make_payload("SessionStart")
            run(p)
            sid = p["session_id"]
            run(make_payload("Stop", session_id=sid, last_assistant_message="x",
                             background_tasks=[{"type": "subagent", "status": "running"}]))
            self.assertEqual(queued(st), [])
            run(make_payload("Stop", session_id=sid, last_assistant_message="x",
                             background_tasks=[{"type": "monitor", "status": "running"},
                                               {"type": "subagent", "status": "completed"}]))
            self.assertEqual([i["kind"] for i in queued(st)], ["finished"])

    def test_unconfigured_project_is_noop(self):
        with temp_data_dir():
            out, api = run(make_payload("Stop", last_assistant_message="x"))
            self.assertEqual((out, api.calls), ("", []))
            out, api = run(make_payload("SessionStart"))
            self.assertEqual((out, api.calls), ("", []))

    def test_stop_queues_without_touching_the_network(self):
        with temp_data_dir():
            st = setup_project()
            p = make_payload("SessionStart")
            run(p)
            t = time.time()
            out, api = run(make_payload("Stop", session_id=p["session_id"],
                                        last_assistant_message="x"),
                           FakeApi(fail_with=TelegramError("boom")))
            self.assertEqual(out, "")
            self.assertLess(time.time() - t, 2)
            self.assertEqual(api.calls, [])
            self.assertEqual(len(queued(st, "finished")), 1)

    def test_malformed_payloads_are_silent(self):
        with temp_data_dir():
            setup_project()
            big = "\U0001F600" * 50000 + "\ud800"
            for inp in ["", "nope", "[1]", {}, make_payload("Stop", last_assistant_message=big),
                        make_payload("Stop", last_assistant_message=5, background_tasks="x"),
                        make_payload("Stop", cwd=None)]:
                out, _ = run(inp)
                self.assertEqual(out, "")

    def test_post_tool_use_closes_only_matching_card(self):
        with temp_data_dir():
            st = setup_project()
            sid = "s1"
            ti = {"command": "ls"}
            base = {"session_id": sid, "tool_name": "Bash", "input_hash": hook.input_hash(ti),
                    "agent_id": None}
            match = st.add_card(base)
            other = st.add_card(dict(base, tool_name="Edit"))
            sub = st.add_card(dict(base, agent_id="a1"))
            run(make_payload("PostToolUse", session_id=sid, tool_name="Bash", tool_input=ti))
            self.assertEqual(st.get_card(match)["outcome"], "answered at the terminal")
            self.assertEqual(st.get_card(other)["status"], "open")
            self.assertEqual(st.get_card(sub)["status"], "open")

    def test_user_prompt_closes_main_cards_only(self):
        with temp_data_dir():
            st = setup_project()
            sid = "s1"
            c = st.add_card({"session_id": sid, "agent_id": None})
            a = st.add_card({"session_id": sid, "agent_id": "x"})
            run(make_payload("UserPromptSubmit", session_id=sid))
            self.assertEqual(st.get_card(c)["status"], "closed")
            self.assertEqual(st.get_card(a)["status"], "open")

    def test_notification_nudge_rate_limited_and_card_gated(self):
        with temp_data_dir():
            st = setup_project()
            p = make_payload("SessionStart")
            run(p)
            sid = p["session_id"]
            run(make_payload("Notification", session_id=sid, message="idle"))
            sends = queued(st, "nudge")
            self.assertEqual(len(sends), 1)
            self.assertTrue(sends[0]["text"].startswith("⏳ Still waiting — "))
            self.assertIn("idle", sends[0]["text"])
            run(make_payload("Notification", session_id=sid, message="idle"))
            self.assertEqual(len(queued(st)), 1)
            st.add_card({"session_id": sid, "agent_id": None})
            s = st.get_session(sid)
            s["last_nudge"] = 0
            st.put_session(s)
            run(make_payload("Notification", session_id=sid, message="idle"))
            self.assertEqual(len(queued(st)), 1)

    def test_idle_nudge_skipped_while_background_tasks_run(self):
        with temp_data_dir():
            st = setup_project()
            p = make_payload("SessionStart")
            run(p)
            sid = p["session_id"]
            idle = dict(notification_type="idle_prompt", message="Claude is waiting for your input")
            with unittest.mock.patch.object(hook.transcripts, "background_running",
                                            return_value=True):
                run(make_payload("Notification", session_id=sid, **idle))
                self.assertEqual(queued(st), [])
                self.assertFalse(st.get_session(sid).get("last_nudge"))
                # any other kind of notification still nudges
                run(make_payload("Notification", session_id=sid,
                                 notification_type="elicitation_dialog", message="?"))
                self.assertEqual(len(queued(st, "nudge")), 1)
            s = st.get_session(sid)
            s["last_nudge"] = 0
            st.put_session(s)
            with unittest.mock.patch.object(hook.transcripts, "background_running",
                                            return_value=False):
                run(make_payload("Notification", session_id=sid, **idle))
                self.assertEqual(len(queued(st, "nudge")), 2)

    def test_session_end(self):
        with temp_data_dir():
            st = setup_project()
            p = make_payload("SessionStart")
            run(p)
            sid = p["session_id"]
            c = st.add_card({"session_id": sid})
            run(make_payload("SessionEnd", session_id=sid, reason="clear"))
            self.assertIsNotNone(st.get_session(sid))
            _, api = run(make_payload("SessionEnd", session_id=sid, reason="logout"))
            self.assertIsNone(st.get_session(sid))
            self.assertEqual(st.get_card(c)["outcome"], "session ended")
            self.assertEqual(api.calls, [])

    def test_permission_request_returns_empty(self):
        with temp_data_dir():
            setup_project()
            out, _ = run(make_payload("PermissionRequest"))
            self.assertEqual(out, "")


class ReviewFixTests(_AlwaysFinished):
    def test_unregistered_session_is_registered_once(self):
        with temp_data_dir():
            st = setup_project()
            sid = "unseen1"
            run(make_payload("Stop", session_id=sid, last_assistant_message="a"))
            s = st.get_session(sid)
            self.assertIsNone(s["secret"])
            self.assertTrue(s["account"])
            self.assertEqual([i["kind"] for i in queued(st)], ["finished"])
            # the leader's sender makes its topic
            project = config.find_project(os.getcwd())
            api = FakeApi(responses={"createForumTopic": [{"message_thread_id": 8}]})
            with unittest.mock.patch.object(blog, "log"):
                sender.run_once(st, project, api, time.time())
            self.assertEqual(st.get_session(sid)["topic_id"], 8)
            run(make_payload("Notification", session_id=sid, message="m"))
            item, = queued(st)
            self.assertEqual((item["kind"], item["topic_id"]), ("nudge", 8))
            self.assertIsNone(st.get_session(sid)["secret"])  # not registered again

    def test_blocked_stop_still_closes_main_cards(self):
        with temp_data_dir():
            st = setup_project()
            c = st.add_card({"session_id": "s1", "agent_id": None})
            _, api = run(make_payload("Stop", session_id="s1",
                                      background_tasks=[{"type": "workflow", "status": "running"}]))
            self.assertEqual(api.calls, [])
            self.assertEqual(queued(st), [])
            self.assertEqual(st.get_card(c)["status"], "closed")

    def test_missing_bridge_exits_silently(self):
        import subprocess
        import sys
        import tempfile
        import shutil
        src = os.path.join(os.path.dirname(hook.__file__), "hook.py")
        with tempfile.TemporaryDirectory() as d, tempfile.TemporaryDirectory() as empty:
            shutil.copy(src, d)
            env = dict(os.environ, PYTHONPATH=empty)
            r = subprocess.run([sys.executable, os.path.join(d, "hook.py")], cwd=d, env=env,
                               input=json.dumps(make_payload("Stop")).encode(),
                               capture_output=True, timeout=20)
            self.assertEqual((r.returncode, r.stdout, r.stderr), (0, b"", b""))

    def test_clear_with_unknown_start_does_not_migrate(self):
        with temp_data_dir():
            st = setup_project()
            p = make_payload("SessionStart")
            run(p, proc=(4242, None))
            p2 = make_payload("SessionStart", source="clear")
            run(p2, proc=(4242, None))
            self.assertIsNotNone(st.get_session(p["session_id"]))

    def test_clear_cleans_stale_session_in_other_project(self):
        with temp_data_dir():
            st = setup_project()
            root = paths.project_root(os.getcwd())
            other_root = root + "-other"
            cfg = config.load()
            cfg.projects[other_root] = config.Project(other_root, "o", "9:T", 1)
            config.save(cfg)
            other = state.ProjectState(paths.project_id(other_root))
            other.put_session({"session_id": "old1", "claude_pid": 4242, "claude_start": 1000,
                               "topic_id": 55})
            card = other.add_card({"session_id": "old1"})
            p2 = make_payload("SessionStart", source="clear")
            run(p2)
            self.assertIsNone(other.get_session("old1"))
            self.assertEqual(other.get_card(card)["outcome"], "session cleared")
            self.assertIsNone(st.get_session(p2["session_id"])["topic_id"])

    def test_last_nudge_kept_on_compact_and_nudge_redacted(self):
        with temp_data_dir():
            st = setup_project()
            p = make_payload("SessionStart")
            run(p)
            sid = p["session_id"]
            run(make_payload("Notification", session_id=sid,
                             message="password=hunter2hunter2 ok"))
            item, = queued(st, "nudge")
            self.assertNotIn("hunter2hunter2", item["text"])
            self.assertIn("ok", item["text"])
            nudged = st.get_session(sid)["last_nudge"]
            self.assertGreater(nudged, 0)
            run(dict(p, source="compact"))
            self.assertEqual(st.get_session(sid)["last_nudge"], nudged)


class QueueTests(unittest.TestCase):
    """Outbox spec, "Hooks": hooks only queue; the leader's sender talks to Telegram."""

    def setUp(self):
        self.enterContext(temp_data_dir())
        self.st = setup_project()
        self.logged = []
        self.enterContext(unittest.mock.patch.object(blog, "log", self.logged.append))
        self.enterContext(unittest.mock.patch.object(hook.transcripts, "background_running",
                                                     return_value=False))

    def start(self, **fields):
        p = make_payload("SessionStart", source="startup")
        run(p)
        if fields:
            self.st.update_session(p["session_id"], **fields)
        return p["session_id"]

    def quiet_stop(self, sid, api=None):
        """A short terminal turn: no Finished."""
        run(make_payload("UserPromptSubmit", session_id=sid))
        self.st.update_session(sid, turn_started_at=time.time() - 5)
        return run(make_payload("Stop", session_id=sid, last_assistant_message="done"), api)[1]

    def test_hooks_make_no_api_calls(self):
        sid = self.start()
        calls = []

        def go(payload):
            api = FakeApi()
            run(payload, api)
            calls.append((payload["hook_event_name"], api.calls))
        go(make_payload("SessionStart", source="startup", session_id=sid))
        go(make_payload("UserPromptSubmit", session_id=sid))
        self.st.update_session(sid, telegram_delivered_at=time.time())
        go(make_payload("Stop", session_id=sid, last_assistant_message="finished"))
        go(make_payload("Notification", session_id=sid, message="idle"))
        go(make_payload("UserPromptSubmit", session_id=sid))
        self.st.update_session(sid, turn_started_at=time.time() - 5)
        go(make_payload("Stop", session_id=sid, last_assistant_message="quiet"))  # held
        go(make_payload("Notification", session_id=sid, notification_type="idle_prompt",
                        message="Claude is waiting for your input"))
        go(make_payload("Stop", session_id=sid, last_assistant_message="quiet again"))
        go(make_payload("SessionEnd", session_id=sid, reason="logout"))
        self.assertEqual([c for _, c in calls], [[]] * len(calls), calls)
        items = queued(self.st)
        # quiet turns of a session without a topic queue a silent "topic" item
        self.assertEqual([i["kind"] for i in items],
                         ["finished", "nudge", "topic", "finished", "topic"])
        self.assertIn("quiet", items[3]["text"])  # the held reply, sent at idle

    def test_quiet_stop_with_open_topic_queues_nothing(self):
        sid = self.start(topic_id=31, topic_renamed_at=time.time())
        api = self.quiet_stop(sid)
        self.assertEqual(api.calls, [])
        self.assertEqual(queued(self.st), [])
        s = self.st.get_session(sid)
        self.assertIsNotNone(s["held_finished"])  # decision fields as before
        self.assertIsInstance(s["last_stop_at"], float)

    def test_quiet_stop_with_unchanged_name_queues_nothing(self):
        sid = self.start()
        s = self.st.get_session(sid)
        self.st.update_session(sid, topic_id=31, topic_name=hook.topic_name(self.st, s))
        self.quiet_stop(sid)  # a rename is due, but the name would not change
        self.assertEqual(queued(self.st), [])

    def test_quiet_stop_without_topic_queues_a_topic_item(self):
        sid = self.start()
        self.quiet_stop(sid)
        item, = queued(self.st)
        self.assertEqual(item["kind"], "topic")
        self.assertIsNone(item["topic_id"])
        self.assertEqual(item["label"], hook._label(self.st.get_session(sid)))
        self.assertIn("transcript_path", item)
        self.assertNotIn("text", item)

    def test_quiet_stop_with_closed_topic_queues_a_topic_item(self):
        sid = self.start(topic_id=31, topic_renamed_at=time.time())
        self.st.set_closed_topic(31, session_id=sid, chat_id=77, closed_at=time.time())
        self.quiet_stop(sid)
        self.assertEqual([(i["kind"], i["topic_id"]) for i in queued(self.st)], [("topic", 31)])

    def test_quiet_stop_with_reopen_flag_queues_a_topic_item(self):
        sid = self.start(topic_id=31, topic_renamed_at=time.time(), reopen=True)
        self.quiet_stop(sid)
        self.assertEqual([i["kind"] for i in queued(self.st)], ["topic"])

    def test_quiet_stop_due_a_rename_queues_a_topic_item(self):
        sid = self.start(topic_id=31, topic_name="old name",
                         topic_renamed_at=time.time() - hook.RENAME_EVERY - 1)
        self.quiet_stop(sid)
        self.assertEqual([i["kind"] for i in queued(self.st)], ["topic"])

    def test_muted_stop_still_queues_its_topic(self):
        sid = self.start(muted=True, telegram_delivered_at=time.time())
        run(make_payload("Stop", session_id=sid, last_assistant_message="x"))
        self.assertEqual([i["kind"] for i in queued(self.st)], ["topic"])

    def test_one_log_line_per_queued_item(self):
        sid = self.start(telegram_delivered_at=time.time())
        run(make_payload("Stop", session_id=sid, last_assistant_message="secret words"))
        (name, _), = outbox.pending(self.st)
        lines = [l for l in self.logged if l.startswith("queued ")]
        self.assertEqual(lines, ["queued finished %s %s" % (sid[:8], name)])
        self.assertFalse(any("secret words" in l for l in self.logged))

    def test_swallowed_exception_is_logged(self):
        sid = self.start()
        exc = []
        with unittest.mock.patch.object(blog, "log_exc", exc.append), \
                unittest.mock.patch.object(hook, "_notify", side_effect=RuntimeError("x")):
            out, _ = run(make_payload("Stop", session_id=sid))
        self.assertEqual(out, "")
        self.assertEqual(exc, ["hook Stop"])

    def test_logging_failure_still_returns_quietly(self):
        sid = self.start()
        with unittest.mock.patch.object(blog, "log_exc", side_effect=OSError("disk")), \
                unittest.mock.patch.object(hook, "_notify", side_effect=RuntimeError("x")):
            out, _ = run(make_payload("Stop", session_id=sid))
        self.assertEqual(out, "")


if __name__ == "__main__":
    unittest.main()
