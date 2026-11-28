#!/usr/bin/env python3
r'''Switch, create, or save JSON profiles backed up in backup.json.

Installation (Linux/macOS):
    mkdir -p ~/.local/bin
    cp switch.py ~/.local/bin/switch.py
    chmod +x ~/.local/bin/switch.py
    ln -sf ~/.local/bin/switch.py ~/.local/bin/switch
    # make sure ~/.local/bin is on PATH (add to ~/.bashrc if not):
    export PATH="$HOME/.local/bin:$PATH"

Installation (Windows): unzip switch.zip and double-click install.bat, or in PowerShell:
    New-Item -ItemType Directory -Force $HOME\bin
    Copy-Item switch.py $HOME\bin\
    Set-Content $HOME\bin\switch.cmd '@python "%~dp0switch.py" %*'
    # add $HOME\bin to the user PATH, then reopen the terminal:
    [Environment]::SetEnvironmentVariable("Path", [Environment]::GetEnvironmentVariable("Path", "User") + ";$HOME\bin", "User")
'''

import argparse
import json
from pathlib import Path

BASE_DIR = Path.home() / ".claude"
JSON_FILE = BASE_DIR / ".credentials.json"
KEY_FIELD = "claudeAiOauth"
BACKUP_FILE = BASE_DIR / "backup.json"
CURRENT_FILE = BASE_DIR / "CURRENT.txt"
USAGE = '''
  switch            pick a profile interactively
  switch <prof>     switch to profile <prof>
  switch -n <prof>  create profile <prof> from the current JSON
  switch -s         save the current JSON to the current profile
  switch --rename <old> <new>  rename profile <old> to <new>'''


def write_json(path: Path, value: dict) -> None:
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def load_data() -> dict:
    data = json.loads(JSON_FILE.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or KEY_FIELD not in data:
        raise ValueError(f"{JSON_FILE.name} must be an object containing {KEY_FIELD!r}")
    return data


def load_backups() -> dict:
    backups = json.loads(BACKUP_FILE.read_text(encoding="utf-8")) if BACKUP_FILE.exists() else {}
    if not isinstance(backups, dict):
        raise ValueError("backup.json must be a JSON object")
    return backups


def read_current() -> str:
    return CURRENT_FILE.read_text(encoding="utf-8").strip() if CURRENT_FILE.exists() else ""


def save_current() -> None:
    """Save the active JSON field under the current profile."""
    current = read_current()
    if not current:
        raise ValueError("No current profile; create one with -n <name>")
    backups = load_backups()
    backups[current] = load_data()[KEY_FIELD]
    write_json(BACKUP_FILE, backups)
    print(f"Saved profile: {current}")


def create_profile(name: str) -> None:
    """Save the active JSON field as a new profile and make it current."""
    name = name.strip()
    backups = load_backups()
    if not name or name in backups:
        raise ValueError(f"Profile name is empty or already exists: {name!r}")
    backups[name] = load_data()[KEY_FIELD]
    write_json(BACKUP_FILE, backups)
    CURRENT_FILE.write_text(name + "\n", encoding="utf-8")
    print(f"Created profile: {name}")


def rename_profile(old: str, new: str) -> None:
    """Rename a backed-up profile, keeping its position and current status."""
    new = new.strip()
    backups = load_backups()
    if old not in backups:
        raise ValueError(f"Unknown profile: {old!r}")
    if not new or new in backups:
        raise ValueError(f"Profile name is empty or already exists: {new!r}")
    write_json(BACKUP_FILE, {new if name == old else name: value for name, value in backups.items()})
    if read_current() == old:
        CURRENT_FILE.write_text(new + "\n", encoding="utf-8")
    print(f"Renamed profile: {old} -> {new}")


def switch_profile(target: str) -> None:
    """Load a backed-up profile into the JSON file, saving the current one if it changed."""
    current = read_current()
    if target == current:
        print(f"Already using profile: {current}")
        return
    backups = load_backups()
    if target not in backups:
        raise ValueError(f"Unknown profile: {target!r}")
    data = load_data()

    # Back up the current profile unless its JSON is empty or unchanged.
    if current and data[KEY_FIELD] and data[KEY_FIELD] != backups.get(current):
        backups[current] = data[KEY_FIELD]
        write_json(BACKUP_FILE, backups)
        print(f"Saved profile: {current}")

    data[KEY_FIELD] = backups[target]
    write_json(JSON_FILE, data)
    CURRENT_FILE.write_text(target + "\n", encoding="utf-8")
    print(f"Switched: {current or '(none)'} -> {target}")


def choose_profile() -> None:
    current = read_current()
    names = list(load_backups())
    print("Available profiles:")
    print("  0. Create new profile")
    for index, name in enumerate(names, start=1):
        print(f"  {index}. {name}{' (current)' if name == current else ''}")

    try:
        selection = int(input("Select profile number: "))
    except (ValueError, EOFError):
        raise ValueError("Invalid selection")

    if selection == 0:
        create_profile(input("New profile name: "))
    elif 1 <= selection <= len(names):
        switch_profile(names[selection - 1])
    else:
        raise ValueError("Invalid selection")


def main() -> None:
    parser = argparse.ArgumentParser(description="Switch active JSON profile", usage=USAGE)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("profile", nargs="?", help="Profile to switch to (current one is saved if changed)")
    group.add_argument("-n", "--new", metavar="NAME", help="Create profile NAME from the current JSON and switch to it")
    group.add_argument("-s", "--save", action="store_true", help="Save the current JSON to the current profile")
    group.add_argument("--rename", nargs=2, metavar=("OLD", "NEW"), help="Rename profile OLD to NEW")
    args = parser.parse_args()

    try:
        if args.save:
            save_current()
        elif args.rename:
            rename_profile(*args.rename)
        elif args.new is not None:
            create_profile(args.new)
        elif args.profile:
            switch_profile(args.profile)
        else:
            parser.print_usage()
            choose_profile()
    except ValueError as error:
        parser.error(str(error))
    except (KeyboardInterrupt, EOFError):
        print("\nCancelled.")
        raise SystemExit(130)


if __name__ == "__main__":
    main()
