import json
import os
import unittest
from unittest import mock

import hook
from bridge import config, decisions, lock, paths, proc, state, waiter
from bridge.telegram_api import TelegramError
from tests.tg.fakes import FakeApi, make_payload, temp_data_dir

FIX = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")
ME = (os.getpid(), proc.start_time(os.getpid()))
DEAD = (4242, 1000)  # pid/start pair that never matches a live process


def fixture(name, **over):
    with open(os.path.join(FIX, name), encoding="utf-8") as f:
        p = json.load(f)
    p.pop("_note", None)
    p.update(session_id="s1", cwd=os.getcwd())
    p.update(over)
    return p


class Ticker:
    """Fake monotonic clock; each sleep advances it and runs on_tick(n)."""

    def __init__(self, on_tick=None):
        self.t = 5000.0
        self.n = 0
        self.slept = []
        self.on_tick = on_tick

    def clock(self):
        return self.t

    def sleep(self, s):
        self.slept.append(s)
        self.t += s
        self.n += 1
        if self.on_tick:
            self.on_tick(self.n)


def setup(chat_id=77, claude=ME, topic_id=31):
    cwd = os.getcwd()
    root = paths.project_root(cwd)
    project = config.Project(root, "p", "123:TOK", chat_id)
    config.save(config.Config(5, {root: project}))
    st = state.ProjectState(paths.project_id(root))
    session = {"session_id": "s1", "cwd": cwd, "claude_pid": claude[0],
               "claude_start": claude[1], "topic_id": topic_id, "title": "t"}
    st.put_session(session)
    return project, st, session


def sent_api(**extra):
    responses = {"sendMessage": [{"message_id": 555}]}
    responses.update(extra)
    return FakeApi(responses=responses)


def run_waiter(payload, project, st, session, api, ticker, **kw):
    return waiter.handle_permission(payload, project, st, session, api,
                                    now=lambda: 1_000_000.0, clock=ticker.clock,
                                    sleep=ticker.sleep, **kw)


def only_card(st):
    cards = st._cards()
    assert len(cards) == 1, cards
    return cards[0]


def claim_on(st, n, answer):
    def tick(i):
        if i == n:
            st.write_claim(only_card(st)["card_id"], answer)
    return tick


