#!/usr/bin/env python3
"""Install or uninstall claude-tools: notify, statusline, switch.

    python install.py                      interactive menu
    python install.py notify statusline    install the named tools
    python install.py --all                install everything
    python install.py --uninstall [tools]  remove the named tools (default: all)

Tools are copied to ~/.claude-tools/<tool>/ and wired into the settings.json of
every Claude config dir found: ~/.claude, $CLAUDE_CONFIG_DIR, and the account
dirs under ~/.claude-swap-backup/sessions/. Each changed settings.json gets a
.bak copy first. Re-running is safe: entries are replaced, never duplicated.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent
HOME = Path.home()
DEST = HOME / ".claude-tools"
WINDOWS = os.name == "nt"
MACOS = sys.platform == "darwin"
if WINDOWS:
    PY = "python" if shutil.which("python") else "py -3"
else:
    PY = "python3"

TOOLS = {
    "notify": "Desktop notification when a Claude Code session is waiting for you",
    "statusline": "Status line: model, account, 5h/7d usage",
    "switch": "'switch' command to swap Claude accounts",
}
# Commands containing these belong to us (old D:/claude-notify paths included, to migrate them).
NOTIFY_MARKERS = ("/.claude-tools/notify/", "claude-notify/notify.")
STATUSLINE_MARKERS = ("statusline.py",)
NOTIFY_EVENTS = ("Stop", "Notification")


# ---------- settings.json helpers ----------

def config_dirs() -> list[Path]:
    dirs = [HOME / ".claude"]
    if os.environ.get("CLAUDE_CONFIG_DIR"):
        dirs.append(Path(os.environ["CLAUDE_CONFIG_DIR"]))
    swap = HOME / ".claude-swap-backup" / "sessions"
    if swap.is_dir():
        dirs += sorted(p for p in swap.iterdir() if p.is_dir())
    (HOME / ".claude").mkdir(exist_ok=True)
    seen, out = set(), []
    for d in dirs:
        key = os.path.normcase(str(d.resolve()))
        if d.is_dir() and key not in seen:
            seen.add(key)
            out.append(d)
    return out


def edit_settings(config_dir: Path, change) -> None:
    path = config_dir / "settings.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else {}
    except ValueError as e:
        print(f"  ! skipped {path}: not valid JSON ({e})")
        return
    before = json.dumps(data, sort_keys=True)
    change(data)
    if json.dumps(data, sort_keys=True) == before:
        print(f"  = {path} (no change)")
        return
    if path.exists():
        shutil.copy2(path, path.with_name("settings.json.bak"))
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"  + {path}")


def is_ours(command: str, markers) -> bool:
    command = command.replace("\\", "/")
    return any(m in command for m in markers)


def remove_hooks(data: dict, markers) -> None:
    hooks = data.get("hooks")
    if not isinstance(hooks, dict):
        return
    for event in list(hooks):
        groups = []
        for group in hooks[event]:
            group["hooks"] = [h for h in group.get("hooks", []) if not is_ours(h.get("command", ""), markers)]
            if group["hooks"]:
                groups.append(group)
        if groups:
            hooks[event] = groups
        else:
            del hooks[event]
    if not hooks:
        del data["hooks"]


def copy_files(tool: str, names: list[str]) -> Path:
    target = DEST / tool
    target.mkdir(parents=True, exist_ok=True)
    for name in names:
        shutil.copy2(REPO / tool / name, target / name)
        if not WINDOWS and name.endswith(".py"):
            (target / name).chmod((target / name).stat().st_mode | stat.S_IXUSR)
    return target


def run_ps(script: str) -> None:
    subprocess.run(["powershell", "-NoProfile", "-Command", script], check=False)


# ---------- notify ----------

def notify_command() -> str:
    if WINDOWS:
        return f'powershell -NoProfile -ExecutionPolicy Bypass -File "{(DEST / "notify" / "notify.ps1").as_posix()}"'
    return f'{PY} "{(DEST / "notify" / "notify.py").as_posix()}"'


FOCUS_KEY = r"Software\Classes\claude-focus"


def register_focus_protocol() -> None:
    """Windows: clicking a toast opens claude-focus:..., which focus.pyw handles."""
    import winreg
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    if not pythonw.exists():
        print("  ! pythonw.exe not found; clicking a notification won't focus the session")
        return
    command = f'"{pythonw}" "{DEST / "notify" / "focus.pyw"}" "%1"'
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, FOCUS_KEY) as key:
        winreg.SetValueEx(key, "", 0, winreg.REG_SZ, "URL:Claude Code focus")
        winreg.SetValueEx(key, "URL Protocol", 0, winreg.REG_SZ, "")
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, FOCUS_KEY + r"\shell\open\command") as key:
        winreg.SetValueEx(key, "", 0, winreg.REG_SZ, command)
    print(r"  + registered claude-focus: (click a notification to jump to its session)")


def unregister_focus_protocol() -> None:
    import winreg
    for sub in (r"\shell\open\command", r"\shell\open", r"\shell", ""):
        try:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, FOCUS_KEY + sub)
        except OSError:
            pass


def install_notify() -> None:
    copy_files("notify", ["notify.ps1", "focus.pyw"] if WINDOWS else ["notify.py"])
    if WINDOWS:
        register_focus_protocol()
    if sys.platform.startswith("linux") and not shutil.which("notify-send"):
        print("  ! notify-send not found; install libnotify (e.g. apt install libnotify-bin)")
    hook = {"hooks": [{"type": "command", "command": notify_command(), "timeout": 15}]}

    def change(data):
        remove_hooks(data, NOTIFY_MARKERS)
        hooks = data.setdefault("hooks", {})
        for event in NOTIFY_EVENTS:
            hooks.setdefault(event, []).append(json.loads(json.dumps(hook)))

    for d in config_dirs():
        edit_settings(d, change)


def uninstall_notify() -> None:
    for d in config_dirs():
        edit_settings(d, lambda data: remove_hooks(data, NOTIFY_MARKERS))
    if WINDOWS:
        unregister_focus_protocol()
    shutil.rmtree(DEST / "notify", ignore_errors=True)


# ---------- statusline ----------

def install_statusline() -> None:
    copy_files("statusline", ["statusline.py"])
    command = f'{PY} "{(DEST / "statusline" / "statusline.py").as_posix()}"'

    def change(data):
        old = (data.get("statusLine") or {}).get("command", "")
        if old and not is_ours(old, STATUSLINE_MARKERS):
            print(f"    replacing existing statusLine: {old}")
        data["statusLine"] = {"type": "command", "command": command}

    for d in config_dirs():
        edit_settings(d, change)


def uninstall_statusline() -> None:
    def change(data):
        if is_ours((data.get("statusLine") or {}).get("command", ""), STATUSLINE_MARKERS):
            del data["statusLine"]

    for d in config_dirs():
        edit_settings(d, change)
    shutil.rmtree(DEST / "statusline", ignore_errors=True)


# ---------- switch ----------

WIN_BIN = DEST / "bin"
UNIX_LINK = HOME / ".local" / "bin" / "switch"
PS_PATH = "$d = '{d}'; $p = [string][Environment]::GetEnvironmentVariable('Path', 'User'); $parts = $p -split ';' | Where-Object {{ $_ }}; "


def install_switch(add_path: bool) -> None:
    if MACOS:
        print("  ! note: on macOS Claude Code keeps credentials in the Keychain, not ~/.claude/.credentials.json,")
        print("    so 'switch' has nothing to swap there.")
    script = copy_files("switch", ["switch.py"]) / "switch.py"
    if WINDOWS:
        WIN_BIN.mkdir(parents=True, exist_ok=True)
        (WIN_BIN / "switch.cmd").write_text(f'@{PY} "%~dp0..\\switch\\switch.py" %*\r\n', encoding="ascii")
        print(f"  + {WIN_BIN / 'switch.cmd'}")
        if add_path:
            run_ps(PS_PATH.format(d=WIN_BIN) +
                   "if ($parts -notcontains $d) { [Environment]::SetEnvironmentVariable('Path', (($parts + $d) -join ';'), 'User'); "
                   "'  + added ' + $d + ' to your PATH (open a new terminal)' }")
    else:
        UNIX_LINK.parent.mkdir(parents=True, exist_ok=True)
        if UNIX_LINK.is_symlink() or UNIX_LINK.exists():
            UNIX_LINK.unlink()
        UNIX_LINK.symlink_to(script)
        print(f"  + {UNIX_LINK} -> {script}")
        if str(UNIX_LINK.parent) not in os.environ.get("PATH", "").split(os.pathsep):
            print(f'  ! add to your shell profile: export PATH="$HOME/.local/bin:$PATH"')


def uninstall_switch() -> None:
    if WINDOWS:
        shutil.rmtree(WIN_BIN, ignore_errors=True)
        run_ps(PS_PATH.format(d=WIN_BIN) +
               "if ($parts -contains $d) { [Environment]::SetEnvironmentVariable('Path', (($parts | Where-Object { $_ -ne $d }) -join ';'), 'User'); "
               "'  - removed ' + $d + ' from your PATH' }")
    elif UNIX_LINK.is_symlink():
        UNIX_LINK.unlink()
    shutil.rmtree(DEST / "switch", ignore_errors=True)


# ---------- main ----------

def pick_interactively() -> tuple[list[str], bool]:
    names = list(TOOLS)
    print("claude-tools\n")
    for i, name in enumerate(names, 1):
        print(f"  {i}. {name:<11} {TOOLS[name]}")
    answer = input("\nNumbers to install (e.g. '1 2'), Enter = all, 'u' = uninstall: ").strip().lower()
    if answer.startswith("u"):
        rest = answer[1:].split()
        return ([names[int(x) - 1] for x in rest] if rest else names), True
    if not answer:
        return names, False
    return [names[int(x) - 1] for x in answer.replace(",", " ").split()], False


def main() -> None:
    parser = argparse.ArgumentParser(description="Install claude-tools")
    parser.add_argument("tools", nargs="*", help=f"tools to (un)install: {', '.join(TOOLS)}")
    parser.add_argument("--all", action="store_true", help="install every tool")
    parser.add_argument("--uninstall", action="store_true", help="remove the named tools (all if none named)")
    parser.add_argument("--no-path", action="store_true", help="don't change PATH (switch, Windows)")
    args = parser.parse_args()
    unknown = [t for t in args.tools if t not in TOOLS]
    if unknown:
        parser.error(f"unknown tool(s): {', '.join(unknown)} (choose from {', '.join(TOOLS)})")

    if args.tools or args.all or args.uninstall:
        tools, uninstall = (args.tools or list(TOOLS)), args.uninstall
    else:
        try:
            tools, uninstall = pick_interactively()
        except (ValueError, IndexError):
            sys.exit("Invalid selection")

    for tool in dict.fromkeys(tools):
        print(f"\n{'Uninstalling' if uninstall else 'Installing'} {tool}")
        if uninstall:
            {"notify": uninstall_notify, "statusline": uninstall_statusline, "switch": uninstall_switch}[tool]()
        elif tool == "switch":
            install_switch(not args.no_path)
        else:
            {"notify": install_notify, "statusline": install_statusline}[tool]()
    print("\nDone. Restart open Claude Code sessions (or run /hooks once) to pick up the changes.")


if __name__ == "__main__":
    main()
