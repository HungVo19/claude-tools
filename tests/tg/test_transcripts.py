import json
import os
import shutil
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from bridge import accounts, paths, transcripts

ROOT = "D:/x/proj"
SID = "11111111-2222-3333-4444-555555555555"
PAD = [{"type": "attachment", "pad": "x" * 1000}] * 100  # pushes earlier lines out of the 64 KB tail


def user(cwd, content="hello", sidechain=False, meta=False):
    r = {"type": "user", "cwd": cwd, "sessionId": SID, "timestamp": "2026-11-30T00:00:00Z",
         "isSidechain": sidechain, "message": {"role": "user", "content": content}}
    if meta:
        r["isMeta"] = True
    return r


def write(cfg, sid, records, mtime, folder="D--x-proj"):
    d = Path(cfg) / "projects" / folder
    d.mkdir(parents=True, exist_ok=True)
    p = d / (sid + ".jsonl")
    with open(p, "w", encoding="utf-8", newline="\n") as f:
        for r in records:
            f.write(r if isinstance(r, str) else json.dumps(r))
            f.write("\n")
    os.utime(p, (mtime, mtime))
    return p


class Fixture(unittest.TestCase):
    """Two fake config dirs; project_root maps cwds by a table, counting calls."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="ct-tr-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.a, self.b = self.tmp / "acctA", self.tmp / "acctB"
        self.a.mkdir()
        self.b.mkdir()
        self.enterContext(mock.patch.object(accounts, "account_dirs", return_value=[self.a, self.b]))
        self.enterContext(mock.patch.object(
            accounts, "account_label", side_effect=lambda d: Path(d).name + "@x"))
        self.roots = {"D:\\x\\proj": ROOT, "D:\\x\\proj\\sub": ROOT, "E:\\wt\\proj-b": ROOT}
        self.root_calls = []

        def fake_root(cwd):
            self.root_calls.append(cwd)
            return self.roots.get(cwd, cwd.replace("\\", "/"))
        self.enterContext(mock.patch.object(paths, "project_root", side_effect=fake_root))
        self.enterContext(mock.patch.object(paths, "project_root_checked",
                                            side_effect=lambda cwd: (fake_root(cwd), True)))
        self.now = time.time()
        transcripts.clear_cache()
        self.addCleanup(transcripts.clear_cache)


class ListTests(Fixture):
    def test_list_conversations_newest_first_across_accounts(self):
        write(self.a, "s-old", [user("D:\\x\\proj")], self.now - 300)
        write(self.b, "s-new", [user("D:\\x\\proj\\sub")], self.now - 10)
        write(self.a, "s-mid", [user("E:\\wt\\proj-b")], self.now - 100, folder="E--wt-proj-b")
        write(self.b, "s-other", [user("D:\\elsewhere")], self.now, folder="D--elsewhere")
        got = transcripts.list_conversations(ROOT)
        self.assertEqual([c.session_id for c in got], ["s-new", "s-mid", "s-old"])
        c = got[0]
        self.assertEqual((c.config_dir, c.account, c.cwd), (str(self.b), "acctB@x", "D:\\x\\proj\\sub"))
        self.assertAlmostEqual(c.mtime, self.now - 10, delta=2)
        self.assertIsInstance(c, transcripts.Conversation)

    def test_offset_and_limit(self):
        for i in range(7):
            write(self.a, "s%d" % i, [user("D:\\x\\proj")], self.now - i * 10)
        self.assertEqual([c.session_id for c in transcripts.list_conversations(ROOT, limit=3)],
                         ["s0", "s1", "s2"])
        self.assertEqual([c.session_id for c in transcripts.list_conversations(ROOT, 5, 5)],
                         ["s5", "s6"])
        self.assertEqual(transcripts.list_conversations(ROOT, 5, 10), [])

    def test_root_comparison_ignores_case_and_slashes(self):
        write(self.a, "s1", [user("D:\\x\\proj")], self.now)
        self.assertEqual(len(transcripts.list_conversations("d:\\X\\Proj")), 1)

    def test_title_fallback_order(self):
        cwd = "D:\\x\\proj"
        write(self.a, "t-custom", [user(cwd, "first prompt"), {"type": "custom-title", "customTitle": "Mine"},
                                   {"type": "ai-title", "aiTitle": "AI"}], self.now - 1)
        write(self.a, "t-ai", [{"type": "last-prompt", "lastPrompt": "last"}, user(cwd, "first prompt"),
                               {"type": "ai-title", "aiTitle": "AI title"}], self.now - 2)
        write(self.a, "t-first", [{"type": "last-prompt", "lastPrompt": "last"},
                                  user(cwd, "<command-name>/x</command-name>", meta=True),
                                  user(cwd, [{"type": "text", "text": "list content"}]),
                                  user(cwd, "first\n  prompt")], self.now - 3)
        write(self.a, "t-last", [{"type": "last-prompt", "lastPrompt": "the last one"},
                                 user(cwd, [{"type": "tool_result"}])], self.now - 4)
        write(self.a, "t-none", [user(cwd, [])], self.now - 5)
        write(self.a, "t-long", [user(cwd, "😀" * 40 + "x" * 40)], self.now - 6)
        write(self.a, "t-secret", [user(cwd, "set api_key=abcdef123456 now")], self.now - 7)
        got = {c.session_id: c.title for c in transcripts.list_conversations(ROOT, limit=20)}
        self.assertEqual(got["t-custom"], "Mine")
        self.assertEqual(got["t-ai"], "AI title")
        self.assertEqual(got["t-first"], "first prompt")
        self.assertEqual(got["t-last"], "the last one")
        self.assertEqual(got["t-none"], "")
        self.assertEqual(got["t-long"], "😀" * 30)  # 60 UTF-16 units, no split pair
        self.assertNotIn("abcdef123456", got["t-secret"])
        self.assertIn("***", got["t-secret"])

    def test_corrupt_transcript_skipped(self):
        cwd = "D:\\x\\proj"
        write(self.a, "c-partly", ["{not json", "[1,2]", '"str"',
                                   {"type": "user", "cwd": 5}, user(cwd, "ok")], self.now - 1)
        write(self.a, "c-all", ["garbage", "\x00\x01"], self.now - 2)
        p = self.a / "projects" / "D--x-proj" / "c-bin.jsonl"
        p.write_bytes(b"\xff\xfe\x00bad\n" + json.dumps(user(cwd, "bin ok")).encode() + b"\n")
        (self.a / "projects" / "D--x-proj" / "c-dir.jsonl").mkdir()  # unreadable as a file
        (self.b / "projects").mkdir()
        (self.b / "projects" / "stray.jsonl").write_text("x", encoding="utf-8")
        got = transcripts.list_conversations(ROOT, limit=20)
        self.assertEqual(sorted(c.session_id for c in got), ["c-bin", "c-partly"])

    def test_open_failure_skipped(self):
        write(self.a, "s1", [user("D:\\x\\proj")], self.now)
        with mock.patch("builtins.open", side_effect=PermissionError("locked")):
            self.assertEqual(transcripts.list_conversations(ROOT), [])

    def test_missing_projects_dir(self):
        self.assertEqual(transcripts.list_conversations(ROOT), [])

    def test_sidechain_skipped(self):
        write(self.a, "side", [{"type": "ai-title", "aiTitle": "t"},
                               user("D:\\x\\proj", sidechain=True)], self.now)
        write(self.a, "main", [user("D:\\x\\proj")], self.now - 5)
        self.assertEqual([c.session_id for c in transcripts.list_conversations(ROOT)], ["main"])

    def test_invalid_session_id_filename_skipped(self):
        for sid in ("bad name", "x.y", "a" * 101, "-flag"):
            write(self.a, sid, [user("D:\\x\\proj")], self.now)
        write(self.a, "good_ID-1", [user("D:\\x\\proj")], self.now - 1)
        self.assertEqual([c.session_id for c in transcripts.list_conversations(ROOT, limit=20)],
                         ["good_ID-1"])

    def test_line_cap_reads_partially(self):
        filler = [{"type": "attachment", "n": i} for i in range(300)]
        write(self.a, "big", [user("D:\\x\\proj", "early prompt")] + filler
              + [{"type": "ai-title", "aiTitle": "late title"}] + PAD, self.now)
        [c] = transcripts.list_conversations(ROOT)
        self.assertEqual(c.title, "early prompt")  # beyond the head's line cap, before the tail

    def test_byte_cap_reads_partially(self):
        huge = json.dumps({"type": "attachment", "blob": "x" * (3 * 1024 * 1024)})
        write(self.a, "huge", [user("D:\\x\\proj", "early prompt"), huge,
                               {"type": "ai-title", "aiTitle": "late title"}] + PAD, self.now)
        [c] = transcripts.list_conversations(ROOT)
        self.assertEqual(c.title, "early prompt")

    def test_stops_reading_once_cwd_and_title_found(self):
        lines = [user("D:\\x\\proj"), {"type": "ai-title", "aiTitle": "AI"}] \
            + [{"type": "attachment"}] * 50
        write(self.a, "s1", lines, self.now)
        real = transcripts._parse_line
        calls = []
        with mock.patch.object(transcripts, "_parse_line",
                               side_effect=lambda b: calls.append(1) or real(b)), \
                mock.patch.object(transcripts, "_tail", return_value={}):
            [c] = transcripts.list_conversations(ROOT)
        self.assertEqual(c.title, "AI")
        self.assertEqual(len(calls), 2)

    def test_project_root_cached_per_cwd(self):
        for i in range(4):
            write(self.a, "w%d" % i, [user("E:\\wt\\proj-b")], self.now - i)
        write(self.b, "o1", [user("D:\\elsewhere")], self.now)
        write(self.b, "o2", [user("D:\\elsewhere")], self.now)
        self.assertEqual(len(transcripts.list_conversations(ROOT, limit=20)), 4)
        self.assertEqual(sorted(self.root_calls), ["D:\\elsewhere", "E:\\wt\\proj-b"])

    def test_no_cwd_skipped(self):
        write(self.a, "nocwd", [{"type": "ai-title", "aiTitle": "t"}], self.now)
        self.assertEqual(transcripts.list_conversations(ROOT), [])

    def test_not_partial_normally(self):
        write(self.a, "s1", [user("D:\\x\\proj")], self.now)
        got = transcripts.list_conversations(ROOT)
        self.assertIsInstance(got, list)
        self.assertFalse(got.partial)

    def test_duplicate_session_id_keeps_newest(self):
        write(self.a, "dup", [user("D:\\x\\proj"), {"type": "ai-title", "aiTitle": "old copy"}],
              self.now - 100)
        write(self.b, "dup", [user("D:\\x\\proj"), {"type": "ai-title", "aiTitle": "new copy"}],
              self.now - 10)
        write(self.a, "solo", [user("D:\\x\\proj")], self.now - 50)
        got = transcripts.list_conversations(ROOT, limit=20)
        self.assertEqual([(c.session_id, c.config_dir, c.title) for c in got],
                         [("dup", str(self.b), "new copy"), ("solo", str(self.a), "hello")])


class TailTitleTests(Fixture):
    def test_last_titles_in_tail_win(self):
        cwd = "D:\\x\\proj"
        write(self.a, "t1", [user(cwd), {"type": "ai-title", "aiTitle": "first ai"},
                             {"type": "ai-title", "aiTitle": "second ai"},
                             {"type": "custom-title", "customTitle": "renamed"},
                             {"type": "custom-title", "customTitle": "renamed again"}], self.now)
        write(self.a, "t2", [user(cwd), {"type": "ai-title", "aiTitle": "first ai"},
                             {"type": "ai-title", "aiTitle": "latest ai"}], self.now - 1)
        write(self.a, "t3", [{"type": "last-prompt", "lastPrompt": "p1"},
                             user(cwd, [{"type": "tool_result"}]),
                             {"type": "last-prompt", "lastPrompt": "p2"}], self.now - 2)
        got = {c.session_id: c.title for c in transcripts.list_conversations(ROOT, limit=20)}
        self.assertEqual(got, {"t1": "renamed again", "t2": "latest ai", "t3": "p2"})

    def test_tail_read_is_bounded(self):
        cwd = "D:\\x\\proj"
        middle = [user(cwd, "early prompt")] + [{"type": "attachment", "n": i} for i in range(300)] \
            + [{"type": "ai-title", "aiTitle": "middle title"}] \
            + [{"type": "attachment", "pad": "x" * 1000}] * 100
        write(self.a, "mid", middle, self.now)
        write(self.a, "end", middle + [{"type": "ai-title", "aiTitle": "end title"}], self.now - 1)
        got = {c.session_id: c.title for c in transcripts.list_conversations(ROOT, limit=20)}
        self.assertEqual(got, {"mid": "early prompt", "end": "end title"})

    def test_head_title_is_the_fallback(self):
        cwd = "D:\\x\\proj"
        lines = [user(cwd), {"type": "custom-title", "customTitle": "head name"}] \
            + [{"type": "attachment", "pad": "x" * 1000}] * 100 \
            + [{"type": "ai-title", "aiTitle": "tail ai"}]
        write(self.a, "s", lines, self.now)
        [c] = transcripts.list_conversations(ROOT)
        self.assertEqual(c.title, "head name")  # a custom title beats a later AI title


class BoundedScanTests(Fixture):
    def count(self, name):
        real, calls = getattr(transcripts, name), []
        self.enterContext(mock.patch.object(
            transcripts, name, side_effect=lambda *a: calls.append(a[0]) or real(*a)))
        return calls

    def test_non_matching_folders_cost_one_head_read_each(self):
        for f in range(5):
            cwd = "D:\\other%d" % f
            for i in range(4):
                write(self.a, "o%d-%d" % (f, i), [user(cwd)] + [{"type": "attachment"}] * 50,
                      self.now - f * 10 - i, folder="D--other%d" % f)
        for i in range(3):
            write(self.b, "m%d" % i, [user("D:\\x\\proj")], self.now - 100 - i)
        heads, tails = self.count("_head"), self.count("_tail")
        got = transcripts.list_conversations(ROOT, limit=20)
        self.assertEqual([c.session_id for c in got], ["m0", "m1", "m2"])
        self.assertEqual(len(heads), 5 + 3)
        self.assertEqual(len(tails), 3)  # only this project's files are read at the end
        self.assertEqual(len(self.root_calls), 6)

    def test_non_matching_file_stops_at_its_cwd(self):
        write(self.a, "o", [user("D:\\other")] + [{"type": "attachment"}] * 50, self.now,
              folder="D--other")
        parsed = self.count("_parse_line")
        self.assertEqual(transcripts.list_conversations(ROOT), [])
        self.assertEqual(len(parsed), 1)

    def test_time_budget(self):
        for i in range(10):
            write(self.a, "s%d" % i, [user("D:\\x\\proj")], self.now - i)
        clock = [100.0]
        real = transcripts._head

        def slow_head(*a):
            clock[0] += 1.0
            return real(*a)
        with mock.patch.object(transcripts, "_head", side_effect=slow_head):
            got = transcripts.list_conversations(ROOT, limit=20, clock=lambda: clock[0])
        self.assertTrue(got.partial)
        self.assertEqual([c.session_id for c in got], ["s0", "s1", "s2", "s3"])
        self.assertLessEqual(clock[0] - 100.0, transcripts.BUDGET + 1)

    def test_budget_partial_kept_through_offset(self):
        for i in range(10):
            write(self.a, "s%d" % i, [user("D:\\x\\proj")], self.now - i)
        ticks = iter(range(0, 1000, 2))
        got = transcripts.list_conversations(ROOT, limit=5, offset=0, clock=lambda: next(ticks))
        self.assertTrue(got.partial)
        self.assertEqual(len(got), 1)

    def test_cache_hit_on_second_call_and_expiry(self):
        for i in range(3):
            write(self.a, "s%d" % i, [user("D:\\x\\proj")], self.now - i)
        write(self.a, "o", [user("D:\\other")], self.now, folder="D--other")
        heads = self.count("_head")
        clock = [500.0]
        first = transcripts.list_conversations(ROOT, clock=lambda: clock[0])
        self.assertEqual(len(heads), 4)
        clock[0] += 60
        second = transcripts.list_conversations(ROOT, clock=lambda: clock[0])
        self.assertEqual(second, first)
        self.assertEqual(len(heads), 4)  # nothing read again
        self.assertEqual(len(self.root_calls), 2)
        p = write(self.a, "s1", [user("D:\\x\\proj"), {"type": "ai-title", "aiTitle": "now titled"}],
                  self.now - 1)
        third = transcripts.list_conversations(ROOT, clock=lambda: clock[0])
        self.assertEqual(len(heads), 5)  # only the changed file
        self.assertEqual(third[1].title, "now titled")
        clock[0] += transcripts.TTL + 1
        transcripts.list_conversations(ROOT, clock=lambda: clock[0])
        self.assertEqual(len(heads), 9)
        self.assertEqual(len(self.root_calls), 4)
        self.assertTrue(p.exists())


class FindConversationTests(Fixture):
    def test_finds_account_and_cwd(self):
        write(self.b, SID, [user("D:\\x\\proj\\sub")], self.now, folder="D--x-proj-sub")
        self.assertEqual(transcripts.find_conversation(SID), (str(self.b), "D:\\x\\proj\\sub"))

    def test_missing_or_bad_id(self):
        write(self.a, SID, [user("D:\\x\\proj")], self.now)
        self.assertIsNone(transcripts.find_conversation(SID.replace("1", "9")))
        self.assertIsNone(transcripts.find_conversation("../" + SID))
        self.assertIsNone(transcripts.find_conversation(None))

    def test_transcript_without_cwd(self):
        write(self.a, SID, [{"type": "summary"}, "not json"], self.now)
        self.assertIsNone(transcripts.find_conversation(SID))


class AgeTests(unittest.TestCase):
    def test_age(self):
        now = 1_000_000
        cases = [(now, "just now"), (now - 59, "just now"), (now + 30, "just now"),
                 (now - 300, "5 min ago"), (now - 3599, "59 min ago"), (now - 3 * 3600 - 5, "3 h ago"),
                 (now - 2 * 86400 - 10, "2 d ago")]
        for t, want in cases:
            self.assertEqual(transcripts.age(t, now), want, t)


if __name__ == "__main__":
    unittest.main()
