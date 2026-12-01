"""Poll lock: one getUpdates poller per bot. The OS lock dies with its holder;
a generation counter lets a thread notice it lost leadership."""
import os
import sys
import time
from pathlib import Path

from . import proc
from .fsutil import atomic_write_json, read_json

_WIN = sys.platform == "win32"
if _WIN:
    import msvcrt
else:
    import fcntl

SENDER_VERSION = 1  # leader.json "version": this leader drains the outbox

class PollLock:
    def __init__(self, state_dir):
        self.dir = Path(state_dir)
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        self._lock_path = self.dir / "poll.lock"
        self._gen_path = self.dir / "generation"
        self._leader_path = self.dir / "leader.json"
        self._fd = None
        self._gen = None
        self.held = False

    def _os_lock(self, fd):
        if _WIN:
            os.lseek(fd, 1, 0)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        else:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def _os_unlock(self, fd):
        if _WIN:
            os.lseek(fd, 1, 0)
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        else:
            fcntl.flock(fd, fcntl.LOCK_UN)

    def try_acquire(self):
        if self.held:
            return True
        fd = None
        try:
            fd = os.open(str(self._lock_path), os.O_RDWR | os.O_CREAT)
            self._os_lock(fd)
        except OSError:
            if fd is not None:
                try:
                    os.close(fd)
                except OSError:
                    pass
            return False
        self._fd = fd
        self.held = True
        try:
            cur = read_json(self._gen_path, {})
            n = cur.get("n", 0) if isinstance(cur, dict) else 0
            if not isinstance(n, int):
                n = 0
            self._gen = n + 1
            atomic_write_json(self._gen_path, {"n": self._gen})
            self._write_leader()
        except OSError:
            self.release()
            return False
        return True

    def _write_leader(self):
        pid = os.getpid()
        atomic_write_json(self._leader_path, {
            "pid": pid, "start": proc.start_time(pid),
            "generation": self._gen, "last_poll": time.time(),
            "version": SENDER_VERSION,
        })

    def heartbeat(self):
        if not self.held:
            return
        try:
            self._write_leader()
        except OSError:
            pass

    def still_leader(self):
        try:
            if not self.held:
                return False
            cur = read_json(self._gen_path, {})
            return isinstance(cur, dict) and cur.get("n") == self._gen
        except Exception:
            return False

    def release(self):
        fd, self._fd = self._fd, None
        self.held = False
        if fd is None:
            return
        try:
            self._os_unlock(fd)
        except OSError:
            pass
        try:
            os.close(fd)
        except OSError:
            pass
