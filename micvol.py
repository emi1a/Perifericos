"""Nivel del micrófono de los PRO X en Windows (Core Audio, solo ctypes)."""
import ctypes as C
import uuid
import winreg
from ctypes import wintypes as W

_ole = C.OleDLL("ole32")
CAPTURE = r"SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices\Audio\Capture"
_DEVICE_NAME = "{b3f8fa53-0004-438e-9003-51a46e139bfc},6"


def _guid(text):
    return (C.c_ubyte * 16).from_buffer_copy(uuid.UUID(text).bytes_le)


def _method(obj, index, *types):
    table = C.cast(obj, C.POINTER(C.POINTER(C.c_void_p)))[0]
    return C.WINFUNCTYPE(C.HRESULT, C.c_void_p, *types)(table[index])


def _release(obj):
    if obj:
        table = C.cast(obj, C.POINTER(C.POINTER(C.c_void_p)))[0]
        C.WINFUNCTYPE(W.ULONG, C.c_void_p)(table[2])(obj)


def endpoint_id():
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, CAPTURE) as root:
        for i in range(winreg.QueryInfoKey(root)[0]):
            guid = winreg.EnumKey(root, i)
            try:
                with winreg.OpenKey(root, guid) as k, winreg.OpenKey(k, "Properties") as p:
                    if (winreg.QueryValueEx(k, "DeviceState")[0] == 1
                            and "PRO X" in str(winreg.QueryValueEx(p, _DEVICE_NAME)[0])):
                        return "{0.0.1.00000000}." + guid
            except OSError:
                continue
    raise OSError("No encuentro el micrófono de los PRO X")


def _with_volume(action):
    # Cada llamada inicia COM en su propio hilo y libera todo al terminar.
    _ole.CoInitializeEx(None, 0)
    enum, dev, vol = C.c_void_p(), C.c_void_p(), C.c_void_p()
    try:
        _ole.CoCreateInstance(_guid("BCDE0395-E52F-467C-8E3D-C4579291692E"), None, 23,
                              _guid("A95664D2-9614-4F35-A746-DE8DB63617E6"), C.byref(enum))
        _method(enum, 5, W.LPCWSTR, C.c_void_p)(enum, endpoint_id(), C.byref(dev))
        _method(dev, 3, C.c_void_p, W.DWORD, C.c_void_p, C.c_void_p)(
            dev, _guid("5CDF2C82-841E-4546-9722-0CF74078229A"), 23, None, C.byref(vol))
        return action(vol)
    finally:
        for obj in (vol, dev, enum):
            _release(obj)
        _ole.CoUninitialize()


def get():
    def action(vol):
        value = C.c_float()
        _method(vol, 9, C.c_void_p)(vol, C.byref(value))
        return round(value.value * 100)
    return _with_volume(action)


def set(level):
    level = int(level)
    if not 0 <= level <= 100:
        raise ValueError("Nivel de micrófono entre 0 y 100")
    _with_volume(lambda vol: _method(vol, 7, C.c_float, C.c_void_p)(vol, level / 100, None))
