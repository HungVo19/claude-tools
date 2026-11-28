"""Bring a Claude Code session's terminal window to the front (Windows).

Run by the claude-focus: URL protocol when a notify toast is clicked:
    pythonw focus.pyw "claude-focus:<claude pid>/<fallback hwnd>"

Finds the console that the claude process is attached to. In Windows Terminal
that is a hidden PseudoConsoleWindow owned by the terminal window; in the classic
console it is the window itself. If neither is visible (e.g. VS Code), it falls
back to the hwnd the hook found by walking parent processes.
"""
import ctypes
import re
import sys
from ctypes import wintypes as w

kernel32 = ctypes.windll.kernel32
user32 = ctypes.windll.user32
kernel32.GetConsoleWindow.restype = w.HWND
user32.GetAncestor.restype = w.HWND
user32.GetAncestor.argtypes = [w.HWND, w.UINT]
for name in ("IsWindow", "IsWindowVisible", "IsIconic", "SetForegroundWindow", "BringWindowToTop"):
    getattr(user32, name).argtypes = [w.HWND]
user32.ShowWindow.argtypes = [w.HWND, ctypes.c_int]
GA_ROOTOWNER, SW_RESTORE, VK_MENU, KEYEVENTF_KEYUP = 3, 9, 0x12, 2


def console_window(pid: int):
    kernel32.FreeConsole()
    if not kernel32.AttachConsole(pid):
        return None
    hwnd = kernel32.GetConsoleWindow()
    kernel32.FreeConsole()
    return user32.GetAncestor(hwnd, GA_ROOTOWNER) if hwnd else None


def main() -> None:
    match = re.search(r"(\d+)/(\d+)", sys.argv[1] if len(sys.argv) > 1 else "")
    if not match:
        return
    pid, fallback = int(match.group(1)), int(match.group(2))
    hwnd = console_window(pid) if pid else None
    if not (hwnd and user32.IsWindowVisible(hwnd)):
        hwnd = fallback or None
    if not (hwnd and user32.IsWindow(hwnd)):
        return
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, SW_RESTORE)
    # A tap of Alt lets this background process take the foreground.
    user32.keybd_event(VK_MENU, 0, 0, 0)
    user32.keybd_event(VK_MENU, 0, KEYEVENTF_KEYUP, 0)
    user32.BringWindowToTop(hwnd)
    user32.SetForegroundWindow(hwnd)


main()
