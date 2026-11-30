import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from bridge import accounts


class AccountTests(unittest.TestCase):
    def test_account_label_reads_email(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp) / "acct"
            d.mkdir()
            self.assertEqual(accounts.account_label(d), "acct")
            (d / ".claude.json").write_text(
                json.dumps({"oauthAccount": {"emailAddress": "a@b.c"}}), encoding="utf-8")
            self.assertEqual(accounts.account_label(d), "a@b.c")

    def test_default_dir_uses_home_claude_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            (home / ".claude").mkdir()
            (home / ".claude.json").write_text(
                json.dumps({"oauthAccount": {"emailAddress": "me@x.y"}}), encoding="utf-8")
            with mock.patch.object(Path, "home", return_value=home):
                self.assertEqual(accounts.account_label(home / ".claude"), "me@x.y")

    def test_account_dirs_discovery(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            (home / ".claude").mkdir()
            sw = home / ".claude-swap-backup" / "sessions"
            (sw / "b").mkdir(parents=True)
            (sw / "a").mkdir()
            extra = home / "extra"
            extra.mkdir()
            env = {"CLAUDE_CONFIG_DIR": str(home / ".claude")}
            with mock.patch.object(Path, "home", return_value=home), \
                    mock.patch.dict(os.environ, env):
                self.assertEqual(accounts.account_dirs(), [home / ".claude", sw / "a", sw / "b"])
                self.assertEqual(accounts.current_config_dir(), home / ".claude")
            with mock.patch.object(Path, "home", return_value=home), \
                    mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(extra)}):
                self.assertEqual(accounts.account_dirs()[1], extra)
                self.assertEqual(accounts.current_config_dir(), extra)
            with mock.patch.object(Path, "home", return_value=home), \
                    mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": ""}):
                self.assertEqual(accounts.current_config_dir(), home / ".claude")

    def test_account_dirs_does_not_mkdir(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            with mock.patch.object(Path, "home", return_value=home), \
                    mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": ""}):
                self.assertEqual(accounts.account_dirs(), [])
            self.assertFalse((home / ".claude").exists())


if __name__ == "__main__":
    unittest.main()
