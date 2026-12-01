import json
import os
import unittest

from bridge import cards

FIX = os.path.join(os.path.dirname(__file__), "fixtures")


def fixture(name):
    with open(os.path.join(FIX, name), encoding="utf-8") as f:
        return json.load(f)


def buttons(markup):
    return [b for row in markup["inline_keyboard"] for b in row]


class CardsTest(unittest.TestCase):
    def test_cards_are_plain_text_and_capped(self):
        p = {"tool_name": "Bash", "tool_input": {"command": "echo <b>*_[ " + "x" * 20000}}
        text, markup = cards.permission_card("0123456789ab", p)
        self.assertLessEqual(len(text), 4096)
        self.assertIn("<b>", text)
        self.assertNotIn("parse_mode", markup)
        self.assertIn("m", [cards.decode_cb(b["callback_data"])[1] for b in buttons(markup)])

    def test_long_tool_name_still_capped(self):
        p = {"tool_name": "T" * 6000, "tool_input": {"command": "x" * 6000}}
        self.assertLessEqual(len(cards.permission_card("0123456789ab", p)[0]), 4096)

    def test_truncate(self):
        self.assertEqual(cards.truncate("abc", 5), ("abc", False))
        t, cut = cards.truncate("a" * 10, 5)
        self.assertTrue(cut)
        self.assertEqual(t, "aaaaa…")

    def test_redact_masks_secrets(self):
        self.assertNotIn("hunter2", cards.redact("password=hunter2"))
        self.assertNotIn("abcdefghijklmnop1234", cards.redact("key sk-abcdefghijklmnop1234"))
        self.assertNotIn("Bearer", cards.redact("Authorization: Bearer abc.def"))
        self.assertNotIn("zzzzzzzzzzzzzzzzzzzzzz", cards.redact("ghp_" + "z" * 22))
        self.assertNotIn("1234567890", cards.redact("xoxb-1234567890-abc"))
        self.assertNotIn("A" * 30, cards.redact("bot123:" + "A" * 30))
        self.assertNotIn("val", cards.redact("x\nDB_URL=val\ny"))
        self.assertIn("password=***", cards.redact("password=hunter2"))

    def test_redact_leaves_normal_code(self):
        code = "def f(token_count):\n    return tokens + 1"
        self.assertEqual(cards.redact(code), code)

    def test_callback_data_fits_64_bytes(self):
        cid = "0123456789ab"
        for a in ["a", "d", "n", "m", "pa", "pm", "pr", "s9", "q9.9", "t9", "q10.10"]:
            d = cards.encode_cb(cid, a)
            self.assertLessEqual(len(d.encode()), 64)
            self.assertEqual(cards.decode_cb(d), (cid, a))
        self.assertIsNone(cards.decode_cb("garbage"))
        self.assertIsNone(cards.decode_cb(None))

    def test_permission_card_suggestion_buttons(self):
        text, markup = cards.permission_card("0123456789ab", fixture("permission_bash.json"))
        self.assertIn("npm test", text)
        self.assertIn("Run tests", text)
        always = [b for b in buttons(markup) if b["text"].startswith("Always allow")]
        self.assertEqual(len(always), 2)
        self.assertEqual(always[0]["text"], "Always allow Bash(npm test:*) in this project (local)")
        self.assertEqual(always[1]["text"], "Always allow: switch to acceptEdits mode for this session")
        acts = [cards.decode_cb(b["callback_data"])[1] for b in buttons(markup)]
        self.assertEqual(acts, ["a", "s0", "s1", "d", "n"])

    def test_suggestion_labels(self):
        p = {"tool_name": "X", "tool_input": {}, "permission_suggestions": [
            {"type": "addRules", "rules": [{"toolName": "A"}, {"toolName": "B", "ruleContent": "c"}],
             "destination": "userSettings"},
            {"type": "weird", "destination": "projectSettings"},
            {"type": "addRules", "rules": [{"toolName": "L", "ruleContent": "y" * 100}],
             "destination": "session"}]}
        _, m = cards.permission_card("0123456789ab", p)
        t = [b["text"] for b in buttons(m)]
        self.assertEqual(t[1], "Always allow A, B(c) everywhere")
        self.assertEqual(t[2], "Always allow (weird) in this project")
        self.assertEqual(len(t[3]), 61)
        self.assertTrue(t[3].endswith("…"))

    def test_permission_edit_summary_and_redaction(self):
        p = {"tool_name": "Write", "tool_input": {"file_path": "a.py", "content": "token=abc123\nx"}}
        text, _ = cards.permission_card("0123456789ab", p)
        self.assertIn("a.py", text)
        self.assertNotIn("abc123", text)

    def test_question_card(self):
        text, m = cards.question_card("0123456789ab", fixture("permission_question.json"))
        self.assertTrue(text.startswith("❓ DB: Which database?"))
        self.assertIn("Postgres", text)
        acts = [cards.decode_cb(b["callback_data"])[1] for b in buttons(m)]
        self.assertEqual(acts, ["q0.0", "q0.1", "t0"])
        self.assertEqual(buttons(m)[-1]["text"], "✏️ Type an answer")

    def test_plan_card_has_three_buttons(self):
        text, m = cards.plan_card("0123456789ab", fixture("permission_plan.json"))
        self.assertTrue(text.startswith("📋 Plan ready for approval"))
        b = buttons(m)
        self.assertEqual([cards.decode_cb(x["callback_data"])[1] for x in b], ["pa", "pm", "pr"])
        self.assertEqual(len(m["inline_keyboard"]), 3)

    def test_finished_text(self):
        t, m = cards.finished_text("proj", "done token=abc")
        self.assertTrue(t.startswith("💬 Claude replied — proj\n\n"))
        self.assertNotIn("abc", t)
        self.assertIsNone(m)
        t, m = cards.finished_text("p", "x" * 9000)
        self.assertLessEqual(len(t), 4096)
        self.assertIsNone(m)
        t, m = cards.finished_text("p", "x" * 9000, card_id="0123456789ab")
        self.assertEqual(cards.decode_cb(buttons(m)[0]["callback_data"])[1], "m")

    def test_lone_surrogates(self):
        s = "a\ud800b"
        t, _ = cards.finished_text("l\udc00", s)
        t.encode("utf-8")
        cards.redact(s).encode("utf-8")
        cards.truncate(s, 100)[0].encode("utf-8")
        text, _ = cards.permission_card("0123456789ab", {"tool_name": "Bash\ud800", "tool_input": {"command": s}})
        text.encode("utf-8")


if __name__ == "__main__":
    unittest.main()
