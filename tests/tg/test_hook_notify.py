import json
import os
import time
import unittest

import hook
from bridge import config, paths, state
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


class HookTests(unittest.TestCase):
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


if __name__ == "__main__":
    unittest.main()
