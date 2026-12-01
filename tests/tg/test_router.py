import os
import time
import unittest

from bridge import cards, config, decisions, leader, paths, proc, router, state
from bridge.callbacks import CLOSED
from tests.tg.fakes import FakeApi, temp_data_dir

USER, CHAT = 5, 77
ME = (os.getpid(), proc.start_time(os.getpid()))
DEAD = (4242, 1000)


def setup(allowed=USER, chat=CHAT):
    project = config.Project("D:/x/proj", "proj", "123:TOK", chat)
    cfg = config.Config(allowed, {project.root: project})
    return project, cfg, state.ProjectState(paths.project_id(project.root))


def add_session(st, sid, topic=None, alive=True, title=None):
    pid, start = ME if alive else DEAD
    st.put_session({"session_id": sid, "claude_pid": pid, "claude_start": start,
                    "topic_id": topic, "title": title or sid, "account": "me@x"})


def add_card(st, sid, kind="permission", waiter=ME, **extra):
    rec = {"session_id": sid, "agent_id": None, "kind": kind, "tool_name": "Bash",
           "tool_input": {"command": "ls"}, "suggestions": [{"type": "addRules"}],
           "chat_id": CHAT, "message_id": 900, "text": "🔐 Bash\n\nls",
           "waiter_pid": waiter[0], "waiter_start": waiter[1]}
    rec.update(extra)
    return st.add_card(rec)


def msg(uid, text, user=USER, chat=CHAT, thread=None, reply_to=None, mid=None):
    m = {"message_id": mid or uid + 1000, "from": {"id": user},
         "chat": {"id": chat, "type": "private"}, "date": 1700000000, "text": text}
    if thread is not None:
        m["message_thread_id"] = thread
    if reply_to is not None:
        m["reply_to_message"] = {"message_id": reply_to}
    return {"update_id": uid, "message": m}


def cb(uid, data, user=USER, chat=CHAT, thread=None):
    m = {"message_id": 900, "chat": {"id": chat, "type": "private"}}
    if thread is not None:
        m["message_thread_id"] = thread
    return {"update_id": uid, "callback_query": {"id": "cq%d" % uid, "from": {"id": user},
                                                 "message": m, "data": data}}


def answers(api):
    return [p.get("text") for m, p in api.calls if m == "answerCallbackQuery"]


def sent(api):
    return [p for m, p in api.calls if m == "sendMessage"]


def inbox(st, sid):
    d = st.dir / "inbox" / sid
    return sorted(p.read_text(encoding="utf-8") for p in d.glob("*.txt")) if d.exists() else []


def held(st, sid):
    d = st.dir / "held" / sid
    return sorted(p.read_text(encoding="utf-8") for p in d.glob("*.txt")) if d.exists() else []


def written(st):
    """Every file under the state dir except sessions/ and cards/ set up by the test."""
    return sorted(str(p.relative_to(st.dir)) for p in st.dir.rglob("*")
                  if p.is_file() and p.parts[-2] not in ("sessions", "cards"))


class SenderTests(unittest.TestCase):
    def test_stranger_ignored(self):
        with temp_data_dir():
            project, cfg, st = setup()
            add_session(st, "s1")
            api = FakeApi()
            router.route(st, project, cfg, msg(1, "hi", user=7), api)
            self.assertEqual(written(st), [])
            self.assertEqual(api.calls, [])

    def test_wrong_chat_ignored(self):
        with temp_data_dir():
            project, cfg, st = setup()
            add_session(st, "s1")
            api = FakeApi()
            router.route(st, project, cfg, msg(1, "hi", chat=99), api)
            self.assertEqual(written(st), [])
            self.assertEqual(api.calls, [])

    def test_unpaired_config_ignores_everyone(self):
        with temp_data_dir():
            project, cfg, st = setup(allowed=None)
            add_session(st, "s1")
            api = FakeApi()
            router.route(st, project, cfg, msg(1, "hi"), api)
            self.assertEqual(written(st), [])
            self.assertEqual(api.calls, [])

    def test_stranger_callback_ignored(self):
        with temp_data_dir():
            project, cfg, st = setup()
            add_session(st, "s1")
            cid = add_card(st, "s1")
            api = FakeApi()
            router.route(st, project, cfg, cb(1, cid + ":a", user=7), api)
            router.route(st, project, cfg, cb(2, cid + ":a", chat=99), api)
            self.assertIsNone(st.read_claim(cid))
            self.assertEqual(api.calls, [])


