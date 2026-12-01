import os
import threading
import time
import unittest
from unittest import mock

from bridge import blog, config, outbox, paths, sender, state
from bridge.telegram_api import TelegramError
from tests.tg.fakes import FakeApi, temp_data_dir


def setup_project(chat_id=77):
    cwd = os.getcwd()
    root = paths.project_root(cwd)
    project = config.Project(root, "p", "123:TOK", chat_id)
    config.save(config.Config(5, {root: project}))
    return state.ProjectState(paths.project_id(root)), project


def add_session(st, sid, topic=None, **kw):
    d = {"session_id": sid, "claude_pid": 1, "claude_start": 10, "topic_id": topic,
         "cwd": os.getcwd(), "transcript_path": ""}
    d.update(kw)
    st.put_session(d)
    return d


def sends(api):
    return [p for m, p in api.calls if m == "sendMessage"]


class SenderTests(unittest.TestCase):
    def setUp(self):
        self.tmp = self.enterContext(temp_data_dir())
        self.st, self.project = setup_project()
        self.now = time.time()
        self.logged = []
        self.enterContext(mock.patch.object(blog, "log", self.logged.append))

    def test_finished_sent_into_topic_and_recorded(self):
        st, sid = self.st, "s1"
        add_session(st, sid, topic=31)
        outbox.put(st, "finished", sid, text="all done", topic_id=31)
        api = FakeApi(responses={"sendMessage": [{"message_id": 556}]})
        self.assertEqual(sender.run_once(st, self.project, api, self.now), 1)
        self.assertEqual(api.calls[0][0], "sendMessage")
        self.assertEqual(api.calls[0][1]["message_thread_id"], 31)
        self.assertEqual(api.calls[0][1]["text"], "all done")
        self.assertEqual(st.get_record("msgmap", "556"), {"session_id": sid})
        self.assertEqual(outbox.pending(st), [])
        line, = [l for l in self.logged if l.startswith("send ")]
        self.assertIn(" finished s1 ok ", line)
        self.assertIn("attempt=1", line)
        self.assertNotIn("all done", line)

    def test_network_error_keeps_item_with_backoff(self):
        st, now = self.st, self.now
        add_session(st, "s1", topic=31)
        outbox.put(st, "finished", "s1", text="x", topic_id=31)
        api = FakeApi(fail_with=TelegramError("net"))
        self.assertEqual(sender.run_once(st, self.project, api, now), 0)
        (_, item), = outbox.pending(st)
        self.assertEqual((item["attempts"], item["next_try"]), (1, now + 2))

    def test_server_error_retried_and_429_waits(self):
        st, now = self.st, self.now
        add_session(st, "s1", topic=31)
        add_session(st, "s2", topic=32)
        outbox.put(st, "nudge", "s1", text="a", topic_id=31)
        outbox.put(st, "nudge", "s2", text="b", topic_id=32)
        api = FakeApi(responses={"sendMessage": [
            TelegramError("Bad Gateway", 502),
            TelegramError("Too Many Requests", 429, retry_after=7)]})
        self.assertEqual(sender.run_once(st, self.project, api, now), 0)
        (_, a), (_, b) = outbox.pending(st)
        self.assertEqual((a["attempts"], a["next_try"]), (1, now + 2))
        self.assertEqual((b["attempts"], b["next_try"]), (0, now + 7))

    def test_other_client_error_dropped(self):
        st = self.st
        add_session(st, "s1", topic=31)
        outbox.put(st, "nudge", "s1", text="a", topic_id=31)
        api = FakeApi(fail_with=TelegramError("Bad Request: chat not found", 400))
        self.assertEqual(sender.run_once(st, self.project, api, self.now), 1)
        self.assertEqual(outbox.pending(st), [])
        self.assertTrue(any("dropped:" in l and "chat not found" in l for l in self.logged))

    def test_retrying_item_holds_back_same_session_only(self):
        st = self.st
        add_session(st, "s1", topic=31)
        add_session(st, "s2", topic=32)
        outbox.put(st, "finished", "s1", text="one", topic_id=31)
        outbox.put(st, "nudge", "s1", text="two", topic_id=31)
        outbox.put(st, "finished", "s2", text="three", topic_id=32)
        api = FakeApi(responses={"sendMessage": [TelegramError("net"), {"message_id": 5}]})
        self.assertEqual(sender.run_once(st, self.project, api, self.now), 1)
        self.assertEqual([(p["message_thread_id"], p["text"]) for p in sends(api)],
                         [(31, "one"), (32, "three")])
        left = outbox.pending(st)
        self.assertEqual([(i["session_id"], i["kind"]) for _, i in left],
                         [("s1", "finished"), ("s1", "nudge")])
        self.assertEqual(left[1][1]["attempts"], 0)

    def test_waiting_item_holds_back_same_session(self):
        st = self.st
        add_session(st, "s1", topic=31)
        n = outbox.put(st, "finished", "s1", text="one", topic_id=31)
        outbox.put(st, "nudge", "s1", text="two", topic_id=31)
        item = outbox.pending(st)[0][1]
        item["next_try"] = self.now + 60
        outbox.save(st, n, item)
        api = FakeApi()
        self.assertEqual(sender.run_once(st, self.project, api, self.now), 0)
        self.assertEqual(api.calls, [])
        self.assertEqual(len(outbox.pending(st)), 2)

    def test_closed_card_dropped_without_sending(self):
        st = self.st
        add_session(st, "s1", topic=31)
        cid = st.add_card({"session_id": "s1", "text": "Allow Bash?"})
        st.close_card(cid, "answered at the terminal")
        outbox.put(st, "card", "s1", card_id=cid, text="Allow Bash?", topic_id=31)
        api = FakeApi()
        self.assertEqual(sender.run_once(st, self.project, api, self.now), 1)
        self.assertEqual(api.calls, [])
        self.assertEqual(outbox.pending(st), [])

    def test_card_sent_and_recorded(self):
        st = self.st
        add_session(st, "s1", topic=31)
        cid = st.add_card({"session_id": "s1"})
        markup = {"inline_keyboard": [[{"text": "Allow", "callback_data": "a"}]]}
        outbox.put(st, "card", "s1", card_id=cid, text="Allow Bash?", markup=markup,
                   topic_id=31)
        api = FakeApi(responses={"sendMessage": [{"message_id": 9}]})
        self.assertEqual(sender.run_once(st, self.project, api, self.now), 1)
        self.assertEqual(api.calls[0][1]["reply_markup"], markup)
        card = st.get_card(cid)
        self.assertEqual((card["message_id"], card["chat_id"], card["text"]),
                         (9, 77, "Allow Bash?"))
        self.assertEqual(len(api.calls), 1)

    def test_card_closed_after_send_gets_edited(self):
        st = self.st
        add_session(st, "s1", topic=31)
        cid = st.add_card({"session_id": "s1"})
        outbox.put(st, "card", "s1", card_id=cid, text="Allow Bash?", topic_id=31)

        class ClosingApi(FakeApi):
            def call(self, method, **params):
                res = super().call(method, **params)
                if method == "sendMessage":
                    st.close_card(cid, "answered at the terminal")
                    return {"message_id": 9}
                return res

        api = ClosingApi()
        self.assertEqual(sender.run_once(st, self.project, api, self.now), 1)
        self.assertEqual([m for m, _ in api.calls], ["sendMessage", "editMessageText"])
        edit = api.calls[1][1]
        self.assertEqual((edit["chat_id"], edit["message_id"]), (77, 9))
        self.assertIn("→ Answered at the terminal", edit["text"])
        self.assertTrue(edit["text"].startswith("Allow Bash?"))
        self.assertEqual(st.get_card(cid)["message_id"], 9)
        self.assertEqual(outbox.pending(st), [])

    def test_card_edit_without_message_id_dropped(self):
        st = self.st
        add_session(st, "s1", topic=31)
        cid = st.add_card({"session_id": "s1", "text": "Allow?"})
        st.close_card(cid, "allowed")
        outbox.put(st, "card_edit", "s1", card_id=cid, outcome="allowed")
        api = FakeApi()
        self.assertEqual(sender.run_once(st, self.project, api, self.now), 1)
        self.assertEqual(api.calls, [])
        self.assertEqual(outbox.pending(st), [])
        self.assertTrue(any("dropped:never_sent" in l for l in self.logged))

    def test_card_edit_edits_and_not_modified_counts_as_success(self):
        st = self.st
        add_session(st, "s1", topic=31)
        cid = st.add_card({"session_id": "s1"})
        st.update_card(cid, message_id=9, chat_id=77, text="Allow?")
        outbox.put(st, "card_edit", "s1", card_id=cid, outcome="allowed")
        outbox.put(st, "card_edit", "s1", card_id=cid, outcome="allowed")
        api = FakeApi(responses={"editMessageText": [
            {}, TelegramError("Bad Request: message is not modified", 400)]})
        self.assertEqual(sender.run_once(st, self.project, api, self.now), 2)
        self.assertEqual(api.calls[0], ("editMessageText", {
            "chat_id": 77, "message_id": 9, "text": "Allow?\n\n→ Allowed"}))
        self.assertEqual(outbox.pending(st), [])

    def test_gone_session_never_creates_topic(self):
        st = self.st
        outbox.put(st, "finished", "gone1", text="bye", topic_id=31)
        api = FakeApi(responses={"sendMessage": [{"message_id": 12}]})
        self.assertEqual(sender.run_once(st, self.project, api, self.now), 1)
        self.assertEqual([m for m, _ in api.calls], ["sendMessage"])
        self.assertEqual(api.calls[0][1]["message_thread_id"], 31)
        self.assertIsNone(st.get_session("gone1"))
        self.assertEqual(st.get_record("msgmap", "12"), {"session_id": "gone1"})

    def test_gone_session_closed_topic_goes_to_general(self):
        st = self.st
        with mock.patch.object(st, "topic_closed", lambda t: t == 31):
            outbox.put(st, "nudge", "gone1", text="still waiting", topic_id=31)
            api = FakeApi()
            self.assertEqual(sender.run_once(st, self.project, api, self.now), 1)
        self.assertEqual([m for m, _ in api.calls], ["sendMessage"])
        self.assertIsNone(api.calls[0][1]["message_thread_id"])

    def test_gone_session_deleted_topic_goes_to_general(self):
        st = self.st
        outbox.put(st, "finished", "gone1", text="bye", topic_id=31)
        api = FakeApi(responses={"sendMessage": [
            TelegramError("Bad Request: message thread not found", 400), {"message_id": 3}]})
        self.assertEqual(sender.run_once(st, self.project, api, self.now), 1)
        self.assertEqual([m for m, _ in api.calls], ["sendMessage", "sendMessage"])
        self.assertEqual(api.calls[0][1]["message_thread_id"], 31)
        self.assertIsNone(api.calls[1][1]["message_thread_id"])
        self.assertEqual(outbox.pending(st), [])
        self.assertIsNone(st.get_session("gone1"))

    def test_gone_session_topic_item_dropped(self):
        st = self.st
        outbox.put(st, "topic", "gone1", topic_id=31)
        api = FakeApi()
        self.assertEqual(sender.run_once(st, self.project, api, self.now), 1)
        self.assertEqual(api.calls, [])
        self.assertTrue(any("dropped:gone" in l for l in self.logged))

    def test_topic_item_creates_topic_for_live_session(self):
        st = self.st
        add_session(st, "s1")
        outbox.put(st, "topic", "s1", topic_id=None)
        api = FakeApi(responses={"createForumTopic": [{"message_thread_id": 70}]})
        self.assertEqual(sender.run_once(st, self.project, api, self.now), 1)
        self.assertEqual(api.calls[0][0], "createForumTopic")
        self.assertEqual(st.get_session("s1")["topic_id"], 70)

    def test_cleared_session_uses_migrated_topic(self):
        st = self.st
        add_session(st, "old", topic=44)
        st.migrate_session("old", "new")
        outbox.put(st, "finished", "old", text="done", topic_id=44)
        api = FakeApi(responses={"sendMessage": [{"message_id": 8}]})
        self.assertEqual(sender.run_once(st, self.project, api, self.now), 1)
        self.assertEqual(api.calls[0][0], "sendMessage")
        self.assertEqual(api.calls[0][1]["message_thread_id"], 44)
        self.assertIsNone(st.get_session("old"))
        self.assertEqual(st.get_record("msgmap", "8"), {"session_id": "new"})

    def test_resolve_session(self):
        st = self.st
        add_session(st, "a", topic=1)
        self.assertEqual(sender.resolve_session(st, "a")["session_id"], "a")
        st.migrate_session("a", "b")
        st.migrate_session("b", "c")
        self.assertEqual(sender.resolve_session(st, "a")["session_id"], "c")
        self.assertIsNone(sender.resolve_session(st, "nobody"))

    def test_finished_older_than_ten_minutes_marked_delayed(self):
        st = self.st
        add_session(st, "s1", topic=31)
        outbox.put(st, "finished", "s1", text="all done", topic_id=31)
        created = outbox.pending(st)[0][1]["created"]
        api = FakeApi(responses={"sendMessage": [{"message_id": 1}]})
        later = created + 700
        self.assertEqual(sender.run_once(st, self.project, api, later), 1)
        text = sends(api)[0]["text"]
        first, rest = text.split("\n", 1)
        self.assertTrue(first.startswith("(delayed, from "))
        self.assertEqual(rest, "all done")

    def test_expired_and_bad_items_dropped(self):
        st = self.st
        outbox.put(st, "finished", "s1", text="x")
        outbox.put(st, "weird", "s1")
        api = FakeApi()
        self.assertEqual(sender.run_once(st, self.project, api, self.now + 90000), 2)
        self.assertEqual(api.calls, [])
        self.assertTrue(any(" expired " in l for l in self.logged))

    def test_unreadable_item_removed_only_after_a_day(self):
        st = self.st
        d = st.dir / "outbox"
        d.mkdir(parents=True, exist_ok=True)
        bad = d / "00000000000000000001-1-0.json"
        bad.write_text("{not json", encoding="utf-8")
        self.assertEqual(sender.run_once(st, self.project, FakeApi(), self.now), 0)
        self.assertTrue(bad.exists())
        old = time.time() - 2 * 86400
        os.utime(bad, (old, old))
        self.assertEqual(sender.run_once(st, self.project, FakeApi(), self.now), 1)
        self.assertFalse(bad.exists())

    def test_no_chat_id_leaves_items(self):
        st, project = setup_project(chat_id=None)
        outbox.put(st, "nudge", "s1", text="a")
        api = FakeApi()
        self.assertEqual(sender.run_once(st, project, api, self.now), 0)
        self.assertEqual(api.calls, [])
        self.assertEqual(len(outbox.pending(st)), 1)

    def test_stops_when_no_longer_leader(self):
        st = self.st
        add_session(st, "s1", topic=31)
        outbox.put(st, "nudge", "s1", text="a", topic_id=31)
        api = FakeApi()
        self.assertEqual(sender.run_once(st, self.project, api, self.now,
                                         still_leader=lambda: False), 0)
        self.assertEqual(api.calls, [])
        self.assertEqual(len(outbox.pending(st)), 1)


