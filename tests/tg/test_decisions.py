import json
import os
import unittest

from bridge import decisions

FIX = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")


def fixture(name):
    with open(os.path.join(FIX, name), encoding="utf-8") as f:
        return json.load(f)


def card_for(payload, kind):
    return {"kind": kind, "tool_name": payload.get("tool_name"),
            "tool_input": payload.get("tool_input"),
            "suggestions": payload.get("permission_suggestions") or []}


def dec(out):
    hso = out["hookSpecificOutput"]
    assert hso["hookEventName"] == "PermissionRequest"
    return hso["decision"]


class DecisionTests(unittest.TestCase):
    def setUp(self):
        self.bash = fixture("permission_bash.json")
        self.question = fixture("permission_question.json")
        self.plan = fixture("permission_plan.json")
        self.pc = card_for(self.bash, "permission")
        self.qc = card_for(self.question, "question")
        self.lc = card_for(self.plan, "plan")

    def test_decision_shapes(self):
        f = decisions.decision_for
        self.assertEqual(f(self.pc, {"action": "a", "text": None}, self.bash), {
            "hookSpecificOutput": {"hookEventName": "PermissionRequest",
                                   "decision": {"behavior": "allow"}}})
        self.assertEqual(dec(f(self.pc, {"action": "s0", "text": None}, self.bash)), {
            "behavior": "allow",
            "updatedPermissions": [self.bash["permission_suggestions"][0]]})
        self.assertEqual(dec(f(self.pc, {"action": "s1", "text": None}, self.bash)), {
            "behavior": "allow",
            "updatedPermissions": [self.bash["permission_suggestions"][1]]})
        self.assertEqual(dec(f(self.pc, {"action": "d", "text": None}, self.bash)), {
            "behavior": "deny", "message": "Denied from Telegram."})
        self.assertEqual(dec(f(self.pc, {"action": "n", "text": "use yarn"}, self.bash)), {
            "behavior": "deny", "message": "Denied from Telegram: use yarn"})
        self.assertEqual(dec(f(self.qc, {"action": "answers", "answers": {"0": "SQLite"}},
                               self.question)), {
            "behavior": "allow",
            "updatedInput": dict(self.question["tool_input"],
                                 answers={"Which database?": "SQLite"})})
        self.assertEqual(dec(f(self.lc, {"action": "pa", "text": None}, self.plan)), {
            "behavior": "allow", "updatedInput": self.plan["tool_input"],
            "updatedPermissions": [{"type": "setMode", "mode": "auto", "destination": "session"}]})
        self.assertEqual(dec(f(self.lc, {"action": "pm", "text": None}, self.plan)), {
            "behavior": "allow", "updatedInput": self.plan["tool_input"],
            "updatedPermissions": [{"type": "setMode", "mode": "default",
                                    "destination": "session"}]})
        self.assertEqual(dec(f(self.lc, {"action": "pr", "text": "too broad"}, self.plan)), {
            "behavior": "deny", "message": "Plan rejected from Telegram: too broad"})
        self.assertEqual(dec(f(self.lc, {"action": "pr", "text": None}, self.plan)), {
            "behavior": "deny", "message": "Plan rejected from Telegram: no reason given"})

    def test_suggestion_out_of_range_is_none(self):
        for action in ("s2", "s9", "s-1", "s", "sx", "s01x"):
            self.assertIsNone(decisions.decision_for(self.pc, {"action": action}, self.bash), action)

    def test_suggestion_regex_is_anchored(self):
        for action in ("s0\n", "s01", "s0 ", "\ns0"):
            self.assertIsNone(decisions.decision_for(self.pc, {"action": action}, self.bash),
                              repr(action))
            self.assertNotEqual(decisions.outcome_for({"action": action}), "allowed", repr(action))

    def test_question_without_string_text_is_not_answerable(self):
        ti = {"questions": [{"question": 5, "options": [{"label": "A"}]},
                            {"question": "Real?", "options": [{"label": "B"}]}]}
        card = {"kind": "question", "tool_input": ti}
        out = decisions.decision_for(card, {"action": "answers", "answers": {"1": "B"}}, {})
        self.assertEqual(dec(out)["updatedInput"]["answers"], {"Real?": "B"})
        self.assertIsNone(decisions.decision_for(
            card, {"action": "answers", "answers": {"0": "A", "1": "B"}}, {}))
        from bridge import cards
        self.assertEqual([qi for qi, _ in cards.valid_questions(ti)], [1])
        _, markup = cards.question_card("0123456789ab", {"tool_input": ti})
        datas = [r[0]["callback_data"] for r in markup["inline_keyboard"]]
        self.assertFalse(any(d.endswith(":q0.0") or d.endswith(":t0") for d in datas), datas)
        self.assertIn("0123456789ab:q1.0", datas)
        self.assertEqual(cards.valid_questions({"questions": [{"question": 1}, "x"]}), [])
        self.assertEqual(cards.valid_questions(None), [])

    def test_suggestion_without_suggestions_is_none(self):
        card = dict(self.pc, suggestions=[])
        self.assertIsNone(decisions.decision_for(card, {"action": "s0"}, self.bash))

    def test_action_kind_mismatch_is_none(self):
        f = decisions.decision_for
        self.assertIsNone(f(self.pc, {"action": "pa"}, self.bash))
        self.assertIsNone(f(self.pc, {"action": "answers", "answers": {"0": "x"}}, self.bash))
        self.assertIsNone(f(self.qc, {"action": "a"}, self.question))
        self.assertIsNone(f(self.lc, {"action": "a"}, self.plan))
        self.assertIsNone(f(self.lc, {"action": "s0"}, self.plan))

    def test_unknown_or_malformed_is_none(self):
        f = decisions.decision_for
        for answer in (None, "a", [], {}, {"action": None}, {"action": "zz"}, {"action": "m"},
                       {"action": "q0.0"}, {"action": "t0"}):
            self.assertIsNone(f(self.pc, answer, self.bash), answer)
        self.assertIsNone(f({"kind": "other"}, {"action": "a"}, self.bash))
        self.assertIsNone(f(None, {"action": "a"}, self.bash))

    def test_incomplete_or_bad_answers_are_none(self):
        f = decisions.decision_for
        for answers in (None, {}, {"1": "x"}, {"0": 5}, {"0": "x", "7": "y"}, "x"):
            self.assertIsNone(f(self.qc, {"action": "answers", "answers": answers},
                                self.question), answers)

    def test_two_questions_keyed_by_question_text(self):
        ti = {"questions": [
            {"question": "Q one?", "options": [{"label": "A"}]},
            {"question": "Q two?", "options": [{"label": "B"}]}]}
        card = {"kind": "question", "tool_input": ti, "suggestions": []}
        out = decisions.decision_for(card, {"action": "answers",
                                            "answers": {"0": "A", "1": "typed"}}, {})
        self.assertEqual(dec(out)["updatedInput"]["answers"], {"Q one?": "A", "Q two?": "typed"})
        self.assertIsNone(decisions.decision_for(card, {"action": "answers",
                                                        "answers": {"0": "A"}}, {}))

    def test_deny_with_empty_note_still_denies(self):
        d = dec(decisions.decision_for(self.pc, {"action": "n", "text": None}, self.bash))
        self.assertEqual(d["behavior"], "deny")

    def test_outcome_words(self):
        self.assertEqual(decisions.outcome_for({"action": "a"}), "allowed")
        self.assertEqual(decisions.outcome_for({"action": "s0"}), "allowed")
        self.assertEqual(decisions.outcome_for({"action": "d"}), "denied")
        self.assertEqual(decisions.outcome_for({"action": "n"}), "denied")
        self.assertEqual(decisions.outcome_for({"action": "answers"}), "answered")
        self.assertEqual(decisions.outcome_for({"action": "pa"}), "approved")
        self.assertEqual(decisions.outcome_for({"action": "pm"}), "approved")
        self.assertEqual(decisions.outcome_for({"action": "pr"}), "rejected")


if __name__ == "__main__":
    unittest.main()
