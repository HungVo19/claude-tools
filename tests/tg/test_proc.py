import os
import unittest

from bridge import proc


class ProcTests(unittest.TestCase):
    def test_start_time_and_alive(self):
        pid = os.getpid()
        st = proc.start_time(pid)
        self.assertIsInstance(st, int)
        self.assertTrue(proc.is_alive(pid, st))
        self.assertFalse(proc.is_alive(pid, 1))
        self.assertFalse(proc.is_alive(999999, 1))

    def test_ancestors_includes_parent(self):
        chain = proc.ancestors(os.getpid())
        self.assertTrue(chain)
        self.assertEqual(chain[0][0], os.getppid())


if __name__ == "__main__":
    unittest.main()
