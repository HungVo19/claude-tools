import unittest
import unittest.mock

from bridge import blog
from tests.tg.fakes import temp_data_dir


class BlogTests(unittest.TestCase):
    def test_line_is_scrubbed_and_one_line(self):
        with temp_data_dir() as d:
            blog.set_tokens(["123:SECRET"])
            blog.log("send failed 123:SECRET\nsecond")
            text = (d / "bridge.log").read_text(encoding="utf-8")
            self.assertNotIn("123:SECRET", text)
            self.assertEqual(text.count("\n"), 1)
            self.assertIn(" | second", text)

    def test_cap_restarts_file(self):
        with temp_data_dir() as d:
            (d / "bridge.log").write_text("x" * (blog.LOG_CAP + 1), encoding="utf-8")
            blog.log("fresh")
            self.assertLess((d / "bridge.log").stat().st_size, 200)

    def test_never_raises_when_dir_unwritable(self):
        with unittest.mock.patch.object(blog.paths, "data_dir", side_effect=OSError):
            blog.log("x")  # no exception
