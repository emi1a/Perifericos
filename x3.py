"""Attack Shark X3 (receptor 1D57:FA60).

Formato obtenido del programa oficial (X3.exe). El mouse no permite leer su
configuración, por eso se parte del perfil guardado por ese programa.
"""
import os
import queue
import struct
import time
from pathlib import Path

import hidwin

CONFIG = r"vid_1d57&pid_fa60&mi_02&col04"
EVENTS = r"vid_1d57&pid_fa60&mi_02&col03"
PROFILE_FILE = Path(os.environ.get("APPDATA", "")) / "Attack SharkX3Mouse/ms_1/pro.data"
FIRST_PROFILE, PROFILE_SIZE = 0x28464, 0x80E0
POLLING = {125: 8, 250: 4, 500: 2, 1000: 1}
DPI_MIN, DPI_MAX, STAGES = 50, 26000, 6


MACRO_FILE = PROFILE_FILE.with_name("macro.data")
# Botones a los que se puede asignar macro: índice -> (nombre, acción normal).
# Clic izquierdo y derecho quedan fuera para no perder el control del mouse.
MACRO_BUTTONS = {2: ("Rueda (clic)", 4), 3: ("Botón DPI", 13), 6: ("Adelante", 6), 7: ("Atrás", 5)}
MODES = ("Repetir N veces", "Hasta pulsar una tecla", "Mientras lo mantengo")
BUTTONS, MAX_EVENTS, MAX_PAIRS = 18, 46, 50
_MACRO = 0x12  # código de "ejecutar macro" en el paquete de botones
# acción guardada en el perfil -> 3 bytes del paquete (tabla de X3.exe)
_ACTIONS = {
    0: (1,), 1: (2,), 2: (3,), 3: (4,), 4: (6,), 5: (5,), 6: (13,), 7: (14,), 8: (15,), 9: (7,),
    10: (8,), 11: (9,), 12: (10,), 13: (11,), 14: (12,), 0x13: (0x13,), 0x73: (0x14,), 0x15: (0x2B,),
    0x16: (0x10, 0, 3), 0x17: (0x29, 0, 3), 0x36: (0x34,), 0x37: (0x35,), 0x38: (0x36,), 0x34: (0x3C,),
    0x40: (0x15,), 0x43: (0x16,), 0x44: (0x17,), 0x41: (0x18,), 0x42: (0x19,), 0x47: (0x1A,),
    0x45: (0x1B,), 0x46: (0x1C,), 0x58: (0x1D,), 0x57: (0x1E,), 0x51: (0x11, 3, 0x12), 0x52: (0x20,),
    0x53: (0x21,), 0x54: (0x22,), 0x59: (0x23,), 0x55: (0x24,), 0x50: (0x25,), 0x56: (0x26,),
    0x20: (0x11, 1, 0x1B), 0x21: (0x11, 1, 6), 0x22: (0x11, 1, 0x19), 0x23: (0x11, 1, 0x12),
    0x2F: (0x11, 1, 0x11), 0x24: (0x11, 1, 0x16), 0x29: (0x11, 1, 0x13), 0x25: (0x11, 1, 9),
    0x26: (0x11, 1, 0x1C), 0x27: (0x11, 1, 0x1D), 0x30: (0x11, 1, 0x2E), 0x31: (0x11, 1, 0x2D),
    0x28: (0x11, 1, 4), 0x2B: (0x11, 4, 0x2B), 0x2C: (0x11, 8, 7), 0x2A: (0x11, 4, 0x3D),
    0x2D: (0x11, 8, 0x15), 0x2E: (0x11, 8, 0xF), 0x32: (0x11, 0xA, 0x16),
}
acks = queue.Queue()  # confirmaciones del mouse; las llena quien lee EVENTS


def polling_packet(hz):
    code = POLLING[hz]
    return bytes([6, 9, 1, code, code ^ 0xFF, 0, 0, 0, 0])


def _finish(pkt):
    total = sum(pkt[3:50]) & 0xFFFF
    pkt[50], pkt[51] = total >> 8, total & 0xFF
    return bytes(pkt)