class PairingTests(unittest.TestCase):
    def pairing(self, st, allowed, expires=None):
        st.set_pairing({"code": "123456", "expires": expires or time.time() + 60,
                        "allowed_user_id": allowed, "result": None})

    def test_pairing_code_reaches_result(self):
        with temp_data_dir():
            project, cfg, st = setup(allowed=None)
            self.pairing(st, None)
            api = FakeApi()
            router.route(st, project, cfg, msg(1, " 123456 ", user=42, chat=42), api)
            self.assertEqual(st.pairing()["result"], {"user_id": 42, "chat_id": 42})
            self.assertEqual(sent(api)[0]["text"], "✅ Paired")

    def test_stranger_code_ignored(self):
        with temp_data_dir():
            project, cfg, st = setup()
            self.pairing(st, USER)
            api = FakeApi()
            router.route(st, project, cfg, msg(1, "123456", user=7, chat=7), api)
            self.assertIsNone(st.pairing()["result"])
            self.assertEqual(api.calls, [])

    def test_expired_or_wrong_code_ignored(self):
        with temp_data_dir():
            project, cfg, st = setup(allowed=None)
            self.pairing(st, None, expires=time.time() - 1)
            api = FakeApi()
            router.route(st, project, cfg, msg(1, "123456", user=42, chat=42), api)
            self.pairing(st, None)
            router.route(st, project, cfg, msg(2, "654321", user=42, chat=42), api)
            self.assertIsNone(st.pairing()["result"])
            self.assertEqual(api.calls, [])


