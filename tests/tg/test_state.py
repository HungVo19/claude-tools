import json
import os
import threading
import time
import unittest
from unittest import mock

from bridge import state
from tests.tg.fakes import temp_data_dir


def sess(sid, pid=1, start=10, topic=None, **kw):
    d = {"session_id": sid, "claude_pid": pid, "claude_start": start, "topic_id": topic}
    d.update(kw)
    return d


class StateTests(unittest.TestCase):
    def test_deliver_is_idempotent(self):
        with temp_data_dir():
            s = state.ProjectState("p")
            self.assertTrue(s.deliver("a", 5, "hi"))
            self.assertFalse(s.deliver("a", 5, "hi"))
            self.assertEqual(s.take_inbox("a"), ["hi"])
            self.assertEqual(s.take_inbox("a"), [])

    def test_take_inbox_ordered_and_once_across_readers(self):
        with temp_data_dir():
            a, b = state.ProjectState("p"), state.ProjectState("p")
            a.deliver("s", 2, "two")
            a.deliver("s", 1, "one")
            a.deliver("s", 10, "ten")
            got = a.take_inbox("s") + b.take_inbox("s")
            self.assertEqual(got, ["one", "two", "ten"])

    def test_claim_first_wins(self):
        with temp_data_dir():
            s = state.ProjectState("p")
            self.assertIsNone(s.read_claim("c"))
            self.assertTrue(s.write_claim("c", {"a": "allow"}))
            self.assertFalse(s.write_claim("c", {"a": "deny"}))
            self.assertEqual(s.read_claim("c"), {"a": "allow"})

    def test_cards_open_close(self):
        with temp_data_dir():
            s = state.ProjectState("p")
            c1 = s.add_card({"session_id": "a", "agent_id": None})
            c2 = s.add_card({"session_id": "a", "agent_id": "sub"})
            s.add_card({"session_id": "b"})
            self.assertEqual(len(c1), 12)
            self.assertEqual(s.get_card(c1)["status"], "open")
            self.assertEqual(len(s.open_cards("a")), 2)
            self.assertEqual([c["card_id"] for c in s.open_cards("a", main_only=True)], [c1])
            self.assertTrue(s.close_card(c2, "allow"))
            self.assertFalse(s.close_card(c2, "deny"))
            self.assertEqual(s.get_card(c2)["outcome"], "allow")
            self.assertEqual(len(s.open_cards("a")), 1)

    def test_migrate_session_moves_cards_and_held(self):
        with temp_data_dir():
            s = state.ProjectState("p")
            s.put_session(sess("old", topic=7, secret="x"))
            s.put_session(sess("new", secret="y"))
            s.hold("old", 3, "held text")
            cid = s.add_card({"session_id": "old"})
            other = s.add_card({"session_id": "zzz"})
            s.migrate_session("old", "new")
            self.assertIsNone(s.get_session("old"))
            n = s.get_session("new")
            self.assertEqual(n["topic_id"], 7)
            self.assertEqual(n["secret"], "y")
            self.assertEqual(s.get_card(cid)["session_id"], "new")
            self.assertEqual(s.get_card(other)["session_id"], "zzz")
            self.assertEqual(s.release_held("old"), 0)
            self.assertEqual(s.release_held("new"), 1)
            self.assertEqual(s.take_inbox("new"), ["held text"])

    def test_migrate_creates_new_with_old_fields(self):
        with temp_data_dir():
            s = state.ProjectState("p")
            s.put_session(sess("old", topic=7, secret="x"))
            s.migrate_session("old", "new")
            n = s.get_session("new")
            self.assertEqual((n["topic_id"], n["secret"]), (7, "x"))
            s.migrate_session("gone", "new")  # missing old: no raise

    def test_migrate_moves_inbox_and_applies_overrides(self):
        with temp_data_dir():
            s = state.ProjectState("p")
            s.put_session(sess("old", topic=7, secret="x"))
            s.deliver("old", 4, "waiting text")
            s.migrate_session("old", "new", secret="z")
            self.assertEqual(s.get_session("new")["secret"], "z")
            self.assertEqual(s.take_inbox("old"), [])
            self.assertEqual(s.take_inbox("new"), ["waiting text"])

    def test_migrated_to_after_migrate_session(self):
        with temp_data_dir():
            s = state.ProjectState("p")
            self.assertIsNone(s.migrated_to("old"))
            s.put_session(sess("old", topic=7))
            s.migrate_session("old", "new")
            self.assertEqual(s.migrated_to("old"), "new")
            self.assertIsNone(s.migrated_to("new"))
            s.migrate_session("gone", "other")  # nothing moved: no record
            self.assertIsNone(s.migrated_to("gone"))
            old = time.time() - 2 * 86400
            os.utime(s.dir / "migrated" / "old.json", (old, old))
            s.prune(time.time())
            self.assertIsNone(s.migrated_to("old"))

    def test_session_by_proc_matches_pid_and_start(self):
        with temp_data_dir():
            s = state.ProjectState("p")
            s.put_session(sess("a", pid=42, start=99))
            self.assertEqual(s.session_by_proc(42, 99)["session_id"], "a")
            self.assertIsNone(s.session_by_proc(42, 98))
            self.assertIsNone(s.session_by_proc(41, 99))

    def test_live_sessions(self):
        with temp_data_dir():
            s = state.ProjectState("p")
            s.put_session(sess("a", pid=1, start=1))
            s.put_session(sess("b", pid=2, start=2))
            with mock.patch("bridge.state.proc.is_alive", lambda p, st: p == 1):
                self.assertEqual([x["session_id"] for x in s.live_sessions()], ["a"])
            s.remove_session("a")
            self.assertIsNone(s.get_session("a"))

    def test_held_release_and_collision(self):
        with temp_data_dir():
            s = state.ProjectState("p")
            self.assertTrue(s.hold("a", 1, "x"))
            self.assertFalse(s.hold("a", 1, "x"))
            s.deliver("a", 1, "x")
            s.hold("a", 2, "y")
            self.assertEqual(s.release_held("a"), 1)  # collision dropped, not counted
            self.assertEqual(s.take_inbox("a"), ["x", "y"])

    def test_orphans(self):
        with temp_data_dir():
            s = state.ProjectState("p")
            self.assertTrue(s.add_orphan(4, {"text": "t"}))
            self.assertFalse(s.add_orphan(4, {"text": "t"}))
            self.assertEqual(s.orphans(), [{"text": "t", "update_id": 4}])

    def test_offset_seen_accounts_pairing_jobs(self):
        with temp_data_dir():
            s = state.ProjectState("p")
            self.assertEqual(s.get_offset(), 0)
            s.set_offset(9)
            self.assertEqual(s.get_offset(), 9)
            self.assertTrue(s.mark_seen(1))
            self.assertFalse(s.mark_seen(1))
            self.assertEqual(s.accounts(), [])
            s.add_account("b"); s.add_account("a"); s.add_account("b")
            self.assertEqual(s.accounts(), ["b", "a"])
            self.assertIsNone(s.pairing())
            s.set_pairing({"code": "1"})
            self.assertEqual(s.pairing(), {"code": "1"})
            s.set_pairing(None)
            self.assertIsNone(s.pairing())
            s.set_pairing(None)
            p = s.write_job({"k": 1})
            self.assertTrue(p.exists())

    def test_prune_drops_old_seen(self):
        with temp_data_dir():
            s = state.ProjectState("p")
            s.mark_seen(1)
            s.mark_seen(2)
            s.add_orphan(3, {})
            old = time.time() - 2 * 86400
            os.utime(s.dir / "seen" / "1", (old, old))
            os.utime(s.dir / "orphan" / ("%012d.json" % 3), (old, old))
            cid = s.add_card({"session_id": "a"})
            s.close_card(cid, "allow")
            for p in (s.dir / "closed" / cid, s.dir / "cards" / (cid + ".json")):
                os.utime(p, (old, old))
            s.prune(time.time())
            self.assertFalse((s.dir / "seen" / "1").exists())
            self.assertTrue((s.dir / "seen" / "2").exists())
            self.assertEqual(s.orphans(), [])
            self.assertIsNone(s.get_card(cid))
            self.assertFalse((s.dir / "closed" / cid).exists())

    def test_prune_jobs_and_pending_after_an_hour(self):
        with temp_data_dir():
            s = state.ProjectState("p")
            old_job = s.write_job({"a": 1})
            new_job = s.write_job({"b": 2})
            pend = s.dir / "pending"
            pend.mkdir()
            old_p, new_p = pend / "x.txt", pend / "y.txt"
            old_p.write_text("x")
            new_p.write_text("y")
            hour_ago = time.time() - 3700
            for p in (old_job, old_p):
                os.utime(p, (hour_ago, hour_ago))
            s.prune(time.time())
            self.assertEqual([old_job.exists(), new_job.exists()], [False, True])
            self.assertEqual([old_p.exists(), new_p.exists()], [False, True])

    def test_resume_text_and_marker_pruned_after_an_hour(self):
        with temp_data_dir():
            s = state.ProjectState("p")
            s.put_resume_text("old", "x")
            s.put_resume_text("new", "y")
            s.put_record("resuming", "old", {"created": 1})
            s.put_record("resuming", "new", {"created": 2})
            hour_ago = time.time() - 3700
            for f in (s.dir / "pending" / "resume-old.txt", s.dir / "resuming" / "old.json"):
                os.utime(f, (hour_ago, hour_ago))
            s.prune(time.time())
            self.assertIsNone(s.take_resume_text("old"))
            self.assertEqual(s.take_resume_text("new"), "y")
            self.assertIsNone(s.get_record("resuming", "old"))
            self.assertIsNotNone(s.get_record("resuming", "new"))

    def test_resume_text_overwrites_and_rejects_bad_ids(self):
        with temp_data_dir():
            s = state.ProjectState("p")
            self.assertTrue(s.put_resume_text("a", "one"))
            self.assertTrue(s.put_resume_text("a", "two"))
            self.assertEqual(s.take_resume_text("a"), "two")
            self.assertFalse(s.put_resume_text("../x", "no"))
            self.assertIsNone(s.take_resume_text("../x"))
            s.drop_resume_text("a")

    def test_missing_dirs_never_raise(self):
        with temp_data_dir():
            s = state.ProjectState("nope")
            self.assertEqual(s.live_sessions(), [])
            self.assertEqual(s.open_cards("a"), [])
            self.assertEqual(s.take_inbox("a"), [])
            self.assertEqual(s.release_held("a"), 0)
            self.assertEqual(s.orphans(), [])
            s.prune(time.time())

    def test_marker_is_source_of_truth_after_crash(self):
        with temp_data_dir():
            s = state.ProjectState("p")
            cid = s.add_card({"session_id": "a"})
            (s.dir / "closed").mkdir(parents=True)
            (s.dir / "closed" / cid).write_bytes(b"")  # crash before rewrite
            self.assertEqual(s.open_cards("a"), [])
            self.assertEqual(s.get_card(cid)["status"], "closed")
            self.assertFalse(s.close_card(cid, "x"))

    def test_migrate_does_not_reopen_closed_card(self):
        with temp_data_dir():
            s = state.ProjectState("p")
            s.put_session(sess("old"))
            cid = s.add_card({"session_id": "old"})
            (s.dir / "closed").mkdir(parents=True)
            (s.dir / "closed" / cid).write_bytes(b"")
            s.migrate_session("old", "new")
            self.assertEqual(s.open_cards("new"), [])
            self.assertEqual(s.get_card(cid)["session_id"], "old")
            self.assertEqual(s.get_card(cid)["status"], "closed")

    def test_take_inbox_readopts_taken(self):
        with temp_data_dir():
            s = state.ProjectState("p")
            t = s.dir / "taken" / "a"
            t.mkdir(parents=True)
            f = t / "000000000001.txt.deadbeef"
            f.write_text("stranded", encoding="utf-8")
            os.utime(f, (1000, 1000))  # claimed long ago: its claimer crashed
            s.deliver("a", 2, "fresh")
            self.assertEqual(s.take_inbox("a"), ["stranded", "fresh"])
            self.assertEqual(list(t.iterdir()), [])

    def test_fresh_claim_of_another_monitor_not_readopted(self):
        with temp_data_dir():
            s = state.ProjectState("p")
            s.deliver("a", 1, "once")
            got = s.claim_inbox("a")  # monitor A is printing it right now
            self.assertEqual([t for _, t in got], ["once"])
            self.assertEqual(s.take_inbox("a"), [])  # monitor B must not print it too
            s.finish_taken([p for p, _ in got])
            self.assertEqual(s.take_inbox("a", now=time.time() + 60), [])

    def test_take_inbox_read_error_keeps_file(self):
        with temp_data_dir():
            s = state.ProjectState("p")
            s.deliver("a", 1, "x")
            with mock.patch("pathlib.Path.read_text", side_effect=OSError):
                self.assertEqual(s.take_inbox("a"), [])
            self.assertEqual(len(list((s.dir / "taken" / "a").iterdir())), 1)
            self.assertEqual(s.take_inbox("a"), [])  # our own fresh claim: retried later
            self.assertEqual(s.take_inbox("a", now=time.time() + 60), ["x"])

    def test_path_guard(self):
        with temp_data_dir() as d:
            s = state.ProjectState("p")
            for bad in ("../x", "a/b", "a\\b", ".."):
                self.assertFalse(s.deliver(bad, 1, "t"))
                self.assertFalse(s.hold(bad, 1, "t"))
                self.assertFalse(s.close_card(bad, "o"))
                self.assertFalse(s.write_claim(bad, {}))
                self.assertIsNone(s.get_session(bad))
                self.assertEqual(s.take_inbox(bad), [])
                s.put_session(sess(bad))
            self.assertFalse((d / "p" / "sessions").exists())
            self.assertFalse((d / "x.txt").exists())

    def test_prune_keeps_open_cards_and_taken(self):
        with temp_data_dir():
            s = state.ProjectState("p")
            cid = s.add_card({"session_id": "a"})
            t = s.dir / "taken" / "a"
            t.mkdir(parents=True)
            f = t / "000000000001.txt.aa"
            f.write_text("x")
            old = time.time() - 5 * 86400
            os.utime(s.dir / "cards" / (cid + ".json"), (old, old))
            os.utime(f, (old, old))
            s.prune(time.time())
            self.assertEqual(len(s.open_cards("a")), 1)
            self.assertTrue(f.exists())

    def test_is_closed_uses_marker_only(self):
        with temp_data_dir():
            s = state.ProjectState("p")
            cid = s.add_card({"session_id": "a"})
            self.assertFalse(s.is_closed(cid))
            (s.dir / "cards" / (cid + ".json")).unlink()  # unreadable card is not "closed"
            self.assertFalse(s.is_closed(cid))
            s.close_card(cid, "x")
            self.assertTrue(s.is_closed(cid))
            self.assertFalse(s.is_closed("../x"))

    def test_has_session_checks_file_exists(self):
        with temp_data_dir():
            s = state.ProjectState("p")
            self.assertFalse(s.has_session("a"))
            s.put_session(sess("a"))
            self.assertTrue(s.has_session("a"))
            (s.dir / "sessions" / "a.json").write_text("{broken")  # unparsable still exists
            self.assertTrue(s.has_session("a"))
            s.remove_session("a")
            self.assertFalse(s.has_session("a"))
            self.assertFalse(s.has_session("../a"))


