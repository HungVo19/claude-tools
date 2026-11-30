import os
import sys
import unittest
from unittest import mock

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

    @unittest.skipUnless(sys.platform == "win32", "Windows only")
    def test_exited_process_is_dead_while_a_handle_is_open(self):
        import subprocess
        p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        try:
            st = proc.start_time(p.pid)
            self.assertTrue(proc.is_alive(p.pid, st))
            p.kill()
            p.wait()  # Popen still holds the handle, so the process object lingers
            self.assertFalse(proc.is_alive(p.pid, st))
        finally:
            if p.poll() is None:
                p.kill()

    @unittest.skipUnless(sys.platform == "win32", "Windows only")
    def test_is_alive_opens_the_process_once(self):
        real = proc._k32
        opens = []

        class Spy:
            def __getattr__(self, name):
                return getattr(real, name)

            def OpenProcess(self, *a):
                opens.append(a)
                return real.OpenProcess(*a)

        st = proc.start_time(os.getpid())
        with mock.patch.object(proc, "_k32", Spy()):
            self.assertTrue(proc.is_alive(os.getpid(), st))
        self.assertEqual(len(opens), 1)

    def test_is_alive_rejects_non_int_pid(self):
        self.assertFalse(proc.is_alive(None, 1))
        self.assertFalse(proc.is_alive("12", 1))

    @unittest.skipUnless(sys.platform == "win32", "Windows only")
    def test_image_names_include_self(self):
        names = proc.image_names()
        self.assertTrue(names[os.getpid()].lower().startswith("python"))


if __name__ == "__main__":
    unittest.main()
