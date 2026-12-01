"""Task 17a: ended topics are closed (and later deleted), quieter "Finished",
/mute and /unmute."""
import json
import os
import time
import unittest
import unittest.mock

import hook
import monitor
from bridge import cards, config, leader, outbox, paths, router, sender, state, topics, waiter
from bridge.telegram_api import TelegramError
from tests.tg.fakes import FakeApi, make_payload, temp_data_dir
from tests.tg.test_router import DEAD, ME, add_session, msg, sent

DAY = 86400
PROC = (4242, 1000)


def setup_project(chat_id=77, **extra):
    root = paths.project_root(os.getcwd())
    project = config.Project(root, "p", "123:TOK", chat_id, **extra)
    config.save(config.Config(5, {root: project}))
    return project, state.ProjectState(paths.project_id(root))


def run(payload, api=None, proc=PROC):
    """Runs the hook, then one sender pass with `api`: hooks only queue (outbox
    spec), so what reaches Telegram is what the leader's sender sends for them."""
    api = api or FakeApi()
    hook_api = FakeApi()
    out = hook.main(json.dumps(payload), {"CLAUDE_CONFIG_DIR": os.getcwd()},
                    api_factory=lambda token: hook_api, proc_info=proc)
    if hook_api.calls:
        raise AssertionError("the hook called Telegram: %r" % hook_api.calls)
    drain(api, payload.get("cwd"))
    return out, api


def drain(api=None, cwd=None):
    """One sender pass over the project's outbox, as the leader would run it."""
    api = api or FakeApi()
    project = config.find_project(cwd or os.getcwd())
    if project is not None:
        sender.run_once(state.state_for(project), project, api, time.time())
    return api


def due_now(st):
    """Time passes: every queued item's retry wait is over."""
    for name, item in outbox.pending(st):
        if item is not None:
            item["next_try"] = 0
            outbox.save(st, name, item)


def start(st, topic=None, source="startup", sid=None, proc=PROC):
    p = make_payload("SessionStart", source=source)
    if sid:
        p["session_id"] = sid
    run(p, proc=proc)
    if topic is not None:
        s = st.get_session(p["session_id"])
        st.update_session(p["session_id"], topic_id=topic,
                          topic_name=hook.topic_name(st, dict(s, topic_id=topic)))
    return p["session_id"]


def methods(api):
    """Calls made, leaving out silent topic renames (TopicNameTests covers them)."""
    return [m for m, _ in api.calls if m != "editForumTopic"]


def stop(sid, api=None):
    return run(make_payload("Stop", session_id=sid, last_assistant_message="done"), api)[1]


def bad(desc, code=400):
    return TelegramError("Bad Request: " + desc, code)


class EndedTopicTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(temp_data_dir())
        self.project, self.st = setup_project()

    def test_session_end_records_ended_topic_locally(self):
        sid = start(self.st, topic=31)
        _, api = run(make_payload("SessionEnd", session_id=sid, reason="logout"))
        self.assertEqual(api.calls, [])
        recs = self.st.ended_topics()
        self.assertEqual(len(recs), 1)
        self.assertEqual(recs[0]["topic_id"], 31)
        self.assertEqual(recs[0]["session_id"], sid)
        self.assertIn("label", recs[0])
        self.assertIsInstance(recs[0]["ended"], float)
        self.assertTrue((self.st.dir / "ended_topics" / "31.json").exists())

    def test_session_end_without_topic_records_nothing(self):
        sid = start(self.st)
        run(make_payload("SessionEnd", session_id=sid, reason="logout"))
        self.assertEqual(self.st.ended_topics(), [])

    def test_sweep_posts_and_closes(self):
        sid = start(self.st, topic=31)
        run(make_payload("SessionEnd", session_id=sid, reason="logout"))
        api = FakeApi()
        leader.sweep(self.st, api, project=self.project)
        self.assertEqual(methods(api)[:2], ["sendMessage", "closeForumTopic"])
        self.assertEqual(api.calls[0][1]["text"], "⏹ Session ended.")
        self.assertEqual(api.calls[0][1]["message_thread_id"], 31)
        self.assertEqual(api.calls[1][1], {"chat_id": 77, "message_thread_id": 31})
        self.assertEqual(self.st.ended_topics(), [])
        self.assertIn("31", self.st.closed_topics())
        api2 = FakeApi()
        leader.sweep(self.st, api2, project=self.project)
        self.assertNotIn("closeForumTopic", methods(api2))

    def test_already_closed_counts_as_done(self):
        sid = start(self.st, topic=31)
        run(make_payload("SessionEnd", session_id=sid, reason="logout"))
        api = FakeApi(responses={"closeForumTopic": [bad("TOPIC_NOT_MODIFIED")]})
        leader.sweep(self.st, api, project=self.project)
        self.assertEqual(self.st.ended_topics(), [])

    def test_closed_topic_send_error_counts_as_done(self):
        sid = start(self.st, topic=31)
        run(make_payload("SessionEnd", session_id=sid, reason="logout"))
        api = FakeApi(responses={"sendMessage": [bad("TOPIC_CLOSED")]})
        leader.sweep(self.st, api, project=self.project)
        self.assertEqual(self.st.ended_topics(), [])

    def test_other_errors_retried_then_dropped_after_a_day(self):
        sid = start(self.st, topic=31)
        run(make_payload("SessionEnd", session_id=sid, reason="logout"))
        t0 = self.st.ended_topics()[0]["ended"]
        leader.sweep(self.st, FakeApi(fail_with=TelegramError("Too Many Requests", 429)),
                     now=t0 + 10, project=self.project)
        self.assertEqual(len(self.st.ended_topics()), 1)
        leader.sweep(self.st, FakeApi(fail_with=TelegramError("down")), now=t0 + 3600,
                     project=self.project)
        self.assertEqual(len(self.st.ended_topics()), 1)
        api = FakeApi()
        leader.sweep(self.st, api, now=t0 + 7200, project=self.project)  # recovered
        self.assertIn("closeForumTopic", methods(api))
        self.assertEqual(self.st.ended_topics(), [])

    def test_failing_for_a_day_is_dropped(self):
        sid = start(self.st, topic=31)
        run(make_payload("SessionEnd", session_id=sid, reason="logout"))
        t0 = self.st.ended_topics()[0]["ended"]
        leader.sweep(self.st, FakeApi(fail_with=TelegramError("down")), now=t0 + DAY + 1,
                     project=self.project)
        self.assertEqual(self.st.ended_topics(), [])

    def test_ended_message_posted_once_across_retries(self):
        sid = start(self.st, topic=31)
        run(make_payload("SessionEnd", session_id=sid, reason="logout"))
        t0 = self.st.ended_topics()[0]["ended"]
        api = FakeApi(responses={"closeForumTopic": [TelegramError("down")]})
        leader.sweep(self.st, api, now=t0 + 1, project=self.project)
        leader.sweep(self.st, api, now=t0 + 600, project=self.project)
        self.assertEqual(methods(api).count("sendMessage"), 1)
        self.assertEqual(methods(api).count("closeForumTopic"), 2)
        self.assertEqual(self.st.ended_topics(), [])

    def test_crashed_session_topic_closed_by_sweep(self):
        add_session(self.st, "dead", topic=40, alive=False)
        add_session(self.st, "live", topic=41)
        add_session(self.st, "unknown", topic=42)
        s = self.st.get_session("unknown")
        s["claude_start"] = None
        self.st.put_session(s)
        api = FakeApi()
        t = time.time()
        leader.sweep(self.st, api, now=t, project=self.project)
        self.assertIsNotNone(self.st.get_session("dead"))  # one verdict is not enough
        leader.sweep(self.st, api, now=t + 61, project=self.project)
        self.assertIsNone(self.st.get_session("dead"))
        self.assertIsNotNone(self.st.get_session("live"))
        self.assertIsNotNone(self.st.get_session("unknown"))
        closes = [p["message_thread_id"] for m, p in api.calls if m == "closeForumTopic"]
        self.assertEqual(closes, [40])

    def test_text_in_dead_sessions_topic_is_still_an_orphan(self):
        add_session(self.st, "dead", topic=40, alive=False)
        add_session(self.st, "live", topic=41)
        t = time.time()
        leader.sweep(self.st, FakeApi(), now=t, project=self.project)
        leader.sweep(self.st, FakeApi(), now=t + 61, project=self.project)
        cfg = config.Config(5, {self.project.root: self.project})
        api = FakeApi()
        router.route(self.st, self.project, cfg, msg(10, "hello?", chat=77, thread=40), api)
        self.assertEqual([o["text"] for o in self.st.orphans()], ["hello?"])
        self.assertEqual(sent(api)[0]["text"], "That session has closed. Send it to another?")
        self.assertFalse((self.st.dir / "inbox" / "live").exists())

    def test_clear_does_not_close_topic(self):
        sid = start(self.st, topic=31, proc=ME)
        run(make_payload("SessionEnd", session_id=sid, reason="clear"), proc=ME)
        new = start(self.st, source="clear", proc=ME)
        self.assertEqual(self.st.get_session(new)["topic_id"], 31)
        self.assertEqual(self.st.ended_topics(), [])
        api = FakeApi()
        leader.sweep(self.st, api, project=self.project)
        self.assertNotIn("closeForumTopic", methods(api))

    def close_via_sweep(self, sid, topic=31):
        run(make_payload("SessionEnd", session_id=sid, reason="logout"))
        t0 = self.st.ended_topics()[0]["ended"]
        leader.sweep(self.st, FakeApi(), now=t0, project=self.project)
        self.assertIn(str(topic), self.st.closed_topics())
        return t0

    def test_resume_reopens_closed_topic(self):
        sid = start(self.st, topic=31)
        self.close_via_sweep(sid)
        start(self.st, source="resume", sid=sid)
        self.assertEqual(self.st.get_session(sid)["topic_id"], 31)
        api = stop_from_telegram(self.st, sid)
        self.assertEqual(methods(api), ["reopenForumTopic", "sendMessage"])
        self.assertEqual(api.calls[0][1], {"chat_id": 77, "message_thread_id": 31})
        self.assertEqual(api.calls[1][1]["message_thread_id"], 31)
        self.assertNotIn("31", self.st.closed_topics())
        api = stop_from_telegram(self.st, sid)
        self.assertEqual(methods(api), ["sendMessage"])

    def test_resume_before_sweep_cancels_close(self):
        sid = start(self.st, topic=31)
        run(make_payload("SessionEnd", session_id=sid, reason="logout"))
        start(self.st, source="resume", sid=sid)
        self.assertEqual(self.st.get_session(sid)["topic_id"], 31)
        self.assertEqual(self.st.ended_topics(), [])
        api = stop_from_telegram(self.st, sid)
        self.assertEqual(methods(api), ["sendMessage"])

    def test_reopen_of_missing_topic_creates_new_one(self):
        sid = start(self.st, topic=31)
        self.close_via_sweep(sid)
        start(self.st, source="resume", sid=sid)
        api = FakeApi(responses={"reopenForumTopic": [bad("message thread not found")],
                                 "createForumTopic": [{"message_thread_id": 77}]})
        stop_from_telegram(self.st, sid, api)
        self.assertEqual(methods(api), ["reopenForumTopic", "createForumTopic", "sendMessage"])
        self.assertEqual(self.st.get_session(sid)["topic_id"], 77)


def stop_from_telegram(st, sid, api=None):
    st.update_session(sid, telegram_delivered_at=time.time())
    return stop(sid, api or FakeApi())


class TopicDeleteTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(temp_data_dir())

    def closed(self, **extra):
        self.project, self.st = setup_project(**extra)
        sid = start(self.st, topic=31)
        run(make_payload("SessionEnd", session_id=sid, reason="logout"))
        t0 = self.st.ended_topics()[0]["ended"]
        self.api = FakeApi()
        leader.sweep(self.st, self.api, now=t0, project=self.project)
        return sid, t0

    def deletes(self, api):
        return [p for m, p in api.calls if m == "deleteForumTopic"]

    def test_not_deleted_before_a_day_then_deleted(self):
        sid, t0 = self.closed()
        self.assertEqual(self.deletes(self.api), [])
        api = FakeApi()
        leader.sweep(self.st, api, now=t0 + DAY - 60, project=self.project)
        self.assertEqual(self.deletes(api), [])
        leader.sweep(self.st, api, now=t0 + DAY + 1, project=self.project)
        self.assertEqual(self.deletes(api), [{"chat_id": 77, "message_thread_id": 31}])
        self.assertTrue(self.st.topic_deleted(31))
        api = FakeApi()
        leader.sweep(self.st, api, now=t0 + DAY + 100, project=self.project)
        self.assertEqual(self.deletes(api), [])

    def test_zero_deletes_in_the_same_sweep(self):
        self.closed(topic_delete_after_seconds=0)
        self.assertEqual(self.deletes(self.api), [{"chat_id": 77, "message_thread_id": 31}])

    def test_negative_or_null_never_deletes(self):
        for value in (-1, None):
            with self.subTest(value=value), temp_data_dir():
                sid, t0 = self.closed(topic_delete_after_seconds=value)
                api = FakeApi()
                leader.sweep(self.st, api, now=t0 + 30 * DAY, project=self.project)
                self.assertEqual(self.deletes(api), [])
                self.assertIn("31", self.st.closed_topics())

    def test_resume_before_deadline_cancels_deletion(self):
        sid, t0 = self.closed()
        start(self.st, source="resume", sid=sid, proc=ME)  # alive: the sweep keeps it
        api = FakeApi()  # resumed but quiet: the sweep must not delete a topic in use
        leader.sweep(self.st, api, now=t0 + DAY + 1, project=self.project)
        self.assertEqual(self.deletes(api), [])
        stop_from_telegram(self.st, sid)  # first send reopens it
        self.assertNotIn("31", self.st.closed_topics())
        run(make_payload("SessionEnd", session_id=sid, reason="logout"))  # closed again, anew
        api = FakeApi()
        leader.sweep(self.st, api, now=t0 + 3 * DAY, project=self.project)
        self.assertEqual(self.deletes(api), [])

    def test_after_deletion_resume_gets_new_topic(self):
        sid, t0 = self.closed()
        leader.sweep(self.st, FakeApi(), now=t0 + DAY + 1, project=self.project)
        start(self.st, source="resume", sid=sid)
        self.assertIsNone(self.st.get_session(sid).get("topic_id"))
        api = FakeApi(responses={"createForumTopic": [{"message_thread_id": 99}]})
        stop_from_telegram(self.st, sid, api)
        self.assertEqual(methods(api), ["createForumTopic", "sendMessage"])
        self.assertEqual(self.st.get_session(sid)["topic_id"], 99)

    def test_ensure_topic_clears_deleted_topic_id(self):
        sid, t0 = self.closed()
        leader.sweep(self.st, FakeApi(), now=t0 + DAY + 1, project=self.project)
        s = {"session_id": "x", "topic_id": 31, "cwd": "D:/a"}
        self.st.put_session(s)
        api = FakeApi(responses={"createForumTopic": [{"message_thread_id": 50}]})
        self.assertEqual(topics.ensure_topic(self.st, self.project, s, api), 50)

    def test_already_gone_counts_as_done(self):
        sid, t0 = self.closed()
        api = FakeApi(responses={"deleteForumTopic": [bad("TOPIC_ID_INVALID")]})
        leader.sweep(self.st, api, now=t0 + DAY + 1, project=self.project)
        self.assertTrue(self.st.topic_deleted(31))
        api = FakeApi()
        leader.sweep(self.st, api, now=t0 + DAY + 100, project=self.project)
        self.assertEqual(self.deletes(api), [])

    def test_delete_errors_retried_then_given_up_after_a_week(self):
        sid, t0 = self.closed()
        leader.sweep(self.st, FakeApi(fail_with=TelegramError("down")), now=t0 + DAY + 1,
                     project=self.project)
        self.assertFalse(self.st.topic_deleted(31))
        api = FakeApi()
        leader.sweep(self.st, api, now=t0 + DAY + 600, project=self.project)
        self.assertEqual(len(self.deletes(api)), 1)
        sid2 = start(self.st, topic=32)
        run(make_payload("SessionEnd", session_id=sid2, reason="logout"))
        leader.sweep(self.st, FakeApi(), now=t0, project=self.project)
        leader.sweep(self.st, FakeApi(fail_with=TelegramError("down")), now=t0 + 8 * DAY,
                     project=self.project)
        api = FakeApi()
        leader.sweep(self.st, api, now=t0 + 9 * DAY, project=self.project)
        self.assertEqual(self.deletes(api), [])

    def test_config_tolerates_new_fields(self):
        with temp_data_dir() as d:
            (d / "projects.json").write_text(json.dumps({"allowed_user_id": 1, "projects": {
                "C:/a": {"name": "a", "bot_token": "t", "chat_id": 1,
                         "finished_min_seconds": 120, "topic_delete_after_seconds": None},
                "C:/b": {"name": "b", "bot_token": "t", "chat_id": 2,
                         "finished_min_seconds": "x", "topic_delete_after_seconds": True},
                "C:/c": {"name": "c", "bot_token": "t", "chat_id": 3}}}), encoding="utf-8")
            cfg = config.load()
            a, b, c = (cfg.projects[k] for k in ("C:/a", "C:/b", "C:/c"))
            self.assertEqual((a.finished_min_seconds, a.topic_delete_after_seconds), (120, None))
            self.assertEqual((b.finished_min_seconds, b.topic_delete_after_seconds), (60, DAY))
            self.assertEqual((c.finished_min_seconds, c.topic_delete_after_seconds), (60, DAY))
            config.save(cfg)
            raw = json.loads((d / "projects.json").read_text(encoding="utf-8"))["projects"]
            self.assertEqual(raw["C:/a"]["finished_min_seconds"], 120)
            self.assertIsNone(raw["C:/a"]["topic_delete_after_seconds"])
            self.assertNotIn("finished_min_seconds", raw["C:/c"])
            self.assertEqual(config.load(), cfg)


class FinishedRuleTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(temp_data_dir())

    def session(self, **extra):
        self.project, self.st = setup_project(**extra)
        return start(self.st, topic=31)

    def finished(self, api):
        return [p for m, p in api.calls if m == "sendMessage"]

    def test_long_turn_sends(self):
        sid = self.session()
        run(make_payload("UserPromptSubmit", session_id=sid))
        self.assertIsInstance(self.st.get_session(sid)["turn_started_at"], float)
        self.st.update_session(sid, turn_started_at=time.time() - 61)
        self.assertEqual(len(self.finished(stop(sid))), 1)

    def test_short_turn_without_card_is_quiet(self):
        sid = self.session()
        run(make_payload("UserPromptSubmit", session_id=sid))
        self.st.update_session(sid, turn_started_at=time.time() - 5)
        self.assertEqual(stop(sid).calls, [])

    def test_no_start_time_and_nothing_else_is_quiet(self):
        sid = self.session()
        self.assertEqual(stop(sid).calls, [])

    def test_short_turn_with_card_sends_and_resets(self):
        sid = self.session()
        run(make_payload("UserPromptSubmit", session_id=sid))
        self.st.update_session(sid, turn_started_at=time.time() - 5)
        session = self.st.get_session(sid)
        session["claude_pid"], session["claude_start"] = DEAD
        payload = {"tool_name": "Bash", "tool_input": {"command": "ls"}, "session_id": sid}
        waiter.handle_permission(payload, self.project, self.st, session,
                                 sleep=lambda s: None)
        self.assertTrue(self.st.get_session(sid)["turn_had_card"])
        api = stop(sid, FakeApi(responses={"sendMessage": [{"message_id": 555}]}))
        self.assertEqual(len(self.finished(api)), 1)
        self.assertEqual(self.st.get_record("msgmap", "555"), {"session_id": sid})
        self.assertFalse(self.st.get_session(sid).get("turn_had_card"))
        self.assertIsNone(self.st.get_session(sid).get("turn_started_at"))
        self.assertEqual(stop(sid).calls, [])  # the next quiet turn stays quiet

    def test_prompt_queued_mid_turn_keeps_the_turn(self):
        # A message typed while Claude works fires UserPromptSubmit again when
        # Claude picks it up; it is the same turn, ended by one Stop.
        sid = self.session()
        run(make_payload("UserPromptSubmit", session_id=sid))
        self.st.update_session(sid, turn_started_at=time.time() - 61, turn_had_card=True,
                               telegram_delivered_at=time.time() - 30)
        run(make_payload("UserPromptSubmit", session_id=sid))
        s = self.st.get_session(sid)
        self.assertLess(s["turn_started_at"], time.time() - 60)
        self.assertTrue(s["turn_had_card"])
        self.assertIsNotNone(s["telegram_delivered_at"])
        self.assertEqual(len(self.finished(stop(sid))), 1)

    def test_user_prompt_resets_card_flag(self):
        sid = self.session()
        self.st.update_session(sid, turn_had_card=True)
        run(make_payload("UserPromptSubmit", session_id=sid))
        self.assertFalse(self.st.get_session(sid)["turn_had_card"])
        self.assertEqual(stop(sid).calls, [])

    def test_turn_from_telegram_sends_and_resets(self):
        sid = self.session()
        self.assertEqual(len(self.finished(stop_from_telegram(self.st, sid))), 1)
        self.assertEqual(stop(sid).calls, [])  # the next turn is the terminal's again

    def test_first_quiet_turn_creates_the_topic_silently(self):
        self.project, self.st = setup_project()
        sid = start(self.st)  # no topic yet
        api = stop(sid, FakeApi(responses={"createForumTopic": [{"message_thread_id": 44}]}))
        self.assertEqual(methods(api), ["createForumTopic"])  # no message in it
        self.assertEqual(self.st.get_session(sid)["topic_id"], 44)
        self.assertEqual(methods(stop(sid)), [])  # made once

    def test_muted_session_still_gets_its_topic(self):
        self.project, self.st = setup_project()
        sid = start(self.st)
        self.st.update_session(sid, muted=True)
        api = stop(sid, FakeApi(responses={"createForumTopic": [{"message_thread_id": 45}]}))
        self.assertEqual(methods(api), ["createForumTopic"])

    def test_session_start_creates_no_topic(self):
        self.project, self.st = setup_project()
        api = FakeApi()
        p = make_payload("SessionStart", source="startup")
        run(p, api)
        self.assertEqual(api.calls, [])
        self.assertIsNone(self.st.get_session(p["session_id"]).get("topic_id"))

    def test_quiet_turn_writes_no_msgmap(self):
        sid = self.session()
        stop(sid, FakeApi(responses={"sendMessage": [{"message_id": 556}]}))
        self.assertIsNone(self.st.get_record("msgmap", "556"))

    def test_per_project_override(self):
        sid = self.session(finished_min_seconds=10)
        self.st.update_session(sid, turn_started_at=time.time() - 12)
        self.assertEqual(len(self.finished(stop(sid))), 1)
        self.st.update_session(sid, turn_started_at=time.time() - 8)
        self.assertEqual(stop(sid).calls, [])

    def test_default_threshold_constant(self):
        self.assertEqual(hook.FINISHED_MIN_SECONDS, 60)
        sid = self.session()
        self.st.update_session(sid, turn_started_at=time.time() - 30)
        self.assertEqual(stop(sid).calls, [])

    def test_monitor_marks_turn_from_telegram_before_printing(self):
        import io
        st = state.ProjectState(paths.project_id("D:/p/a"))
        st.put_session({"session_id": "s1", "claude_pid": 1, "claude_start": 2,
                        "secret": "0123456789abcdef"})
        st.deliver("s1", 10, "hi")
        seen = {}

        class Out(io.StringIO):
            def write(self, s):
                seen["flag"] = st.get_session("s1").get("telegram_delivered_at")
                return super().write(s)
        out = Out()
        monitor._deliver((st, st.get_session("s1")), None, [], None, out)
        self.assertIsInstance(seen["flag"], float)
        self.assertIn("hi", out.getvalue())


class MuteTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(temp_data_dir())
        self.project, self.st = setup_project()
        self.cfg = config.Config(5, {self.project.root: self.project})
        self.a = start(self.st, topic=31)
        self.b = start(self.st, topic=32)
        for sid in (self.a, self.b):
            self.st.update_session(sid, claude_pid=ME[0], claude_start=ME[1])

    def command(self, text, thread=None):
        api = FakeApi()
        router.route(self.st, self.project, self.cfg, msg(int(time.time() * 1000) % 10 ** 9,
                                                          text, chat=77, thread=thread), api)
        return [p["text"] for p in sent(api)]

    def nudge(self, sid):
        s = self.st.get_session(sid)
        s["last_nudge"] = 0
        self.st.put_session(s)
        return run(make_payload("Notification", session_id=sid, message="idle"))[1]

    def test_mute_in_topic_mutes_that_session_only(self):
        self.assertEqual(self.command("/mute", thread=31),
                         ["🔕 Muted this session (cards still come through)"])
        self.assertTrue(self.st.get_session(self.a)["muted"])
        self.assertEqual(stop_from_telegram(self.st, self.a).calls, [])
        self.assertEqual(self.nudge(self.a).calls, [])
        self.assertEqual(len(sent(stop_from_telegram(self.st, self.b))), 1)
        self.assertEqual(len(sent(self.nudge(self.b))), 1)

    def test_unmute_in_topic(self):
        self.command("/mute", thread=31)
        self.assertEqual(self.command("/unmute", thread=31), ["🔔 Unmuted"])
        self.assertFalse(self.st.get_session(self.a)["muted"])
        self.assertEqual(len(sent(stop_from_telegram(self.st, self.a))), 1)

    def test_project_wide_mute_and_unmute(self):
        self.assertEqual(self.command("/mute"), ["🔕 Muted all sessions of p"])
        self.assertTrue(self.st.project_muted())
        for sid in (self.a, self.b):
            self.assertEqual(stop_from_telegram(self.st, sid).calls, [])
            self.assertEqual(self.nudge(sid).calls, [])
        self.assertEqual(self.command("/unmute"), ["🔔 Unmuted"])
        self.assertFalse(self.st.project_muted())
        self.assertEqual(len(sent(stop_from_telegram(self.st, self.a))), 1)

    def test_cards_still_go_out_when_muted(self):
        self.command("/mute")
        self.command("/mute", thread=31)
        api = FakeApi(responses={"sendMessage": [{"message_id": 9}]})
        session = self.st.get_session(self.a)
        session["claude_start"] = None  # no liveness check: the waiter waits for the tap

        def tick(_):  # the leader's sender runs, then the user taps Deny
            drain(api)
            for c in self.st.open_cards(self.a):
                self.st.write_claim(c["card_id"], {"action": "d", "text": None})
        payload = {"tool_name": "Bash", "tool_input": {"command": "ls"}, "session_id": self.a}
        out = waiter.handle_permission(payload, self.project, self.st, session, sleep=tick)
        self.assertEqual(json.loads(out)["hookSpecificOutput"]["decision"]["behavior"], "deny")
        self.assertEqual(len(sent(api)), 1)
        self.assertEqual(sent(api)[0]["message_thread_id"], 31)

    def test_help_lists_mute_commands(self):
        text = self.command("/help")[0]
        self.assertIn("/mute", text)
        self.assertIn("/unmute", text)



