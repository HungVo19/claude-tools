#!/usr/bin/env python3
"""Build dist/claude-tools.zip for machines without git access."""
import zipfile
from fnmatch import fnmatch
from pathlib import Path

REPO = Path(__file__).resolve().parent
SKIP_DIRS = {".git", "dist", "__pycache__", "telegram-data"}
SKIP_NAMES = {"usage-cache.json", "projects.json", "backup.json", ".credentials.json"}

out = REPO / "dist" / "claude-tools.zip"
out.parent.mkdir(exist_ok=True)
with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
    for path in sorted(REPO.rglob("*")):
        rel = path.relative_to(REPO)
        if path.is_dir() or SKIP_DIRS & set(rel.parts) or path.name in SKIP_NAMES or path.suffix in {".bak", ".tmp"} or fnmatch(path.name, "*.env"):
            continue
        info = zipfile.ZipInfo.from_file(path, Path("claude-tools") / rel)
        if path.suffix in {".sh", ".py"}:
            info.external_attr = 0o755 << 16  # keep scripts executable on macOS/Linux
        z.writestr(info, path.read_bytes(), zipfile.ZIP_DEFLATED)
        print(" ", rel.as_posix())
print(f"Built {out}")
