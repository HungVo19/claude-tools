import json
import os
import time
import unittest
import unittest.mock

import hook
from bridge import cards, config, paths, state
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


class _AlwaysFinished(unittest.TestCase):
    """These tests are about how "Finished" is sent, not when: every Stop sends it
    (test_topic_lifecycle.FinishedRuleTests covers the rule)."""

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

    def test_stop_sends_finished(self):
        with temp_data_dir():
            st = setup_project()
            p = make_payload("SessionStart", source="startup")
            run(p)
            api = FakeApi(responses={"createForumTopic": [{"message_thread_id": 31}]})
            out, _ = run(make_payload("Stop", session_id=p["session_id"],
                                      last_assistant_message="all done"), api)
            self.assertEqual(out, "")
            self.assertEqual([c[0] for c in api.calls], ["createForumTopic", "sendMessage"])
            self.assertEqual(api.calls[1][1]["message_thread_id"], 31)
            self.assertEqual(api.calls[1][1]["chat_id"], 77)
            self.assertIn("all done", api.calls[1][1]["text"])
            self.assertEqual(st.get_session(p["session_id"])["topic_id"], 31)

    def test_long_finished_gets_show_more_with_the_rest(self):
        with temp_data_dir():
            st = setup_project()
            p = make_payload("SessionStart", source="startup")
            run(p)
            body = "a" * 3000 + "MIDDLE" + "b" * 3000 + " token=hunter2 END"
            api = FakeApi(responses={"createForumTopic": [{"message_thread_id": 31}]})
            run(make_payload("Stop", session_id=p["session_id"],
                             last_assistant_message=body), api)
            params = [c[1] for c in api.calls if c[0] == "sendMessage"][0]
            key, action = cards.decode_cb(
                params["reply_markup"]["inline_keyboard"][0][0]["callback_data"])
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
            api = FakeApi(responses={"createForumTopic": [{"message_thread_id": 31}]})
            run(make_payload("Stop", session_id=p["session_id"],
                             last_assistant_message="Which one?\n\n1. **Alpha**\n2. Beta"), api)
            params = [c[1] for c in api.calls if c[0] == "sendMessage"][0]
            rows = params["reply_markup"]["inline_keyboard"]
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
            api = FakeApi(responses={"createForumTopic": [{"message_thread_id": 31}]})
            run(make_payload("Stop", session_id=p["session_id"],
                             last_assistant_message="all done"), api)
            params = [c[1] for c in api.calls if c[0] == "sendMessage"][0]
            self.assertIsNone(params.get("reply_markup"))

    def test_stop_records_finished_message_for_replies(self):
        with temp_data_dir():
            st = setup_project()
            p = make_payload("SessionStart", source="startup")
            run(p)
            api = FakeApi(responses={"createForumTopic": [{"message_thread_id": 31}],
                                     "sendMessage": [{"message_id": 555}]})
            run(make_payload("Stop", session_id=p["session_id"], last_assistant_message="ok"), api)
            self.assertEqual(st.get_record("msgmap", "555"), {"session_id": p["session_id"]})

    def test_nudge_is_not_recorded_as_finished(self):
        with temp_data_dir():
            st = setup_project()
            p = make_payload("SessionStart", source="startup")
            run(p)
            api = FakeApi(responses={"createForumTopic": [{"message_thread_id": 31}],
                                     "sendMessage": [{"message_id": 556}]})
            run(make_payload("Notification", session_id=p["session_id"], message="hi"), api)
            self.assertIsNone(st.get_record("msgmap", "556"))

    def test_stop_skipped_for_running_subagent_not_for_monitor(self):
        with temp_data_dir():
            setup_project()
            p = make_payload("SessionStart")
            run(p)
            sid = p["session_id"]
            _, api = run(make_payload("Stop", session_id=sid, last_assistant_message="x",
                                      background_tasks=[{"type": "subagent", "status": "running"}]))
            self.assertEqual(api.calls, [])
            _, api = run(make_payload("Stop", session_id=sid, last_assistant_message="x",
                                      background_tasks=[{"type": "monitor", "status": "running"},
                                                        {"type": "subagent", "status": "completed"}]))
            self.assertIn("sendMessage", [c[0] for c in api.calls])

    def test_unconfigured_project_is_noop(self):
        with temp_data_dir():
            out, api = run(make_payload("Stop", last_assistant_message="x"))
            self.assertEqual((out, api.calls), ("", []))
            out, api = run(make_payload("SessionStart"))
            self.assertEqual((out, api.calls), ("", []))

    def test_stop_survives_network_failure(self):
        with temp_data_dir():
            setup_project()
            p = make_payload("SessionStart")
            run(p)
            t = time.time()
            out, api = run(make_payload("Stop", session_id=p["session_id"],
                                        last_assistant_message="x"),
                           FakeApi(fail_with=TelegramError("boom")))
            self.assertEqual(out, "")
            self.assertLess(time.time() - t, 2)
            self.assertTrue(api.calls)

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
            _, api = run(make_payload("Notification", session_id=sid, message="idle"))
            sends = [c for c in api.calls if c[0] == "sendMessage"]
            self.assertEqual(len(sends), 1)
            self.assertTrue(sends[0][1]["text"].startswith("⏳ Still waiting — "))
            self.assertIn("idle", sends[0][1]["text"])
            _, api = run(make_payload("Notification", session_id=sid, message="idle"))
            self.assertEqual(api.calls, [])
            st.add_card({"session_id": sid, "agent_id": None})
            s = st.get_session(sid)
            s["last_nudge"] = 0
            st.put_session(s)
            _, api = run(make_payload("Notification", session_id=sid, message="idle"))
            self.assertEqual(api.calls, [])

    def test_idle_nudge_skipped_while_background_tasks_run(self):
        with temp_data_dir():
            st = setup_project()
            p = make_payload("SessionStart")
            run(p)
            sid = p["session_id"]
            idle = dict(notification_type="idle_prompt", message="Claude is waiting for your input")
            with unittest.mock.patch.object(hook.transcripts, "background_running",
                                            return_value=True):
                _, api = run(make_payload("Notification", session_id=sid, **idle))
                self.assertEqual(api.calls, [])
                self.assertFalse(st.get_session(sid).get("last_nudge"))
                # any other kind of notification still nudges
                _, api = run(make_payload("Notification", session_id=sid,
                                          notification_type="elicitation_dialog", message="?"))
                self.assertEqual(len([c for c in api.calls if c[0] == "sendMessage"]), 1)
            s = st.get_session(sid)
            s["last_nudge"] = 0
            st.put_session(s)
            with unittest.mock.patch.object(hook.transcripts, "background_running",
                                            return_value=False):
                _, api = run(make_payload("Notification", session_id=sid, **idle))
                self.assertEqual(len([c for c in api.calls if c[0] == "sendMessage"]), 1)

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


