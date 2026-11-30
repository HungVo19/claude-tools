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
    _k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    _k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]

    _QUERY_LIMITED = 0x1000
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


def start_time(pid):
    """Creation FILETIME of pid as an int, or None."""
    if not _WIN:
        return None
    h = _k32.OpenProcess(_QUERY_LIMITED, False, pid)
    if not h:
        return None
    try:
        c, e, k, u = (wintypes.FILETIME() for _ in range(4))
        if not _k32.GetProcessTimes(h, c, e, k, u):
            return None
        return (c.dwHighDateTime << 32) | c.dwLowDateTime
    finally:
        _k32.CloseHandle(h)


def is_alive(pid, start):
    st = start_time(pid)
    return st is not None and st == start


def _parent_map():
    snap = _k32.CreateToolhelp32Snapshot(_TH32CS_SNAPPROCESS, 0)
    if not snap or snap == _INVALID:
        return {}
    out = {}
    try:
        pe = _PE32()
        pe.dwSize = ctypes.sizeof(_PE32)
        ok = _k32.Process32FirstW(snap, ctypes.byref(pe))
        while ok:
            out[pe.th32ProcessID] = pe.th32ParentProcessID
            ok = _k32.Process32NextW(snap, ctypes.byref(pe))
    finally:
        _k32.CloseHandle(snap)
    return out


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
