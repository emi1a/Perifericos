"""Datos de la app: perfiles, biblioteca de macros y lo último que hay en el mouse."""
import copy

import x3

BASE = "General"


def new_profile(source=None):
    profile = copy.deepcopy(source) if source else {"mouse": None, "assign": {}, "headset": None}
    profile["exes"] = []
    return profile


def _valid_mouse(mouse):
    try:
        pkt = bytes.fromhex(mouse["packet"])
        return len(pkt) == 56 and pkt[:3] == b"\x04\x38\x01" and mouse["hz"] in x3.POLLING
    except (KeyError, TypeError, ValueError):
        return False


def _clean_assign(assign, library):
    return {str(int(i)): [name, int(mode), int(loops)] for i, (name, mode, loops) in assign.items()
            if int(i) in x3.MACRO_BUTTONS and name in library and 0 <= int(mode) < len(x3.MODES)}


def load(cfg, official=None, official_buttons=None, official_macros=None):
    """Devuelve la configuración actual, migrando la versión sin perfiles."""
    device = {"packet": None, "hz": None, "buttons": None, "slots": {}, "macros": {}}
    if cfg.get("version") == 2:
        store = copy.deepcopy(cfg)
        store["device"] = {**device, **store.get("device", {})}
        store["profiles"].setdefault(BASE, new_profile())
    else:
        base = new_profile()
        store = {"version": 2, "auto": True, "active": BASE, "library": {}, "buttons": None,
                 "profiles": {BASE: base}, "device": device}
        if _valid_mouse(cfg.get("mouse")):
            base["mouse"] = dict(cfg["mouse"])
            device["packet"], device["hz"] = cfg["mouse"]["packet"], cfg["mouse"]["hz"]
        elif official:
            pkt, hz = next(iter(official.values()))
            base["mouse"] = {"packet": pkt.hex(), "hz": hz}
        if cfg.get("headset"):
            base["headset"] = dict(cfg["headset"])
        old = cfg.get("macros")
        if old:
            store["library"], store["buttons"], base["assign"] = old["library"], old["buttons"], old["assign"]
            if cfg.get("macros_applied") is not None:
                device["macros"] = cfg["macros_applied"]
        else:
            store["library"] = dict(official_macros or {})
            if official_buttons:
                body, macros = next(iter(official_buttons.values()))
                store["buttons"] = body.hex()
                for i, (name, events, mode, loops) in macros.items():
                    store["library"][name] = events
                    base["assign"][str(i)] = [name, mode, loops]
    for profile in store["profiles"].values():
        profile["assign"] = _clean_assign(profile["assign"], store["library"])
        if not _valid_mouse(profile["mouse"]):
            profile["mouse"] = None
    if store["active"] not in store["profiles"]:
        store["active"] = BASE
    return store


def exe_map(store):
    return {exe: name for name, p in store["profiles"].items() for exe in p["exes"]}


def pick(exes, names, foreground, last):
    """Perfil que toca: el juego al frente; si no, el que ya estaba y sigue abierto."""
    if foreground in exes:
        return exes[foreground]
    found = [profile for exe, profile in exes.items() if exe in names]
    return last if last in found else found[0] if found else BASE


def rename_macro(store, old, new):
    store["library"] = {new if k == old else k: v for k, v in store["library"].items()}
    for profile in store["profiles"].values():
        for a in profile["assign"].values():
            if a[0] == old:
                a[0] = new


def delete_macro(store, name):
    del store["library"][name]
    for profile in store["profiles"].values():
        profile["assign"] = {i: a for i, a in profile["assign"].items() if a[0] != name}