class CardLockTests(unittest.TestCase):
    """Card read-modify-writes run under `locked("card-<id>")`: a second writer
    that runs while the first sits between its read and its write must wait,
    not be undone by the first one's stale copy."""

    def setUp(self):
        self.enterContext(temp_data_dir())
        self.st = state.ProjectState("p")
        self.cid = self.st.add_card({"session_id": "s1", "text": "t"})
        self.path = self.st.dir / "cards" / (self.cid + ".json")

    def raw(self):
        return json.loads(self.path.read_text(encoding="utf-8"))

    def interleave(self, first, second):
        """Run first(); just before its card write, run second() in another thread
        and give it 0.5 s (it finishes at once unless a lock holds it back)."""
        real = state.fsutil.atomic_write_json
        main = threading.get_ident()
        other = []

        def write(path, obj):
            if threading.get_ident() == main and str(path) == str(self.path) and not other:
                t = threading.Thread(target=second)
                other.append(t)
                t.start()
                t.join(0.5)
            return real(path, obj)
        with mock.patch.object(state.fsutil, "atomic_write_json", write):
            first()
            other[0].join(5)
        self.assertFalse(other[0].is_alive())

    def test_update_card_and_close_card_keep_both_fields(self):
        self.interleave(lambda: self.st.update_card(self.cid, message_id=9),
                        lambda: self.st.close_card(self.cid, "allowed"))
        c = self.raw()
        self.assertEqual((c.get("message_id"), c.get("outcome")), (9, "allowed"))

    def test_close_card_and_update_card_keep_both_fields(self):
        self.interleave(lambda: self.st.close_card(self.cid, "denied"),
                        lambda: self.st.update_card(self.cid, message_id=9))
        c = self.raw()
        self.assertEqual((c.get("message_id"), c.get("outcome")), (9, "denied"))

    def test_migrate_and_update_card_keep_both_fields(self):
        self.st.put_session(sess("s1"))
        self.interleave(lambda: self.st.migrate_session("s1", "s2"),
                        lambda: self.st.update_card(self.cid, message_id=9))
        c = self.raw()
        self.assertEqual((c.get("message_id"), c.get("session_id")), (9, "s2"))

    def test_sequential_calls_keep_both_fields_either_order(self):
        self.st.update_card(self.cid, message_id=9)
        self.st.close_card(self.cid, "allowed")
        self.assertEqual((self.raw()["message_id"], self.raw()["outcome"]), (9, "allowed"))
        cid = self.st.add_card({"session_id": "s1"})
        self.st.close_card(cid, "denied")
        self.st.update_card(cid, message_id=4)
        c = self.st.get_card(cid)
        self.assertEqual((c["message_id"], c["outcome"]), (4, "denied"))


if __name__ == "__main__":
    unittest.main()
