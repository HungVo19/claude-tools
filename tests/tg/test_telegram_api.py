import json
import unittest

from bridge import telegram_api
from bridge.telegram_api import Api, TelegramError, scrub

from tests.tg.fakes import FakeApi

TOKEN = "123456789:" + "A" * 35


class ScrubTests(unittest.TestCase):
    def test_scrub_removes_token(self):
        out = scrub("GET https://api.telegram.org/bot%s/getMe failed" % TOKEN, TOKEN)
        self.assertNotIn(TOKEN, out)
        self.assertIn("bot***", out)

    def test_scrub_removes_pattern_without_known_token(self):
        other = "987654321:" + "b_-" * 12
        out = scrub("url /bot%s/x" % other, "")
        self.assertNotIn(other, out)
        self.assertIn("bot***", out)


class ParseTests(unittest.TestCase):
    def setUp(self):
        self.api = Api(TOKEN)

    def test_ok_returns_result(self):
        self.assertEqual(self.api._parse(200, b'{"ok":true,"result":[1]}'), [1])

    def test_retry_after_parsed(self):
        body = b'{"ok":false,"error_code":429,"parameters":{"retry_after":3}}'
        with self.assertRaises(TelegramError) as cm:
            self.api._parse(429, body)
        self.assertEqual(cm.exception.retry_after, 3)
        self.assertEqual(cm.exception.code, 429)

    def test_ok_false_with_200(self):
        body = json.dumps({"ok": False, "error_code": 400, "description": "bad"}).encode()
        with self.assertRaises(TelegramError) as cm:
            self.api._parse(200, body)
        self.assertEqual(cm.exception.code, 400)
        self.assertIn("bad", str(cm.exception))

    def test_non_json_body(self):
        with self.assertRaises(TelegramError):
            self.api._parse(502, b"<html>bad gateway</html>")

    def test_description_is_scrubbed(self):
        body = json.dumps({"ok": False, "description": "oops bot%s" % TOKEN}).encode()
        with self.assertRaises(TelegramError) as cm:
            self.api._parse(400, body)
        self.assertNotIn(TOKEN, str(cm.exception))


class NetworkTests(unittest.TestCase):
    def test_error_message_has_no_token(self):
        class Local(Api):
            BASE = "http://127.0.0.1:9"
        api = Local(TOKEN, timeout=2)
        with self.assertRaises(TelegramError) as cm:
            api.call("getMe")
        self.assertNotIn(TOKEN, str(cm.exception))
        self.assertIsNone(cm.exception.__cause__)
        self.assertTrue(cm.exception.__suppress_context__)


class FakeApiTests(unittest.TestCase):
    def test_records_and_scripts(self):
        api = FakeApi({"sendMessage": [{"message_id": 1}, RuntimeError("x")]})
        self.assertEqual(api.call("sendMessage", text="a"), {"message_id": 1})
        with self.assertRaises(RuntimeError):
            api.call("sendMessage", text="b")
        self.assertEqual(api.call("sendMessage"), {})
        self.assertEqual(api.call("getUpdates"), [])
        self.assertEqual(api.calls[0], ("sendMessage", {"text": "a"}))

    def test_fail_with(self):
        api = FakeApi(fail_with=ValueError)
        with self.assertRaises(ValueError):
            api.call("getMe")


if __name__ == "__main__":
    unittest.main()
