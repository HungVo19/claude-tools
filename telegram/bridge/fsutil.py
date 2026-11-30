"""Small file helpers: atomic JSON writes, exclusive create, claim-by-rename."""
import json
import os
import random
import time
import uuid
from pathlib import Path

REPLACE_TRIES = 10  # Windows refuses a rename over a file another process has open


def tmp_path(path):
    """A temp name next to path, unique per write (several threads may write one file)."""
    path = Path(path)
    return path.with_name(path.name + ".tmp-%d-%s" % (os.getpid(), uuid.uuid4().hex[:12]))


def replace(src, dst):
    """os.replace, retried on PermissionError: on Windows it fails (winerror 5) while
    another process has dst open for reading. Raises after REPLACE_TRIES attempts."""
    for i in range(REPLACE_TRIES):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if i == REPLACE_TRIES - 1:
                raise
            time.sleep(random.uniform(0.01, 0.05))


def atomic_write_json(path, obj):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = tmp_path(path)
    try:
        tmp.write_text(json.dumps(obj), encoding="utf-8")
        replace(tmp, path)
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass


def read_json(path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def create_exclusive(path, data):
    """Create path with data, complete from the moment it is visible.
    Returns False if path already exists."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp-" + uuid.uuid4().hex[:8])
    try:
        tmp.write_bytes(data)
        try:
            os.link(tmp, path)
        except FileExistsError:
            return False
        return True
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass


def claim(src, dest_dir):
    """Move src into dest_dir; return the new path, or None if someone else got it."""
    src, dest_dir = Path(src), Path(dest_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / (src.name + "." + uuid.uuid4().hex[:8])
    try:
        os.rename(src, dest)
    except OSError:
        return None
    return dest