class SlowApi(FakeApi):
    def call(self, method, **params):
        time.sleep(1.0)
        return super().call(method, **params)


class ReviewFixTests(_AlwaysFinished):
    def test_slow_network_stays_under_budget(self):
        with temp_data_dir():
            setup_project()
            p = make_payload("SessionStart")
            run(p)
            t = time.time()
            out, _ = run(make_payload("Stop", session_id=p["session_id"],
                                      last_assistant_message="x"), SlowApi())
            self.assertEqual(out, "")
            self.assertLess(time.time() - t, hook.BUDGET + 0.5)
            self.assertLess(hook.BUDGET, 10)  # well inside the 15 s hook timeout

    def test_slow_round_trip_still_delivers_finished(self):
        # A cold HTTPS call to api.telegram.org takes ~1 s from some networks; a
        # 1.7 s budget dropped the reply after a 5-minute Telegram-started turn.
        class SlowSend(FakeApi):
            def call(self, method, **params):
                if method == "sendMessage":
                    time.sleep(2.0)  # local work before it plus one cold round trip
                return super().call(method, **params)
        with temp_data_dir():
            st = setup_project()
            p = make_payload("SessionStart")
            run(p)
            st.update_session(p["session_id"], topic_id=31)
            api = SlowSend(responses={"sendMessage": [{"message_id": 556}]})
            run(make_payload("Stop", session_id=p["session_id"], last_assistant_message="x"), api)
            self.assertEqual(st.get_record("msgmap", "556"), {"session_id": p["session_id"]})

    def test_transport_failure_on_topic_skips_send(self):
        with temp_data_dir():
            setup_project()
            p = make_payload("SessionStart")
            run(p)
            api = FakeApi(responses={"createForumTopic": [TelegramError("net")]})
            run(make_payload("Stop", session_id=p["session_id"], last_assistant_message="x"), api)
            self.assertEqual([c[0] for c in api.calls], ["createForumTopic"])

    def test_topics_unsupported_is_cached(self):
        with temp_data_dir():
            setup_project()
            p = make_payload("SessionStart")
            run(p)
            api = FakeApi(responses={"createForumTopic": [TelegramError("Bad Request: the chat is not a forum", 400)]})
            run(make_payload("Stop", session_id=p["session_id"], last_assistant_message="x"), api)
            self.assertEqual([c[0] for c in api.calls], ["createForumTopic", "sendMessage"])
            self.assertIsNone(api.calls[1][1]["message_thread_id"])
            api2 = FakeApi()
            run(make_payload("Stop", session_id=p["session_id"], last_assistant_message="y"), api2)
            self.assertEqual([c[0] for c in api2.calls], ["sendMessage"])

    def test_unregistered_session_is_registered_once(self):
        with temp_data_dir():
            st = setup_project()
            sid = "unseen1"
            api = FakeApi(responses={"createForumTopic": [{"message_thread_id": 8}]})
            run(make_payload("Stop", session_id=sid, last_assistant_message="a"), api)
            s = st.get_session(sid)
            self.assertEqual(s["topic_id"], 8)
            self.assertIsNone(s["secret"])
            self.assertTrue(s["account"])
            api2 = FakeApi()
            run(make_payload("Notification", session_id=sid, message="m"), api2)
            self.assertEqual([c[0] for c in api2.calls], ["sendMessage"])
            self.assertEqual(api2.calls[0][1]["message_thread_id"], 8)

    def test_blocked_stop_still_closes_main_cards(self):
        with temp_data_dir():
            st = setup_project()
            c = st.add_card({"session_id": "s1", "agent_id": None})
            _, api = run(make_payload("Stop", session_id="s1",
                                      background_tasks=[{"type": "workflow", "status": "running"}]))
            self.assertEqual(api.calls, [])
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
            _, api = run(make_payload("Notification", session_id=sid,
                                      message="password=hunter2hunter2 ok"))
            self.assertNotIn("hunter2hunter2", api.calls[-1][1]["text"])
            nudged = st.get_session(sid)["last_nudge"]
            self.assertGreater(nudged, 0)
            run(dict(p, source="compact"))
            self.assertEqual(st.get_session(sid)["last_nudge"], nudged)