class DeliveryTests(unittest.TestCase):
    """How queued items reach Telegram: topic creation, recovery and the
    topics-unsupported cache. Moved from the hook tests (test_hook_notify,
    test_review_fixes.TopicGoneTests) when the hooks stopped sending."""

    def setUp(self):
        self.tmp = self.enterContext(temp_data_dir())
        self.st, self.project = setup_project()
        self.now = time.time()
        self.enterContext(mock.patch.object(blog, "log", lambda line: None))

    def drain(self, api):
        sender.run_once(self.st, self.project, api, time.time())
        return api

    def test_finished_creates_missing_topic_then_sends(self):
        st = self.st
        add_session(st, "s1")
        outbox.put(st, "finished", "s1", text="all done", topic_id=None)
        api = self.drain(FakeApi(responses={"createForumTopic": [{"message_thread_id": 31}]}))
        self.assertEqual([c[0] for c in api.calls], ["createForumTopic", "sendMessage"])
        self.assertEqual(api.calls[1][1]["message_thread_id"], 31)
        self.assertEqual(api.calls[1][1]["chat_id"], 77)
        self.assertIn("all done", api.calls[1][1]["text"])
        self.assertEqual(st.get_session("s1")["topic_id"], 31)

    def test_hook_finished_item_delivered_and_recorded_for_replies(self):
        import json
        import hook
        from tests.tg.fakes import make_payload
        st = self.st
        p = make_payload("SessionStart", source="startup")
        hook.main(json.dumps(p), {"CLAUDE_CONFIG_DIR": os.getcwd()},
                  api_factory=lambda t: FakeApi(), proc_info=(4242, 1000))
        sid = p["session_id"]
        st.update_session(sid, telegram_delivered_at=time.time())  # a Finished is wanted
        hook.main(json.dumps(make_payload("Stop", session_id=sid, last_assistant_message="ok")),
                  {"CLAUDE_CONFIG_DIR": os.getcwd()}, api_factory=lambda t: FakeApi(),
                  proc_info=(4242, 1000))
        api = self.drain(FakeApi(responses={"createForumTopic": [{"message_thread_id": 31}],
                                            "sendMessage": [{"message_id": 555}]}))
        self.assertEqual([c[0] for c in api.calls], ["createForumTopic", "sendMessage"])
        self.assertIn("ok", api.calls[1][1]["text"])
        self.assertEqual(st.get_record("msgmap", "555"), {"session_id": sid})
        self.assertEqual(outbox.pending(st), [])

    def test_nudge_is_not_recorded_as_finished(self):
        st = self.st
        add_session(st, "s1", topic=31)
        outbox.put(st, "nudge", "s1", text="hi", topic_id=31)
        self.drain(FakeApi(responses={"sendMessage": [{"message_id": 556}]}))
        self.assertIsNone(st.get_record("msgmap", "556"))

    def test_transport_failure_on_topic_skips_send(self):
        st = self.st
        add_session(st, "s1")
        outbox.put(st, "finished", "s1", text="x", topic_id=None)
        api = self.drain(FakeApi(responses={"createForumTopic": [TelegramError("net")]}))
        self.assertEqual([c[0] for c in api.calls], ["createForumTopic"])
        self.assertEqual(len(outbox.pending(st)), 1)  # retried later, not lost

    def test_topics_unsupported_is_cached(self):
        st = self.st
        add_session(st, "s1")
        outbox.put(st, "finished", "s1", text="x", topic_id=None)
        api = self.drain(FakeApi(responses={"createForumTopic": [
            TelegramError("Bad Request: the chat is not a forum", 400)]}))
        self.assertEqual([c[0] for c in api.calls], ["createForumTopic", "sendMessage"])
        self.assertIsNone(api.calls[1][1]["message_thread_id"])
        outbox.put(st, "finished", "s1", text="y", topic_id=None)
        api2 = self.drain(FakeApi())
        self.assertEqual([c[0] for c in api2.calls], ["sendMessage"])

    def _create_fails(self, err):
        add_session(self.st, "s1")
        outbox.put(self.st, "finished", "s1", text="x", topic_id=None)
        return self.drain(FakeApi(responses={"createForumTopic": [err]}))

    def test_unrelated_errors_do_not_poison_cache(self):
        for err in [TelegramError("Unauthorized", 401),
                    TelegramError("Forbidden: bot was kicked from the chat", 403),
                    TelegramError("Telegram returned an invalid response (HTTP 407)", 407),
                    TelegramError("Bad Request: chat not found", 400)]:
            with self.subTest(err=str(err)), temp_data_dir():
                self.st, self.project = setup_project()
                api = self._create_fails(err)
                self.assertEqual([c[0] for c in api.calls], ["createForumTopic", "sendMessage"])
                self.assertFalse((self.st.dir / "topics.json").exists())

    def test_not_a_forum_sets_cache(self):
        import json
        self._create_fails(TelegramError("Bad Request: the chat is not a forum", 400))
        c = json.loads((self.st.dir / "topics.json").read_text())
        self.assertEqual((c["topics_unsupported"], c["chat_id"]), (True, 77))

    def _cache_then_send(self, **cache):
        from bridge import fsutil
        fsutil.atomic_write_json(self.st.dir / "topics.json", dict(topics_unsupported=True, **cache))
        add_session(self.st, "s1")
        outbox.put(self.st, "finished", "s1", text="x", topic_id=None)
        return [c[0] for c in self.drain(FakeApi()).calls]

    def test_cache_ignored_for_other_chat_or_when_old(self):
        for cache, want in [(dict(chat_id=999, at=time.time()), ["createForumTopic", "sendMessage"]),
                            (dict(chat_id=77, at=time.time() - 90000),
                             ["createForumTopic", "sendMessage"]),
                            (dict(chat_id=77, at=time.time()), ["sendMessage"])]:
            with self.subTest(cache=cache), temp_data_dir():
                self.st, self.project = setup_project()
                self.assertEqual(self._cache_then_send(**cache), want)

    def _gone(self, error):
        st = self.st
        add_session(st, "s1", topic=31)
        outbox.put(st, "finished", "s1", text="hi", topic_id=31)
        api = self.drain(FakeApi({"sendMessage": [TelegramError(error, 400), {"message_id": 5}],
                                  "createForumTopic": [{"message_thread_id": 99}]}))
        return api, st.get_session("s1")

    def test_deleted_topic_replaced_and_message_resent(self):
        api, s = self._gone("Bad Request: message thread not found")
        self.assertEqual(s["topic_id"], 99)
        self.assertEqual([p["message_thread_id"] for p in sends(api)], [31, 99])
        self.assertEqual(self.st.get_record("msgmap", "5"), {"session_id": "s1"})
        self.assertEqual(outbox.pending(self.st), [])

    def test_closed_topic_reopened_and_message_resent(self):
        api, s = self._gone("Bad Request: TOPIC_CLOSED")
        self.assertIn("reopenForumTopic", [m for m, _ in api.calls])
        self.assertEqual(s["topic_id"], 31)
        self.assertEqual(len(sends(api)), 2)
        self.assertEqual(self.st.get_record("msgmap", "5"), {"session_id": "s1"})

    def test_other_errors_not_retried(self):
        api, s = self._gone("Bad Request: message is too long")
        self.assertEqual(len(sends(api)), 1)
        self.assertEqual(outbox.pending(self.st), [])  # a 400 is dropped, not resent