class WaiterTests(unittest.TestCase):
    def test_waiter_returns_claim(self):
        with temp_data_dir():
            project, st, session = setup()
            p = fixture("permission_bash.json")
            api = sent_api()
            t = Ticker(claim_on(st, 1, {"action": "a", "text": None}))
            out = run_waiter(p, project, st, session, api, t)
            card = only_card(st)
            self.assertEqual(json.loads(out), decisions.decision_for(
                card, {"action": "a", "text": None}, p))
            self.assertEqual(t.slept, [0.5])
            send = api.calls[0]
            self.assertEqual(send[0], "sendMessage")
            self.assertEqual(send[1]["chat_id"], 77)
            self.assertEqual(send[1]["message_thread_id"], 31)
            self.assertIn("npm test", send[1]["text"])
            self.assertIn("inline_keyboard", send[1]["reply_markup"])
            edit = api.calls[-1]
            self.assertEqual(edit[0], "editMessageText")
            self.assertEqual(edit[1]["message_id"], 555)
            self.assertEqual(edit[1]["chat_id"], 77)
            self.assertNotIn("reply_markup", edit[1])
            self.assertTrue(edit[1]["text"].endswith("\n\n→ Allowed"))
            self.assertTrue(edit[1]["text"].startswith(send[1]["text"]))
            self.assertEqual(card["status"], "closed")
            self.assertEqual(card["outcome"], "allowed")

    def test_card_record_fields(self):
        with temp_data_dir():
            project, st, session = setup()
            p = fixture("permission_bash.json")
            seen = {}

            def tick(i):
                seen.update(only_card(st))
                st.write_claim(seen["card_id"], {"action": "d", "text": None})
            run_waiter(p, project, st, session, sent_api(), Ticker(tick))
            self.assertEqual(seen["session_id"], "s1")
            self.assertIsNone(seen["agent_id"])
            self.assertEqual(seen["kind"], "permission")
            self.assertEqual(seen["tool_name"], "Bash")
            self.assertEqual(seen["input_hash"], hook.input_hash(p["tool_input"]))
            self.assertEqual(seen["tool_input"], p["tool_input"])
            self.assertEqual(seen["suggestions"], p["permission_suggestions"])
            self.assertEqual(seen["expiry"], 1_000_000.0 + waiter.MAIN_DEADLINE)
            self.assertEqual(seen["waiter_pid"], os.getpid())
            self.assertEqual(seen["waiter_start"], proc.start_time(os.getpid()))
            self.assertEqual(seen["message_id"], 555)
            self.assertEqual(seen["chat_id"], 77)
            self.assertTrue(seen["text"].startswith("🔐 Bash"))
            self.assertEqual(seen["status"], "open")

    def test_waiter_silent_when_card_closed_locally(self):
        with temp_data_dir():
            project, st, session = setup()
            api = sent_api()

            def tick(i):
                if i == 3:
                    st.close_card(only_card(st)["card_id"], "answered at the terminal")
            out = run_waiter(fixture("permission_bash.json"), project, st, session, api,
                             Ticker(tick))
            self.assertEqual(out, "")
            self.assertEqual(only_card(st)["outcome"], "answered at the terminal")
            self.assertEqual(api.calls[-1][0], "editMessageText")
            self.assertTrue(api.calls[-1][1]["text"].endswith("→ Answered at the terminal"))

    def test_waiter_silent_when_claude_gone(self):
        with temp_data_dir():
            project, st, session = setup(claude=DEAD)
            t = Ticker()
            out = run_waiter(fixture("permission_bash.json"), project, st, session,
                             sent_api(), t)
            self.assertEqual(out, "")
            self.assertLessEqual(sum(t.slept), 3)
            self.assertEqual(only_card(st)["status"], "closed")

    def test_claude_check_skipped_without_start(self):
        with temp_data_dir():
            project, st, session = setup(claude=(4242, None))
            t = Ticker(claim_on(st, 2, {"action": "a", "text": None}))
            out = run_waiter(fixture("permission_bash.json"), project, st, session,
                             sent_api(), t)
            self.assertEqual(json.loads(out)["hookSpecificOutput"]["decision"],
                             {"behavior": "allow"})

    def test_waiter_silent_when_session_file_gone(self):
        with temp_data_dir():
            project, st, session = setup()

            def tick(i):
                st.remove_session("s1")
            out = run_waiter(fixture("permission_bash.json"), project, st, session,
                             sent_api(), Ticker(tick))
            self.assertEqual(out, "")
            self.assertEqual(only_card(st)["status"], "closed")

    def test_waiter_without_network_emits_nothing(self):
        with temp_data_dir():
            project, st, session = setup()
            api = FakeApi(responses={"sendMessage": [TelegramError("down")]})
            t = Ticker()
            out = run_waiter(fixture("permission_bash.json"), project, st, session, api, t)
            self.assertEqual(out, "")
            self.assertEqual(t.slept, [])
            self.assertEqual([c[0] for c in api.calls], ["sendMessage"])
            card = only_card(st)
            self.assertEqual((card["status"], card["outcome"]), ("closed", "send failed"))

    def test_send_without_message_id_emits_nothing(self):
        with temp_data_dir():
            project, st, session = setup()
            api = FakeApi(responses={"sendMessage": [{}]})
            out = run_waiter(fixture("permission_bash.json"), project, st, session, api, Ticker())
            self.assertEqual(out, "")
            self.assertEqual(only_card(st)["outcome"], "send failed")

    def test_subagent_deadline_shorter(self):
        with temp_data_dir():
            project, st, session = setup()
            t = Ticker()
            start = t.clock()
            api = sent_api()
            out = run_waiter(fixture("permission_bash.json", agent_id="ag1"), project, st,
                             session, api, t)
            self.assertEqual(out, "")
            self.assertLessEqual(t.clock() - start, waiter.SUBAGENT_DEADLINE)
            self.assertGreaterEqual(t.clock() - start, waiter.SUBAGENT_DEADLINE - 0.5)
            card = only_card(st)
            self.assertEqual(card["agent_id"], "ag1")
            self.assertLessEqual(card["expiry"] - 1_000_000.0, 600)
            self.assertEqual(card["outcome"], "expired")
            self.assertTrue(api.calls[-1][1]["text"].endswith("→ Expired"))

    def test_main_deadline(self):
        self.assertEqual(waiter.MAIN_DEADLINE, 23 * 3600)
        self.assertEqual(waiter.SUBAGENT_DEADLINE, 600)
        self.assertEqual(hook.MAIN_DEADLINE, 23 * 3600)
        self.assertEqual(hook.SUBAGENT_DEADLINE, 600)

    def test_claim_loses_race_with_terminal_close(self):
        with temp_data_dir():
            project, st, session = setup()
            api = sent_api()

            def tick(i):
                cid = only_card(st)["card_id"]
                st.write_claim(cid, {"action": "a", "text": None})
                st.close_card(cid, "answered at the terminal")
            out = run_waiter(fixture("permission_bash.json"), project, st, session, api,
                             Ticker(tick))
            self.assertEqual(out, "")
            self.assertEqual(only_card(st)["outcome"], "answered at the terminal")
            self.assertFalse(any("Allowed" in c[1].get("text", "") for c in api.calls))

    def test_unsupported_claim_emits_nothing(self):
        with temp_data_dir():
            project, st, session = setup()
            for answer in ({"action": "s7", "text": None}, {"action": "pa", "text": None},
                           ["garbage"]):
                out = run_waiter(fixture("permission_bash.json"), project, st, session,
                                 sent_api(), Ticker(lambda i, a=answer: [
                                     st.write_claim(c["card_id"], a)
                                     for c in st.open_cards("s1")]))
                self.assertEqual(out, "", answer)
            outcomes = sorted(c["outcome"] for c in st._cards())
            self.assertEqual(outcomes, ["unsupported answer"] * 3)

    def test_non_ascii_answer_is_escaped(self):
        with temp_data_dir():
            project, st, session = setup()
            p = fixture("permission_question.json")
            answer = {"action": "answers", "answers": {"0": "Tiếng Việt ✓ 日本"}}
            api = sent_api()
            out = run_waiter(p, project, st, session, api, Ticker(claim_on(st, 1, answer)))
            out.encode("ascii")  # cp1252-safe
            d = json.loads(out)["hookSpecificOutput"]["decision"]
            self.assertEqual(d["updatedInput"]["answers"], {"Which database?": "Tiếng Việt ✓ 日本"})
            self.assertEqual(d["updatedInput"]["questions"], p["tool_input"]["questions"])
            self.assertEqual(only_card(st)["kind"], "question")
            self.assertTrue(api.calls[-1][1]["text"].endswith("→ Answered"))

    def test_deny_with_note_non_ascii(self):
        with temp_data_dir():
            project, st, session = setup()
            out = run_waiter(fixture("permission_bash.json"), project, st, session, sent_api(),
                             Ticker(claim_on(st, 1, {"action": "n", "text": "không — dùng yarn"})))
            out.encode("ascii")
            self.assertEqual(json.loads(out)["hookSpecificOutput"]["decision"]["message"],
                             "Denied from Telegram: không — dùng yarn")

    def test_plan_approve_auto(self):
        with temp_data_dir():
            project, st, session = setup()
            p = fixture("permission_plan.json")
            api = sent_api()
            out = run_waiter(p, project, st, session, api,
                             Ticker(claim_on(st, 1, {"action": "pa", "text": None})))
            d = json.loads(out)["hookSpecificOutput"]["decision"]
            self.assertEqual(d["updatedPermissions"][0]["mode"], "auto")
            card = only_card(st)
            self.assertEqual((card["kind"], card["outcome"]), ("plan", "approved"))
            self.assertIn("Plan ready", api.calls[0][1]["text"])

    def test_poll_fallback_called_and_errors_swallowed(self):
        with temp_data_dir():
            project, st, session = setup()
            calls = []

            def fallback():
                calls.append(1)
                raise RuntimeError("boom")
            out = run_waiter(fixture("permission_bash.json"), project, st, session, sent_api(),
                             Ticker(claim_on(st, 3, {"action": "a", "text": None})),
                             poll_fallback=fallback)
            self.assertEqual(len(calls), 3)
            self.assertNotEqual(out, "")

    def test_edit_failure_still_returns_decision(self):
        with temp_data_dir():
            project, st, session = setup()
            api = sent_api(editMessageText=[TelegramError("gone")])
            out = run_waiter(fixture("permission_bash.json"), project, st, session, api,
                             Ticker(claim_on(st, 1, {"action": "a", "text": None})))
            self.assertEqual(json.loads(out)["hookSpecificOutput"]["decision"],
                             {"behavior": "allow"})

    def test_creates_topic_when_missing(self):
        with temp_data_dir():
            project, st, session = setup(topic_id=None)
            api = sent_api(createForumTopic=[{"message_thread_id": 44}])
            run_waiter(fixture("permission_bash.json"), project, st, session, api,
                       Ticker(claim_on(st, 1, {"action": "a", "text": None})),
                       topic_fn=hook.ensure_topic)
            self.assertEqual(api.calls[0][0], "createForumTopic")
            self.assertEqual(api.calls[1][1]["message_thread_id"], 44)

    def test_subagent_card_is_labelled(self):
        with temp_data_dir():
            project, st, session = setup()
            api = sent_api()
            run_waiter(fixture("permission_bash.json", agent_id="ag1"), project, st, session,
                       api, Ticker(claim_on(st, 1, {"action": "a", "text": None})))
            self.assertTrue(api.calls[0][1]["text"].startswith("🤖 Subagent — 🔐 Bash"))
            api = sent_api()
            run_waiter(fixture("permission_bash.json"), project, st, session,
                       api, Ticker(lambda i: [st.write_claim(c["card_id"], {"action": "a"})
                                               for c in st.open_cards("s1")]))
            self.assertTrue(api.calls[0][1]["text"].startswith("🔐 Bash"))

    def test_subagent_label_stays_within_cap(self):
        from bridge import cards
        with temp_data_dir():
            project, st, session = setup()
            api = sent_api()
            p = fixture("permission_plan.json", agent_id="ag1",
                        tool_input={"plan": "x" * 3000 + "😀" * 2000})
            run_waiter(p, project, st, session, api,
                       Ticker(claim_on(st, 1, {"action": "pm", "text": None})))
            sent = api.calls[0][1]["text"]
            self.assertTrue(sent.startswith("🤖 Subagent — 📋 Plan ready"))
            self.assertLessEqual(cards._u16(sent), cards.MAX_TEXT)
            self.assertLessEqual(cards._u16(api.calls[-1][1]["text"]), cards.MAX_TEXT)

    def test_question_without_valid_questions_is_silent(self):
        with temp_data_dir():
            project, st, session = setup()
            api = sent_api()
            for ti in ({"questions": []}, {"questions": [{"question": 3}, "x"]}, {}, None):
                p = fixture("permission_question.json", tool_input=ti)
                t = Ticker()
                self.assertEqual(run_waiter(p, project, st, session, api, t), "")
                self.assertEqual(t.slept, [])
            self.assertEqual(api.calls, [])
            self.assertEqual(st._cards(), [])

    def test_transient_read_failures_do_not_end_wait(self):
        with temp_data_dir():
            project, st, session = setup()
            real_gs, real_gc, real_hs = st.get_session, st.get_card, st.has_session
            misses = {"gs": 1, "gc": 1, "hs": 1}

            def flaky(name, real, miss_value):
                def f(*a, **k):
                    if misses[name]:
                        misses[name] -= 1
                        return miss_value
                    return real(*a, **k)
                return f
            st.get_session = flaky("gs", real_gs, None)
            st.get_card = flaky("gc", real_gc, None)
            st.has_session = flaky("hs", real_hs, False)
            t = Ticker(claim_on(st, 3, {"action": "a", "text": None}))
            out = run_waiter(fixture("permission_bash.json"), project, st, session,
                             sent_api(), t)
            self.assertEqual(json.loads(out)["hookSpecificOutput"]["decision"],
                             {"behavior": "allow"})
            self.assertEqual(t.n, 3)

    def test_claude_identity_read_once_from_passed_session(self):
        with temp_data_dir():
            project, st, session = setup()
            on_disk = dict(session, claude_pid=DEAD[0], claude_start=DEAD[1])
            st.put_session(on_disk)  # a rewrite on disk must not change who we watch
            out = run_waiter(fixture("permission_bash.json"), project, st, session, sent_api(),
                             Ticker(claim_on(st, 2, {"action": "a", "text": None})))
            self.assertNotEqual(out, "")

    def test_no_leader_hook_polls_itself(self):
        with temp_data_dir():
            _, st, _ = setup()

            class BotApi(FakeApi):
                """A bot with no leader: the tap only arrives through the hook's own poll."""
                def call(self, method, **params):
                    self.calls.append((method, params))
                    if method == "sendMessage":
                        return {"message_id": 7}
                    if method == "getUpdates":
                        cards_ = st.open_cards("s1")
                        if not cards_:
                            return []
                        return [{"update_id": 50, "callback_query": {
                            "id": "q1", "from": {"id": 5}, "data": cards_[0]["card_id"] + ":a",
                            "message": {"message_id": 7, "chat": {"id": 77, "type": "private"}}}}]
                    return {}
            api = BotApi()
            with mock.patch.object(waiter, "MAIN_DEADLINE", 3):  # fail, don't hang, if unwired
                out = hook.main(json.dumps(fixture("permission_bash.json")),
                                {"CLAUDE_CONFIG_DIR": os.getcwd()},
                                api_factory=lambda token: api, proc_info=ME)
            self.assertNotEqual(out, "")
            self.assertEqual(json.loads(out)["hookSpecificOutput"]["decision"],
                             {"behavior": "allow"})
            methods = [c[0] for c in api.calls]
            self.assertIn("getUpdates", methods)
            self.assertIn("answerCallbackQuery", methods)
            gu = [p for m, p in api.calls if m == "getUpdates"][0]
            self.assertEqual(gu["timeout"], 2)
            self.assertEqual(st.get_offset(), 51)
            other = lock.PollLock(st.dir)  # released once the hook is done
            self.assertTrue(other.try_acquire())
            other.release()

    def tap_api(self, st, fail=None):
        class BotApi(FakeApi):
            def call(self, method, **params):
                self.calls.append((method, params))
                if method == "sendMessage":
                    return {"message_id": 7}
                if method == "getUpdates":
                    if fail is not None:
                        raise fail
                    cards_ = st.open_cards("s1")
                    if not cards_:
                        return []
                    return [{"update_id": 50, "callback_query": {
                        "id": "q1", "from": {"id": 5}, "data": cards_[0]["card_id"] + ":a",
                        "message": {"message_id": 7, "chat": {"id": 77, "type": "private"}}}}]
                return {}
        return BotApi()

    def test_hook_fallback_does_not_cache_a_bad_config(self):
        with temp_data_dir():
            _, st, _ = setup()
            api = self.tap_api(st)
            real = config.load
            n = []

            def flaky_load():  # call 1 is find_project; call 2 is the fallback's first load
                n.append(1)
                return config.Config(None, {}) if len(n) == 2 else real()
            with mock.patch.object(waiter, "MAIN_DEADLINE", 4), \
                    mock.patch.object(config, "load", flaky_load):
                out = hook.main(json.dumps(fixture("permission_bash.json")),
                                {"CLAUDE_CONFIG_DIR": os.getcwd()},
                                api_factory=lambda token: api, proc_info=ME)
            self.assertNotEqual(out, "")
            self.assertEqual(json.loads(out)["hookSpecificOutput"]["decision"],
                             {"behavior": "allow"})
            self.assertGreaterEqual(len(n), 3)  # the bad load was retried, not cached

    def test_hook_fallback_backs_off_on_errors(self):
        with temp_data_dir():
            _, st, _ = setup()
            api = self.tap_api(st, fail=TelegramError("down", 500))
            with mock.patch.object(waiter, "MAIN_DEADLINE", 3):
                out = hook.main(json.dumps(fixture("permission_bash.json")),
                                {"CLAUDE_CONFIG_DIR": os.getcwd()},
                                api_factory=lambda token: api, proc_info=ME)
            self.assertEqual(out, "")
            self.assertEqual([c[0] for c in api.calls].count("getUpdates"), 1)

    def test_hook_fallback_api_has_short_socket_timeouts(self):
        with temp_data_dir():
            _, st, _ = setup()
            made = []

            def factory(token):
                a = self.tap_api(st)
                a.timeout, a.poll_slack = 1.5, 10
                made.append(a)
                return a
            hook.main(json.dumps(fixture("permission_bash.json")),
                      {"CLAUDE_CONFIG_DIR": os.getcwd()}, api_factory=factory, proc_info=ME)
            pollers = [a for a in made if "getUpdates" in [c[0] for c in a.calls]]
            self.assertEqual(len(pollers), 1)
            self.assertEqual((pollers[0].timeout, pollers[0].poll_slack), (4, 3))

    def test_hook_does_not_poll_while_a_leader_holds_the_lock(self):
        with temp_data_dir():
            _, st, _ = setup()
            holder = lock.PollLock(st.dir)
            self.assertTrue(holder.try_acquire())
            try:
                class TapApi(FakeApi):
                    def call(self, method, **params):
                        r = super().call(method, **params)
                        if method == "sendMessage":
                            for c in st.open_cards("s1"):
                                st.write_claim(c["card_id"], {"action": "d", "text": None})
                        return r
                api = TapApi(responses={"sendMessage": [{"message_id": 7}]})
                out = hook.main(json.dumps(fixture("permission_bash.json")),
                                {"CLAUDE_CONFIG_DIR": os.getcwd()},
                                api_factory=lambda token: api, proc_info=ME)
                self.assertEqual(json.loads(out)["hookSpecificOutput"]["decision"]["behavior"],
                                 "deny")
                self.assertNotIn("getUpdates", [c[0] for c in api.calls])
            finally:
                holder.release()


