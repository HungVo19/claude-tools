"""Task 17a: ended topics are closed (and later deleted), quieter "Finished",
/mute and /unmute."""
import json
import os
import time
import unittest

import hook
import monitor
from bridge import config, leader, paths, router, state, waiter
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
    api = api or FakeApi()
    out = hook.main(json.dumps(payload), {"CLAUDE_CONFIG_DIR": os.getcwd()},
                    api_factory=lambda token: api, proc_info=proc)
    return out, api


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
        leader.sweep(self.st, api, project=self.project)
        self.assertIsNone(self.st.get_session("dead"))
        self.assertIsNotNone(self.st.get_session("live"))
        self.assertIsNotNone(self.st.get_session("unknown"))
        closes = [p["message_thread_id"] for m, p in api.calls if m == "closeForumTopic"]
        self.assertEqual(closes, [40])

    def test_text_in_dead_sessions_topic_is_still_an_orphan(self):
        add_session(self.st, "dead", topic=40, alive=False)
        add_session(self.st, "live", topic=41)
        leader.sweep(self.st, FakeApi(), project=self.project)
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
    st.update_session(sid, turn_from_telegram=True)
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
        self.assertEqual(hook.ensure_topic(self.st, self.project, s, api), 50)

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
        api = FakeApi(responses={"sendMessage": [{"message_id": 9}]})
        session = self.st.get_session(sid)
        session["claude_pid"], session["claude_start"] = DEAD
        payload = {"tool_name": "Bash", "tool_input": {"command": "ls"}, "session_id": sid}
        waiter.handle_permission(payload, self.project, self.st, session, api,
                                 sleep=lambda s: None)
        self.assertTrue(self.st.get_session(sid)["turn_had_card"])
        api = stop(sid, FakeApi(responses={"sendMessage": [{"message_id": 555}]}))
        self.assertEqual(len(self.finished(api)), 1)
        self.assertEqual(self.st.get_record("msgmap", "555"), {"session_id": sid})
        self.assertFalse(self.st.get_session(sid).get("turn_had_card"))
        self.assertIsNone(self.st.get_session(sid).get("turn_started_at"))
        self.assertEqual(stop(sid).calls, [])  # the next quiet turn stays quiet

    def test_user_prompt_resets_card_flag(self):
        sid = self.session()
        self.st.update_session(sid, turn_had_card=True)
        run(make_payload("UserPromptSubmit", session_id=sid))
        self.assertFalse(self.st.get_session(sid)["turn_had_card"])
        self.assertEqual(stop(sid).calls, [])

    def test_turn_from_telegram_sends_and_resets(self):
        sid = self.session()
        self.assertEqual(len(self.finished(stop_from_telegram(self.st, sid))), 1)
        self.assertFalse(self.st.get_session(sid)["turn_from_telegram"])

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
                seen["flag"] = st.get_session("s1").get("turn_from_telegram")
                return super().write(s)
        out = Out()
        monitor._deliver((st, st.get_session("s1")), None, [], None, out)
        self.assertTrue(seen["flag"])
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
        session["claude_pid"], session["claude_start"] = DEAD
        payload = {"tool_name": "Bash", "tool_input": {"command": "ls"}, "session_id": self.a}
        waiter.handle_permission(payload, self.project, self.st, session, api,
                                 sleep=lambda s: None)
        self.assertEqual(len(sent(api)), 1)
        self.assertEqual(sent(api)[0]["message_thread_id"], 31)

    def test_help_lists_mute_commands(self):
        text = self.command("/help")[0]
        self.assertIn("/mute", text)
        self.assertIn("/unmute", text)


if __name__ == "__main__":
    unittest.main()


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
        self.st.update_session(self.sid, turn_from_telegram=True)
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
