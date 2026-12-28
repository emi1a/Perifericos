"""Icono de bandeja, instancia única e inicio con Windows (solo ctypes)."""
import ctypes as C
import sys
import threading
import winreg
import winsound
from ctypes import wintypes as W
from pathlib import Path

_u = C.WinDLL("user32", use_last_error=True)
_s = C.WinDLL("shell32")
_k = C.WinDLL("kernel32", use_last_error=True)
_CLASS = "PerifericosBandeja"
_RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"
_VALUE = "Perifericos"
_WM_ICON, _WM_SHOW, _WM_CLOSE, _WM_DESTROY = 0x8001, 0x8002, 0x10, 0x02
_SHOW, _AUTOSTART, _QUIT = 1, 2, 3
_LRESULT = C.c_ssize_t
_PROC = C.WINFUNCTYPE(_LRESULT, W.HWND, W.UINT, W.WPARAM, W.LPARAM)


class _WNDCLASS(C.Structure):
    _fields_ = [("style", W.UINT), ("proc", _PROC), ("a", C.c_int), ("b", C.c_int), ("inst", W.HINSTANCE),
                ("icon", W.HICON), ("cursor", W.HANDLE), ("brush", W.HBRUSH), ("menu", W.LPCWSTR),
                ("name", W.LPCWSTR)]


class _ICONDATA(C.Structure):
    _fields_ = [("size", W.DWORD), ("hwnd", W.HWND), ("id", W.UINT), ("flags", W.UINT), ("msg", W.UINT),
                ("icon", W.HICON), ("tip", W.WCHAR * 128), ("state", W.DWORD), ("mask", W.DWORD),
                ("info", W.WCHAR * 256), ("version", W.UINT), ("title", W.WCHAR * 64), ("iflags", W.DWORD),
                ("guid", C.c_ubyte * 16), ("balloon", W.HICON)]


_u.DefWindowProcW.argtypes = [W.HWND, W.UINT, W.WPARAM, W.LPARAM]
_u.DefWindowProcW.restype = _LRESULT
_u.CreateWindowExW.argtypes = [W.DWORD, W.LPCWSTR, W.LPCWSTR, W.DWORD, C.c_int, C.c_int, C.c_int, C.c_int,
                               W.HWND, W.HMENU, W.HINSTANCE, W.LPVOID]
_u.CreateWindowExW.restype = W.HWND
_u.FindWindowW.argtypes = [W.LPCWSTR, W.LPCWSTR]
_u.FindWindowW.restype = W.HWND
_u.PostMessageW.argtypes = [W.HWND, W.UINT, W.WPARAM, W.LPARAM]
_u.LoadImageW.argtypes = [W.HINSTANCE, W.LPCWSTR, W.UINT, C.c_int, C.c_int, W.UINT]
_u.LoadImageW.restype = W.HANDLE
_u.CreatePopupMenu.restype = W.HMENU
_u.AppendMenuW.argtypes = [W.HMENU, W.UINT, C.c_size_t, W.LPCWSTR]
_u.TrackPopupMenu.argtypes = [W.HMENU, W.UINT, C.c_int, C.c_int, C.c_int, W.HWND, C.c_void_p]
_u.DestroyMenu.argtypes = [W.HMENU]
_u.SetForegroundWindow.argtypes = [W.HWND]
_u.SetTimer.argtypes = [W.HWND, C.c_size_t, W.UINT, C.c_void_p]
_u.KillTimer.argtypes = [W.HWND, C.c_size_t]
_s.Shell_NotifyIconW.argtypes = [W.DWORD, C.POINTER(_ICONDATA)]
_k.GetModuleHandleW.argtypes = [W.LPCWSTR]
_k.GetModuleHandleW.restype = W.HMODULE
_k.CreateMutexW.argtypes = [C.c_void_p, W.BOOL, W.LPCWSTR]
_k.CreateMutexW.restype = W.HANDLE


def already_running(show=True):
    """True si ya hay otra instancia; si show, le pide mostrar su ventana."""
    already_running.mutex = _k.CreateMutexW(None, False, _CLASS)
    if C.get_last_error() != 183:  # ERROR_ALREADY_EXISTS
        return False
    if show:
        for _ in range(30):  # puede estar todavía abriendo
            if hwnd := _u.FindWindowW(_CLASS, None):
                _u.AllowSetForegroundWindow(-1)
                _u.PostMessageW(hwnd, _WM_SHOW, 0, 0)
                break
            _k.Sleep(100)
    return True


def _command():
    exe = Path(sys.executable).with_name("pythonw.exe")
    return f'"{exe}" "{Path(__file__).with_name("app.pyw")}" --bandeja'


