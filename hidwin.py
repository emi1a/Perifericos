"""Acceso HID mínimo para Windows usando solo ctypes."""
import ctypes as C
import queue
import re
import threading
from ctypes import wintypes as W

_cm = C.WinDLL("cfgmgr32")
_hid = C.WinDLL("hid")
_k = C.WinDLL("kernel32", use_last_error=True)
_INVALID = C.c_void_p(-1).value
READ, WRITE = 0x80000000, 0x40000000


class _GUID(C.Structure):
    _fields_ = [("a", W.DWORD), ("b", W.WORD), ("c", W.WORD), ("d", C.c_ubyte * 8)]


_k.CreateFileW.restype = C.c_void_p
_k.CreateFileW.argtypes = [W.LPCWSTR, W.DWORD, W.DWORD, C.c_void_p, W.DWORD, W.DWORD, C.c_void_p]
_k.CloseHandle.argtypes = [C.c_void_p]
for _f in (_k.ReadFile, _k.WriteFile):
    _f.argtypes = [C.c_void_p, C.c_void_p, W.DWORD, C.POINTER(W.DWORD), C.c_void_p]
_hid.HidD_SetFeature.argtypes = [C.c_void_p, C.c_void_p, W.ULONG]
_hid.HidD_SetFeature.restype = C.c_ubyte


def find(pattern):
    """Ruta del primer dispositivo HID conectado que coincida, o None."""
    guid = _GUID()
    _hid.HidD_GetHidGuid(C.byref(guid))
    size = W.ULONG()
    _cm.CM_Get_Device_Interface_List_SizeW(C.byref(size), C.byref(guid), None, 0)
    buf = C.create_unicode_buffer(size.value)
    _cm.CM_Get_Device_Interface_ListW(C.byref(guid), None, buf, size, 0)
    return next((p for p in buf[:].split("\0") if re.search(pattern, p, re.I)), None)


def _open(path, access):
    handle = _k.CreateFileW(path, access, 3, None, 3, 0, None)
    if handle == _INVALID:
        raise C.WinError(C.get_last_error())
    return handle


def send_feature(path, data):
    handle = _open(path, READ | WRITE)
    try:
        buf = (C.c_ubyte * len(data))(*data)
        if not _hid.HidD_SetFeature(handle, buf, len(data)):
            raise C.WinError(C.get_last_error())
    finally:
        _k.CloseHandle(handle)


def write(path, data):
    handle = _open(path, WRITE)
    try:
        buf = (C.c_ubyte * len(data))(*data)
        done = W.DWORD()
        if not _k.WriteFile(handle, buf, len(data), C.byref(done), None):
            raise C.WinError(C.get_last_error())
    finally:
        _k.CloseHandle(handle)


class Reader:
    """Lee reportes en un hilo. `alive` pasa a False si se desconecta."""

    def __init__(self, path, size):
        self.queue = queue.Queue()
        self.alive = True
        self._handle = _open(path, READ)
        self._size = size
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        buf = (C.c_ubyte * self._size)()
        done = W.DWORD()
        while _k.ReadFile(self._handle, buf, self._size, C.byref(done), None):
            self.queue.put(bytes(buf[: done.value]))
        self.alive = False
        _k.CloseHandle(self._handle)