class CallbackTests(unittest.TestCase):
    def test_callback_claims_once(self):
        with temp_data_dir():
            project, cfg, st = setup()
            add_session(st, "s1")
            cid = add_card(st, "s1")
            api = FakeApi()
            router.route(st, project, cfg, cb(1, cid + ":a"), api)
            router.route(st, project, cfg, cb(2, cid + ":d"), api)
            self.assertEqual(st.read_claim(cid), {"action": "a", "text": None})
            self.assertEqual(answers(api), ["Received", "Already answered"])

    def test_suggestion_and_plan_claims(self):
        with temp_data_dir():
            project, cfg, st = setup()
            add_session(st, "s1")
            c1 = add_card(st, "s1")
            c2 = add_card(st, "s1", kind="plan", tool_name="ExitPlanMode",
                          tool_input={"plan": "do it"})
            api = FakeApi()
            router.route(st, project, cfg, cb(1, c1 + ":s0"), api)
            router.route(st, project, cfg, cb(2, c2 + ":pm"), api)
            self.assertEqual(st.read_claim(c1), {"action": "s0", "text": None})
            self.assertEqual(st.read_claim(c2), {"action": "pm", "text": None})

    def test_tap_on_closed_or_unknown_card(self):
        with temp_data_dir():
            project, cfg, st = setup()
            add_session(st, "s1")
            cid = add_card(st, "s1")
            st.close_card(cid, "answered at the terminal")
            api = FakeApi()
            router.route(st, project, cfg, cb(1, cid + ":a"), api)
            router.route(st, project, cfg, cb(2, "abcdefabcdef:a"), api)
            self.assertIsNone(st.read_claim(cid))
            self.assertEqual(answers(api), ["Already answered or closed"] * 2)
            self.assertEqual(sent(api), [])

    def test_action_not_fitting_kind(self):
        with temp_data_dir():
            project, cfg, st = setup()
            add_session(st, "s1")
            cid = add_card(st, "s1")
            api = FakeApi()
            for i, a in enumerate(["pa", "s1", "q0.0", "t0", "zz"]):
                router.route(st, project, cfg, cb(i + 1, cid + ":" + a), api)
            self.assertIsNone(st.read_claim(cid))
            self.assertEqual(answers(api), ["Not available"] * 5)

    def question_card(self, st):
        ti = {"questions": ["broken",
                            {"question": "Q1?", "options": [{"label": "A"}, {"label": "B"}]},
                            {"question": "Q2?", "options": [{"label": "X"}]}]}
        return add_card(st, "s1", kind="question", tool_name="AskUserQuestion",
                        tool_input=ti), ti

    def test_two_question_partial_answers_original_index(self):
        with temp_data_dir():
            project, cfg, st = setup()
            add_session(st, "s1")
            cid, ti = self.question_card(st)
            api = FakeApi()
            router.route(st, project, cfg, cb(1, cid + ":q0.0"), api)  # invalid question
            router.route(st, project, cfg, cb(2, cid + ":q1.1"), api)
            self.assertIsNone(st.read_claim(cid))
            router.route(st, project, cfg, cb(3, cid + ":q2.0"), api)
            claim = st.read_claim(cid)
            self.assertEqual(claim, {"action": "answers", "answers": {"1": "B", "2": "X"}})
            self.assertEqual(answers(api), ["Not available", "Got it — 1 more to answer",
                                            "Received"])
            d = decisions.decision_for(st.get_card(cid), claim, {})
            self.assertEqual(d["hookSpecificOutput"]["decision"]["updatedInput"]["answers"],
                             {"Q1?": "B", "Q2?": "X"})

    def test_typed_answer_completes_questions(self):
        with temp_data_dir():
            project, cfg, st = setup()
            add_session(st, "s1")
            cid, _ = self.question_card(st)
            api = FakeApi(responses={"sendMessage": [{"message_id": 4000}]})
            router.route(st, project, cfg, cb(1, cid + ":q1.0"), api)
            router.route(st, project, cfg, cb(2, cid + ":t2", thread=31), api)
            prompt = sent(api)[0]
            self.assertEqual(prompt["text"], "Reply with your answer to: Q2?")
            self.assertEqual(prompt["reply_markup"], {"force_reply": True})
            self.assertEqual(prompt["message_thread_id"], 31)
            router.route(st, project, cfg, msg(3, "my own", reply_to=4000, thread=31), api)
            self.assertEqual(st.read_claim(cid),
                             {"action": "answers", "answers": {"1": "A", "2": "my own"}})
            self.assertIsNone(st.get_record("replies", "4000"))
            self.assertEqual(inbox(st, "s1"), [])

    def test_force_reply_note_claims_n(self):
        with temp_data_dir():
            project, cfg, st = setup()
            add_session(st, "s1")
            cid = add_card(st, "s1")
            api = FakeApi(responses={"sendMessage": [{"message_id": 4001}]})
            router.route(st, project, cfg, cb(1, cid + ":n"), api)
            self.assertEqual(sent(api)[0]["text"], "Reply with your note:")
            self.assertEqual(st.get_record("replies", "4001"),
                             {"card_id": cid, "action": "n", "qi": None})
            self.assertIsNone(st.read_claim(cid))
            router.route(st, project, cfg, msg(2, "too risky", reply_to=4001), api)
            self.assertEqual(st.read_claim(cid), {"action": "n", "text": "too risky"})
            self.assertIsNone(st.get_record("replies", "4001"))
            self.assertEqual(inbox(st, "s1") + held(st, "s1"), [])

    def test_slash_reply_to_prompt_is_the_note_not_a_command(self):
        with temp_data_dir():
            project, cfg, st = setup()
            add_session(st, "s1")
            cid = add_card(st, "s1")
            api = FakeApi(responses={"sendMessage": [{"message_id": 4003}]})
            router.route(st, project, cfg, cb(1, cid + ":n"), api)
            router.route(st, project, cfg, msg(2, "/tmp is wrong", reply_to=4003), api)
            self.assertEqual(st.read_claim(cid), {"action": "n", "text": "/tmp is wrong"})
            self.assertNotIn("Not available yet", [m["text"] for m in sent(api)])

    def test_plan_feedback_prompt(self):
        with temp_data_dir():
            project, cfg, st = setup()
            add_session(st, "s1")
            cid = add_card(st, "s1", kind="plan", tool_input={"plan": "p"})
            api = FakeApi(responses={"sendMessage": [{"message_id": 4002}]})
            router.route(st, project, cfg, cb(1, cid + ":pr"), api)
            self.assertEqual(sent(api)[0]["text"], "Reply with your feedback:")
            router.route(st, project, cfg, msg(2, "smaller", reply_to=4002), api)
            self.assertEqual(st.read_claim(cid), {"action": "pr", "text": "smaller"})

    def test_show_more_sends_redacted_chunks(self):
        with temp_data_dir():
            project, cfg, st = setup()
            add_session(st, "s1")
            plan = "password=hunter2\n" + "x" * 20000
            cid = add_card(st, "s1", kind="plan", tool_input={"plan": plan})
            api = FakeApi()
            router.route(st, project, cfg, cb(1, cid + ":m", thread=31), api)
            chunks = sent(api)
            self.assertEqual(len(chunks), 3)
            for c in chunks:
                self.assertLessEqual(cards._u16(c["text"]), 3500)
                self.assertEqual(c["message_thread_id"], 31)
            self.assertNotIn("hunter2", "".join(c["text"] for c in chunks))
            self.assertIsNone(st.read_claim(cid))


    def test_finished_show_more_sends_the_rest(self):
        with temp_data_dir():
            project, cfg, st = setup()
            rest = "r" * 5000 + "TAIL"
            st.put_record("refs", "0123456789ab", {"type": "more", "text": rest})
            api = FakeApi()
            router.route(st, project, cfg, cb(1, "0123456789ab:m", thread=31), api)
            chunks = sent(api)
            self.assertEqual("".join(c["text"] for c in chunks), rest)
            self.assertTrue(all(c["message_thread_id"] == 31 for c in chunks))
            api = FakeApi()  # a second tap works too
            router.route(st, project, cfg, cb(2, "0123456789ab:m", thread=31), api)
            self.assertEqual(len(sent(api)), 2)

    def test_finished_show_more_expired(self):
        with temp_data_dir():
            project, cfg, st = setup()
            api = FakeApi()
            router.route(st, project, cfg, cb(1, "0123456789ab:m"), api)
            self.assertEqual(sent(api), [])
            answers = [c[1] for c in api.calls if c[0] == "answerCallbackQuery"]
            self.assertEqual(answers[0].get("text"), "Expired")