def load_profiles(path=PROFILE_FILE):
    """{nombre: (paquete_dpi, hz)} de los perfiles del programa oficial."""
    try:
        data = Path(path).read_bytes()
    except OSError:
        return {}
    out = {}
    for base in range(FIRST_PROFILE, len(data) - PROFILE_SIZE + 1, PROFILE_SIZE):
        prof = data[base : base + PROFILE_SIZE]
        name = prof[:128].decode("utf-16le", "ignore").split("\0")[0] or f"Perfil {len(out) + 1}"
        ints = lambda off, n: struct.unpack_from(f"<{n}I", prof, off)
        pkt = bytearray(56)
        pkt[0:3] = 4, 0x38, 1
        pkt[3], pkt[4] = prof[0x8B4], prof[0x940]
        pkt[5] = sum(1 << i for i, on in enumerate(ints(0x904, 8)) if on == 1)
        pkt[6], pkt[7] = prof[0x944], prof[0x948]
        for i, units in enumerate(ints(0x8C4, 8)):
            if units:
                pkt[8 + i], pkt[16 + i] = (units - 1) & 0xFF, (units - 1) >> 8
        pkt[24] = (prof[0x934] + 1) & 0xFF
        for i in range(8):
            pkt[25 + 3 * i : 28 + 3 * i] = prof[0x960 + 4 * i : 0x963 + 4 * i]
        pkt[49] = 1
        poll = ints(0x938, 1)[0]
        out[name] = _finish(pkt), (125, 250, 500, 1000)[poll] if poll < 4 else 1000
    return out


def read_dpi(pkt):
    """(lista de dpi, etapa activa desde 0)"""
    dpis = [((pkt[8 + i] | pkt[16 + i] << 8) + 1) * 50 for i in range(STAGES)]
    return dpis, max(0, min(STAGES - 1, pkt[24] - 1))


def with_dpi(pkt, dpis, stage):
    """Cambia solo DPI y etapa; conserva colores y demás ajustes."""
    if len(dpis) != STAGES or not 0 <= stage < STAGES:
        raise ValueError("Etapas de DPI inválidas")
    new = bytearray(pkt)
    for i, dpi in enumerate(dpis):
        if not DPI_MIN <= dpi <= DPI_MAX or dpi % 50:
            raise ValueError(f"DPI {dpi}: usa múltiplos de 50 entre {DPI_MIN} y {DPI_MAX}")
        raw = dpi // 50 - 1
        new[8 + i], new[16 + i] = raw & 0xFF, raw >> 8
    new[5] |= 1 << stage
    new[24] = stage + 1
    return _finish(new)


def parse_event(rep):
    """('battery', %), ('stage', índice), ('offline', None) o None."""
    if len(rep) < 5 or rep[0] != 3:
        return None
    kind = rep[1] | rep[2] << 8
    if kind == 0x4010:
        # Conectado = 1. Un nivel fuera de 1..10 no es una lectura válida.
        if rep[3] == 0:
            return "offline", None
        return ("battery", rep[4] * 10) if 1 <= rep[4] <= 10 else None
    if kind == 0x5010:
        return "ack", (rep[4], rep[3] == 0)
    if kind == 0x1000 and 1 <= rep[3] <= STAGES:
        return "stage", rep[3] - 1
    return None


