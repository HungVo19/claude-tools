import json
import os
import threading
import time
import unittest
from unittest import mock

import hook
from bridge import cards, config, decisions, outbox, paths, proc, state, waiter
from tests.tg.fakes import temp_data_dir

FIX = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")
ME = (os.getpid(), proc.start_time(os.getpid()))
DEAD = (4242, 1000)  # pid/start pair that never matches a live process
ALLOW = {"action": "a", "text": None}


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


def run_waiter(payload, project, st, session, ticker, **kw):
    return waiter.handle_permission(payload, project, st, session,
                                    now=lambda: 1_000_000.0, clock=ticker.clock,
                                    sleep=ticker.sleep, **kw)


def only_card(st):
    cards_ = st._cards()
    assert len(cards_) == 1, cards_
    return cards_[0]


def queued(st, kind=None):
    """The outbox items, oldest first (optionally only one kind)."""
    return [i for _, i in outbox.pending(st) if kind is None or i["kind"] == kind]


def edit_outcomes(st):
    return [i["outcome"] for i in queued(st, "card_edit")]


def claim_on(st, n, answer):
    def tick(i):
        if i == n:
            st.write_claim(only_card(st)["card_id"], answer)
    return tick


def posted(st, then=None):
    """Tick 1: the leader's sender has posted the card (it sets message_id)."""
    def tick(i):
        if i == 1:
            st.update_card(only_card(st)["card_id"], message_id=555, chat_id=77)
        if then:
            then(i)
    return tick


def no_api(calls):
    def factory(token):
        calls.append(token)
        raise AssertionError("the PermissionRequest hook made an Api")
    return factory


def run_hook_async(payload, api_factory):
    """hook.main in a thread (it really waits); returns (thread, box)."""
    box = {}

    def go():
        box["out"] = hook.main(json.dumps(payload), {"CLAUDE_CONFIG_DIR": os.getcwd()},
                               api_factory=api_factory, proc_info=ME)
    t = threading.Thread(target=go, daemon=True)
    t.start()
    return t, box