class SenderFinalFixTests(unittest.TestCase):
    def setUp(self):
        self.tmp = self.enterContext(temp_data_dir())
        self.st, self.project = setup_project()
        self.now = time.time()
        self.logged = []
        self.enterContext(mock.patch.object(blog, "log", self.logged.append))
        add_session(self.st, "s1", topic=31)

    def flaky_remove(self, failures):
        """outbox.remove that fails `failures` times (None: always), then works."""
        real = outbox.remove
        calls = []

        def remove(st, name):
            calls.append(name)
            if failures is None or len(calls) <= failures:
                return False
            return real(st, name)
        self.enterContext(mock.patch.object(outbox, "remove", remove))
        return calls

    def test_delete_fails_once_then_succeeds_sent_exactly_once(self):
        st = self.st
        outbox.put(st, "nudge", "s1", text="a", topic_id=31)
        calls = self.flaky_remove(1)
        api = FakeApi()
        sender.run_once(st, self.project, api, self.now)
        sender.run_once(st, self.project, api, self.now + 1)
        sender.run_once(st, self.project, api, self.now + 2)
        self.assertEqual(len(sends(api)), 1)
        self.assertEqual(len(calls), 2)
        self.assertEqual(outbox.pending(st), [])

    def test_delete_keeps_failing_no_resend_and_loop_sleeps(self):
        st = self.st
        outbox.put(st, "nudge", "s1", text="a", topic_id=31)
        calls = self.flaky_remove(None)
        api = FakeApi()
        results = [sender.run_once(st, self.project, api, self.now + i) for i in range(4)]
        self.assertEqual(len(sends(api)), 1)
        self.assertEqual(results, [0, 0, 0, 0])
        self.assertEqual(len(calls), 4)  # the delete is retried every pass
        failures = [l for l in self.logged if "could not delete" in l]
        self.assertEqual(len(failures), 1)  # logged once

    def test_undeleted_item_removed_later_without_resend(self):
        st = self.st
        outbox.put(st, "nudge", "s1", text="a", topic_id=31)
        self.flaky_remove(None)
        api = FakeApi()
        sender.run_once(st, self.project, api, self.now)
        self.enterContext(mock.patch.object(outbox, "remove", lambda st, name: True))
        self.assertEqual(sender.run_once(st, self.project, api, self.now + 1), 0)
        self.assertEqual(len(sends(api)), 1)

    def test_unparsable_200_is_retried(self):
        st, now = self.st, self.now
        outbox.put(st, "nudge", "s1", text="a", topic_id=31)
        api = FakeApi(fail_with=TelegramError("bad response", 200))
        self.assertEqual(sender.run_once(st, self.project, api, now), 0)
        (_, item), = outbox.pending(st)
        self.assertEqual((item["attempts"], item["next_try"]), (1, now + 2))

    def test_unauthorized_401_is_retried(self):
        st, now = self.st, self.now
        outbox.put(st, "nudge", "s1", text="a", topic_id=31)
        api = FakeApi(fail_with=TelegramError("Unauthorized", 401))
        self.assertEqual(sender.run_once(st, self.project, api, now), 0)
        (_, item), = outbox.pending(st)
        self.assertEqual((item["attempts"], item["next_try"]), (1, now + 2))
        self.assertTrue(any(" retry " in l for l in self.logged))

    def test_403_still_dropped(self):
        st = self.st
        outbox.put(st, "nudge", "s1", text="a", topic_id=31)
        api = FakeApi(fail_with=TelegramError("Forbidden: bot was kicked", 403))
        self.assertEqual(sender.run_once(st, self.project, api, self.now), 1)
        self.assertEqual(outbox.pending(st), [])

    def test_non_telegram_exception_retries_with_backoff_and_keeps_item(self):
        st, now = self.st, self.now
        name = outbox.put(st, "nudge", "s1", text="a", topic_id=31)
        api = FakeApi(fail_with=ValueError("bug"))
        self.assertEqual(sender.run_once(st, self.project, api, now), 0)
        (n, item), = outbox.pending(st)
        self.assertEqual(n, name)
        self.assertEqual((item["attempts"], item["next_try"]), (1, now + 2))
        self.assertTrue(any(" retry " in l and "ValueError" in l for l in self.logged))
        self.assertEqual(sender.run_once(st, self.project, api, now + 3), 0)
        (_, item), = outbox.pending(st)
        self.assertEqual((item["attempts"], item["next_try"]), (2, now + 3 + 5))


class SenderThreadTests(unittest.TestCase):
    def setUp(self):
        self.tmp = self.enterContext(temp_data_dir())
        self.st, self.project = setup_project()
        self.enterContext(mock.patch.object(blog, "log", lambda line: None))

    def test_sender_stops_when_leadership_lost(self):
        st = self.st
        add_session(st, "s1", topic=31)
        outbox.put(st, "nudge", "s1", text="a", topic_id=31)

        class LostLock:
            held = True
            checks = 0

            def still_leader(self):
                self.checks += 1
                return self.checks <= 1
        lk, api = LostLock(), FakeApi()
        waits = []
        s = sender.Sender(st, lambda: self.project, lambda tok: api, lk, threading.Event(),
                          wait=waits.append)
        s.run()  # returns once leadership is gone
        self.assertEqual(api.calls, [])
        self.assertEqual(len(outbox.pending(st)), 1)
        self.assertGreaterEqual(lk.checks, 2)
        self.assertEqual(sender.SEND_TICK, 0.5)


if __name__ == "__main__":
    unittest.main()
