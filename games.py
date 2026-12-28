"""Detecta qué juego está abierto mirando solo nombres de procesos y ventanas."""
import ctypes as C
import os
from ctypes import wintypes as W

_u = C.WinDLL("user32")
_k = C.WinDLL("kernel32")


class _ENTRY(C.Structure):
    _fields_ = [("size", W.DWORD), ("usage", W.DWORD), ("pid", W.DWORD), ("heap", C.c_size_t), ("module", W.DWORD),
                ("threads", W.DWORD), ("parent", W.DWORD), ("prio", W.LONG), ("flags", W.DWORD),
                ("exe", W.WCHAR * 260)]


_k.CreateToolhelp32Snapshot.restype = W.HANDLE
_k.CreateToolhelp32Snapshot.argtypes = [W.DWORD, W.DWORD]
_k.Process32FirstW.argtypes = _k.Process32NextW.argtypes = [W.HANDLE, C.POINTER(_ENTRY)]
_k.CloseHandle.argtypes = [W.HANDLE]
_u.GetForegroundWindow.restype = W.HWND
_u.GetWindowThreadProcessId.argtypes = [W.HWND, C.POINTER(W.DWORD)]
_u.IsWindowVisible.argtypes = [W.HWND]
_u.GetWindowTextW.argtypes = [W.HWND, W.LPWSTR, C.c_int]
_ENUM = C.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
_IGNORE = {"explorer.exe", "textinputhost.exe", "applicationframehost.exe", "systemsettings.exe",
           "shellexperiencehost.exe", "searchhost.exe", "startmenuexperiencehost.exe"}


def running():
    """{pid: ejecutable en minúsculas}"""
    snap = _k.CreateToolhelp32Snapshot(2, 0)
    out, entry = {}, _ENTRY(size=C.sizeof(_ENTRY))
    ok = _k.Process32FirstW(snap, C.byref(entry))
    while ok:
        out[entry.pid] = entry.exe.lower()
        ok = _k.Process32NextW(snap, C.byref(entry))
    _k.CloseHandle(snap)
    return out


def _pid(hwnd):
    pid = W.DWORD()
    _u.GetWindowThreadProcessId(hwnd, C.byref(pid))
    return pid.value


def foreground(procs):
    return procs.get(_pid(_u.GetForegroundWindow()), "")


def open_programs():
    """{ejecutable: título} de los programas con ventana visible."""
    procs, out = running(), {}

    def each(hwnd, _):
        title = C.create_unicode_buffer(120)
        pid = _pid(hwnd)
        if _u.IsWindowVisible(hwnd) and pid != os.getpid() and _u.GetWindowTextW(hwnd, title, 120):
            exe = procs.get(pid, "")
            if exe and exe not in _IGNORE:
                out.setdefault(exe, title.value)
        return True

    _u.EnumWindows(_ENUM(each), 0)
    return dict(sorted(out.items(), key=lambda item: item[1].lower()))
