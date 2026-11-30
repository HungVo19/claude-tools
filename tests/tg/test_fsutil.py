import unittest
from pathlib import Path

from bridge import fsutil
from tests.tg.fakes import temp_data_dir


class FsutilTests(unittest.TestCase):
    def test_atomic_write_then_read(self):
        with temp_data_dir() as d:
            p = d / "a.json"
            obj = {"x": [1, 2], "y": "z"}
            fsutil.atomic_write_json(p, obj)
            self.assertEqual(fsutil.read_json(p), obj)
            self.assertEqual(list(d.glob("*.tmp*")), [])

    def test_read_json_bad_file_returns_default(self):
        with temp_data_dir() as d:
            self.assertEqual(fsutil.read_json(d / "missing.json", 5), 5)
            bad = d / "bad.json"
            bad.write_text("{nope", encoding="utf-8")
            self.assertEqual(fsutil.read_json(bad, "dflt"), "dflt")

    def test_create_exclusive_first_wins(self):
        with temp_data_dir() as d:
            p = d / "lock"
            self.assertTrue(fsutil.create_exclusive(p, b"one"))
            self.assertFalse(fsutil.create_exclusive(p, b"two"))
            self.assertEqual(p.read_bytes(), b"one")

    def test_claim_only_once(self):
        with temp_data_dir() as d:
            src = d / "msg.json"
            src.write_text("{}", encoding="utf-8")
            dest = d / "claimed"
            first = fsutil.claim(src, dest)
            second = fsutil.claim(src, dest)
            self.assertIsInstance(first, Path)
            self.assertTrue(first.exists())
            self.assertIsNone(second)

    def test_create_exclusive_atomic_no_temp_left(self):
        with temp_data_dir() as d:
            p = d / "sub" / "f.txt"
            self.assertTrue(fsutil.create_exclusive(p, b"data"))
            self.assertFalse(fsutil.create_exclusive(p, b"other"))
            self.assertEqual(p.read_bytes(), b"data")
            self.assertEqual([x.name for x in p.parent.iterdir()], ["f.txt"])


if __name__ == "__main__":
    unittest.main()
