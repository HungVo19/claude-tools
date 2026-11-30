import os
import sys
import unittest

from bridge import proc


class ProcTests(unittest.TestCase):
    @unittest.skipUnless(sys.platform == "win32", "Windows only")
    def test_start_time_and_alive(self):
        pid = os.getpid()
        st = proc.start_time(pid)
        self.assertIsInstance(st, int)
        self.assertTrue(proc.is_alive(pid, st))
        self.assertFalse(proc.is_alive(pid, 1))
        self.assertFalse(proc.is_alive(999999, 1))

    @unittest.skipUnless(sys.platform == "win32", "Windows only")
    def test_ancestors_includes_parent(self):
        chain = proc.ancestors(os.getpid())
        self.assertTrue(chain)
        self.assertEqual(chain[0][0], os.getppid())

    def test_walk_stops_at_reused_pid(self):
        parents = {10: 20, 20: 30, 30: 40}
        starts = {10: 500, 20: 400, 30: 900, 40: 100}  # 30 started after its child
        self.assertEqual(proc._walk(10, parents, starts.get, 12), [(20, 400)])

    def test_walk_full_chain_and_depth(self):
        parents = {1: 2, 2: 3, 3: 4}
        starts = {1: 40, 2: 30, 3: 20, 4: 10}
        self.assertEqual(proc._walk(1, parents, starts.get, 12), [(2, 30), (3, 20), (4, 10)])
        self.assertEqual(proc._walk(1, parents, starts.get, 2), [(2, 30), (3, 20)])


if __name__ == "__main__":
    unittest.main()
