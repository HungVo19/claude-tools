import sys
from pathlib import Path

_TG = str(Path(__file__).resolve().parents[2] / "telegram")
if _TG not in sys.path:
    sys.path.insert(0, _TG)
