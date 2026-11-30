import http.client
import io
import json
import unittest
import urllib.error
from unittest import mock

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


class _Resp:
    status = 200

    def __init__(self, body=b'{"ok":true,"result":1}'):
        self._body = body

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class CallTests(unittest.TestCase):
    def setUp(self):
        self.api = Api(TOKEN, timeout=7)

    def _patched(self, **kw):
        return mock.patch("urllib.request.urlopen", **kw)

    def assertClean(self, cm):
        self.assertNotIn(TOKEN, str(cm.exception))
        self.assertIsNone(cm.exception.__context__)
        self.assertIsNone(cm.exception.__cause__)

    def test_urlerror_scrubbed_and_unchained(self):
        err = urllib.error.URLError("fail /bot%s/getMe" % TOKEN)
        with self._patched(side_effect=err):
            with self.assertRaises(TelegramError) as cm:
                self.api.call("getMe")
        self.assertClean(cm)
        self.assertIn("bot***", str(cm.exception))

    def test_incomplete_read_wrapped(self):
        with self._patched(side_effect=http.client.IncompleteRead(b"")):
            with self.assertRaises(TelegramError) as cm:
                self.api.call("getMe")
        self.assertClean(cm)

    def test_bad_token_scrubbed(self):
        bad = "123456789:" + "A" * 35 + "\n"
        api = Api(bad)
        err = http.client.InvalidURL("URL can't contain control characters. '/bot%s/x'" % bad)
        with self._patched(side_effect=err):
            with self.assertRaises(TelegramError) as cm:
                api.call("getMe")
        self.assertNotIn(TOKEN, str(cm.exception))
        self.assertIsNone(cm.exception.__context__)

    def test_bad_token_real_request_builds_telegram_error(self):
        class Local(Api):
            BASE = "http://127.0.0.1:9"
        with self.assertRaises(TelegramError) as cm:
            Local("123456789:" + "A" * 35 + "\n x", timeout=1).call("getMe")
        self.assertNotIn(TOKEN, str(cm.exception))
        self.assertIsNone(cm.exception.__context__)

    def test_timeout_arithmetic(self):
        with self._patched(return_value=_Resp()) as m:
            self.api.call("getUpdates", timeout=30)
            self.assertEqual(m.call_args.kwargs["timeout"], 40)
            self.api.call("getMe")
            self.assertEqual(m.call_args.kwargs["timeout"], 7)

    def test_poll_slack_caps_long_poll_socket(self):
        api = Api(TOKEN, timeout=4)
        api.poll_slack = 3
        with self._patched(return_value=_Resp()) as m:
            api.call("getUpdates", timeout=2)
            self.assertEqual(m.call_args.kwargs["timeout"], 5)

    def test_http_429_retry_after_through_call(self):
        body = b'{"ok":false,"error_code":429,"parameters":{"retry_after":3}}'
        err = urllib.error.HTTPError("u", 429, "Too Many", {}, io.BytesIO(body))
        with self._patched(side_effect=err):
            with self.assertRaises(TelegramError) as cm:
                self.api.call("sendMessage")
        self.assertEqual(cm.exception.retry_after, 3)

    def test_5xx_html_body(self):
        err = urllib.error.HTTPError("u", 502, "Bad", {}, io.BytesIO(b"<html>x</html>"))
        with self._patched(side_effect=err):
            with self.assertRaises(TelegramError) as cm:
                self.api.call("getMe")
        self.assertEqual(cm.exception.code, 502)

    def test_none_params_dropped(self):
        with self._patched(return_value=_Resp()) as m:
            self.api.call("sendMessage", text="hi", reply_markup=None)
        req = m.call_args.args[0]
        self.assertEqual(json.loads(req.data), {"text": "hi"})
        self.assertEqual(req.get_header("Content-type"), "application/json")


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
