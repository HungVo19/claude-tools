#!/usr/bin/env python3
"""Install or uninstall claude-tools: notify, statusline, switch, telegram.

    python install.py                      interactive menu
    python install.py notify statusline    install the named tools
    python install.py --all                install everything
    python install.py --uninstall [tools]  remove the named tools (default: all)
    python install.py --uninstall --purge telegram   also delete telegram-data/

Tools are copied to ~/.claude-tools/<tool>/ and wired into the settings.json of
every Claude config dir found: ~/.claude, $CLAUDE_CONFIG_DIR, and the account
dirs under ~/.claude-swap-backup/sessions/. Each changed settings.json gets a
.bak copy first. Re-running is safe: entries are replaced, never duplicated.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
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
def _real_python_on_path() -> bool:
    """A python.exe on PATH that isn't the Microsoft Store stub (which only offers
    to install Python, and is all a fresh machine with the py launcher may have)."""
    found = shutil.which("python")
    return bool(found) and "windowsapps" not in (part.lower() for part in Path(found).parts)


if WINDOWS:
    PY = "python" if _real_python_on_path() else "py -3"
else:
    PY = "python3"

TOOLS = {
    "notify": "Desktop notification when a Claude Code session is waiting for you",
    "statusline": "Status line: model, account, 5h/7d usage",
    "switch": "'switch' command to swap Claude accounts",
    "telegram": "Telegram bridge: session cards, replies and permission prompts on your phone",
}
# Commands containing these belong to us (old D:/claude-notify paths included, to migrate them).
NOTIFY_MARKERS = ("/.claude-tools/notify/", "claude-notify/notify.")
STATUSLINE_MARKERS = ("/.claude-tools/statusline/statusline.py",)  # the only path we ever wrote
NOTIFY_EVENTS = ("Stop", "Notification")
TELEGRAM_MARKERS = ("/.claude-tools/telegram/",)
TELEGRAM_EVENTS = ("SessionStart", "SessionEnd", "Stop", "Notification", "UserPromptSubmit",
                   "PostToolUse", "PostToolUseFailure", "PermissionRequest")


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


_BACKED_UP: set[str] = set()  # settings.json paths already copied to .bak in this run


def edit_settings(config_dir: Path, change) -> bool:
    """Apply change to config_dir/settings.json. False when the file was skipped (invalid JSON)."""
    path = config_dir / "settings.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else {}
    except ValueError as e:
        print(f"  ! skipped {path}: not valid JSON ({e})")
        return False
    before = json.dumps(data, sort_keys=True)
    change(data)
    if json.dumps(data, sort_keys=True) == before:
        print(f"  = {path} (no change)")
        return True
    key = os.path.normcase(str(path))
    if path.exists() and key not in _BACKED_UP:
        shutil.copy2(path, path.with_name("settings.json.bak"))
    _BACKED_UP.add(key)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"  + {path}")
    return True


def is_ours(hook, markers) -> bool:
    """hook is a settings.json hook entry (dict) or a bare command string."""
    if isinstance(hook, dict):
        parts = [hook.get("command", "")] + list(hook.get("args") or [])
        text = " ".join(p for p in parts if isinstance(p, str))
    else:
        text = str(hook or "")
    text = text.replace("\\", "/")
    return any(m in text for m in markers)


def remove_hooks(data: dict, markers) -> None:
    hooks = data.get("hooks")
    if not isinstance(hooks, dict):
        return
    for event in list(hooks):
        groups = []
        for group in hooks[event]:
            group["hooks"] = [h for h in group.get("hooks", []) if not is_ours(h, markers)]
            if group["hooks"]:
                groups.append(group)
        if groups:
            hooks[event] = groups
        else:
            del hooks[event]
    if not hooks:
        del data["hooks"]


def slots(data: dict, markers) -> dict:
    """Per event, how many surviving groups precede our first group (so a re-install keeps its position)."""
    out = {}
    for event, groups in (data.get("hooks") or {}).items():
        kept = 0
        for g in groups:
            hs = g.get("hooks", [])
            if any(is_ours(h, markers) for h in hs):
                out[event] = kept
                break
            kept += 1
    return out


def add_group(data: dict, event: str, group: dict, slot: int | None) -> None:
    groups = data.setdefault("hooks", {}).setdefault(event, [])
    groups.insert(len(groups) if slot is None else min(slot, len(groups)), group)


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
    if os.environ.get("CT_SKIP_REGISTRY") == "1":  # tests: never touch the real HKCU key
        return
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
    if os.environ.get("CT_SKIP_REGISTRY") == "1":
        return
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
        at = slots(data, NOTIFY_MARKERS)
        remove_hooks(data, NOTIFY_MARKERS)
        for event in NOTIFY_EVENTS:
            add_group(data, event, json.loads(json.dumps(hook)), at.get(event))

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
UNIX_BIN = HOME / ".local" / "bin"
PS_PATH = "$d = '{d}'; $p = [string][Environment]::GetEnvironmentVariable('Path', 'User'); $parts = $p -split ';' | Where-Object {{ $_ }}; "


def add_shim(name: str, body: str, add_path: bool) -> None:
    """Windows: write bin/<name>.cmd with text `body`. Unix: symlink ~/.local/bin/<name> to the path `body`."""
    if WINDOWS:
        WIN_BIN.mkdir(parents=True, exist_ok=True)
        (WIN_BIN / f"{name}.cmd").write_text(body, encoding="ascii", newline="")
        print(f"  + {WIN_BIN / (name + '.cmd')}")
        if add_path:
            run_ps(PS_PATH.format(d=WIN_BIN) +
                   "if ($parts -notcontains $d) { [Environment]::SetEnvironmentVariable('Path', (($parts + $d) -join ';'), 'User'); "
                   "'  + added ' + $d + ' to your PATH (open a new terminal)' }")
    else:
        link, target = UNIX_BIN / name, Path(body)
        link.parent.mkdir(parents=True, exist_ok=True)
        if link.is_symlink() or link.exists():
            if not _our_link(link):  # the user's own command of that name: never replace it
                print(f"  ! {link} already exists and isn't ours; left it alone (run {target} directly)")
                return
            link.unlink()
        link.symlink_to(target)
        print(f"  + {link} -> {target}")
        if str(link.parent) not in os.environ.get("PATH", "").split(os.pathsep):
            print('  ! add to your shell profile: export PATH="$HOME/.local/bin:$PATH"')


def remove_shim(name: str, touch_path: bool) -> None:
    """Remove only this tool's shim; drop bin/ (and its PATH entry) once it is empty."""
    if WINDOWS:
        (WIN_BIN / f"{name}.cmd").unlink(missing_ok=True)
        if WIN_BIN.is_dir() and not any(WIN_BIN.iterdir()):
            WIN_BIN.rmdir()
            if touch_path:
                run_ps(PS_PATH.format(d=WIN_BIN) +
                       "if ($parts -contains $d) { [Environment]::SetEnvironmentVariable('Path', (($parts | Where-Object { $_ -ne $d }) -join ';'), 'User'); "
                       "'  - removed ' + $d + ' from your PATH' }")
    else:
        link = UNIX_BIN / name
        if _our_link(link):
            link.unlink()