class FinishedOptionTests(unittest.TestCase):
    REF = "0123456789ab"

    def put(self, st, text=""):
        st.put_record("refs", self.REF, {"type": "finished", "session_id": "s1", "text": text,
                                         "options": [["1", "Cache in memory"],
                                                     ["2", "Cache on disk"]]})

    def markups(self, api):
        return [p["reply_markup"] for m, p in api.calls if m == "editMessageReplyMarkup"]

    def test_tap_sends_the_option_to_the_session(self):
        with temp_data_dir():
            project, cfg, st = setup()
            add_session(st, "s1", topic=31)
            self.put(st)
            api = FakeApi()
            router.route(st, project, cfg, cb(1, self.REF + ":o2", thread=31), api)
            self.assertEqual(inbox(st, "s1"), ["2. Cache on disk"])
            self.assertIn("📨 Sent to s1", [p["text"] for p in sent(api)])
            self.assertEqual(self.markups(api), [{"inline_keyboard": []}])

    def test_buttons_answer_once(self):
        with temp_data_dir():
            project, cfg, st = setup()
            add_session(st, "s1")
            self.put(st)
            router.route(st, project, cfg, cb(1, self.REF + ":o1"), FakeApi())
            api = FakeApi()
            router.route(st, project, cfg, cb(2, self.REF + ":o2"), api)
            self.assertEqual(inbox(st, "s1"), ["1. Cache in memory"])
            self.assertEqual(answers(api), [CLOSED])

    def test_show_more_survives_an_option_tap(self):
        with temp_data_dir():
            project, cfg, st = setup()
            add_session(st, "s1")
            self.put(st, text="the middle")
            api = FakeApi()
            router.route(st, project, cfg, cb(1, self.REF + ":o1"), api)
            rows = self.markups(api)[0]["inline_keyboard"]
            self.assertEqual([cards.decode_cb(r[0]["callback_data"])[1] for r in rows], ["m"])
            api = FakeApi()
            router.route(st, project, cfg, cb(2, self.REF + ":m"), api)
            self.assertEqual([p["text"] for p in sent(api)], ["the middle"])

    def test_closed_session_turns_the_tap_into_an_orphan(self):
        with temp_data_dir():
            project, cfg, st = setup()
            add_session(st, "s1", alive=False)
            self.put(st)
            api = FakeApi()
            router.route(st, project, cfg, cb(1, self.REF + ":o1"), api)
            self.assertEqual([o.get("text") for o in st.orphans()], ["1. Cache in memory"])
            self.assertTrue(any("No open session" in p["text"] for p in sent(api)))

    def test_unknown_option(self):
        with temp_data_dir():
            project, cfg, st = setup()
            add_session(st, "s1")
            self.put(st)
            api = FakeApi()
            router.route(st, project, cfg, cb(1, self.REF + ":o3"), api)
            self.assertEqual(answers(api), ["Not available"])
            self.assertEqual(inbox(st, "s1"), [])

    def test_expired(self):
        with temp_data_dir():
            project, cfg, st = setup()
            api = FakeApi()
            router.route(st, project, cfg, cb(1, self.REF + ":o1"), api)
            self.assertEqual(answers(api), ["Expired"])