# ---------- macros ----------
def _split_delay(ms):
    """(byte de espera, bloques extra de 200 ms), igual que el programa oficial."""
    extra, rest = (ms // 200, ms % 200) if ms > 1270 else (0, ms)
    return int(max(1, rest) / 10 + 0.5) | 1, extra


def real_delay(ms):
    """Espera que el mouse guarda en realidad (pasos de 20 ms: 10, 30, 50…)."""
    unit, extra = _split_delay(max(0, min(50000, int(ms))))
    return unit * 10 + extra * 200


def check_events(events):
    if not events:
        raise ValueError("La macro está vacía")
    if len(events) > MAX_EVENTS:
        raise ValueError(f"Máximo {MAX_EVENTS} acciones por macro")
    held = set()
    for key, down, _ in events:
        if down:
            held.add(key)
        elif key in held:
            held.remove(key)
        else:
            raise ValueError("Hay una tecla que se suelta sin haberse presionado")
    if held:
        raise ValueError("Hay una tecla que se presiona y nunca se suelta")


def macro_packet(button, events, mode=0, loops=1):
    """events: [(código HID, presionar?, espera ms)]"""
    check_events(events)
    if button not in MACRO_BUTTONS or not 0 <= mode < len(MODES) or not 1 <= loops <= 255:
        raise ValueError("Repeticiones: de 1 a 255")
    pairs = []
    for key, down, ms in events:
        unit, extra = _split_delay(ms)
        pairs.append((unit if down else unit | 0x80, key))
        if extra:
            pairs.append((extra, 3))
    if len(pairs) > MAX_PAIRS:
        raise ValueError("La macro no cabe en el mouse: quita acciones o esperas largas")
    pkt = bytearray(131)
    pkt[0:4] = 9, 0x83, button + 1, mode
    pkt[7], pkt[28] = loops, len(pairs)
    for i, pair in enumerate(pairs):
        pkt[29 + 2 * i : 31 + 2 * i] = pair
    total = sum(pkt[3:129]) & 0xFFFF
    pkt[129], pkt[130] = total >> 8, total & 0xFF
    return bytes(pkt)


def macro_chunks(pkt):
    """El receptor inalámbrico recibe la macro en 3 bloques de 64 bytes."""
    data = pkt[3:].ljust(180, b"\0")
    return [bytes([9, 12 if k == 2 else 64, pkt[2], k]) + data[60 * k : 60 * k + 60] for k in range(3)]


def buttons_packet(base, macro_buttons):
    """base: 54 bytes (18 botones x 3) del perfil; cambia solo los de macro."""
    if len(base) != 3 * BUTTONS:
        raise ValueError("Asignación de botones inválida")
    body = bytearray(base)
    for i, (_, normal) in MACRO_BUTTONS.items():
        if i in macro_buttons:
            body[3 * i : 3 * i + 3] = _MACRO, 0, i + 1
        elif body[3 * i] == _MACRO:
            body[3 * i : 3 * i + 3] = normal, 0, 0
    total = sum(body) & 0xFFFF
    return bytes([8, 0x3B, 1]) + bytes(body) + bytes([total >> 8, total & 0xFF])


def _name(raw):
    return raw.decode("utf-16le", "ignore").split("\0")[0]


def _events(raw, count):
    return [[k, a == 1, real_delay(d)] for k, a, d in struct.iter_unpack("<BBH", raw[: 4 * min(count, MAX_EVENTS)])]


def load_macros(path=MACRO_FILE):
    """{nombre: eventos} de la biblioteca del programa oficial."""
    try:
        data = Path(path).read_bytes()
    except OSError:
        return {}
    out = {}
    for o in range(0, len(data) - 0xEF, 0xF0):
        count = struct.unpack_from("<H", data, o + 0x34)[0]
        if count:
            out[_name(data[o : o + 0x30]) or f"Macro {len(out) + 1}"] = _events(data[o + 0x38 : o + 0xF0], count)
    return out


def load_buttons(path=PROFILE_FILE):
    """{perfil: (54 bytes de botones, {botón: (nombre, eventos, modo, repeticiones)})}"""
    try:
        data = Path(path).read_bytes()
    except OSError:
        return {}
    out = {}
    for base in range(FIRST_PROFILE, len(data) - PROFILE_SIZE + 1, PROFILE_SIZE):
        body, macros = bytearray(), {}
        for i in range(BUTTONS):
            r = data[base + 0x9A0 + i * 0x4F8 :][:0x4F8]
            if r[1] == 0x11:
                body += bytes([_MACRO, 0, i + 1])
                count = struct.unpack_from("<H", r, 0x44)[0]
                if i in MACRO_BUTTONS and count:
                    mode = r[0xC] if r[0xC] < len(MODES) else 0
                    macros[i] = _name(r[0x10:0x40]) or "Macro", _events(r[0x440:], count), mode, max(1, r[0x40])
            elif r[1] == 0x10:
                body += bytes([0x11, r[7], r[3]])
            else:
                body += bytes(_ACTIONS.get(r[1], ())).ljust(3, b"\0")
        out[_name(data[base : base + 128]) or f"Perfil {len(out) + 1}"] = bytes(body), macros
    return out


# ---------- envío ----------
def send(pkt):
    """Envía y espera la confirmación del mouse; reintenta si no llega."""
    path = hidwin.find(CONFIG)
    if not path:
        raise OSError("No encuentro el receptor del Attack Shark X3")
    parts, pause = (macro_chunks(pkt), 1.0) if pkt[0] == 9 else ([pkt], 0.5)
    for _ in range(4):
        while not acks.empty():
            acks.get_nowait()
        for n, part in enumerate(parts):
            if n:
                time.sleep(pause)
            hidwin.send_feature(path, part)
        end = time.monotonic() + 1.5
        while (left := end - time.monotonic()) > 0:
            try:
                if acks.get(timeout=left) == (pkt[0], True):
                    time.sleep(0.2)
                    return
            except queue.Empty:
                break
    raise OSError("El mouse no confirmó el cambio. Muévelo para despertarlo e inténtalo de nuevo.")
