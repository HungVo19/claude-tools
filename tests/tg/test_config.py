import os
import tempfile
import unittest

from bridge import config, paths
from tests.tg.fakes import temp_data_dir


class ConfigTests(unittest.TestCase):
    def test_config_missing_or_corrupt(self):
        with temp_data_dir() as d:
            self.assertEqual(config.load(), config.Config(None, {}))
            (d / "projects.json").write_text("", encoding="utf-8")
            self.assertEqual(config.load(), config.Config(None, {}))
            (d / "projects.json").write_text('{"projects": 5}', encoding="utf-8")
            self.assertEqual(config.load(), config.Config(None, {}))
            for raw in (b"{bad", b"[]", bytes([0xFF, 0xFE, 0x00]) + b"bad", b'{"projects": []}'):
                (d / "projects.json").write_bytes(raw)
                self.assertEqual(config.load(), config.Config(None, {}), raw)

    def test_repr_hides_token(self):
        proj = config.Project("C:/p", "p", "tok", 9)
        self.assertNotIn("tok", repr(proj))
        self.assertNotIn("tok", repr(config.Config(5, {"C:/p": proj})))

    def test_bad_entries_skipped(self):
        with temp_data_dir() as d:
            (d / "projects.json").write_text(
                '{"allowed_user_id": 7, "projects": {"C:/a": {"name": 1}, "C:/b": 3,'
                ' "C:/c": {"name": "c", "bot_token": "t", "chat_id": null}}}', encoding="utf-8")
            cfg = config.load()
            self.assertEqual(cfg.allowed_user_id, 7)
            self.assertEqual(list(cfg.projects), ["C:/c"])

    def test_roundtrip(self):
        with temp_data_dir():
            cfg = config.Config(5, {"C:/p": config.Project("C:/p", "p", "tok", 9)})
            config.save(cfg)
            self.assertEqual(config.load(), cfg)

    def test_find_project_from_subfolder(self):
        with temp_data_dir(), tempfile.TemporaryDirectory() as tmp:
            tmp = os.path.realpath(tmp)
            proj = os.path.join(tmp, "proj")
            os.makedirs(os.path.join(proj, "sub", "deep"))
            os.makedirs(os.path.join(tmp, "sibling"))
            root = paths.project_root(proj)
            config.save(config.Config(None, {root: config.Project(root, "p", "t", None)}))
            self.assertEqual(config.find_project(proj).name, "p")
            self.assertEqual(config.find_project(os.path.join(proj, "sub", "deep")).name, "p")
            self.assertIsNone(config.find_project(os.path.join(tmp, "sibling")))


if __name__ == "__main__":
    unittest.main()
