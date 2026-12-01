#!/usr/bin/env python3
"""Build dist/claude-tools.zip for machines without git access.

    python build_zip.py [--out PATH] [--root DIR]
"""
import argparse
import zipfile
from fnmatch import fnmatch
from pathlib import Path

REPO = Path(__file__).resolve().parent
SKIP_DIRS = {".git", "dist", "__pycache__", "telegram-data"}
SKIP_NAMES = {"usage-cache.json", "projects.json", "backup.json", ".credentials.json", "CLAUDE.local.md"}


def build(out=None, root=None):
    """Zip `root` (default: this repo) into `out` (default: <root>/dist/claude-tools.zip)."""
    root = Path(root or REPO).resolve()
    out = Path(out) if out else root / "dist" / "claude-tools.zip"
    out.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for path in sorted(root.rglob("*")):
            rel = path.relative_to(root)
            if path.is_dir() or SKIP_DIRS & set(rel.parts) or path.name in SKIP_NAMES \
                    or path.suffix in {".bak", ".tmp"} or fnmatch(path.name, "*.env"):
                continue
            info = zipfile.ZipInfo.from_file(path, Path("claude-tools") / rel)
            if path.suffix in {".sh", ".py"}:
                info.external_attr = 0o755 << 16  # keep scripts executable on macOS/Linux
            z.writestr(info, path.read_bytes(), zipfile.ZIP_DEFLATED)
            print(" ", rel.as_posix())
    print(f"Built {out}")
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Build dist/claude-tools.zip")
    ap.add_argument("--out", help="zip file to write (default: dist/claude-tools.zip)")
    ap.add_argument("--root", help="folder to zip (default: this repo)")
    a = ap.parse_args()
    build(a.out, a.root)
