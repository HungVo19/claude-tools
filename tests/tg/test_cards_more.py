import time
import unittest

from bridge import cards


def buttons(markup):
    return [b for row in markup["inline_keyboard"] for b in row]


class CardsHardeningTest(unittest.TestCase):
    def test_utf16_cap(self):
        big = "\U0001F600" * 5000
        for text in (
            cards.permission_card("0123456789ab", {"tool_name": "Bash", "tool_input": {"command": big}})[0],
            cards.finished_text("p", big)[0],
            cards.plan_card("0123456789ab", {"tool_input": {"plan": big}})[0],
        ):
            self.assertLessEqual(cards._u16(text), 4096)
            text.encode("utf-8")

    def test_redact_more(self):
        r = cards.redact
        for src, secret in [('{"token":"abc"}', "abc"), ("access_token=abc", "abc"),
                            ('client_secret: "x y"', "x y"), ("Bearer abc", "abc"),
                            ("GET /a?token=abc", "abc"), ("authorization: Basic xyz", "xyz"),
                            ("AWS_SECRET_KEY=qq1", "qq1"), ('password="a b"', "b")]:
            self.assertNotIn(secret, r(src), src)
        self.assertIn("return x", r("if token:\n    return x"))
        self.assertEqual(r("password_field = form.get(x)"), "password_field = form.get(x)")

    def test_edit_excerpt_redacted_before_cut(self):
        p = {"tool_name": "Write",
             "tool_input": {"file_path": "a", "content": "x" * 290 + " token=abcdefghij"}}
        self.assertNotIn("abcd", cards.permission_card("0123456789ab", p)[0])

    def test_suggestion_label_redacted(self):
        p = {"tool_name": "Bash", "tool_input": {}, "permission_suggestions": [
            {"type": "addRules", "rules": [{"toolName": "Bash", "ruleContent": "curl -H token=abc123"}]}]}
        self.assertNotIn("abc123", buttons(cards.permission_card("0123456789ab", p)[1])[1]["text"])

    def test_malformed_payloads(self):
        bad = [None, 5, "s", [], {}, {"tool_input": None}, {"tool_input": "x"},
               {"tool_input": {"questions": {"a": 1}}}, {"tool_input": {"questions": "q"}},
               {"tool_input": {"questions": [None, 3, "x"]}},
               {"tool_input": {"questions": [{"options": "abc"}]}},
               {"tool_input": {"questions": [{"question": "q", "options": [None, {"label": ""}, {}, "z"]}]}},
               {"tool_name": None, "permission_suggestions": 5},
               {"permission_suggestions": [None, "x", {"type": "addRules", "rules": "r"},
                                           {"type": "addRules", "rules": [None, 3]}, {}]},
               {"permission_suggestions": {"a": 1}}]
        for p in bad:
            for fn in (cards.permission_card, cards.question_card, cards.plan_card):
                text, m = fn("0123456789ab", p)
                self.assertTrue(text)
                for b in buttons(m):
                    self.assertTrue(b["text"].strip())
        text, m = cards.question_card("0123456789ab", {"tool_input": {"questions": "q"}})
        self.assertEqual(text, "❓ Claude has a question (open the terminal to see it)")
        self.assertEqual(buttons(m), [])
        self.assertIn("(no input)", cards.permission_card("0123456789ab", {"tool_name": "X"})[0])
        q = {"tool_input": {"questions": [{"question": "q", "options": [{"label": ""}]}]}}
        self.assertEqual(buttons(cards.question_card("0123456789ab", q)[1])[0]["text"], "Option 1")

    def test_redact_is_linear_on_adversarial_input(self):
        for unit in ("a-", "-", "token-", "A_", "password ", "Authorization: ", "sk-"):
            text = unit * (200000 // len(unit))
            for fn in (cards.redact,
                       lambda t: cards.permission_card(
                           "0123456789ab", {"tool_name": "Bash", "tool_input": {"command": t}})):
                t0 = time.perf_counter()
                fn(text)
                self.assertLess(time.perf_counter() - t0, 1.0, unit)


if __name__ == "__main__":
    unittest.main()
