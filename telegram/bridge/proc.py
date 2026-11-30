"""Windows process helpers via ctypes. On other platforms: None / []."""
import sys

_WIN = sys.platform == "win32"

if _WIN:
    import ctypes
    from ctypes import wintypes

    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _k32.OpenProcess.restype = wintypes.HANDLE
    _k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    _k32.CloseHandle.argtypes = [wintypes.HANDLE]
    _k32.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
    _k32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    _k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    _k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]

    _QUERY_LIMITED = 0x1000
    _STILL_ACTIVE = 259
    _TH32CS_SNAPPROCESS = 0x2
    _INVALID = wintypes.HANDLE(-1).value

    class _PE32(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD), ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", wintypes.LONG),
            ("dwFlags", wintypes.DWORD), ("szExeFile", wintypes.WCHAR * 260),
        ]

    _k32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PE32)]
    _k32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PE32)]


def _filetime(h):
    c, e, k, u = (wintypes.FILETIME() for _ in range(4))
    if not _k32.GetProcessTimes(h, c, e, k, u):
        return None
    return (c.dwHighDateTime << 32) | c.dwLowDateTime


def start_time(pid):
    """Creation FILETIME of pid as an int, or None."""
    if not _WIN or not isinstance(pid, int) or isinstance(pid, bool):
        return None
    h = _k32.OpenProcess(_QUERY_LIMITED, False, pid)
    if not h:
        return None
    try:
        return _filetime(h)
    finally:
        _k32.CloseHandle(h)


def is_alive(pid, start):
    """True while pid is running and was created at `start`. Checks the exit code
    too: a process object lingers while anyone holds a handle to it, and
    GetProcessTimes still answers for it then. One OpenProcess for both reads."""
    if not _WIN or not isinstance(pid, int) or isinstance(pid, bool) or start is None:
        return False
    h = _k32.OpenProcess(_QUERY_LIMITED, False, pid)
    if not h:
        return False
    try:
        if _filetime(h) != start:
            return False
        code = wintypes.DWORD()
        if not _k32.GetExitCodeProcess(h, ctypes.byref(code)):
            return True  # unknown is not "gone"
        return code.value == _STILL_ACTIVE
    finally:
        _k32.CloseHandle(h)


def _snapshot():
    """[(pid, parent pid, image name)] for every process."""
    snap = _k32.CreateToolhelp32Snapshot(_TH32CS_SNAPPROCESS, 0)
    if not snap or snap == _INVALID:
        return []
    out = []
    try:
        pe = _PE32()
        pe.dwSize = ctypes.sizeof(_PE32)
        ok = _k32.Process32FirstW(snap, ctypes.byref(pe))
        while ok:
            out.append((pe.th32ProcessID, pe.th32ParentProcessID, pe.szExeFile))
            ok = _k32.Process32NextW(snap, ctypes.byref(pe))
    finally:
        _k32.CloseHandle(snap)
    return out


def _parent_map():
    return {pid: ppid for pid, ppid, _ in _snapshot()}


def image_names():
    """{pid: image name} for every process, e.g. 'claude.exe'; {} on failure."""
    if not _WIN:
        return {}
    try:
        return {pid: name for pid, _, name in _snapshot()}
    except Exception:
        return {}


def _walk(pid, parents, start_fn, depth):
    """Follow parents upward. Stop when a parent is missing, repeated, or started
    after its child (its pid was reused by an unrelated process)."""
    out = []
    cur = pid
    child_start = start_fn(pid)
    seen = {pid}
    for _ in range(depth):
        cur = parents.get(cur)
        if not cur or cur in seen:
            break
        seen.add(cur)
        st = start_fn(cur)
        if st is None or (child_start is not None and st >= child_start):
            break
        out.append((cur, st))
        child_start = st
    return out


def ancestors(pid, depth=12):
    """(pid, start) pairs from the parent upward."""
    if not _WIN:
        return []
    try:
        parents = _parent_map()
    except Exception:
        return []
    return _walk(pid, parents, start_time, depth)
