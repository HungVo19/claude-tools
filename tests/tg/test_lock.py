import json
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from bridge import lock

REPO = Path(__file__).resolve().parents[2]


def _child_env_code(state, body):
    return (
        "import sys\n"
        "sys.path.insert(0, %r)\n"
        "from pathlib import Path\n"
        "from bridge import lock\n"
        "l = lock.PollLock(Path(%r))\n" % (str(REPO / "telegram"), str(state))
    ) + body


def _run_child(state, body):
    return subprocess.Popen(
        [sys.executable, "-c", _child_env_code(state, body)],
        cwd=str(REPO), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    )


class PollLockTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="ct-lock-")
        self.addCleanup(self._tmp.cleanup)
        self.state = Path(self._tmp.name) / "state"

    def test_creates_state_dir(self):
        lock.PollLock(self.state)
        self.assertTrue(self.state.is_dir())

    def test_acquire_writes_leader_and_generation(self):
        a = lock.PollLock(self.state)
        self.addCleanup(a.release)
        self.assertTrue(a.try_acquire())
        self.assertTrue(a.held)
        self.assertTrue(a.still_leader())
        gen = json.loads((self.state / "generation").read_text())
        self.assertEqual(gen, {"n": 1})
        leader = json.loads((self.state / "leader.json").read_text())
        self.assertEqual(leader["generation"], 1)
        self.assertEqual(leader["pid"], __import__("os").getpid())
        self.assertIn("start", leader)
        self.assertIn("last_poll", leader)

    def test_leader_json_has_version(self):
        a = lock.PollLock(self.state)
        self.addCleanup(a.release)
        self.assertTrue(a.try_acquire())
        leader = json.loads((self.state / "leader.json").read_text())
        self.assertEqual(leader["version"], lock.SENDER_VERSION)
        self.assertEqual(lock.SENDER_VERSION, 1)

    def test_heartbeat_updates_last_poll(self):
        a = lock.PollLock(self.state)
        self.addCleanup(a.release)
        a.try_acquire()
        first = json.loads((self.state / "leader.json").read_text())["last_poll"]
        time.sleep(0.02)
        a.heartbeat()
        second = json.loads((self.state / "leader.json").read_text())["last_poll"]
        self.assertGreater(second, first)

    def test_heartbeat_noop_when_not_held(self):
        a = lock.PollLock(self.state)
        a.heartbeat()
        self.assertFalse((self.state / "leader.json").exists())

    def test_second_process_cannot_acquire(self):
        a = lock.PollLock(self.state)
        self.addCleanup(a.release)
        self.assertTrue(a.try_acquire())
        p = _run_child(self.state, "print(l.try_acquire())\n")
        out, err = p.communicate(timeout=30)
        self.assertEqual(out.strip(), "False", err)

    def test_second_object_same_process_cannot_acquire(self):
        a = lock.PollLock(self.state)
        self.addCleanup(a.release)
        self.assertTrue(a.try_acquire())
        b = lock.PollLock(self.state)
        self.assertFalse(b.try_acquire())
        self.assertFalse(b.held)

    def test_lock_freed_when_holder_dies(self):
        p = _run_child(
            self.state,
            "import time\nassert l.try_acquire()\nprint('ok', flush=True)\ntime.sleep(60)\n",
        )
        try:
            self.assertEqual(p.stdout.readline().strip(), "ok")
            a = lock.PollLock(self.state)
            self.addCleanup(a.release)
            self.assertFalse(a.try_acquire())
            p.kill()
            p.wait(timeout=10)
            deadline = time.time() + 5
            got = False
            while time.time() < deadline:
                if a.try_acquire():
                    got = True
                    break
                time.sleep(0.1)
            self.assertTrue(got)
        finally:
            p.kill()
            p.wait(timeout=10)
            p.stdout.close()
            p.stderr.close()

    def test_release_is_idempotent_and_frees_lock(self):
        a = lock.PollLock(self.state)
        self.assertTrue(a.try_acquire())
        a.release()
        a.release()
        self.assertFalse(a.held)
        self.assertFalse(a.still_leader())
        b = lock.PollLock(self.state)
        self.addCleanup(b.release)
        self.assertTrue(b.try_acquire())

    def test_generation_changes_on_takeover(self):
        a = lock.PollLock(self.state)
        self.assertTrue(a.try_acquire())
        a.release()
        b = lock.PollLock(self.state)
        self.addCleanup(b.release)
        self.assertTrue(b.try_acquire())
        self.assertFalse(a.still_leader())
        self.assertTrue(b.still_leader())

    def test_still_leader_false_when_generation_bumped_while_held(self):
        a = lock.PollLock(self.state)
        self.addCleanup(a.release)
        self.assertTrue(a.try_acquire())
        (self.state / "generation").write_text(json.dumps({"n": a._gen + 1}))
        self.assertTrue(a.held)
        self.assertFalse(a.still_leader())


if __name__ == "__main__":
    unittest.main()