class TopicNameTests(unittest.TestCase):
    """Feature 4: topics named after the conversation."""

    def setUp(self):
        import tempfile
        from pathlib import Path
        from unittest import mock
        from bridge import accounts
        self.enterContext(temp_data_dir())
        self.project, self.st = setup_project()
        self.acct = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(mock.patch.object(accounts, "account_dirs", return_value=[self.acct]))
        self.tpath = self.acct / "projects" / "D--x-proj" / "abc.jsonl"
        self.tpath.parent.mkdir(parents=True)
        self.tpath.write_text(json.dumps({"type": "user", "cwd": "D:/x/proj",
                                          "message": {"content": "hi"}}) + "\n", encoding="utf-8")
        self.sid = None

    def add(self, kind, text):
        field = {"ai-title": "aiTitle", "custom-title": "customTitle"}[kind]
        with open(self.tpath, "a", encoding="utf-8") as f:
            f.write(json.dumps({"type": kind, field: text}) + "\n")

    def begin(self, tpath=None):
        p = make_payload("SessionStart", source="startup", cwd=os.getcwd(),
                         transcript_path=str(tpath or self.tpath))
        run(p)
        self.sid = p["session_id"]
        self.st.update_session(self.sid, telegram_delivered_at=time.time())
        return self.sid

    def stop(self, api=None, tpath=None):
        api = api or FakeApi(responses={"createForumTopic": [{"message_thread_id": 31}]})
        run(make_payload("Stop", session_id=self.sid, last_assistant_message="done",
                         transcript_path=str(tpath or self.tpath)), api)
        return api

    def placeholder(self):
        return "%s · %s" % (os.path.basename(os.getcwd()), self.sid[:6])

    def edits(self, api):
        return [p for m, p in api.calls if m == "editForumTopic"]

    def test_placeholder_before_a_title_exists(self):
        self.begin()
        api = self.stop()
        create = [p for m, p in api.calls if m == "createForumTopic"]
        self.assertEqual(create[0]["name"], self.placeholder())
        self.assertEqual(self.edits(api), [])
        self.assertEqual(self.st.get_session(self.sid)["topic_name"], self.placeholder())

    def test_ai_title_renames_on_stop_and_custom_title_wins(self):
        self.begin()
        self.stop()
        self.add("ai-title", "Fix the login bug")
        api = self.stop()
        self.assertEqual(self.edits(api), [{"chat_id": 77, "message_thread_id": 31,
                                            "name": "Fix the login bug"}])
        s = self.st.get_session(self.sid)
        self.assertEqual(s["topic_name"], "Fix the login bug")
        self.assertIsInstance(s["topic_renamed_at"], float)
        self.st.update_session(self.sid, topic_renamed_at=time.time() - 181)
        self.add("custom-title", "my rename")
        self.add("ai-title", "Later AI title")
        api = self.stop()
        self.assertEqual([e["name"] for e in self.edits(api)], ["my rename"])

    def test_rename_happens_without_finished_and_when_muted(self):
        self.begin()
        self.stop()
        self.add("ai-title", "Quiet work")
        self.st.update_session(self.sid, muted=True)
        api = self.stop()  # turn flags reset: no Finished, muted anyway
        self.assertEqual([e["name"] for e in self.edits(api)], ["Quiet work"])
        self.assertNotIn("sendMessage", methods(api))

    def test_throttle_180s(self):
        self.begin()
        self.stop()
        self.add("ai-title", "First")
        self.stop()
        self.add("ai-title", "Second")
        api = self.stop()
        self.assertEqual(self.edits(api), [])
        self.st.update_session(self.sid, topic_renamed_at=time.time() - 179)
        self.assertEqual(self.edits(self.stop()), [])
        self.st.update_session(self.sid, topic_renamed_at=time.time() - 181)
        self.assertEqual([e["name"] for e in self.edits(self.stop())], ["Second"])
        self.assertEqual(self.edits(self.stop()), [])  # same name: nothing to do

    def test_failed_rename_retried_after_gap(self):
        self.begin()
        self.stop()
        self.add("ai-title", "Title")
        self.stop(FakeApi(responses={"editForumTopic": [TelegramError("down")]}))
        self.assertNotEqual(self.st.get_session(self.sid)["topic_name"], "Title")
        self.assertEqual(self.edits(self.stop()), [])  # within the gap
        self.st.update_session(self.sid, topic_renamed_at=time.time() - 181)
        self.assertEqual([e["name"] for e in self.edits(self.stop())], ["Title"])

    def test_account_suffix_only_with_several_accounts(self):
        self.add("ai-title", "Work")
        self.begin()
        api = self.stop()
        self.assertEqual([p["name"] for m, p in api.calls if m == "createForumTopic"], ["Work"])
        self.st.add_account("C:/other")
        self.st.update_session(self.sid, account="someone.long.name@example-company.com")
        self.st.update_session(self.sid, topic_renamed_at=time.time() - 181)
        api = self.stop()
        self.assertEqual([e["name"] for e in self.edits(api)],
                         ["Work · someone.long.name@example-company.com"])

    def test_long_title_cut_account_kept(self):
        from bridge import cards
        self.add("ai-title", "é" * 300)
        self.begin()
        self.st.add_account("C:/other")
        self.st.update_session(self.sid, account="a@b.co")
        api = self.stop()
        name = [p["name"] for m, p in api.calls if m == "createForumTopic"][0]
        self.assertLessEqual(cards._u16(name), 128)
        self.assertTrue(name.endswith(" · a@b.co"))
        self.assertTrue(name.startswith("éé"))

    def test_transcript_outside_account_dirs_ignored(self):
        import tempfile
        from pathlib import Path
        other = Path(self.enterContext(tempfile.TemporaryDirectory())) / "x.jsonl"
        other.write_text(json.dumps({"type": "ai-title", "aiTitle": "Sneaky"}) + "\n",
                         encoding="utf-8")
        self.begin(other)
        api = self.stop(tpath=other)
        self.assertEqual([p["name"] for m, p in api.calls if m == "createForumTopic"],
                         [self.placeholder()])
        notjsonl = self.acct / "projects" / "D--x-proj" / "abc.txt"
        notjsonl.write_text(json.dumps({"type": "ai-title", "aiTitle": "Txt"}) + "\n",
                            encoding="utf-8")
        api = self.stop(tpath=notjsonl)
        self.assertEqual(self.edits(api), [])

    def test_secret_in_title_redacted(self):
        self.add("custom-title", "deploy with sk-ant-api03-" + "A" * 40)
        self.begin()
        api = self.stop()
        name = [p["name"] for m, p in api.calls if m == "createForumTopic"][0]
        self.assertNotIn("A" * 40, name)
        self.assertTrue(name.startswith("deploy with"))