class WaitForAnswerTests(unittest.TestCase):
    def test_returns_existing_claim_without_sleeping(self):
        with temp_data_dir():
            _, st, session = setup()
            cid = st.add_card({"session_id": "s1"})
            st.write_claim(cid, {"action": "a", "text": None})
            t = Ticker()
            got = waiter.wait_for_answer(st, cid, t.clock() + 10, session, lambda: None,
                                         clock=t.clock, sleep=t.sleep)
            self.assertEqual(got, {"action": "a", "text": None})
            self.assertEqual(t.slept, [])

    def test_deadline(self):
        with temp_data_dir():
            _, st, session = setup()
            cid = st.add_card({"session_id": "s1"})
            t = Ticker()
            got = waiter.wait_for_answer(st, cid, t.clock() + 2, session, lambda: None,
                                         clock=t.clock, sleep=t.sleep)
            self.assertIsNone(got)
            self.assertEqual(t.slept, [0.5] * 4)

    def test_missing_card_is_none(self):
        with temp_data_dir():
            _, st, session = setup()
            t = Ticker()
            self.assertIsNone(waiter.wait_for_answer(st, "abcdefabcdef", t.clock() + 10, session,
                                                     lambda: None, clock=t.clock, sleep=t.sleep))


class HookPermissionTests(unittest.TestCase):
    def run_hook(self, payload, api, proc_info=ME):
        return hook.main(json.dumps(payload), {"CLAUDE_CONFIG_DIR": os.getcwd()},
                         api_factory=lambda token: api, proc_info=proc_info)

    def test_without_chat_id_returns_nothing(self):
        with temp_data_dir():
            setup(chat_id=None)
            api = sent_api()
            self.assertEqual(self.run_hook(fixture("permission_bash.json"), api), "")
            self.assertEqual(api.calls, [])

    def test_registers_session_and_claude_gone_is_silent(self):
        with temp_data_dir():
            _, st, _ = setup()
            p = fixture("permission_bash.json", session_id="fresh1")
            api = sent_api(createForumTopic=[{"message_thread_id": 9}])
            out = self.run_hook(p, api, proc_info=DEAD)
            self.assertEqual(out, "")
            self.assertEqual(st.get_session("fresh1")["claude_pid"], 4242)
            self.assertEqual([c[0] for c in api.calls],
                             ["createForumTopic", "sendMessage", "editMessageText"])
            card = [c for c in st._cards() if c["session_id"] == "fresh1"][0]
            self.assertEqual(card["outcome"], "answered at the terminal")

    def test_hook_emits_decision_json(self):
        with temp_data_dir():
            _, st, _ = setup()

            class TapApi(FakeApi):
                def call(self, method, **params):
                    r = super().call(method, **params)
                    if method == "sendMessage":
                        for c in st.open_cards("s1"):
                            st.write_claim(c["card_id"], {"action": "s0", "text": None})
                    return r
            p = fixture("permission_bash.json")
            api = TapApi(responses={"sendMessage": [{"message_id": 7}]})
            out = self.run_hook(p, api)
            self.assertEqual(json.loads(out), {"hookSpecificOutput": {
                "hookEventName": "PermissionRequest",
                "decision": {"behavior": "allow",
                             "updatedPermissions": [p["permission_suggestions"][0]]}}})
            self.assertEqual(api.calls[-1][0], "editMessageText")

    def test_bad_payload_is_silent(self):
        with temp_data_dir():
            setup()
            api = sent_api()
            out = self.run_hook(fixture("permission_bash.json", tool_name=None), api,
                                proc_info=DEAD)
            self.assertEqual(out, "")
            self.assertEqual(api.calls, [])


class UpdateCardTests(unittest.TestCase):
    def test_update_card_merges_fields_and_keeps_closed(self):
        with temp_data_dir():
            st = state.ProjectState("p1")
            cid = st.add_card({"session_id": "s1", "kind": "permission"})
            self.assertTrue(st.update_card(cid, message_id=5))
            self.assertEqual(st.get_card(cid)["message_id"], 5)
            self.assertEqual(st.get_card(cid)["kind"], "permission")
            st.close_card(cid, "expired")
            st.update_card(cid, text="x")
            self.assertEqual(st.get_card(cid)["status"], "closed")
            self.assertFalse(st.update_card("nope00000000", a=1))
            self.assertFalse(st.update_card("../x", a=1))


if __name__ == "__main__":
    unittest.main()
