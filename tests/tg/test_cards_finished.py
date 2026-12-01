"""The "Finished" message: Markdown flattened for the phone, the head and the
tail of a long reply, and buttons for a numbered choice at the end."""
import unittest

from bridge import cards

REF = "0123456789ab"


def buttons(markup):
    return [b for row in markup["inline_keyboard"] for b in row]


def actions(markup):
    return [cards.decode_cb(b["callback_data"])[1] for b in buttons(markup)]


class FlattenTests(unittest.TestCase):
    def test_plain_text_unchanged(self):
        self.assertEqual(cards.flatten("All 42 tests pass.\nDone."), "All 42 tests pass.\nDone.")

    def test_headings_bold_and_inline_code(self):
        self.assertEqual(cards.flatten("## Summary\n**Done**: run `npm test`"),
                         "Summary\nDone: run npm test")

    def test_links(self):
        self.assertEqual(cards.flatten("See [cards.py:12](bridge/cards.py#L12)."), "See cards.py:12.")
        self.assertEqual(cards.flatten("[PR #3](https://github.com/o/r/pull/3)"),
                         "PR #3 (https://github.com/o/r/pull/3)")
        self.assertEqual(cards.flatten("[https://x.io](https://x.io)"), "https://x.io")

    def test_table_becomes_lines(self):
        md = "| Name | Size |\n|---|:--:|\n| a.py | 3 |\n| b \\| c | 4 |"
        self.assertEqual(cards.flatten(md), "Name — Size\n• a.py — 3\n• b | c — 4")

    def test_code_fence_kept_verbatim_and_indented(self):
        self.assertEqual(cards.flatten("Run:\n```sh\n**a** `b` | c |\n```\nok"),
                         "Run:\n  **a** `b` | c |\nok")

    def test_bullets(self):
        self.assertEqual(cards.flatten("- one\n  * two\n+ three"), "• one\n  • two\n• three")

    def test_numbered_lines_untouched(self):
        self.assertEqual(cards.flatten("1. **First**\n2) Second"), "1. First\n2) Second")

    def test_redaction_marks_survive(self):
        self.assertEqual(cards.flatten("token=*** and **b**"), "token=*** and b")
        self.assertEqual(cards.flatten(cards.redact("PASSWORD=hunter2")), "PASSWORD=***")

    def test_blank_runs_collapse(self):
        self.assertEqual(cards.flatten("a\n\n\n\nb\n"), "a\n\nb")


class FindOptionsTests(unittest.TestCase):
    def test_question_then_list(self):
        text = "Which approach?\n\n1. Cache in memory\n2. Cache on disk"
        self.assertEqual(cards.find_options(text),
                         [("1", "Cache in memory"), ("2", "Cache on disk")])

    def test_list_then_question_with_details(self):
        text = ("Two ways to do it:\n\n1. Fast — keeps it simple\n   more detail here\n\n"
                "2) Thorough\n\nWhich do you prefer?")
        self.assertEqual(cards.find_options(text),
                         [("1", "Fast — keeps it simple"), ("2", "Thorough")])

    def test_summary_list_is_not_a_choice(self):
        self.assertEqual(cards.find_options(
            "Changes:\n\n1. Fixed the redirect\n2. Added a test\n\nAnything else?"), [])
        self.assertEqual(cards.find_options("Done:\n1. Fixed\n2. Added"), [])

    def test_list_must_be_near_the_end(self):
        text = "Which one?\n1. A\n2. B\n\nPara one.\nPara two.\nPara three?"
        self.assertEqual(cards.find_options(text), [])

    def test_last_list_wins(self):
        text = "Which?\n1. Old\n2. Older\nThen:\nWhich now?\n1. New\n2. Newer"
        self.assertEqual(cards.find_options(text), [("1", "New"), ("2", "Newer")])

    def test_numbering_must_run_from_one(self):
        self.assertEqual(cards.find_options("Which?\n2. A\n3. B"), [])
        self.assertEqual(cards.find_options("Which?\n1. A\n3. B"), [])

    def test_size_limits(self):
        self.assertEqual(cards.find_options("Which?\n1. Only"), [])
        nine = "Which?\n" + "\n".join("%d. o%d" % (i, i) for i in range(1, 10))
        self.assertEqual(cards.find_options(nine), [])
        eight = "Which?\n" + "\n".join("%d. o%d" % (i, i) for i in range(1, 9))
        self.assertEqual(len(cards.find_options(eight)), 8)

    def test_indented_list_is_ignored(self):  # code or a nested list
        self.assertEqual(cards.find_options("Which?\n  1. A\n  2. B"), [])

    def test_long_label_capped(self):
        opts = cards.find_options("Which?\n1. " + "x" * 500 + "\n2. B")
        self.assertEqual(len(opts[0][1]), cards.OPTION_MAX)