def _our_link(link: Path) -> bool:
    """True when link is a symlink pointing into ~/.claude-tools (a shim we made)."""
    if not link.is_symlink():
        return False
    try:
        target = Path(os.readlink(link))
    except OSError:
        return False
    if not target.is_absolute():
        target = link.parent / target
    t, d = (os.path.normcase(os.path.abspath(x)) for x in (target, DEST))
    return t.startswith(d.rstrip(os.sep) + os.sep)


def cmd_shim(tool: str, script: str) -> str:
    return f'@{PY} "%~dp0..\\{tool}\\{script}" %*\r\n'


def install_switch(add_path: bool) -> None:
    if MACOS:
        print("  ! note: on macOS Claude Code keeps credentials in the Keychain, not ~/.claude/.credentials.json,")
        print("    so 'switch' has nothing to swap there.")
    script = copy_files("switch", ["switch.py"]) / "switch.py"
    add_shim("switch", cmd_shim("switch", "switch.py") if WINDOWS else str(script), add_path)


def uninstall_switch(touch_path: bool = True) -> None:
    remove_shim("switch", touch_path)
    shutil.rmtree(DEST / "switch", ignore_errors=True)


# ---------- telegram ----------

DATA_DIR = DEST / "telegram-data"


def real_python() -> str:
    """The real interpreter, not a venv redirector, so the hook's parent process is claude."""
    return Path(getattr(sys, "_base_executable", None) or sys.executable).as_posix()