class ReviewFixTests(unittest.TestCase):
    """Task 17a review: topics of live sessions are never closed or deleted, and
    the other review findings."""

    def setUp(self):
        self.enterContext(temp_data_dir())
        self.project, self.st = setup_project()

    def sweep(self, now, api=None):
        api = api or FakeApi()
        leader.sweep(self.st, api, now=now, project=self.project)
        return api

    def deletes(self, api):
        return [p for m, p in api.calls if m == "deleteForumTopic"]

    def closes(self, api):
        return [p for m, p in api.calls if m == "closeForumTopic"]

    # Critical 1
    def test_wrong_dead_verdict_keeps_topic_and_never_deletes_it(self):
        add_session(self.st, "s1", topic=40, alive=False)
        t = time.time()
        self.sweep(t)
        self.sweep(t + 61)
        self.assertIsNone(self.st.get_session("s1"))
        self.assertIn("40", self.st.closed_topics())
        # it was alive after all: its next hook re-registers it (first sight)
        api = run(make_payload("Stop", session_id="s1", last_assistant_message="x"), proc=ME)[1]
        self.assertEqual(self.st.get_session("s1")["topic_id"], 40)
        self.assertIn("reopenForumTopic", methods(api))  # a quiet Stop reopens it too
        api = self.sweep(t + 30 * DAY)
        self.assertEqual(self.deletes(api), [])

    def test_every_registration_source_reclaims_the_topic(self):
        for source in ("startup", "compact", "resume", None):
            with self.subTest(source=source), temp_data_dir():
                project, st = setup_project()
                st.record_ended_topic(44, "x", "sid-" + str(source))
                if source is None:
                    run(make_payload("Stop", session_id="sid-None", last_assistant_message="x"))
                else:
                    start(st, source=source, sid="sid-" + source)
                self.assertEqual(st.get_session("sid-" + str(source))["topic_id"], 44)
                self.assertEqual(st.ended_topics(), [])

    def test_dead_twice_60s_apart_and_alive_clears_the_mark(self):
        add_session(self.st, "s1", topic=40, alive=False)
        t = time.time()
        self.sweep(t)
        self.assertEqual(self.st.get_session("s1")["dead_seen_at"], t)
        self.sweep(t + 59)
        self.assertIsNotNone(self.st.get_session("s1"))
        self.assertEqual(self.st.ended_topics(), [])
        add_session(self.st, "s2", topic=41)
        self.st.update_session("s2", dead_seen_at=t)
        self.sweep(t + 120)
        self.assertIsNone(self.st.get_session("s2")["dead_seen_at"])
        self.assertIsNone(self.st.get_session("s1"))

    def test_reregistration_clears_dead_mark(self):
        sid = start(self.st, topic=31, proc=ME)
        self.st.update_session(sid, dead_seen_at=123.0)
        start(self.st, source="compact", sid=sid, proc=ME)
        self.assertIsNone(self.st.get_session(sid).get("dead_seen_at"))

    def test_unreadable_or_mid_replace_session_file_counts_as_in_use(self):
        self.st.record_ended_topic(50, "x", "gone")
        bad = self.st.dir / "sessions" / "bad.json"
        bad.parent.mkdir(parents=True, exist_ok=True)
        bad.write_text("{half", encoding="utf-8")
        self.assertTrue(self.st.topic_in_use(50))
        self.assertEqual(self.closes(self.sweep(time.time())), [])
        bad.unlink()
        tmp = self.st.dir / "sessions" / "s9.json.tmp-123"
        tmp.write_text("{}", encoding="utf-8")
        self.assertTrue(self.st.topic_in_use(50))
        tmp.unlink()
        self.assertFalse(self.st.topic_in_use(50))
        self.assertEqual(len(self.closes(self.sweep(time.time()))), 1)

    def test_registered_session_id_blocks_close_and_delete(self):
        self.st.record_ended_topic(50, "x", "back")
        add_session(self.st, "back")  # registered again, without a topic yet
        self.assertEqual(self.closes(self.sweep(time.time())), [])
        self.st.set_closed_topic(51, session_id="back", chat_id=77, closed_at=0.0)
        self.assertEqual(self.deletes(self.sweep(time.time())), [])

    def test_delete_skipped_while_recorded_process_is_alive(self):
        self.st.set_closed_topic(52, session_id="gone", chat_id=77, closed_at=0.0,
                                 claude_pid=ME[0], claude_start=ME[1])
        self.assertEqual(self.deletes(self.sweep(time.time())), [])
        self.st.set_closed_topic(52, claude_pid=DEAD[0], claude_start=DEAD[1])
        self.assertEqual(len(self.deletes(self.sweep(time.time()))), 1)

    def test_closed_record_keeps_process_identity(self):
        sid = start(self.st, topic=31)
        run(make_payload("SessionEnd", session_id=sid, reason="logout"))
        self.sweep(time.time())
        info = self.st.closed_topics()["31"]
        self.assertEqual((info["claude_pid"], info["claude_start"]), PROC)

    # Important 2
    def test_quiet_resumed_turn_reopens_its_topic(self):
        sid = start(self.st, topic=31)
        run(make_payload("SessionEnd", session_id=sid, reason="logout"))
        self.sweep(time.time())
        start(self.st, source="resume", sid=sid)
        api = stop(sid)  # no Finished: a short turn from the terminal
        self.assertEqual(methods(api), ["reopenForumTopic"])
        self.assertNotIn("31", self.st.closed_topics())

    def test_topic_in_closed_list_is_reopened_even_without_flag(self):
        sid = start(self.st, topic=31)
        self.st.set_closed_topic(31, session_id=sid, chat_id=77, closed_at=time.time())
        self.assertFalse(self.st.get_session(sid).get("reopen"))
        api = stop_from_telegram(self.st, sid)
        self.assertEqual(methods(api), ["reopenForumTopic", "sendMessage"])

    # Important 3
    def test_notification_does_not_undo_a_concurrent_write(self):
        sid = start(self.st, topic=31)
        orig = state.ProjectState.open_cards

        def racing(st_self, *a, **k):  # another process writes between read and write
            st_self.update_session(sid, turn_had_card=True)
            return orig(st_self, *a, **k)
        from unittest import mock
        with mock.patch.object(state.ProjectState, "open_cards", racing):
            run(make_payload("Notification", session_id=sid, message="idle"))
        s = self.st.get_session(sid)
        self.assertTrue(s["turn_had_card"])
        self.assertGreater(s["last_nudge"], 0)

    # Important 4
    def test_no_rights_error_is_retried_not_done(self):
        sid = start(self.st, topic=31)
        run(make_payload("SessionEnd", session_id=sid, reason="logout"))
        err = bad("not enough rights to manage topics")
        self.sweep(time.time(), FakeApi(responses={"closeForumTopic": [err]}))
        self.assertEqual(len(self.st.ended_topics()), 1)
        self.assertNotIn("31", self.st.closed_topics())
        self.st.set_closed_topic(60, session_id="x", chat_id=77, closed_at=0.0)
        self.sweep(time.time(), FakeApi(responses={"deleteForumTopic": [bad("thread rights")]}))
        self.assertFalse(self.st.topic_deleted(60))

    def test_topic_error_matches_known_descriptions_only(self):
        for desc in ("TOPIC_NOT_MODIFIED", "topic_closed", "message thread not found",
                     "TOPIC_ID_INVALID", "TOPIC_DELETED"):
            self.assertTrue(leader._topic_error(bad(desc)), desc)
        for desc in ("not enough rights to manage topics", "chat not found", "thread is busy"):
            self.assertFalse(leader._topic_error(bad(desc)), desc)
        self.assertFalse(leader._topic_error(TelegramError("Too Many Requests", 429)))

    def test_reopen_429_or_500_is_retried(self):  # (403: test_hardening.ReopenFailureTests)
        for err in (TelegramError("Too Many Requests: retry after 5", 429),
                    TelegramError("Internal Server Error", 500)):
            with self.subTest(code=err.code), temp_data_dir():
                project, st = setup_project()
                sid = start(st, topic=31)
                st.set_closed_topic(31, session_id=sid, chat_id=77, closed_at=time.time())
                api = stop_from_telegram(st, sid, FakeApi(responses={"reopenForumTopic": [err]}))
                self.assertEqual(methods(api), ["reopenForumTopic"])
                self.assertIn("31", st.closed_topics())
                self.assertEqual(st.get_session(sid)["topic_id"], 31)
                self.assertEqual(len(outbox.pending(st)), 1)  # kept for a retry, not lost
                due_now(st)
                api = drain()
                self.assertEqual(methods(api), ["reopenForumTopic", "sendMessage"])
                self.assertNotIn("31", st.closed_topics())
                self.assertEqual(outbox.pending(st), [])

    # Minor 1
    def test_idle_delivery_then_terminal_turn_is_not_from_telegram(self):
        sid = start(self.st, topic=31)
        self.st.update_session(sid, telegram_delivered_at=time.time() - 30)
        run(make_payload("UserPromptSubmit", session_id=sid))
        self.st.update_session(sid, turn_started_at=time.time() - 5)
        self.assertEqual(stop(sid).calls, [])

    def test_delivery_during_the_turn_counts(self):
        sid = start(self.st, topic=31)
        run(make_payload("UserPromptSubmit", session_id=sid))
        self.st.update_session(sid, turn_started_at=time.time() - 5,
                               telegram_delivered_at=time.time())
        self.assertEqual(len(sent(stop(sid))), 1)

    def test_delivery_before_the_last_stop_does_not_count(self):
        sid = start(self.st, topic=31)
        self.st.update_session(sid, telegram_delivered_at=time.time() - 100)
        stop(sid)  # that delivery's turn
        self.st.update_session(sid, telegram_delivered_at=time.time() - 100)  # stale value
        self.assertEqual(stop(sid).calls, [])

    # Minor 2
    def test_backing_off_records_do_not_use_up_the_cap(self):
        t = time.time()
        for topic in range(100, 106):
            self.st.record_ended_topic(topic, "x", "s%d" % topic, chat_id=77, now=t)
        for rec in self.st.ended_topics()[:leader.TOPICS_PER_SWEEP]:
            rec["retry_at"] = t + 3600
            self.st.put_ended_topic(rec)
        api = self.sweep(t)
        self.assertEqual(len(self.closes(api)), 1)

    # Minor 3
    def test_rename_throttle_checked_before_reading_transcript(self):
        from unittest import mock
        from bridge import transcripts
        sid = start(self.st, topic=31)
        self.st.update_session(sid, topic_renamed_at=time.time())
        with mock.patch.object(transcripts, "session_title", return_value=None) as title:
            stop(sid)
        title.assert_not_called()

    # Minor 4
    def test_transcript_path_shape(self):
        import tempfile
        from pathlib import Path
        from unittest import mock
        from bridge import accounts, transcripts
        acct = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(mock.patch.object(accounts, "account_dirs", return_value=[acct]))
        good = acct / "projects" / "D--x" / "abc-123.jsonl"
        deep = acct / "projects" / "D--x" / "sub" / "abc.jsonl"
        flat = acct / "abc.jsonl"
        badname = acct / "projects" / "D--x" / "a b.jsonl"
        for f in (good, deep, flat, badname):
            f.parent.mkdir(parents=True, exist_ok=True)
            f.write_text(json.dumps({"type": "ai-title", "aiTitle": "T"}) + "\n", encoding="utf-8")
        self.assertEqual(transcripts.session_title(str(good)), "T")
        for f in (deep, flat, badname):
            self.assertIsNone(transcripts.own_transcript(str(f)), f)
        dotted = str(acct / "projects" / "D--x" / ".." / "D--x" / "abc-123.jsonl")
        self.assertIsNone(transcripts.own_transcript(dotted))
        with mock.patch.object(Path, "is_symlink", return_value=True):
            self.assertIsNone(transcripts.own_transcript(str(good)))  # a link is never read

    def test_real_symlinked_transcript_rejected(self):
        import tempfile
        from pathlib import Path
        from unittest import mock
        from bridge import accounts, transcripts
        acct = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(mock.patch.object(accounts, "account_dirs", return_value=[acct]))
        good = acct / "projects" / "D--x" / "abc.jsonl"
        good.parent.mkdir(parents=True)
        good.write_text("{}", encoding="utf-8")
        link = acct / "projects" / "D--x" / "lnk.jsonl"
        try:
            os.symlink(good, link)
        except (OSError, NotImplementedError):
            self.skipTest("creating symlinks needs a privilege on this machine")
        self.assertIsNone(transcripts.own_transcript(str(link)))