class TopicCacheTests(_AlwaysFinished):
    def _stop(self, st, err):
        p = make_payload("SessionStart")
        run(p)
        api = FakeApi(responses={"createForumTopic": [err]})
        run(make_payload("Stop", session_id=p["session_id"], last_assistant_message="x"), api)
        return api

    def test_unrelated_errors_do_not_poison_cache(self):
        for err in [TelegramError("Unauthorized", 401),
                    TelegramError("Forbidden: bot was kicked from the chat", 403),
                    TelegramError("Telegram returned an invalid response (HTTP 407)", 407),
                    TelegramError("Bad Request: chat not found", 400)]:
            with temp_data_dir():
                st = setup_project()
                api = self._stop(st, err)
                self.assertEqual([c[0] for c in api.calls], ["createForumTopic", "sendMessage"])
                self.assertFalse((st.dir / "topics.json").exists())

    def test_not_a_forum_sets_cache(self):
        with temp_data_dir():
            st = setup_project()
            self._stop(st, TelegramError("Bad Request: the chat is not a forum", 400))
            c = json.loads((st.dir / "topics.json").read_text())
            self.assertEqual((c["topics_unsupported"], c["chat_id"]), (True, 77))

    def _cache_then_stop(self, st, **cache):
        from bridge import fsutil
        fsutil.atomic_write_json(st.dir / "topics.json", dict(topics_unsupported=True, **cache))
        p = make_payload("SessionStart")
        run(p)
        api = FakeApi()
        run(make_payload("Stop", session_id=p["session_id"], last_assistant_message="x"), api)
        return [c[0] for c in api.calls]

    def test_cache_ignored_for_other_chat_or_when_old(self):
        with temp_data_dir():
            st = setup_project()
            self.assertEqual(self._cache_then_stop(st, chat_id=999, at=time.time()),
                             ["createForumTopic", "sendMessage"])
        with temp_data_dir():
            st = setup_project()
            self.assertEqual(self._cache_then_stop(st, chat_id=77, at=time.time() - 90000),
                             ["createForumTopic", "sendMessage"])
        with temp_data_dir():
            st = setup_project()
            self.assertEqual(self._cache_then_stop(st, chat_id=77, at=time.time()),
                             ["sendMessage"])


if __name__ == "__main__":
    unittest.main()
