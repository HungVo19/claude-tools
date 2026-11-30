"""Minimal Telegram Bot API client (stdlib only). Never leaks the bot token."""
import json
import re
import urllib.error
import urllib.request

_TOKEN_RE = re.compile(r"bot\d+:[A-Za-z0-9_-]{30,}")


def scrub(text, token):
    text = str(text)
    if token:  # the URL form first, so "bot<token>" becomes "bot***", not "botbot***"
        text = text.replace("bot" + token, "bot***").replace(token, "bot***")
    return _TOKEN_RE.sub("bot***", text)


def bot_id(token):
    """The bot's numeric id (the part of the token before ':'), or None. Not secret."""
    head = token.split(":", 1)[0] if isinstance(token, str) and ":" in token else ""
    return head if head.isdigit() else None


class TelegramError(Exception):
    def __init__(self, message, code=None, retry_after=None):
        super().__init__(message)
        self.description = str(message)  # already scrubbed by Api._err
        self.code = code
        self.retry_after = retry_after


class Api:
    BASE = "https://api.telegram.org"

    def __init__(self, token, timeout=10):
        self.token = token
        self.timeout = timeout
        self.poll_slack = 10  # socket timeout of a long poll = its timeout + this

    def _err(self, message, code=None, retry_after=None):
        return TelegramError(scrub(message, self.token), code, retry_after)

    def _parse(self, status, body):
        try:
            data = json.loads(body.decode("utf-8"))
            if not isinstance(data, dict):
                raise ValueError("not an object")
        except (ValueError, UnicodeDecodeError):
            raise self._err("Telegram returned an invalid response (HTTP %s)" % status, status) from None
        if 200 <= status < 300 and data.get("ok"):
            return data.get("result")
        params = data.get("parameters")
        retry = params.get("retry_after") if isinstance(params, dict) else None
        code = data.get("error_code", status)
        desc = data.get("description") or "Telegram API error (HTTP %s)" % status
        raise self._err(desc, code, retry)

    def call(self, method, **params):
        params = {k: v for k, v in params.items() if v is not None}
        sock_timeout = params["timeout"] + self.poll_slack if "timeout" in params else self.timeout
        failure = None
        try:
            req = urllib.request.Request(
                "%s/bot%s/%s" % (self.BASE, self.token, method),
                data=json.dumps(params).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=sock_timeout) as resp:
                status, body = resp.status, resp.read()
        except urllib.error.HTTPError as e:
            try:
                status, body = e.code, e.read()
            except Exception:
                failure = self._err("HTTP error %s" % e.code, e.code)
        except Exception as e:
            failure = self._err("Request failed: %s" % e)
        # Raised outside the except block so the original exception (whose
        # text/url holds the token) is not kept in __context__.
        if failure is not None:
            raise failure
        return self._parse(status, body)