def autostart():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN) as key:
            return winreg.QueryValueEx(key, _VALUE)[0] == _command()
    except OSError:
        return False


def set_autostart(on):
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN, 0, winreg.KEY_SET_VALUE) as key:
        if on:
            winreg.SetValueEx(key, _VALUE, 0, winreg.REG_SZ, _command())
        else:
            try:
                winreg.DeleteValue(key, _VALUE)
            except FileNotFoundError:
                pass


class Tray:
    """Llama a on_event("show" | "quit") desde su propio hilo."""

    def __init__(self, icon_path, on_event):
        self._icon_path, self._on_event = str(icon_path), on_event
        self._hwnd = None
        self.ready = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def close(self):
        if self._hwnd:
            _u.PostMessageW(self._hwnd, _WM_CLOSE, 0, 0)
            self._thread.join(2)

    def notify(self, title, text):
        """Aviso de Windows junto al reloj; devuelve False si no se pudo mostrar."""
        if not self.ready.is_set():
            return False
        # Icono de advertencia y sin sonido propio: Windows calla sus avisos durante un juego.
        data = _ICONDATA(size=C.sizeof(_ICONDATA), hwnd=self._hwnd, id=1, flags=0x10, title=title, info=text,
                         iflags=0x12)
        if not _s.Shell_NotifyIconW(1, C.byref(data)):
            return False
        winsound.PlaySound("SystemExclamation", winsound.SND_ALIAS | winsound.SND_ASYNC)
        return True

    def _run(self):
        inst = _k.GetModuleHandleW(None)
        self._proc = _PROC(self._handle)  # referencia viva mientras exista la ventana
        cls = _WNDCLASS(proc=self._proc, inst=inst, name=_CLASS)
        _u.RegisterClassW(C.byref(cls))
        self._taskbar = _u.RegisterWindowMessageW("TaskbarCreated")
        # Ventana normal oculta: las de tipo "solo mensajes" no reciben TaskbarCreated.
        self._hwnd = _u.CreateWindowExW(0, _CLASS, _CLASS, 0, 0, 0, 0, 0, None, None, inst, None)
        size = _u.GetSystemMetrics(49)
        self._data = _ICONDATA(size=C.sizeof(_ICONDATA), hwnd=self._hwnd, id=1, flags=7, msg=_WM_ICON,
                               icon=_u.LoadImageW(None, self._icon_path, 1, size, size, 0x10), tip="Periféricos")
        self._add()
        msg = W.MSG()
        while _u.GetMessageW(C.byref(msg), None, 0, 0) > 0:
            _u.DispatchMessageW(C.byref(msg))

    def _add(self):
        if _s.Shell_NotifyIconW(0, C.byref(self._data)):
            _u.KillTimer(self._hwnd, 1)
            self.ready.set()
        else:  # al iniciar sesión la barra puede no estar lista
            _u.SetTimer(self._hwnd, 1, 2000, None)

    def _handle(self, hwnd, msg, wp, lp):
        if msg == _WM_ICON and lp in (0x202, 0x203, 0x405) or msg == _WM_SHOW:
            self._on_event("show")
        elif msg == _WM_ICON and lp == 0x205:
            self._menu()
        elif msg == 0x113:  # WM_TIMER
            self._add()
        elif msg == _WM_DESTROY:
            _s.Shell_NotifyIconW(2, C.byref(self._data))
            _u.PostQuitMessage(0)
        elif msg == getattr(self, "_taskbar", None):
            self._add()
        else:
            return _u.DefWindowProcW(hwnd, msg, wp, lp)
        return 0

    def _menu(self):
        menu, on = _u.CreatePopupMenu(), autostart()
        _u.AppendMenuW(menu, 0, _SHOW, "Abrir Periféricos")
        _u.AppendMenuW(menu, 8 if on else 0, _AUTOSTART, "Iniciar con Windows")
        _u.AppendMenuW(menu, 0x800, 0, None)
        _u.AppendMenuW(menu, 0, _QUIT, "Salir")
        pos = W.POINT()
        _u.GetCursorPos(C.byref(pos))
        _u.SetForegroundWindow(self._hwnd)  # sin esto el menú no se cierra al hacer clic fuera
        choice = _u.TrackPopupMenu(menu, 0x182, pos.x, pos.y, 0, self._hwnd, None)
        _u.DestroyMenu(menu)
        if choice == _AUTOSTART:
            set_autostart(not on)
        elif choice:
            self._on_event("show" if choice == _SHOW else "quit")