class FinishedPartsTests(unittest.TestCase):
    def test_short_reply_is_flattened(self):
        text, markup, rest, opts = cards.finished_parts("p", "## Done\n**All** tests pass", REF)
        self.assertEqual(text, "💬 Claude replied — p\n\nDone\nAll tests pass")
        self.assertIsNone(markup)
        self.assertEqual((rest, opts), ("", []))

    def _split(self, text):
        body = text.split("\n\n", 1)[1]
        head, after = body.split(cards.MARK_OPEN, 1)
        tail = after.split(cards.MARK_CLOSE, 1)[1]
        return head, tail

    def test_long_reply_keeps_head_and_tail(self):
        body = "START " + "a" * 3000 + "\n" + "MIDDLE " * 500 + "\n" + "b" * 1000 + " token=hunter2 END"
        text, markup, rest, _ = cards.finished_parts("p", body, REF)
        self.assertLessEqual(cards._u16(text), cards.MAX_TEXT)
        head, tail = self._split(text)
        self.assertEqual(head + rest + tail, cards.flatten(cards.redact(body)))
        self.assertTrue(head.startswith("START"))
        self.assertTrue(tail.endswith("END"))
        self.assertNotIn("hunter2", text + rest)
        self.assertIn("Show more", text)
        self.assertEqual(actions(markup), ["m"])

    def test_cuts_fall_on_line_ends(self):
        body = "\n".join("line %04d " % i + "x" * 70 for i in range(100))
        text, _, rest, _ = cards.finished_parts("p", body, REF)
        head, tail = self._split(text)
        self.assertTrue(head.endswith("x"))
        self.assertTrue(rest.startswith("\n") and rest.endswith("\n"))
        self.assertTrue(tail.startswith("line "))
        self.assertTrue(tail.endswith("line 0099 " + "x" * 70))

    def test_long_reply_without_ref_has_no_button(self):
        text, markup, rest, _ = cards.finished_parts("p", "x" * 9000)
        self.assertIsNone(markup)
        self.assertTrue(rest)
        self.assertNotIn("Show more", text)

    def test_emoji_stay_within_the_cap(self):
        text, _, _, _ = cards.finished_parts("p", "\U0001F600" * 5000, REF)
        self.assertLessEqual(cards._u16(text), cards.MAX_TEXT)
        text.encode("utf-8")

    def test_option_buttons(self):
        reply = "Which approach?\n\n1. **Cache** in memory\n2. Cache on disk"
        text, markup, _, opts = cards.finished_parts("p", reply, REF)
        self.assertEqual(opts, [("1", "Cache in memory"), ("2", "Cache on disk")])
        self.assertEqual(actions(markup), ["o1", "o2"])
        self.assertEqual(buttons(markup)[0]["text"], "1. Cache in memory")

    def test_option_buttons_found_in_the_tail_of_a_long_reply(self):
        reply = "x" * 8000 + "\n\nWhich approach?\n1. A\n2. B"
        _, markup, _, opts = cards.finished_parts("p", reply, REF)
        self.assertEqual(actions(markup), ["o1", "o2", "m"])
        self.assertEqual(len(opts), 2)

    def test_no_buttons_without_ref(self):
        _, markup, _, opts = cards.finished_parts("p", "Which?\n1. A\n2. B")
        self.assertIsNone(markup)
        self.assertEqual(len(opts), 2)

    def test_options_redacted(self):
        _, markup, _, opts = cards.finished_parts("p", "Which?\n1. use token=abc123\n2. B", REF)
        self.assertNotIn("abc123", repr(opts) + repr(markup))


if __name__ == "__main__":
    unittest.main()
