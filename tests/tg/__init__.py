import atexit
import os
import shutil
import sys
import tempfile
from pathlib import Path

_TG = str(Path(__file__).resolve().parents[2] / "telegram")
if _TG not in sys.path:
    sys.path.insert(0, _TG)

# Safety net: a test that forgets temp_data_dir() must never read or write the
# real ~/.claude-tools/telegram-data (projects.json holds the user's bot tokens).
_SANDBOX = tempfile.mkdtemp(prefix="ct-tg-sandbox-")
os.environ["CT_TELEGRAM_DATA"] = _SANDBOX
atexit.register(shutil.rmtree, _SANDBOX, ignore_errors=True)