class TextTests(unittest.TestCase):
    def test_text_in_topic_delivered(self):
        with temp_data_dir():
            project, cfg, st = setup()
            add_session(st, "s1", topic=10)
            add_session(st, "s2", topic=20)
            api = FakeApi()
            router.route(st, project, cfg, msg(1, "hello", thread=20), api)
            self.assertEqual(inbox(st, "s2"), ["hello"])
            self.assertEqual(inbox(st, "s1"), [])
            self.assertEqual(sent(api)[0]["text"], "📨 Sent to s2")
            self.assertEqual(sent(api)[0]["message_thread_id"], 20)

    def test_reply_to_topic_root_falls_through_to_topic(self):
        with temp_data_dir():
            project, cfg, st = setup()
            add_session(st, "s1", topic=10)
            add_session(st, "s2", topic=20)
            api = FakeApi()
            router.route(st, project, cfg, msg(1, "hello", thread=20, reply_to=20), api)
            self.assertEqual(inbox(st, "s2"), ["hello"])

    def test_single_live_session_gets_text(self):
        with temp_data_dir():
            project, cfg, st = setup()
            add_session(st, "s1")
            add_session(st, "dead", alive=False)
            api = FakeApi()
            router.route(st, project, cfg, msg(1, "go"), api)
            self.assertEqual(inbox(st, "s1"), ["go"])

    def test_text_held_while_card_open_then_released(self):
        with temp_data_dir():
            project, cfg, st = setup()
            add_session(st, "s1")
            cid = add_card(st, "s1", waiter=DEAD)
            api = FakeApi()
            router.route(st, project, cfg, msg(1, "later"), api)
            self.assertEqual(held(st, "s1"), ["later"])
            self.assertEqual(inbox(st, "s1"), [])
            self.assertEqual(sent(api)[0]["text"], "⏸ Held until you answer the open card")
            leader.sweep(st, api)
            self.assertTrue(st.is_closed(cid))
            self.assertEqual(inbox(st, "s1"), ["later"])

    def test_subagent_card_does_not_hold(self):
        with temp_data_dir():
            project, cfg, st = setup()
            add_session(st, "s1")
            add_card(st, "s1", agent_id="ag1")
            router.route(st, project, cfg, msg(1, "now"), FakeApi())
            self.assertEqual(inbox(st, "s1"), ["now"])

    def test_duplicate_update_routed_once(self):
        with temp_data_dir():
            project, cfg, st = setup()
            add_session(st, "s1")
            api = FakeApi()
            router.route(st, project, cfg, msg(1, "once"), api)
            router.route(st, project, cfg, msg(1, "once"), api)
            self.assertEqual(inbox(st, "s1"), ["once"])
            self.assertEqual(len(sent(api)), 1)

    def test_closed_session_text_becomes_orphan_with_buttons(self):
        with temp_data_dir():
            project, cfg, st = setup()
            add_session(st, "gone", alive=False, topic=10)
            api = FakeApi()
            router.route(st, project, cfg, msg(1, "anyone?", thread=10), api)
            self.assertEqual([o["text"] for o in st.orphans()], ["anyone?"])
            m = sent(api)[0]
            self.assertEqual(m["text"], "No open session for proj.")
            datas = [r[0]["callback_data"] for r in m["reply_markup"]["inline_keyboard"]]
            ref = datas[0].split(":")[0]
            self.assertEqual(sorted(d.split(":")[1] for d in datas), ["n", "r", "x"])
            self.assertEqual(st.get_record("refs", ref)["type"], "orphan")
            self.assertEqual(st.get_record("refs", ref)["resume_sid"], "gone")
            self.assertEqual(inbox(st, "gone"), [])

    def test_orphan_discard(self):
        with temp_data_dir():
            project, cfg, st = setup()
            api = FakeApi()
            router.route(st, project, cfg, msg(1, "lost"), api)
            ref = sent(api)[0]["reply_markup"]["inline_keyboard"][0][0]["callback_data"].split(":")[0]
            router.route(st, project, cfg, cb(2, ref + ":x"), api)
            self.assertEqual(st.orphans(), [])
            self.assertIsNone(st.get_record("refs", ref))
            router.route(st, project, cfg, cb(3, ref + ":x"), api)
            router.route(st, project, cfg, cb(4, ref + ":n"), api)
            self.assertEqual(answers(api), ["Discarded", "Expired", CLOSED])

    def test_pick_session_button_delivers(self):
        with temp_data_dir():
            project, cfg, st = setup()
            add_session(st, "s1", title="one")
            add_session(st, "s2", title="two")
            api = FakeApi()
            router.route(st, project, cfg, msg(1, "which?"), api)
            m = sent(api)[0]
            self.assertEqual(m["text"], "Which session?")
            rows = m["reply_markup"]["inline_keyboard"]
            self.assertEqual(sorted(r[0]["text"] for r in rows), ["me@x / one", "me@x / two"])
            ref = rows[0][0]["callback_data"].split(":")[0]
            rec = st.get_record("refs", ref)
            self.assertEqual((rec["type"], rec["text"], rec["update_id"]), ("pick", "which?", 1))
            target = rec["sids"][1]
            router.route(st, project, cfg, cb(2, ref + ":w1"), api)
            self.assertEqual(inbox(st, target), ["which?"])
            self.assertIsNone(st.get_record("refs", ref))
            router.route(st, project, cfg, cb(3, ref + ":w0"), api)
            self.assertEqual(answers(api)[-1], "Expired")

    def test_reply_to_finished_message_routes_to_its_session(self):
        with temp_data_dir():
            project, cfg, st = setup()
            add_session(st, "s1")
            add_session(st, "s2")
            st.put_record("msgmap", "555", {"session_id": "s2"})
            router.route(st, project, cfg, msg(1, "more please", reply_to=555), FakeApi())
            self.assertEqual(inbox(st, "s2"), ["more please"])

    def test_reply_to_card_routes_to_card_session(self):
        with temp_data_dir():
            project, cfg, st = setup()
            add_session(st, "s1")
            add_session(st, "s2")
            cid = add_card(st, "s2", message_id=901)
            st.close_card(cid, "allowed")
            router.route(st, project, cfg, msg(1, "thanks", reply_to=901), FakeApi())
            self.assertEqual(inbox(st, "s2"), ["thanks"])

    def test_commands(self):
        with temp_data_dir():
            project, cfg, st = setup()
            add_session(st, "s1")
            api = FakeApi()
            router.route(st, project, cfg, msg(1, "/start"), api)
            texts = [m["text"] for m in sent(api)]
            self.assertIn("proj", texts[0])
            self.assertEqual(inbox(st, "s1"), [])


if __name__ == "__main__":
    unittest.main()