def current_sid() -> str | None:
    # Never %USERNAME%: on a domain machine it can resolve to the computer account.
    try:
        # whoami writes the OEM code page; decode bytes ourselves so a non-ASCII name can't raise.
        out = subprocess.run(["whoami", "/user", "/fo", "csv", "/nh"], capture_output=True, timeout=15).stdout
        sid = out.decode("ascii", "replace").strip().split(",")[1].strip().strip('"')
        return sid if sid.startswith("S-") else None
    except (OSError, subprocess.SubprocessError, ValueError, IndexError, AttributeError):
        return None


def ensure_data_dir() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if not WINDOWS:
        DATA_DIR.chmod(0o700)
        return
    marker = DATA_DIR / ".acl-ok"
    if marker.exists():
        return  # ACL already applied once; never re-ACL
    sid = current_sid()
    if not sid:
        print(f"  ! could not determine your SID; {DATA_DIR} keeps default permissions (retried on next install)")
        return
    try:
        r = subprocess.run(["icacls", str(DATA_DIR), "/inheritance:r", "/grant:r", f"*{sid}:(OI)(CI)F"],
                           capture_output=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        r = None
    if r is None or r.returncode != 0:
        print(f"  ! icacls failed on {DATA_DIR}; check its permissions (retried on next install)")
        return
    marker.write_text("", encoding="ascii")


# ---------- telegram plugin (runs monitor.py once per session) ----------

MARKETPLACE, PLUGIN = "ct-local", "tg-bridge"
PLUGIN_ID = f"{PLUGIN}@{MARKETPLACE}"
CLI_TIMEOUT = 60
_CLI_WARNED = False  # "claude not on PATH" is printed once per run


def _bash_dq(text: str) -> str:
    """Escape text for use inside double quotes in bash (the monitor command runs under Git Bash)."""
    for ch in ("\\", '"', "$", "`"):
        text = text.replace(ch, "\\" + ch)
    return text


LAUNCHER = "run-monitor.sh"  # next to monitor.py; rewritten by every install


def launcher_text(code: Path) -> str:
    python, monitor = _bash_dq(real_python()), _bash_dq((code / "monitor.py").as_posix())
    return ("#!/bin/sh\n# Written by install.py on every install: which Python runs the Telegram monitor.\n"
            "# Git Bash may start this script from a short-lived fork, cutting the Windows parent\n"
            "# chain; the parent shell's Windows pid lets the monitor still find its claude.\n"
            'CT_MONITOR_SHELL_PID="$(cat "/proc/$PPID/winpid" 2>/dev/null)"\n'
            "export CT_MONITOR_SHELL_PID\n"
            f'exec "{python}" "{monitor}"\n')


def write_monitor_launcher(code: Path, old: str | None) -> bool:
    """Write code/run-monitor.sh (LF), which the plugin's monitor runs under Git Bash. Claude Code
    caches the plugin, so the Python path lives here, not in monitors.json. Prints only when the
    content differs from `old` (the previous install's). True when it changed."""
    text = launcher_text(code)
    path = code / LAUNCHER
    path.write_text(text, encoding="utf-8", newline="\n")
    if not WINDOWS:
        path.chmod(path.stat().st_mode | stat.S_IXUSR)
    if text == old:
        return False
    print(f"  + {path}")
    return True


def fill_monitor_template(code: Path) -> None:
    """Point the installed plugin's monitor at the installed launcher (the repo copy keeps the {{...}} template).
    The command holds no Python path, so a cached copy of the plugin never goes stale."""
    path = code / "marketplace" / PLUGIN / "monitors" / "monitors.json"
    launcher = _bash_dq((code / LAUNCHER).as_posix())
    monitors = json.loads(path.read_text(encoding="utf-8"))
    for m in monitors:
        m["command"] = m["command"].replace("{{LAUNCHER}}", launcher)
    path.write_text(json.dumps(monitors, indent=2) + "\n", encoding="utf-8")


def _cli_env(config_dir: Path) -> dict:
    """Environment for the claude CLI acting on config_dir, minus the variables that mark a nested session."""
    env = {k: v for k, v in os.environ.items() if k != "CLAUDECODE" and not k.startswith("CLAUDE_CODE_")}
    if os.path.normcase(os.path.abspath(config_dir)) == os.path.normcase(os.path.abspath(HOME / ".claude")):
        env.pop("CLAUDE_CONFIG_DIR", None)
    else:
        env["CLAUDE_CONFIG_DIR"] = str(config_dir)
    return env


def _claude() -> str | None:
    """Path of the claude CLI, or None when tests skip it or it is missing (warned once per run)."""
    global _CLI_WARNED
    if os.environ.get("CT_SKIP_PLUGIN_CLI") == "1":  # tests: never touch real plugin records
        return None
    exe = shutil.which("claude")
    if not exe and not _CLI_WARNED:
        _CLI_WARNED = True
        print("  ! 'claude' not found on PATH; the Telegram monitor plugin was not (un)registered."
              " Re-run the installer once claude is installed.")
    return exe


def _cli(exe: str, config_dir: Path, *args: str) -> subprocess.CompletedProcess:
    """Run one claude CLI command. Raises OSError/SubprocessError; never waits on a prompt."""
    # cwd = home, so the current project's .claude/settings*.json can't leak in.
    return subprocess.run([exe, *args], env=_cli_env(config_dir), cwd=str(HOME), stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=CLI_TIMEOUT)


def _last_line(r: subprocess.CompletedProcess) -> str:
    lines = ((r.stderr or "") + "\n" + (r.stdout or "")).strip().splitlines()
    return lines[-1].strip() if lines else f"exit code {r.returncode}"


def _cli_ok(exe: str, config_dir: Path, *args: str) -> str:
    r = _cli(exe, config_dir, *args)
    if r.returncode != 0:
        raise subprocess.SubprocessError(_last_line(r))
    return r.stdout or ""


_ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


def _json_list(out: str) -> list:
    """The JSON array in a --json output, tolerating ANSI codes and notice lines before it. Raises ValueError."""
    out = _ANSI.sub("", out or "").strip()
    if not out:
        return []
    try:
        data = json.loads(out)
    except ValueError:
        lines, data = out.splitlines(), None
        for i, line in enumerate(lines):  # a notice like "[warn] ..." also starts with "["
            if line.lstrip().startswith("["):
                try:
                    data = json.loads("\n".join(lines[i:]))
                    break
                except ValueError:
                    continue
        if data is None:
            raise ValueError("no JSON array in --json output")
    if not isinstance(data, list):
        raise ValueError("unexpected --json output")
    return data


def _same_path(a: str, b: Path) -> bool:
    return os.path.normcase(os.path.normpath(a)) == os.path.normcase(os.path.normpath(str(b)))


def plugin_version() -> str | None:
    try:
        data = json.loads((REPO / "telegram" / "marketplace" / PLUGIN / ".claude-plugin" / "plugin.json")
                          .read_text(encoding="utf-8"))
        return data.get("version")
    except (OSError, ValueError, AttributeError):
        return None


def register_plugin(config_dir: Path) -> None:
    """Add the ct-local marketplace and install tg-bridge in config_dir, unless already installed and enabled.
    An enabled copy of an older version (1.0.0 baked the Python path into its cached monitors.json) is updated."""
    exe = _claude()
    if not exe:
        return
    source = DEST / "telegram" / "marketplace"
    try:
        plugins = _json_list(_cli_ok(exe, config_dir, "plugin", "list", "--json"))
        ours = [p for p in plugins if isinstance(p, dict) and p.get("id") == PLUGIN_ID
                and p.get("scope", "user") == "user"]
        enabled = [p for p in ours if p.get("enabled") is True]
        if enabled:
            ver = plugin_version()
            if ver and any(isinstance(p.get("version"), str) and p["version"] != ver for p in enabled):
                _cli_ok(exe, config_dir, "plugin", "marketplace", "update", MARKETPLACE)
                _cli_ok(exe, config_dir, "plugin", "update", "--scope", "user", PLUGIN_ID)
                print(f"  + plugin {PLUGIN} updated to {ver} in {config_dir}")
            return
        if ours:  # installed but disabled: enable it, no add/install
            _cli_ok(exe, config_dir, "plugin", "enable", "--scope", "user", PLUGIN_ID)
            print(f"  + plugin {PLUGIN} re-enabled in {config_dir}")
            return
        for m in _json_list(_cli_ok(exe, config_dir, "plugin", "marketplace", "list", "--json")):
            if isinstance(m, dict) and m.get("name") == MARKETPLACE and not _same_path(str(m.get("path", "")), source):
                _cli_ok(exe, config_dir, "plugin", "marketplace", "remove", MARKETPLACE)  # added from another folder
        _cli_ok(exe, config_dir, "plugin", "marketplace", "add", str(source))  # a no-op when already added here
        _cli_ok(exe, config_dir, "plugin", "install", "--scope", "user", PLUGIN_ID)
    except (OSError, ValueError, TypeError, subprocess.SubprocessError) as e:
        print(f"  ! plugin {PLUGIN} not registered in {config_dir}: {e}")
        return
    print(f"  + plugin {PLUGIN} in {config_dir}")


def prune_plugin_keys(data: dict) -> None:
    """Drop the plugin keys the CLI leaves behind as exactly {} after uninstall."""
    for key in ("enabledPlugins", "extraKnownMarketplaces"):
        if key in data and data[key] == {}:
            del data[key]


def unregister_plugin(config_dir: Path) -> None:
    """Uninstall tg-bridge and remove the ct-local marketplace from config_dir; already gone is fine."""
    exe = _claude()
    if not exe:
        return
    for args in (("plugin", "uninstall", "--scope", "user", PLUGIN_ID),
                 ("plugin", "marketplace", "remove", MARKETPLACE)):
        try:
            r = _cli(exe, config_dir, *args)
            if r.returncode == 0 or "not found" in (r.stdout or "") + (r.stderr or ""):
                continue  # removed, or was never there
            msg = _last_line(r)
        except (OSError, subprocess.SubprocessError) as e:
            msg = str(e)
        print(f"  ! {' '.join(args)} failed in {config_dir}: {msg}")


COPY_SKIP = ("__pycache__", "*.pyc", "*.env", "projects.json", "backup.json",
             ".credentials.json", "telegram-data")


def _gitignored(src: Path) -> set[Path]:
    """Files and folders under src that .gitignore excludes; empty when src is not
    in a git checkout (an unzipped copy, which already left them out) or git is missing."""
    try:
        # only this repo's own rules: an unzipped copy inside some other checkout
        # must not lose files to that checkout's .gitignore
        top = subprocess.run(["git", "-C", str(src), "rev-parse", "--show-toplevel"],
                             capture_output=True, text=True, timeout=30)
        if top.returncode != 0 or not top.stdout.strip()                 or Path(top.stdout.strip()).resolve() != src.resolve().parent:  # repo/<tool>
            return set()
        r = subprocess.run(["git", "-C", str(src), "ls-files", "-z", "--others", "--ignored",
                            "--exclude-standard", "--directory", "--", "."],
                           capture_output=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return set()
    if r.returncode != 0:
        return set()
    return {(src / n.rstrip("/")).resolve()
            for n in r.stdout.decode("utf-8", "replace").split("\0") if n}


def copy_tree(src: Path, dst: Path) -> None:
    """Copy a tool's folder, leaving out secrets, caches and anything gitignored."""
    skip = shutil.ignore_patterns(*COPY_SKIP)
    ignored = _gitignored(src)

    def ignore(folder, names):
        here = Path(folder).resolve()
        return set(skip(folder, names)) | {n for n in names if here / n in ignored}

    shutil.copytree(src, dst, dirs_exist_ok=True, ignore=ignore)


def replace_tree(src: Path, dst: Path, keep: tuple = ()) -> None:
    """Copy src over dst in place, then drop files the new copy doesn't have.
    Never deletes dst first: running sessions' hooks point at files in it, and a
    missing hook script makes Python exit 2, which Claude Code treats as blocking."""
    copy_tree(src, dst)
    fresh = set()
    for folder, _, names in os.walk(src):
        rel = Path(folder).relative_to(src)
        fresh.update(rel / n for n in names)
    for folder, dirs, names in os.walk(dst, topdown=False):
        rel = Path(folder).relative_to(dst)
        for n in names:
            if rel / n not in fresh and (rel / n).as_posix() not in keep:
                try:
                    (Path(folder) / n).unlink()
                except OSError:
                    pass
        try:
            Path(folder).rmdir()  # only when empty
        except OSError:
            pass


def _tree_digest(root: Path) -> "dict | None":
    """Relative path -> content hash of every file under root; None when root is missing."""
    if not root.is_dir():
        return None
    out = {}
    for p in sorted(root.rglob("*")):
        try:
            if "__pycache__" in p.parts or p.suffix == ".pyc":
                continue  # written by running hooks and monitors; copy_tree never copies them
            if p.is_file():
                out[p.relative_to(root).as_posix()] = hashlib.sha256(p.read_bytes()).hexdigest()
        except OSError:
            pass
    return out


def install_telegram(add_path: bool) -> None:
    code = DEST / "telegram"
    before = _tree_digest(code)
    try:
        old_launcher = (code / LAUNCHER).read_text(encoding="utf-8")
    except (OSError, ValueError):
        old_launcher = None
    replace_tree(REPO / "telegram", code, keep=(LAUNCHER,))  # user data lives in telegram-data
    write_monitor_launcher(code, old_launcher)
    fill_monitor_template(code)
    if before and "tg.py" in before and before != _tree_digest(code):  # was installed (not an uninstall stub)
        print("  ! telegram: restart open Claude Code sessions; until then replies wait in the outbox")
    ensure_data_dir()
    if not WINDOWS:
        (code / "tg.py").chmod((code / "tg.py").stat().st_mode | stat.S_IXUSR)
    add_shim("tg", cmd_shim("telegram", "tg.py") if WINDOWS else str(code / "tg.py"), add_path)
    python, script = real_python(), (code / "hook.py").as_posix()

    def change(data):
        at = slots(data, TELEGRAM_MARKERS)
        remove_hooks(data, TELEGRAM_MARKERS)
        for event in TELEGRAM_EVENTS:
            entry = {"type": "command", "command": python, "args": [script],
                     "timeout": 86400 if event == "PermissionRequest" else 15}
            if event != "Stop":
                entry["onFailure"] = "continue"
            add_group(data, event, {"hooks": [entry]}, at.get(event))

    for d in config_dirs():
        if edit_settings(d, change):  # skipped (invalid JSON): leave the CLI out of it too
            register_plugin(d)  # after the settings edit, so our .bak holds the user's original


STUB_HOOK = ("# Left by install.py --uninstall: sessions started before the uninstall still\n"
             "# run this hook until they restart. It does nothing. Safe to delete.\n")


def uninstall_telegram(purge: bool, touch_path: bool = True) -> None:
    for d in config_dirs():
        if edit_settings(d, lambda data: remove_hooks(data, TELEGRAM_MARKERS)):
            unregister_plugin(d)
            edit_settings(d, prune_plugin_keys)  # the CLI leaves both keys behind as {}
    remove_shim("tg", touch_path)
    code = DEST / "telegram"
    shutil.rmtree(code, ignore_errors=True)
    # Sessions started before this keep calling hook.py until restarted; a missing
    # script would exit 2 and block their Stop. Leave a stub that exits 0.
    try:
        code.mkdir(parents=True, exist_ok=True)
        (code / "hook.py").write_text(STUB_HOOK, encoding="utf-8", newline="\n")
        print(f"  = left a no-op {code / 'hook.py'} for sessions still running (safe to delete)")
    except OSError:
        pass
    if purge:
        shutil.rmtree(DATA_DIR, ignore_errors=True)
        print(f"  - purged {DATA_DIR}")
    elif DATA_DIR.is_dir():
        print(f"  = kept {DATA_DIR} (use --purge to delete)")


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
    parser.add_argument("--no-path", action="store_true", help="don't change PATH (switch/tg shims, Windows)")
    parser.add_argument("--purge", action="store_true", help="with --uninstall telegram: also delete telegram-data/")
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
        if tool == "telegram" and not uninstall and not WINDOWS:
            print("\ntelegram: Windows only for now (see telegram/README.md); skipped")
            continue
        print(f"\n{'Uninstalling' if uninstall else 'Installing'} {tool}")
        if uninstall:
            if tool == "switch":
                uninstall_switch(not args.no_path)
            elif tool == "telegram":
                uninstall_telegram(args.purge, not args.no_path)
            else:
                {"notify": uninstall_notify, "statusline": uninstall_statusline}[tool]()
        elif tool == "switch":
            install_switch(not args.no_path)
        elif tool == "telegram":
            install_telegram(not args.no_path)
        else:
            {"notify": install_notify, "statusline": install_statusline}[tool]()
    print("\nDone. Restart open Claude Code sessions (or run /hooks once) to pick up the changes.")


if __name__ == "__main__":
    main()