def wait_for(fn, timeout=2.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        got = fn()
        if got:
            return got
        time.sleep(0.02)
    return fn()


class OutboxWaiterTests(unittest.TestCase):
    def test_post_wait(self):
        self.assertEqual(waiter.POST_WAIT, 120)

    def test_card_is_queued_not_sent(self):
        with temp_data_dir():
            _, st, _ = setup()
            calls = []
            with mock.patch.object(waiter, "MAIN_DEADLINE", 10):  # fail, don't hang
                t, box = run_hook_async(fixture("permission_bash.json"), no_api(calls))
                items = wait_for(lambda: queued(st, "card"))
                self.assertEqual(len(items), 1)
                card = only_card(st)
                self.assertEqual(items[0]["card_id"], card["card_id"])
                st.update_card(card["card_id"], message_id=555, chat_id=77)
                st.write_claim(card["card_id"], ALLOW)
                t.join(5)
            self.assertFalse(t.is_alive())
            self.assertEqual(json.loads(box["out"])["hookSpecificOutput"]["decision"],
                             {"behavior": "allow"})
            edits = queued(st, "card_edit")
            self.assertEqual(len(edits), 1)
            self.assertEqual(edits[0]["card_id"], card["card_id"])
            self.assertEqual(edits[0]["outcome"], decisions.outcome_for(ALLOW))
            self.assertEqual(edits[0]["outcome"], "allowed")
            self.assertEqual(calls, [])

    def test_card_not_posted_in_time_falls_back_to_terminal(self):
        with temp_data_dir():
            project, st, session = setup()
            t = Ticker()
            start = t.clock()
            out = run_waiter(fixture("permission_bash.json"), project, st, session, t)
            self.assertEqual(out, "")
            card = only_card(st)
            self.assertEqual((card["status"], card["outcome"]), ("closed", "not sent"))
            self.assertGreaterEqual(t.clock() - start, waiter.POST_WAIT)
            self.assertLessEqual(t.clock() - start, waiter.POST_WAIT + 1)
            self.assertEqual(len(queued(st, "card")), 1)
            self.assertEqual(queued(st, "card_edit"), [])

    def test_subagent_card_not_posted_gives_up_at_post_wait(self):
        with temp_data_dir():
            project, st, session = setup()
            t = Ticker()
            start = t.clock()
            out = run_waiter(fixture("permission_bash.json", agent_id="ag1"), project, st,
                             session, t)
            self.assertEqual(out, "")
            self.assertLess(t.clock() - start, waiter.SUBAGENT_DEADLINE)
            self.assertEqual(only_card(st)["outcome"], "not sent")

    def test_posted_card_waits_past_post_wait(self):
        with temp_data_dir():
            project, st, session = setup()
            t = Ticker(posted(st, then=lambda i: i == 400 and st.write_claim(
                only_card(st)["card_id"], ALLOW)))
            out = run_waiter(fixture("permission_bash.json"), project, st, session, t)
            self.assertEqual(json.loads(out)["hookSpecificOutput"]["decision"],
                             {"behavior": "allow"})
            self.assertEqual(t.n, 400)  # 200 s: well past POST_WAIT

    def test_card_posted_during_not_sent_close_gets_an_edit(self):
        # the sender writes message_id between the waiter's read and its close:
        # its is_closed() check saw an open card, so the waiter must queue the edit
        with temp_data_dir():
            project, st, session = setup()
            real_close = st.close_card

            def close(cid, outcome):
                if outcome == "not sent":
                    st.update_card(cid, message_id=555, chat_id=77)
                return real_close(cid, outcome)
            st.close_card = close
            out = run_waiter(fixture("permission_bash.json"), project, st, session, Ticker())
            self.assertEqual(out, "")
            self.assertEqual(only_card(st)["outcome"], "not sent")
            self.assertEqual(edit_outcomes(st), ["not sent"])

    def test_card_posted_just_after_post_wait_keeps_waiting(self):
        with temp_data_dir():
            project, st, session = setup()
            real_wait = waiter.wait_for_answer
            calls = []

            def wait(*a, **k):
                got = real_wait(*a, **k)
                calls.append(k.get("post_wait_until"))
                if len(calls) == 1:  # gave up on an unposted card; the sender posts now
                    st.update_card(only_card(st)["card_id"], message_id=555, chat_id=77)
                    st.write_claim(only_card(st)["card_id"], ALLOW)
                return got
            with mock.patch.object(waiter, "wait_for_answer", wait):
                out = run_waiter(fixture("permission_bash.json"), project, st, session, Ticker())
            self.assertEqual(json.loads(out)["hookSpecificOutput"]["decision"],
                             {"behavior": "allow"})
            self.assertEqual(len(calls), 2)
            self.assertIsNone(calls[1])  # the second wait has no post-wait limit
            self.assertEqual(only_card(st)["outcome"], "allowed")
            self.assertEqual(edit_outcomes(st), ["allowed"])

    def test_waiter_makes_no_api_calls(self):
        with temp_data_dir():
            _, st, _ = setup()
            calls = []
            with mock.patch.object(waiter, "MAIN_DEADLINE", 10):
                t, box = run_hook_async(fixture("permission_bash.json"), no_api(calls))
                item = wait_for(lambda: queued(st, "card"))[0]
                st.update_card(item["card_id"], message_id=7, chat_id=77)
                st.write_claim(item["card_id"], ALLOW)
                t.join(5)
            self.assertEqual(json.loads(box["out"])["hookSpecificOutput"]["decision"],
                             {"behavior": "allow"})
            self.assertEqual(calls, [])
            self.assertEqual(only_card(st)["outcome"], "allowed")
            self.assertEqual(edit_outcomes(st), ["allowed"])

    def test_queue_failure_falls_back_to_terminal_at_once(self):
        with temp_data_dir():
            project, st, session = setup()
            t = Ticker()
            with mock.patch.object(outbox, "put", lambda *a, **k: None):
                out = run_waiter(fixture("permission_bash.json"), project, st, session, t)
            self.assertEqual(out, "")
            self.assertEqual(t.slept, [])
            card = only_card(st)
            self.assertEqual((card["status"], card["outcome"]), ("closed", "not sent"))


class WaiterTests(unittest.TestCase):
    def test_waiter_returns_claim(self):
        with temp_data_dir():
            project, st, session = setup()
            session["transcript_path"] = "D:/x/s1.jsonl"
            p = fixture("permission_bash.json")
            t = Ticker(claim_on(st, 1, ALLOW))
            out = run_waiter(p, project, st, session, t)
            card = only_card(st)
            self.assertEqual(json.loads(out), decisions.decision_for(card, ALLOW, p))
            self.assertEqual(t.slept, [0.5])
            item, edit = queued(st)
            self.assertEqual(item["kind"], "card")
            self.assertEqual(item["session_id"], "s1")
            self.assertEqual(item["card_id"], card["card_id"])
            self.assertEqual(item["topic_id"], 31)
            self.assertEqual(item["label"], "t")
            self.assertEqual(item["transcript_path"], "D:/x/s1.jsonl")
            self.assertIn("npm test", item["text"])
            self.assertIn("inline_keyboard", item["markup"])
            self.assertEqual(edit["kind"], "card_edit")
            self.assertEqual(edit["card_id"], card["card_id"])
            self.assertEqual(edit["outcome"], "allowed")
            self.assertTrue(waiter._outcome_text(item["text"], "allowed")
                            .endswith("\n\n→ Allowed"))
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
            run_waiter(p, project, st, session, Ticker(tick))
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
            self.assertNotIn("message_id", seen)  # the sender sets it once posted
            self.assertEqual(seen["status"], "open")

    def test_turn_had_card_is_set(self):
        with temp_data_dir():
            project, st, session = setup()
            run_waiter(fixture("permission_bash.json"), project, st, session,
                       Ticker(claim_on(st, 1, ALLOW)))
            self.assertTrue(st.get_session("s1")["turn_had_card"])

    def test_waiter_silent_when_card_closed_locally(self):
        with temp_data_dir():
            project, st, session = setup()

            def tick(i):
                if i == 3:
                    st.close_card(only_card(st)["card_id"], "answered at the terminal")
            out = run_waiter(fixture("permission_bash.json"), project, st, session,
                             Ticker(tick))
            self.assertEqual(out, "")
            self.assertEqual(only_card(st)["outcome"], "answered at the terminal")
            self.assertEqual(edit_outcomes(st), ["answered at the terminal"])

    def test_waiter_silent_when_claude_gone(self):
        with temp_data_dir():
            project, st, session = setup(claude=DEAD)
            t = Ticker()
            out = run_waiter(fixture("permission_bash.json"), project, st, session, t)
            self.assertEqual(out, "")
            self.assertLessEqual(sum(t.slept), 3)
            self.assertEqual(only_card(st)["status"], "closed")
            self.assertEqual(edit_outcomes(st), ["answered at the terminal"])

    def test_claude_check_skipped_without_start(self):
        with temp_data_dir():
            project, st, session = setup(claude=(4242, None))
            t = Ticker(claim_on(st, 2, ALLOW))
            out = run_waiter(fixture("permission_bash.json"), project, st, session, t)
            self.assertEqual(json.loads(out)["hookSpecificOutput"]["decision"],
                             {"behavior": "allow"})

    def test_waiter_silent_when_session_file_gone(self):
        with temp_data_dir():
            project, st, session = setup()

            def tick(i):
                st.remove_session("s1")
            out = run_waiter(fixture("permission_bash.json"), project, st, session,
                             Ticker(tick))
            self.assertEqual(out, "")
            self.assertEqual(only_card(st)["status"], "closed")

    def test_subagent_deadline_shorter(self):
        with temp_data_dir():
            project, st, session = setup()
            t = Ticker(posted(st))
            start = t.clock()
            out = run_waiter(fixture("permission_bash.json", agent_id="ag1"), project, st,
                             session, t)
            self.assertEqual(out, "")
            self.assertLessEqual(t.clock() - start, waiter.SUBAGENT_DEADLINE)
            self.assertGreaterEqual(t.clock() - start, waiter.SUBAGENT_DEADLINE - 0.5)
            card = only_card(st)
            self.assertEqual(card["agent_id"], "ag1")
            self.assertLessEqual(card["expiry"] - 1_000_000.0, 600)
            self.assertEqual(card["outcome"], "expired")
            self.assertEqual(edit_outcomes(st), ["expired"])

    def test_main_deadline(self):
        self.assertEqual(waiter.MAIN_DEADLINE, 23 * 3600)
        self.assertEqual(waiter.SUBAGENT_DEADLINE, 600)
        self.assertEqual(hook.MAIN_DEADLINE, 23 * 3600)
        self.assertEqual(hook.SUBAGENT_DEADLINE, 600)

    def test_claim_loses_race_with_terminal_close(self):
        with temp_data_dir():
            project, st, session = setup()

            def tick(i):
                cid = only_card(st)["card_id"]
                st.write_claim(cid, ALLOW)
                st.close_card(cid, "answered at the terminal")
            out = run_waiter(fixture("permission_bash.json"), project, st, session,
                             Ticker(tick))
            self.assertEqual(out, "")
            self.assertEqual(only_card(st)["outcome"], "answered at the terminal")
            self.assertEqual(edit_outcomes(st), ["answered at the terminal"])

    def test_unsupported_claim_emits_nothing(self):
        with temp_data_dir():
            project, st, session = setup()
            for answer in ({"action": "s7", "text": None}, {"action": "pa", "text": None},
                           ["garbage"]):
                out = run_waiter(fixture("permission_bash.json"), project, st, session,
                                 Ticker(lambda i, a=answer: [
                                     st.write_claim(c["card_id"], a)
                                     for c in st.open_cards("s1")]))
                self.assertEqual(out, "", answer)
            outcomes = sorted(c["outcome"] for c in st._cards())
            self.assertEqual(outcomes, ["unsupported answer"] * 3)
            self.assertEqual(edit_outcomes(st), ["unsupported answer"] * 3)

    def test_non_ascii_answer_is_escaped(self):
        with temp_data_dir():
            project, st, session = setup()
            p = fixture("permission_question.json")
            answer = {"action": "answers", "answers": {"0": "Tiếng Việt ✓ 日本"}}
            out = run_waiter(p, project, st, session, Ticker(claim_on(st, 1, answer)))
            out.encode("ascii")  # cp1252-safe
            d = json.loads(out)["hookSpecificOutput"]["decision"]
            self.assertEqual(d["updatedInput"]["answers"], {"Which database?": "Tiếng Việt ✓ 日本"})
            self.assertEqual(d["updatedInput"]["questions"], p["tool_input"]["questions"])
            self.assertEqual(only_card(st)["kind"], "question")
            self.assertEqual(edit_outcomes(st), ["answered"])

    def test_deny_with_note_non_ascii(self):
        with temp_data_dir():
            project, st, session = setup()
            out = run_waiter(fixture("permission_bash.json"), project, st, session,
                             Ticker(claim_on(st, 1, {"action": "n", "text": "không — dùng yarn"})))
            out.encode("ascii")
            self.assertEqual(json.loads(out)["hookSpecificOutput"]["decision"]["message"],
                             "Denied from Telegram: không — dùng yarn")

    def test_plan_approve_auto(self):
        with temp_data_dir():
            project, st, session = setup()
            p = fixture("permission_plan.json")
            out = run_waiter(p, project, st, session,
                             Ticker(claim_on(st, 1, {"action": "pa", "text": None})))
            d = json.loads(out)["hookSpecificOutput"]["decision"]
            self.assertEqual(d["updatedPermissions"][0]["mode"], "auto")
            card = only_card(st)
            self.assertEqual((card["kind"], card["outcome"]), ("plan", "approved"))
            self.assertIn("Plan ready", queued(st, "card")[0]["text"])

    def test_edit_queue_failure_still_returns_decision(self):
        with temp_data_dir():
            project, st, session = setup()
            real = outbox.put

            def put(st_, kind, sid, **fields):
                return None if kind == "card_edit" else real(st_, kind, sid, **fields)
            with mock.patch.object(outbox, "put", put):
                out = run_waiter(fixture("permission_bash.json"), project, st, session,
                                 Ticker(claim_on(st, 1, ALLOW)))
            self.assertEqual(json.loads(out)["hookSpecificOutput"]["decision"],
                             {"behavior": "allow"})

    def test_card_without_topic_is_left_to_the_sender(self):
        with temp_data_dir():
            project, st, session = setup(topic_id=None)
            run_waiter(fixture("permission_bash.json"), project, st, session,
                       Ticker(claim_on(st, 1, ALLOW)))
            item = queued(st, "card")[0]
            self.assertIsNone(item["topic_id"])  # the sender creates the topic
            self.assertIsNone(st.get_session("s1").get("topic_id"))

    def test_subagent_card_is_labelled(self):
        with temp_data_dir():
            project, st, session = setup()
            run_waiter(fixture("permission_bash.json", agent_id="ag1"), project, st, session,
                       Ticker(claim_on(st, 1, ALLOW)))
            self.assertTrue(queued(st, "card")[0]["text"].startswith("🤖 Subagent — 🔐 Bash"))
            run_waiter(fixture("permission_bash.json"), project, st, session,
                       Ticker(lambda i: [st.write_claim(c["card_id"], {"action": "a"})
                                         for c in st.open_cards("s1")]))
            self.assertTrue(queued(st, "card")[1]["text"].startswith("🔐 Bash"))

    def test_subagent_label_stays_within_cap(self):
        with temp_data_dir():
            project, st, session = setup()
            p = fixture("permission_plan.json", agent_id="ag1",
                        tool_input={"plan": "x" * 3000 + "😀" * 2000})
            run_waiter(p, project, st, session,
                       Ticker(claim_on(st, 1, {"action": "pm", "text": None})))
            sent = queued(st, "card")[0]["text"]
            self.assertTrue(sent.startswith("🤖 Subagent — 📋 Plan ready"))
            self.assertLessEqual(cards._u16(sent), cards.MAX_TEXT)
            outcome = edit_outcomes(st)[0]
            self.assertLessEqual(cards._u16(waiter._outcome_text(sent, outcome)), cards.MAX_TEXT)

    def test_question_without_valid_questions_is_silent(self):
        with temp_data_dir():
            project, st, session = setup()
            for ti in ({"questions": []}, {"questions": [{"question": 3}, "x"]}, {}, None):
                p = fixture("permission_question.json", tool_input=ti)
                t = Ticker()
                self.assertEqual(run_waiter(p, project, st, session, t), "")
                self.assertEqual(t.slept, [])
            self.assertEqual(queued(st), [])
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
            t = Ticker(claim_on(st, 3, ALLOW))
            out = run_waiter(fixture("permission_bash.json"), project, st, session, t)
            self.assertEqual(json.loads(out)["hookSpecificOutput"]["decision"],
                             {"behavior": "allow"})
            self.assertEqual(t.n, 3)

    def test_claude_identity_read_once_from_passed_session(self):
        with temp_data_dir():
            project, st, session = setup()
            on_disk = dict(session, claude_pid=DEAD[0], claude_start=DEAD[1])
            st.put_session(on_disk)  # a rewrite on disk must not change who we watch
            out = run_waiter(fixture("permission_bash.json"), project, st, session,
                             Ticker(claim_on(st, 2, ALLOW)))
            self.assertNotEqual(out, "")


class WaitForAnswerTests(unittest.TestCase):
    def test_returns_existing_claim_without_sleeping(self):
        with temp_data_dir():
            _, st, session = setup()
            cid = st.add_card({"session_id": "s1"})
            st.write_claim(cid, ALLOW)
            t = Ticker()
            got = waiter.wait_for_answer(st, cid, t.clock() + 10, session,
                                         clock=t.clock, sleep=t.sleep)
            self.assertEqual(got, ALLOW)
            self.assertEqual(t.slept, [])

    def test_deadline(self):
        with temp_data_dir():
            _, st, session = setup()
            cid = st.add_card({"session_id": "s1"})
            t = Ticker()
            got = waiter.wait_for_answer(st, cid, t.clock() + 2, session,
                                         clock=t.clock, sleep=t.sleep)
            self.assertIsNone(got)
            self.assertEqual(t.slept, [0.5] * 4)

    def test_missing_card_is_none(self):
        with temp_data_dir():
            _, st, session = setup()
            t = Ticker()
            self.assertIsNone(waiter.wait_for_answer(st, "abcdefabcdef", t.clock() + 10, session,
                                                     clock=t.clock, sleep=t.sleep))

    def test_post_wait_ends_an_unposted_card(self):
        with temp_data_dir():
            _, st, session = setup()
            cid = st.add_card({"session_id": "s1"})
            t = Ticker()
            got = waiter.wait_for_answer(st, cid, t.clock() + 100, session, t.clock, t.sleep,
                                         t.clock() + 2)
            self.assertIsNone(got)
            self.assertEqual(t.slept, [0.5] * 4)

    def test_post_wait_failed_card_read_decides_nothing(self):
        with temp_data_dir():
            _, st, session = setup()
            cid = st.add_card({"session_id": "s1"})
            real, n = st.get_card, []

            def flaky(*a, **k):  # the first read after POST_WAIT fails
                n.append(1)
                return None if len(n) == 1 else real(*a, **k)
            st.get_card = flaky
            t = Ticker()
            got = waiter.wait_for_answer(st, cid, t.clock() + 100, session, t.clock, t.sleep,
                                         t.clock() + 2)
            self.assertIsNone(got)
            self.assertEqual(t.slept, [0.5] * 5)  # one tick later, not never

    def test_post_wait_ignored_once_posted(self):
        with temp_data_dir():
            _, st, session = setup()
            cid = st.add_card({"session_id": "s1"})
            st.update_card(cid, message_id=9)
            t = Ticker()
            got = waiter.wait_for_answer(st, cid, t.clock() + 5, session, t.clock, t.sleep,
                                         t.clock() + 2)
            self.assertIsNone(got)
            self.assertEqual(t.slept, [0.5] * 10)  # ran to the deadline


class HookPermissionTests(unittest.TestCase):
    def run_hook(self, payload, proc_info=ME):
        calls = []
        out = hook.main(json.dumps(payload), {"CLAUDE_CONFIG_DIR": os.getcwd()},
                        api_factory=no_api(calls), proc_info=proc_info)
        self.assertEqual(calls, [])
        return out

    def test_without_chat_id_returns_nothing(self):
        with temp_data_dir():
            _, st, _ = setup(chat_id=None)
            self.assertEqual(self.run_hook(fixture("permission_bash.json")), "")
            self.assertEqual(queued(st), [])

    def test_registers_session_and_claude_gone_is_silent(self):
        with temp_data_dir():
            _, st, _ = setup()
            p = fixture("permission_bash.json", session_id="fresh1")
            out = self.run_hook(p, proc_info=DEAD)
            self.assertEqual(out, "")
            self.assertEqual(st.get_session("fresh1")["claude_pid"], 4242)
            self.assertEqual([i["kind"] for i in queued(st)], ["card", "card_edit"])
            self.assertIsNone(queued(st, "card")[0]["topic_id"])
            card = [c for c in st._cards() if c["session_id"] == "fresh1"][0]
            self.assertEqual(card["outcome"], "answered at the terminal")

    def test_hook_emits_decision_json(self):
        with temp_data_dir():
            _, st, _ = setup()
            p = fixture("permission_bash.json")
            calls = []
            with mock.patch.object(waiter, "MAIN_DEADLINE", 10):
                t, box = run_hook_async(p, no_api(calls))
                item = wait_for(lambda: queued(st, "card"))[0]
                st.update_card(item["card_id"], message_id=7, chat_id=77)
                st.write_claim(item["card_id"], {"action": "s0", "text": None})
                t.join(5)
            self.assertEqual(json.loads(box["out"]), {"hookSpecificOutput": {
                "hookEventName": "PermissionRequest",
                "decision": {"behavior": "allow",
                             "updatedPermissions": [p["permission_suggestions"][0]]}}})
            self.assertEqual(edit_outcomes(st),
                             [decisions.outcome_for({"action": "s0", "text": None})])
            self.assertEqual(calls, [])

    def test_bad_payload_is_silent(self):
        with temp_data_dir():
            _, st, _ = setup()
            out = self.run_hook(fixture("permission_bash.json", tool_name=None), proc_info=DEAD)
            self.assertEqual(out, "")
            self.assertEqual(queued(st), [])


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
