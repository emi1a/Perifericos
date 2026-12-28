"""Ecualizador de voz y nivel de salida de Blue VO!CE (PRO X con cable).

El efecto corre en Windows, no en los audífonos. Se lee de las propiedades del
micrófono y se cambia con el servicio local de G HUB, igual que su ventana.
"""
import json
import math
import os
import sqlite3
import struct
import time
import winreg
from pathlib import Path

from websockets.exceptions import WebSocketException
from websockets.sync.client import connect

import micvol

GAIN_MAX = 15
BANDS = ("low", "mid", "high")
_DB = Path(os.environ.get("LOCALAPPDATA", "")) / "LGHUB/settings.db"
_SLOT = "pro71headset_blue_voice_settings"
_PROPS = "{ba8caf9f-6b5a-4dde-830b-29e9eaf6e293},"
_VOLUME, _EQ_ON, _GAIN, _FREQ = 102, 500, (501, 504, 507), (502, 505, 508)


def to_db(gain):
    return round(20 * math.log10(max(gain, 1e-3)), 1)


def read():
    """Valores que el efecto está usando ahora mismo."""
    path = micvol.CAPTURE + "\\" + micvol.endpoint_id().rsplit(".", 1)[1] + r"\Properties"
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path) as key:
        def prop(pid, fmt="<f"):
            return struct.unpack_from(fmt, winreg.QueryValueEx(key, f"{_PROPS}{pid}")[0], 8)[0]
        try:
            return {"volume": round(prop(_VOLUME) * 100), "eq_on": prop(_EQ_ON, "<H") != 0,
                    "gains": [to_db(prop(p)) for p in _GAIN], "freqs": [round(prop(p)) for p in _FREQ]}
        except FileNotFoundError:
            raise OSError("Blue VO!CE no está configurado. Actívalo una vez en G HUB.") from None


def _active_card():
    """Ajuste de Blue VO!CE del perfil activo de G HUB, en solo lectura."""
    try:
        db = sqlite3.connect(f"{_DB.as_uri()}?mode=ro", uri=True, timeout=3)
        try:
            data = json.loads(db.execute("select file from data").fetchone()[0])
        finally:
            db.close()
        profile = next(p for p in data["profiles"]["profiles"] if p.get("activeForApplication"))
        card_id = next(a["cardId"] for a in profile["assignments"] if a["slotId"] == _SLOT)
        card = next(c for c in data["cards"]["cards"] if c["id"] == card_id)
        card["blueVoiceSettings"]["settings"]["voiceEq"]
    except (sqlite3.Error, StopIteration, KeyError, TypeError, ValueError):
        raise OSError("No pude leer tu ajuste de Blue VO!CE en G HUB") from None
    if card.get("readOnly"):
        raise OSError("G HUB usa un preajuste de fábrica. Mueve allí un control una vez para crear tu copia.")
    return {**card, "profileId": profile["id"]}


def _with_values(card, now, volume, eq_on, gains):
    """Cambia solo EQ y volumen; respeta compresor, reducción de ruido, etc."""
    if not 0 <= volume <= 100 or len(gains) != 3 or any(abs(g) > GAIN_MAX for g in gains):
        raise ValueError("Valores de micrófono fuera de rango")
    card = json.loads(json.dumps(card))
    settings = card["blueVoiceSettings"]["settings"]
    settings["volume"] = volume / 100
    settings["voiceEq"]["enabled"] = bool(eq_on)
    for band, new, old in zip(BANDS, gains, now["gains"]):
        # Sin mover el control se conserva el valor exacto, sin redondear.
        if new != old or to_db(settings["voiceEq"][band]["gain"]) != old:
            settings["voiceEq"][band]["gain"] = 10 ** (new / 20)
    return card


def write(volume, eq_on, gains):
    card = _with_values(_active_card(), read(), volume, eq_on, gains)
    try:
        with connect("ws://127.0.0.1:9010", subprotocols=["json"], open_timeout=3, max_size=2**25) as ws:
            ws.send(json.dumps({"msgId": "1", "verb": "SET", "path": "/card", "payload": card}))
            end = time.monotonic() + 6
            while (left := end - time.monotonic()) > 0:
                reply = json.loads(ws.recv(timeout=left))
                if reply.get("msgId") == "1":
                    break
            else:
                raise TimeoutError
    except (WebSocketException, TimeoutError, ConnectionError, ValueError):
        raise OSError("G HUB no responde. Tiene que estar abierto, aunque sea en la bandeja.") from None
    if reply.get("result", {}).get("code") != "SUCCESS":
        raise OSError("G HUB rechazó el cambio de Blue VO!CE")
    want = (volume, bool(eq_on), list(gains))
    for _ in range(20):
        time.sleep(0.15)
        now = read()
        if (now["volume"], now["eq_on"], now["gains"]) == want:
            return now
    raise OSError("G HUB aceptó el cambio, pero el micrófono no lo refleja")
