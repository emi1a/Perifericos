"""Logitech PRO X con cable (046D:0AAA) por HID++ 2.0."""
import queue
import threading
import time

import hidwin

PATH = r"vid_046d&pid_0aaa&mi_03&col04"
EQ, SIDETONE = 0x8310, 0x8300
GAIN_MAX = 12
SW_ID = 0xB


class ProX:
    def __init__(self):
        self._lock = threading.Lock()
        self.path = hidwin.find(PATH)
        if not self.path:
            raise OSError("No encuentro los Logitech PRO X")
        self._reader = hidwin.Reader(self.path, 20)
        self._index = {f: self._feature(f) for f in (EQ, SIDETONE)}
        r = self._call(self._index[EQ], 1, 0)
        self.bands = [r[1 + 2 * i] << 8 | r[2 + 2 * i] for i in range(5)]

    @property
    def alive(self):
        return self._reader.alive

    def _send(self, index, fn, *args):
        msg = bytes([0x11, 0xFF, index, fn << 4 | SW_ID, *args]).ljust(20, b"\0")
        hidwin.write(self.path, msg)

    def _call(self, index, fn, *args):
        with self._lock:
            while not self._reader.queue.empty():
                self._reader.queue.get_nowait()
            self._send(index, fn, *args)
            end = time.monotonic() + 1
            while (left := end - time.monotonic()) > 0:
                try:
                    r = self._reader.queue.get(timeout=left)
                except queue.Empty:
                    break
                if r[2] == index and r[3] == (fn << 4 | SW_ID):
                    return r[4:]
        raise OSError("Los audífonos no respondieron")

    def _feature(self, fid):
        index = self._call(0, 0, fid >> 8, fid & 0xFF)[0]
        if not index:
            raise OSError(f"Función {fid:#06x} no disponible")
        return index

    def _set_checked(self, index, args, getter, expected):
        # El dispositivo no confirma todas las escrituras: se verifica leyendo.
        with self._lock:
            self._send(index, args[0], *args[1:])
        for _ in range(5):
            time.sleep(0.05)
            if getter() == expected:
                return
        raise OSError("Los audífonos no aceptaron el cambio")

    def get_eq(self):
        r = self._call(self._index[EQ], 2, 0)
        return [b - 256 if b > 127 else b for b in r[:5]]

    def set_eq(self, gains):
        gains = [int(g) for g in gains]
        if len(gains) != 5 or any(abs(g) > GAIN_MAX for g in gains):
            raise ValueError("Ecualizador: 5 bandas entre -12 y 12 dB")
        self._set_checked(self._index[EQ], (3, 0, *(g & 0xFF for g in gains)), self.get_eq, gains)

    def get_sidetone(self):
        return self._call(self._index[SIDETONE], 0)[0]

    def set_sidetone(self, level):
        level = int(level)
        if not 0 <= level <= 100:
            raise ValueError("Sidetone entre 0 y 100")
        self._set_checked(self._index[SIDETONE], (1, level), self.get_sidetone, level)