IDLE = dict(notification_type="idle_prompt", message="Claude is waiting for your input")


class HeldFinishedTests(unittest.TestCase):
    """A quiet (short) turn holds its "Finished"; the idle nudge that follows,
    which means nobody is at the terminal, sends it in place of "Still waiting"."""

    def setUp(self):
        self.enterContext(temp_data_dir())
        self.enterContext(unittest.mock.patch.object(hook.transcripts, "background_running",
                                                     return_value=False))
        self.project, self.st = setup_project()
        self.sid = start(self.st, topic=31)

    def quiet_turn(self, message="done"):
        run(make_payload("UserPromptSubmit", session_id=self.sid))
        self.st.update_session(self.sid, turn_started_at=time.time() - 5)
        api = run(make_payload("Stop", session_id=self.sid, last_assistant_message=message))[1]
        self.assertEqual(methods(api), [])

    def idle(self, api=None, **kw):
        return run(make_payload("Notification", session_id=self.sid, **dict(IDLE, **kw)), api)[1]

    def sends(self, api):
        return [p for m, p in api.calls if m == "sendMessage"]

    def test_idle_sends_the_held_finished_once(self):
        self.quiet_turn("the answer")
        api = self.idle(FakeApi(responses={"sendMessage": [{"message_id": 700}]}))
        sent = self.sends(api)
        self.assertEqual(len(sent), 1)
        self.assertTrue(sent[0]["text"].startswith("💬 Claude replied"))
        self.assertIn("the answer", sent[0]["text"])
        self.assertNotIn("Still waiting", sent[0]["text"])
        self.assertEqual(sent[0]["message_thread_id"], 31)
        self.assertEqual(self.st.get_record("msgmap", "700"), {"session_id": self.sid})
        self.assertIsNone(self.st.get_session(self.sid).get("held_finished"))
        self.assertEqual(self.idle().calls, [])  # released once, then rate-limited

    def test_held_finished_ignores_the_nudge_interval(self):
        self.st.update_session(self.sid, last_nudge=time.time() - 10)
        self.quiet_turn()
        self.assertEqual(len(self.sends(self.idle())), 1)

    def test_long_held_finished_keeps_show_more_and_options(self):
        body = "x " * 3000 + "\n\nPick one?\n\n1. Alpha\n2. Beta"
        self.quiet_turn(body)
        refs = self.st.dir / "refs"
        self.assertEqual(list(refs.glob("*")) if refs.exists() else [], [])  # not yet
        sent = self.sends(self.idle())[0]
        rows = sent["reply_markup"]["inline_keyboard"]
        key, action = cards.decode_cb(rows[-1][0]["callback_data"])
        self.assertEqual(action, "m")
        rec = self.st.get_record("refs", key)
        self.assertEqual(rec["type"], "finished")
        self.assertEqual(rec["session_id"], self.sid)
        self.assertTrue(rec["text"])
        self.assertEqual(rec["options"], [["1", "Alpha"], ["2", "Beta"]])

    def test_new_prompt_drops_the_held_finished(self):
        self.quiet_turn("old answer")
        run(make_payload("UserPromptSubmit", session_id=self.sid))
        sent = self.sends(self.idle())
        self.assertEqual(len(sent), 1)
        self.assertTrue(sent[0]["text"].startswith("⏳ Still waiting"))
        self.assertNotIn("old answer", sent[0]["text"])

    def test_next_stop_replaces_or_clears_it(self):
        self.quiet_turn("first")
        self.quiet_turn("second")
        self.assertIn("second", self.sends(self.idle())[0]["text"])
        self.quiet_turn("third")
        self.st.update_session(self.sid, turn_started_at=time.time() - 61)
        api = stop(self.sid)  # sent at Stop: nothing left to hold
        self.assertEqual(len(self.sends(api)), 1)
        self.assertIsNone(self.st.get_session(self.sid).get("held_finished"))

    def test_muted_holds_nothing_back(self):
        self.quiet_turn()
        self.st.update_session(self.sid, muted=True)
        self.assertEqual(self.idle().calls, [])

    def test_background_work_keeps_it_held(self):
        self.quiet_turn("later")
        with unittest.mock.patch.object(hook.transcripts, "background_running",
                                        return_value=True):
            self.assertEqual(self.idle().calls, [])
        self.assertIsNotNone(self.st.get_session(self.sid).get("held_finished"))
        self.assertIn("later", self.sends(self.idle())[0]["text"])

    def test_other_notifications_leave_it_held(self):
        self.quiet_turn("kept")
        api = self.idle(notification_type="elicitation_dialog", message="?")
        self.assertTrue(self.sends(api)[0]["text"].startswith("⏳ Still waiting"))
        self.assertIn("kept", self.sends(self.idle())[0]["text"])

    def test_bad_held_value_falls_back_to_the_nudge(self):
        self.st.update_session(self.sid, held_finished={"text": 5})
        sent = self.sends(self.idle())
        self.assertTrue(sent[0]["text"].startswith("⏳ Still waiting"))


if __name__ == "__main__":
    unittest.main()
