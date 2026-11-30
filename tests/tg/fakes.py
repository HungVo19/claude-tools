"""Shared test helpers for the telegram bridge."""
import contextlib
import os
import shutil
import tempfile
import uuid
from pathlib import Path


@contextlib.contextmanager
def temp_data_dir():
    old = os.environ.get("CT_TELEGRAM_DATA")
    d = tempfile.mkdtemp(prefix="ct-tg-")
    os.environ["CT_TELEGRAM_DATA"] = d
    try:
        yield Path(d)
    finally:
        if old is None:
            os.environ.pop("CT_TELEGRAM_DATA", None)
        else:
            os.environ["CT_TELEGRAM_DATA"] = old
        shutil.rmtree(d, ignore_errors=True)


def make_payload(event, **fields):
    p = {
        "hook_event_name": event,
        "session_id": str(uuid.uuid4()),
        "cwd": os.getcwd(),
        "transcript_path": "",
    }
    p.update(fields)
    return p
