import itertools
import os
import unittest
from unittest import mock

from bridge import outbox, state
from tests.tg.fakes import temp_data_dir


class OutboxTests(unittest.TestCase):
    def test_put_then_pending_in_creation_order(self):
        with temp_data_dir():
            st = state.ProjectState("p1")
            a = outbox.put(st, "finished", "s1", text="one")
            b = outbox.put(st, "nudge", "s1", text="two")
            names = [n for n, _ in outbox.pending(st)]
            self.assertEqual(names, [a, b])
            first = outbox.pending(st)[0][1]
            self.assertEqual(first["attempts"], 0)
            self.assertEqual(first["text"], "one")
            self.assertEqual(first["kind"], "finished")

    def test_pending_empty_without_folder_and_ignores_non_json(self):
        with temp_data_dir():
            st = state.ProjectState("p1")
            self.assertEqual(outbox.pending(st), [])
            self.assertFalse(outbox.has_for_session(st, "s1"))
            self.assertEqual(outbox.stats(st), (0, None))
            outbox.put(st, "card", "s1")
            (st.dir / "outbox" / "x.json.tmp123").write_text("{}", encoding="utf-8")
            self.assertEqual(len(outbox.pending(st)), 1)

    def test_save_remove_and_has_for_session(self):
        with temp_data_dir():
            st = state.ProjectState("p1")
            n = outbox.put(st, "card", "s1")
            self.assertTrue(outbox.has_for_session(st, "s1"))
            self.assertFalse(outbox.has_for_session(st, "s2"))
            item = outbox.pending(st)[0][1]
            item["attempts"] = 3
            outbox.save(st, n, item)
            self.assertEqual(outbox.pending(st)[0][1]["attempts"], 3)
            outbox.remove(st, n)
            outbox.remove(st, n)  # twice is fine
            self.assertEqual(outbox.pending(st), [])

    def test_put_never_raises(self):
        with temp_data_dir():
            st = state.ProjectState("p1")
            st.dir.mkdir(parents=True, exist_ok=True)
            (st.dir / "outbox").write_text("a file, not a folder", encoding="utf-8")
            self.assertIsNone(outbox.put(st, "card", "s1"))

    def test_stats_count_and_oldest(self):
        with temp_data_dir():
            st = state.ProjectState("p1")
            outbox.put(st, "card", "s1")
            count, oldest = outbox.stats(st)
            self.assertEqual(count, 1)
            self.assertGreater(oldest, 0)

    def test_verdict_rules(self):
        now = 1_000_000.0
        item = {"kind": "nudge", "session_id": "s", "created": now - 1801, "next_try": 0}
        self.assertEqual(outbox.verdict(item, now), "drop:stale_nudge")
        item = {"kind": "finished", "session_id": "s", "created": now - 86401, "next_try": 0}
        self.assertEqual(outbox.verdict(item, now), "drop:expired")
        item = {"kind": "finished", "session_id": "s", "created": now, "next_try": now + 5}
        self.assertEqual(outbox.verdict(item, now), "wait")
        item["next_try"] = now
        self.assertEqual(outbox.verdict(item, now), "send")
        self.assertEqual(outbox.verdict({"kind": "zzz", "session_id": "s"}, now), "drop:bad")
        self.assertEqual(outbox.verdict({"kind": "card"}, now), "drop:bad")

    def test_backoff_sequence(self):
        self.assertEqual([outbox.backoff(n) for n in range(6)], [2, 5, 15, 60, 300, 300])

    def test_delayed_text(self):
        self.assertEqual(outbox.delayed_text("hi", 0, 600), "hi")
        out = outbox.delayed_text("hi", 0, 601)
        self.assertTrue(out.startswith("(delayed, from "))
        self.assertTrue(out.endswith(")\nhi"))
        long = outbox.delayed_text("x" * 5000, 0, 601)
        self.assertEqual(len(long.encode("utf-16-le")) // 2, 4096)

    def test_unreadable_item_skipped_then_expired(self):
        with temp_data_dir():
            st = state.ProjectState("p1")
            p = st.dir / "outbox" / "00000000000000000001-1-0.json"
            p.parent.mkdir(parents=True)
            p.write_text("{half", encoding="utf-8")
            self.assertEqual(outbox.pending(st), [(p.name, None)])
            count, oldest = outbox.stats(st)
            self.assertEqual(count, 1)
            self.assertAlmostEqual(oldest, p.stat().st_mtime, delta=1)


class OutboxFinalFixTests(unittest.TestCase):
    def test_names_sort_in_creation_order_across_counter_widths(self):
        with temp_data_dir():
            st = state.ProjectState("p1")
            with mock.patch.object(outbox, "_counter", itertools.count(9)),                     mock.patch.object(outbox.time, "time_ns", return_value=5):
                a = outbox.put(st, "finished", "s1", text="nine")
                b = outbox.put(st, "finished", "s1", text="ten")
            self.assertLess(a, b)
            self.assertEqual(len(a), len(b))
            self.assertEqual([n for n, _ in outbox.pending(st)], [a, b])

    def test_remove_retries_a_sharing_error_and_reports(self):
        with temp_data_dir():
            st = state.ProjectState("p1")
            name = outbox.put(st, "finished", "s1", text="x")
            real = os.remove
            fails = [PermissionError(13, "in use")]

            def flaky(path):
                if fails:
                    raise fails.pop()
                real(path)
            with mock.patch.object(outbox.os, "remove", flaky),                     mock.patch.object(outbox.time, "sleep"):
                self.assertTrue(outbox.remove(st, name))
            self.assertEqual(outbox.pending(st), [])
            self.assertTrue(outbox.remove(st, name))  # already gone counts as removed

    def test_remove_returns_false_when_it_keeps_failing(self):
        with temp_data_dir():
            st = state.ProjectState("p1")
            name = outbox.put(st, "finished", "s1", text="x")
            with mock.patch.object(outbox.os, "remove",
                                   side_effect=PermissionError(13, "in use")),                     mock.patch.object(outbox.time, "sleep"):
                self.assertFalse(outbox.remove(st, name))
            self.assertEqual(len(outbox.pending(st)), 1)


if __name__ == "__main__":
    unittest.main()
