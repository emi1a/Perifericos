"""Periféricos: panel único para Attack Shark X3 y Logitech PRO X."""
import copy
import json
import os
import queue
import sys
import threading
import time
import tkinter as tk
import tkinter.filedialog
import tkinter.messagebox
from pathlib import Path
from tkinter import ttk

import customtkinter as ctk

import bluevoice
import games
import hidwin
import keys
import micvol
import profiles
import tray
import x3
from profiles import BASE
from prox import GAIN_MAX, ProX

CONFIG = Path(os.environ["APPDATA"]) / "Perifericos" / "config.json"
PRESETS = {
    "Plano": [0, 0, 0, 0, 0],
    "Bajos": [6, 3, 0, 0, 1],
    "Voces": [-3, 0, 4, 3, 0],
    "Pasos (FPS)": [-4, -1, 2, 5, 3],
}
BG, CARD, LINE = "#101418", "#191f25", "#2b343d"
TEXT, MUTED, ACCENT, HOVER = "#e9eef2", "#8d9aa6", "#2fb7a3", "#249483"
NORMAL = "Función normal"
OK, BAD = "#5fd08a", "#f0776c"
LOW_BATTERY = 20  # %


def load_config():
    try:
        data = json.loads(CONFIG.read_text("utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


class App(ctk.CTk):
    def __init__(self, hidden=False):
        super().__init__(fg_color=BG)
        if hidden:
            self.withdraw()
        self.title("Periféricos")
        self.geometry("1000x680")
        self.minsize(940, 640)
        self.working = False
        self.warned = 100  # nivel de batería del último aviso
        self.events, self.jobs = queue.Queue(), queue.Queue()
        self.headset, self.head_live = None, None
        self.recording, self.sending_macros, self.retry = None, False, set()
        self.official, self.official_buttons = x3.load_profiles(), x3.load_buttons()
        old = load_config()
        self.store = profiles.load(old, self.official, self.official_buttons, x3.load_macros())
        if old and old.get("version") != 2:
            self._backup()
        # Copia propia del hilo que envía: qué tiene el mouse ahora mismo.
        self.device = copy.deepcopy(self.store["device"])
        self.exe_map = profiles.exe_map(self.store)
        self.buttons = bytes.fromhex(self.store["buttons"]) if self.store["buttons"] else None
        self._load_profile(self.store["active"])

        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)
        self.pages, self.tabs = {}, {}
        self._build_sidebar()
        self._build_profiles()
        self._build_mouse()
        self._build_macros()
        self._build_headset()
        self._build_mic()
        self.status = ctk.CTkLabel(self, text="", text_color=MUTED, anchor="w")
        self.status.grid(row=1, column=1, sticky="ew", padx=28, pady=(0, 14))
        self._show_profile()
        self.show_page("profiles")
        for target in (self._worker, self._watch_mouse, self._watch_headset, self._watch_games):
            threading.Thread(target=target, daemon=True).start()
        icon = Path(ctk.__file__).parent / "assets/icons/CustomTkinter_icon_Windows.ico"
        self.tray = tray.Tray(icon, lambda what: self.events.put(("tray", what)))
        self.protocol("WM_DELETE_WINDOW", self._hide)
        self._pump()

    # ---------- bandeja ----------
    def _hide(self):
        if not self.tray.ready.is_set():  # sin icono no habría forma de volver a abrirla
            return self._quit()
        self._stop_recording()
        self.withdraw()

    def _show(self):
        if self.state() == "withdrawn":
            self._select_profile(self.store["active"])
        self.deiconify()
        self.lift()
        self.focus_force()

    def _quit(self):
        self._stop_recording()
        if self.working or not self.jobs.empty():  # no cortar un envío al mouse a la mitad
            self.withdraw()
            self.after(200, self._quit)
            return
        self.tray.close()
        self.destroy()

    # ---------- interfaz ----------
    def _build_sidebar(self):
        bar = ctk.CTkFrame(self, fg_color=CARD, corner_radius=0, width=210)
        bar.grid(row=0, column=0, rowspan=2, sticky="ns")
        bar.pack_propagate(False)

        def add_tab(key, text):
            tab = ctk.CTkButton(bar, text=text, anchor="w", height=36, corner_radius=8, fg_color="transparent",
                                hover_color=LINE, text_color=TEXT, font=("Segoe UI", 14),
                                command=lambda: self.show_page(key))
            tab.pack(fill="x", padx=10, pady=2)
            self.tabs[key] = tab

        ctk.CTkLabel(bar, text="Perfil", text_color=TEXT, anchor="w",
                     font=("Segoe UI Semibold", 15)).pack(fill="x", padx=18, pady=(20, 4))
        self.profile_menu = ctk.CTkOptionMenu(bar, values=[BASE], command=self._select_profile, fg_color=LINE,
                                              button_color=LINE, button_hover_color=HOVER, text_color=TEXT)
        self.profile_menu.pack(fill="x", padx=14)
        self.active_label = ctk.CTkLabel(bar, text="", text_color=MUTED, anchor="w")
        self.active_label.pack(fill="x", padx=18, pady=(4, 4))
        add_tab("profiles", "Perfiles y juegos")

        def device(name, pages):
            ctk.CTkLabel(bar, text=name, text_color=TEXT, anchor="w",
                         font=("Segoe UI Semibold", 15)).pack(fill="x", padx=18, pady=(20, 0))
            state = ctk.CTkLabel(bar, text="Buscando…", text_color=MUTED, anchor="w")
            state.pack(fill="x", padx=18, pady=(0, 6))
            for key, text in pages:
                add_tab(key, text)
            return state

        self.mouse_state = device("Attack Shark X3", [("mouse", "DPI y sondeo"), ("macros", "Macros")])
        self.head_state = device("Logitech PRO X", [("headset", "Sonido"), ("mic", "Micrófono")])

    def show_page(self, key):
        self._stop_recording()
        for name, page in self.pages.items():
            page.grid_forget()
            self.tabs[name].configure(fg_color=LINE if name == key else "transparent",
                                      text_color=ACCENT if name == key else TEXT)
        self.pages[key].grid(row=0, column=1, sticky="nsew", padx=20, pady=(20, 10))
        if key == "mic":
            self._refresh_mic()
        elif key == "profiles":
            self._show_profiles_page()  # actualiza la lista de programas abiertos

    def _page(self, key, title):
        page = ctk.CTkFrame(self, fg_color=CARD, border_color=LINE, border_width=1, corner_radius=12)
        ctk.CTkLabel(page, text=title, text_color=TEXT, anchor="w",
                     font=("Segoe UI Semibold", 19)).pack(fill="x", padx=20, pady=(18, 4))
        self.pages[key] = page
        return page

    def _heading(self, parent, text):
        ctk.CTkLabel(parent, text=text, text_color=MUTED, anchor="w").pack(fill="x", padx=20, pady=(12, 4))

    def _segmented(self, parent, values, command=None):
        return ctk.CTkSegmentedButton(
            parent, values=values, command=command, fg_color=LINE, unselected_color=LINE,
            selected_color=ACCENT, selected_hover_color=HOVER, text_color=TEXT)

    def _button(self, parent, text, command):
        return ctk.CTkButton(parent, text=text, command=command, height=38, fg_color=ACCENT,
                             hover_color=HOVER, text_color="#06221e", font=("Segoe UI Semibold", 14))

    def _build_mouse(self):
        card = self._page("mouse", "DPI y sondeo")
        self._heading(card, "Etapas de DPI (marca la activa)")
        self.stage = ctk.IntVar(value=0)
        self.dpi_entries = []
        for i in range(x3.STAGES):
            row = ctk.CTkFrame(card, fg_color="transparent")
            row.pack(fill="x", padx=20, pady=3)
            ctk.CTkRadioButton(row, text=f"Etapa {i + 1}", variable=self.stage, value=i, text_color=TEXT,
                               fg_color=ACCENT, hover_color=HOVER).pack(side="left")
            entry = ctk.CTkEntry(row, width=110, justify="right", fg_color=BG, border_color=LINE, text_color=TEXT)
            entry.pack(side="right")
            self.dpi_entries.append(entry)
        self._heading(card, "Frecuencia de sondeo (Hz)")
        self.poll = self._segmented(card, [str(h) for h in x3.POLLING])
        self.poll.pack(fill="x", padx=20)
        if self.official:
            self._heading(card, "Copiar ajustes desde el programa oficial de Attack Shark (opcional)")
            menu = ctk.CTkOptionMenu(card, values=list(self.official), command=self._import_profile,
                                     fg_color=LINE, button_color=LINE, button_hover_color=HOVER, text_color=TEXT)
            menu.set("Elegir…")
            menu.pack(fill="x", padx=20)
        self.mouse_button = self._button(card, "Aplicar al mouse", self._apply_mouse)
        self.mouse_button.pack(side="bottom", fill="x", padx=20, pady=20)

    def _build_headset(self):
        card = self._page("headset", "Sonido")
        self._heading(card, "Ecualizador (dB)")
        self.preset = self._segmented(card, list(PRESETS), lambda n: self._show_eq(PRESETS[n]))
        self.preset.pack(fill="x", padx=20, pady=(0, 10))
        bands = ctk.CTkFrame(card, fg_color="transparent")
        bands.pack(fill="both", expand=True, padx=14)
        bands.grid_rowconfigure(1, weight=1)
        self.eq, self.eq_values, self.eq_names = [], [], []
        for i in range(5):
            bands.grid_columnconfigure(i, weight=1)
            value = ctk.CTkLabel(bands, text="0", text_color=TEXT)
            value.grid(row=0, column=i)
            slider = ctk.CTkSlider(bands, from_=-GAIN_MAX, to=GAIN_MAX, number_of_steps=2 * GAIN_MAX,
                                   orientation="vertical", height=170, fg_color=LINE, progress_color=LINE,
                                   button_color=ACCENT, button_hover_color=HOVER, command=self._eq_moved)
            slider.grid(row=1, column=i, sticky="ns", pady=4)
            name = ctk.CTkLabel(bands, text="–", text_color=MUTED)
            name.grid(row=2, column=i)
            self.eq.append(slider)
            self.eq_values.append(value)
            self.eq_names.append(name)
        self._show_eq([0] * 5)
        self.side_label = ctk.CTkLabel(card, text="", text_color=MUTED, anchor="w")
        self.side_label.pack(fill="x", padx=20, pady=(12, 4))
        self.side = ctk.CTkSlider(card, from_=0, to=100, number_of_steps=100, fg_color=LINE,
                                  progress_color=ACCENT, button_color=ACCENT, button_hover_color=HOVER,
                                  command=self._side_moved)
        self.side.pack(fill="x", padx=16)
        self._show_side(0)
        self.head_button = self._button(card, "Aplicar a los audífonos", self._apply_headset)
        self.head_button.configure(state="disabled")
        self.head_button.pack(side="bottom", fill="x", padx=20, pady=20)

    # ---------- perfiles ----------
    @property
    def is_active(self):
        return self.profile == self.store["active"]

    def _load_profile(self, name):
        """Carga en memoria el perfil que se edita."""
        self.profile = name
        data = self.store["profiles"][name]
        mouse = data["mouse"] or self.store["profiles"][BASE]["mouse"]
        self.packet, self.hz = (bytes.fromhex(mouse["packet"]), mouse["hz"]) if mouse else (None, 1000)
        self.macros = self.store["library"]
        self.assign = {int(i): tuple(v) for i, v in data["assign"].items()}
        self.button = next(iter(self.assign), 7)

    def _select_profile(self, name):
        self._stop_recording()
        self._load_profile(name)
        self._show_profile()

    def _show_status(self):
        """Lo que depende de qué perfil está en uso; no toca lo que se esté editando."""
        self.profile_menu.configure(values=list(self.store["profiles"]))
        self.profile_menu.set(self.profile)
        self.active_label.configure(text=f"En uso: {self.store['active']}", text_color=OK if self.is_active else MUTED)
        for button, text in ((self.mouse_button, "Aplicar al mouse"), (self.macro_button, "Aplicar al mouse"),
                             (self.head_button, "Aplicar a los audífonos")):
            button.configure(text=text if self.is_active else f"Guardar en «{self.profile}»")
        self._show_cards()
        self._show_profiles_page()

    def _show_profile(self):
        self._show_mouse()
        self._show_macros()
        self._show_headset()
        self._show_status()

    def _activate(self, name):
        """Pone un perfil en uso y envía a los dispositivos solo lo que cambie."""
        self.store["active"] = name
        self._write()
        if self.state() == "withdrawn":
            self._select_profile(name)
        else:
            self._show_status()
        self._sync(("mouse", "macros", "headset"))

    def _sync(self, parts, force=False, button=None):
        name, plan, skipped = self.store["active"], {}, []
        data = self.store["profiles"][name]
        if "mouse" in parts and data["mouse"]:
            plan["mouse"] = bytes.fromhex(data["mouse"]["packet"]), data["mouse"]["hz"]
        if "macros" in parts and self.buttons:
            macros = {}
            for i, (macro, mode, loops) in data["assign"].items():
                events = copy.deepcopy(self.store["library"][macro])
                try:
                    macros[i] = x3.macro_packet(int(i), events, mode, loops), [macro, mode, loops, events]
                except ValueError:
                    skipped.append(macro)  # vacía o incompleta: ese botón queda normal
            plan["macros"] = x3.buttons_packet(self.buttons, {int(i) for i in macros}), macros
        if "headset" in parts:
            # Antes de cambiar el sonido por primera vez, recuerda el que había.
            plan["headset"] = data["headset"], name != BASE and not self.store["profiles"][BASE]["headset"]
        self._run(button, lambda: self._sync_job(name, plan, force, skipped))

    def _sync_job(self, name, plan, force, skipped):
        """Corre en el hilo de envío."""
        if name != self.store["active"]:
            return "noop", None  # ya se cambió a otro perfil
        dev, failed, errors, baseline = self.device, set(), [], None

        def send(target, key, value, pkt):
            if force or target.get(key) != value:
                target[key] = None  # si falla a medias, no se da por enviado
                x3.send(pkt)
                target[key] = value

        try:
            if "mouse" in plan:
                pkt, hz = plan["mouse"]
                send(dev, "packet", pkt.hex(), pkt)
                send(dev, "hz", hz, x3.polling_packet(hz))
            if "macros" in plan:
                buttons, macros = plan["macros"]
                send(dev, "buttons", buttons.hex(), buttons)
                for i, (pkt, _) in macros.items():
                    send(dev["slots"], i, pkt.hex(), pkt)
                dev["macros"] = {i: snapshot for i, (_, snapshot) in macros.items()}
        except OSError as e:
            failed = {"mouse", "macros"} & plan.keys()
            errors.append(str(e))
        head = self.headset
        if "headset" in plan and head:
            wanted, remember = plan["headset"]
            try:
                if remember:
                    baseline = {"eq": head.get_eq(), "sidetone": head.get_sidetone()}
                if wanted:
                    head.set_eq(wanted["eq"])
                    head.set_sidetone(wanted["sidetone"])
            except (OSError, ValueError) as e:
                errors.append(str(e))
        return "synced", {"name": name, "device": copy.deepcopy(dev), "failed": failed, "errors": errors,
                          "baseline": baseline, "skipped": skipped}

    def _synced(self, result):
        self.store["device"] = result["device"]
        if result["baseline"]:
            self.store["profiles"][BASE]["headset"] = result["baseline"]
        self.retry = result["failed"]
        self._write()
        self._show_cards()
        if result["errors"]:
            later = " Lo reintentaré cuando el mouse despierte." if self.retry else ""
            self._say(" ".join(result["errors"]) + later, BAD)
        elif result["skipped"]:
            self._say(f"«{result['name']}» en uso, sin estas macros incompletas: {', '.join(result['skipped'])}.", BAD)
        else:
            self._say(f"Listo: «{result['name']}» está aplicado y confirmado.", OK)

    def _commit(self, part, button):
        """Tras guardar una sección: la envía si el perfil está en uso."""
        self._write()
        if self.is_active:
            return self._sync((part,), force=True, button=button)
        when = "cuando abras su juego" if self.store["profiles"][self.profile]["exes"] else "cuando lo pongas en uso"
        self._say(f"Guardado en «{self.profile}». Se aplicará {when}.", OK)

    def _watch_games(self):
        last, misses = None, 0
        while True:
            if not self.store["auto"]:
                last = None
            else:
                procs = games.running()
                target = profiles.pick(self.exe_map, set(procs.values()), games.foreground(procs), last)
                # Algunos juegos se reinician al abrir: espera un poco antes de volver a General.
                misses = misses + 1 if target == BASE and last not in (None, BASE) else 0
                if target != last and misses in (0, 3):
                    last, misses = target, 0
                    self.events.put(("target", target))
            time.sleep(2)

    def _build_profiles(self):
        page = self._page("profiles", "Perfiles y juegos")
        ctk.CTkLabel(page, text="Cada perfil guarda su propio DPI, macros y sonido. Se activa solo al abrir su juego y, "
                                "al cerrarlo, vuelve «General».", text_color=MUTED, anchor="w", justify="left",
                     wraplength=680).pack(fill="x", padx=20, pady=(0, 10))
        self.auto_switch = ctk.CTkSwitch(page, text="Cambiar de perfil automáticamente", text_color=TEXT,
                                         progress_color=ACCENT, command=self._toggle_auto)
        self.auto_switch.pack(side="bottom", anchor="w", padx=20, pady=(8, 20))
        if self.store["auto"]:
            self.auto_switch.select()
        left = ctk.CTkFrame(page, fg_color="transparent")
        left.pack(side="left", fill="y", padx=(20, 0))
        self._button(left, "Crear perfil", self._new_profile).pack(side="bottom", fill="x", pady=(8, 0))
        self.profile_list = ctk.CTkScrollableFrame(left, fg_color="transparent", width=200)
        self.profile_list.pack(fill="both", expand=True)
        self.profile_box = ctk.CTkFrame(page, fg_color="transparent")
        self.profile_box.pack(side="left", fill="both", expand=True, padx=(16, 20))

    def _show_profiles_page(self):
        for frame in (self.profile_list, self.profile_box):
            for child in frame.winfo_children():
                child.destroy()
        for name, data in self.store["profiles"].items():
            chosen = name == self.profile
            detail = "Sin juego abierto" if name == BASE else ", ".join(data["exes"]) or "Falta agregar su juego"
            card = ctk.CTkButton(self.profile_list, height=56, anchor="w", corner_radius=8, border_width=1,
                                 text=f"{name}{'  • en uso' if name == self.store['active'] else ''}\n"
                                      f"{detail if len(detail) <= 24 else detail[:23] + '…'}",
                                 fg_color=LINE if chosen else "transparent", border_color=ACCENT if chosen else LINE,
                                 hover_color=LINE, text_color=TEXT, font=("Segoe UI", 13),
                                 command=lambda n=name: self._select_profile(n))
            card._text_label.configure(justify="left")
            card.pack(fill="x", pady=(0, 8))
        box, data = self.profile_box, self.store["profiles"][self.profile]
        ctk.CTkLabel(box, text=self.profile, text_color=TEXT, anchor="w",
                     font=("Segoe UI Semibold", 17)).pack(fill="x", pady=(0, 6))
        if self.profile == BASE:
            ctk.CTkLabel(box, text="Es el que se usa cuando no hay ningún juego de tu lista abierto.",
                         text_color=MUTED, anchor="w").pack(fill="x", pady=(0, 10))
        else:
            ctk.CTkLabel(box, text="Se activa al abrir:", text_color=MUTED, anchor="w").pack(fill="x")
            for exe in data["exes"]:
                line = ctk.CTkFrame(box, fg_color=BG, corner_radius=8)
                line.pack(fill="x", pady=3)
                ctk.CTkLabel(line, text=exe, text_color=TEXT, anchor="w").pack(side="left", padx=12, pady=6)
                self._small(line, "Quitar", lambda e=exe: self._remove_exe(e), 64).pack(side="right", padx=6)
            add = ctk.CTkFrame(box, fg_color="transparent")
            add.pack(fill="x", pady=(6, 16))
            options = {f"{title[:34]} ({exe})": exe for exe, title in games.open_programs().items()
                       if exe not in self.exe_map}
            menu = ctk.CTkOptionMenu(add, values=list(options) or ["No hay programas abiertos"], width=270,
                                     fg_color=LINE, button_color=LINE, button_hover_color=HOVER, text_color=TEXT,
                                     command=lambda label: label in options and self._add_exe(options[label]))
            menu.set("Agregar un programa abierto…")
            menu.pack(side="left")
            self._small(add, "Buscar .exe", self._browse_exe, 100).pack(side="left", padx=(8, 0))
        ctk.CTkLabel(box, text="Para cambiar su DPI, macros o sonido, usa las pestañas de la izquierda.",
                     text_color=MUTED, anchor="w").pack(fill="x", pady=(0, 10))
        row = ctk.CTkFrame(box, fg_color="transparent")
        row.pack(fill="x")
        if not self.is_active:
            self._small(row, "Usar ahora", lambda: self._activate(self.profile), 100).pack(side="left", padx=(0, 8))
        if self.profile != BASE:
            self._small(row, "Renombrar", self._rename_profile, 90).pack(side="left", padx=(0, 8))
            self._small(row, "Borrar", self._delete_profile, 70).pack(side="left")

    def _profiles_changed(self):
        self.exe_map = profiles.exe_map(self.store)
        self._write()
        self._show_profile()

    def _toggle_auto(self):
        self.store["auto"] = bool(self.auto_switch.get())
        self._write()

    def _ask(self, title, text, taken):
        self._stop_recording()
        name = (ctk.CTkInputDialog(title=title, text=text, fg_color=CARD, button_fg_color=ACCENT,
                                   button_hover_color=HOVER).get_input() or "").strip()
        if name in taken:
            self._say("Ya existe uno con ese nombre.", BAD)
            return None
        return name or None

    def _new_profile(self):
        if name := self._ask("Crear perfil", "Nombre del juego o perfil:", self.store["profiles"]):
            self.store["profiles"][name] = profiles.new_profile(self.store["profiles"][BASE])
            self._load_profile(name)
            self._profiles_changed()
            self._say(f"«{name}» empezó como copia de «General». Ahora agrega su juego.")

    def _rename_profile(self):
        old = self.profile
        if name := self._ask("Renombrar perfil", "Nuevo nombre:", self.store["profiles"]):
            self.store["profiles"] = {name if k == old else k: v for k, v in self.store["profiles"].items()}
            if self.store["active"] == old:
                self.store["active"] = name
            self._load_profile(name)
            self._profiles_changed()

    def _delete_profile(self):
        name = self.profile
        if not tk.messagebox.askyesno("Borrar perfil", f"¿Borrar «{name}»? Sus macros siguen en la lista.", parent=self):
            return
        was_active = self.is_active
        self._load_profile(BASE)
        if was_active:
            self._activate(BASE)
        del self.store["profiles"][name]
        self._profiles_changed()

    def _add_exe(self, exe):
        exe = exe.lower()
        if exe in self.exe_map:
            return self._say(f"{exe} ya activa el perfil «{self.exe_map[exe]}».", BAD)
        self.store["profiles"][self.profile]["exes"].append(exe)
        self._profiles_changed()
        self._say(f"«{self.profile}» se activará al abrir {exe}.", OK)

    def _browse_exe(self):
        path = tk.filedialog.askopenfilename(parent=self, title="Elige el programa del juego",
                                             filetypes=[("Programas", "*.exe")])
        if path:
            self._add_exe(Path(path).name)

    def _remove_exe(self, exe):
        self.store["profiles"][self.profile]["exes"].remove(exe)
        self._profiles_changed()

    # ---------- mouse ----------
    def _show_mouse(self):
        self.poll.set(str(self.hz))
        if self.packet is None:
            self.mouse_button.configure(state="disabled")
            self._say("No encontré un perfil del programa oficial del X3. Ábrelo una vez y reinicia esta app.", BAD)
            return
        dpis, stage = x3.read_dpi(self.packet)
        self.stage.set(stage)
        for entry, dpi in zip(self.dpi_entries, dpis):
            entry.delete(0, "end")
            entry.insert(0, str(dpi))

    def _import_profile(self, name):
        self.packet, self.hz = self.official[name]
        self._show_mouse()
        self._load_assignments(name)
        self._show_macros()
        self._say(f"Copié DPI, botones y macros de «{name}». Guárdalos aquí y en «Macros».")

    def _apply_mouse(self):
        try:
            pkt = x3.with_dpi(self.packet, [int(e.get()) for e in self.dpi_entries], self.stage.get())
        except ValueError as e:
            text = str(e) if str(e).startswith("DPI") else "Escribe solo números en las etapas de DPI."
            return self._say(text, BAD)
        self.packet, self.hz = pkt, int(self.poll.get())
        self.store["profiles"][self.profile]["mouse"] = {"packet": pkt.hex(), "hz": self.hz}
        self._commit("mouse", self.mouse_button)

    def _watch_mouse(self):
        reader = None
        while True:
            try:
                if reader is None or not reader.alive:
                    path = hidwin.find(x3.EVENTS)
                    reader = hidwin.Reader(path, 5) if path else None
                    self.events.put(("mouse", ("Conectado", OK) if path else ("Desconectado", BAD)))
                    if not path:
                        time.sleep(2)
                        continue
                event = x3.parse_event(reader.queue.get(timeout=2))
                if event and event[0] == "ack":
                    x3.acks.put(event[1])
                elif event:
                    self.events.put(event)
            except queue.Empty:
                pass
            except OSError as e:
                reader = None
                self.events.put(("mouse", (f"Error: {e.strerror or e}", BAD)))
                time.sleep(3)

    # ---------- macros ----------
    @property
    def current(self):
        """Macro del botón elegido, o None si hace su función normal."""
        return self.assign.get(self.button, (None,))[0]

    def _snapshot(self):
        return {str(i): [name, mode, loops, [list(e) for e in self.macros[name]]]
                for i, (name, mode, loops) in self.assign.items()}

    def _load_assignments(self, profile):
        if profile not in self.official_buttons:
            return
        self.buttons, macros = self.official_buttons[profile]
        self.assign = {}
        for i, (name, events, mode, loops) in macros.items():
            if self.macros.get(name, events) != events:
                name = f"{name} ({profile})"
            self.macros[name] = events
            self.assign[i] = (name, mode, loops)

    def _save_macros(self):
        self.store["buttons"] = self.buttons.hex() if self.buttons else None
        self.store["profiles"][self.profile]["assign"] = {str(i): list(a) for i, a in self.assign.items()}
        self._write()

    def _small(self, parent, text, command, width=0):
        return ctk.CTkButton(parent, text=text, command=command, height=30, width=width, fg_color=LINE,
                             hover_color=HOVER, text_color=TEXT)

    def _build_macros(self):
        page = self._page("macros", "Macros")
        ctk.CTkLabel(page, text="Elige un botón del mouse, dile qué macro usar y aplica.", text_color=MUTED,
                     anchor="w").pack(fill="x", padx=20, pady=(0, 10))
        self.macro_button = self._button(page, "Aplicar al mouse", self._apply_macros)
        self.macro_button.pack(side="bottom", fill="x", padx=20, pady=(10, 20))

        left = ctk.CTkFrame(page, fg_color="transparent")
        left.pack(side="left", fill="y", padx=(20, 0))
        self.button_cards = {}
        for i in x3.MACRO_BUTTONS:
            card = ctk.CTkButton(left, text="", width=168, height=58, anchor="w", corner_radius=8, border_width=1,
                                 hover_color=LINE, text_color=TEXT, font=("Segoe UI", 13),
                                 command=lambda k=i: self._select_button(k))
            card.pack(fill="x", pady=(0, 8))
            self.button_cards[i] = card

        right = ctk.CTkFrame(page, fg_color="transparent")
        right.pack(side="left", fill="both", expand=True, padx=(16, 20))
        self.button_title = ctk.CTkLabel(right, text="", text_color=TEXT, anchor="w", font=("Segoe UI Semibold", 15))
        self.button_title.pack(fill="x")
        style = dict(fg_color=LINE, button_color=LINE, button_hover_color=HOVER, text_color=TEXT)
        top = ctk.CTkFrame(right, fg_color="transparent")
        top.pack(fill="x", pady=(4, 8))
        self.macro_menu = ctk.CTkOptionMenu(top, values=[""], command=self._select_macro, width=200, **style)
        self.macro_menu.pack(side="left")
        self._small(top, "Crear macro nueva", self._new_macro, 130).pack(side="left", padx=(8, 0))

        self.normal_hint = ctk.CTkLabel(right, text="", text_color=MUTED, justify="left", anchor="nw")
        self.editor = ctk.CTkFrame(right, fg_color="transparent")
        how = ctk.CTkFrame(self.editor, fg_color="transparent")
        how.pack(fill="x", pady=(0, 8))
        self.mode_menu = ctk.CTkOptionMenu(how, values=list(x3.MODES), command=self._mode_changed, width=200, **style)
        self.mode_menu.pack(side="left")
        self.loops_label = ctk.CTkLabel(how, text="Veces:", text_color=MUTED)
        self.loops_entry = ctk.CTkEntry(how, width=56, justify="right", fg_color=BG, border_color=LINE,
                                        text_color=TEXT)
        self.loops_entry.bind("<KeyRelease>", lambda _: self._read_loops())
        self._small(how, "Borrar", self._delete_macro, 64).pack(side="right")
        self._small(how, "Renombrar", self._rename_macro, 84).pack(side="right", padx=(0, 8))
        page = self.editor

        side = ctk.CTkFrame(page, fg_color="transparent", width=170)
        side.pack(side="right", fill="y", padx=(10, 0))
        self.record_button = self._button(side, "Grabar teclas", self._toggle_recording)
        self.record_button.pack(fill="x", pady=(0, 8))
        ctk.CTkLabel(side, text="Agregar clic", text_color=MUTED, anchor="w").pack(fill="x")
        self.click_menu = ctk.CTkOptionMenu(side, values=list(keys.MOUSE.values()), command=self._add_click, **style)
        self.click_menu.set("Elegir…")
        self.click_menu.pack(fill="x", pady=(0, 8))
        ctk.CTkLabel(side, text="Espera (ms)", text_color=MUTED, anchor="w").pack(fill="x")
        wait = ctk.CTkFrame(side, fg_color="transparent")
        wait.pack(fill="x", pady=(0, 8))
        self.wait_entry = ctk.CTkEntry(wait, width=70, justify="right", fg_color=BG, border_color=LINE, text_color=TEXT)
        self.wait_entry.insert(0, "50")
        self.wait_entry.pack(side="left")
        self._small(wait, "Cambiar", self._set_wait, 80).pack(side="right", padx=(6, 0))
        move = ctk.CTkFrame(side, fg_color="transparent")
        move.pack(fill="x", pady=(0, 8))
        self._small(move, "Subir", lambda: self._move(-1), 74).pack(side="left")
        self._small(move, "Bajar", lambda: self._move(1), 74).pack(side="right")
        self._small(side, "Quitar selección", self._remove_events).pack(fill="x")

        ttk_style = ttk.Style(self)
        ttk_style.theme_use("clam")
        scale = ctk.ScalingTracker.get_window_scaling(self)
        ttk_style.configure("M.Treeview", background=BG, fieldbackground=BG, foreground=TEXT, borderwidth=0,
                            bordercolor=LINE, lightcolor=LINE, darkcolor=LINE,
                            rowheight=int(25 * scale), font=("Segoe UI", 10))
        ttk_style.configure("M.Treeview.Heading", background=LINE, foreground=MUTED, relief="flat",
                            font=("Segoe UI", 9))
        ttk_style.map("M.Treeview", background=[("selected", HOVER)], foreground=[("selected", "#ffffff")])
        ttk_style.map("M.Treeview.Heading", background=[("active", LINE)])
        box = tk.Frame(page, bg=BG)
        box.pack(side="left", fill="both", expand=True)
        self.tree = ttk.Treeview(box, columns=("key", "action", "wait"), show="headings", style="M.Treeview", height=3)
        for col, text, width in (("key", "Tecla o clic", 120), ("action", "Acción", 80), ("wait", "Espera después", 100)):
            self.tree.heading(col, text=text, anchor="w")
            self.tree.column(col, width=width, anchor="w")
        scroll = ctk.CTkScrollbar(box, command=self.tree.yview, fg_color=BG, button_color=LINE)
        self.tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.tree.pack(side="left", fill="both", expand=True)
        self.tree.bind("<Delete>", lambda _: self._remove_events())

        # Recibe el teclado durante la grabación sin que otro control lo use.
        self.sink = tk.Frame(self.pages["macros"], width=1, height=1, bg=CARD, takefocus=0)
        self.sink.place(x=2, y=2)
        self.sink.bind("<KeyPress>", lambda e: self._record(e, True))
        self.sink.bind("<KeyRelease>", lambda e: self._record(e, False))
        self.sink.bind("<FocusOut>", lambda _: self._stop_recording())
        self._show_macros()

    def _show_macros(self):
        name = self.current
        label, _ = x3.MACRO_BUTTONS[self.button]
        self.button_title.configure(text=f"Al presionar «{label}»:")
        self.macro_menu.configure(values=[NORMAL, *self.macros])
        self.macro_menu.set(name or NORMAL)
        if name:
            _, mode, loops = self.assign[self.button]
            self.mode_menu.set(x3.MODES[mode])
            self.loops_entry.delete(0, "end")
            self.loops_entry.insert(0, str(loops))
            self._show_loops(mode)
            self.normal_hint.pack_forget()
            self.editor.pack(fill="both", expand=True)
        else:
            self.editor.pack_forget()
            self.normal_hint.configure(text="Este botón hace lo de siempre.\n\n"
                                            "Para ponerle una macro, pulsa «Crear macro nueva»\n"
                                            "o elige en el menú una que ya tengas.")
            self.normal_hint.pack(fill="both", expand=True, pady=(12, 0))
        self.macro_button.configure(state="normal" if self.buttons and not self.sending_macros else "disabled")
        self._show_events()

    def _show_cards(self):
        """Resumen de cada botón: qué hace y si el mouse ya lo tiene."""
        now, applied = self._snapshot(), self.store["device"]["macros"]
        for i, card in self.button_cards.items():
            name = self.assign.get(i, (None,))[0]
            detail = f"Macro: {name if len(name) <= 16 else name[:15] + '…'}" if name else "Función normal"
            pending = self.is_active and now.get(str(i)) != applied.get(str(i))
            card.configure(text=f"{x3.MACRO_BUTTONS[i][0]}{'  • sin aplicar' if pending else ''}\n{detail}",
                           fg_color=LINE if i == self.button else "transparent",
                           border_color=ACCENT if i == self.button else LINE)
            card._text_label.configure(justify="left")  # CTkButton no lo ofrece como opción

    def _show_loops(self, mode):
        for widget in (self.loops_label, self.loops_entry):
            widget.pack_forget()
            if mode == 0:
                widget.pack(side="left", padx=(8, 0))

    def _show_events(self, select=()):
        self._show_cards()
        self.tree.delete(*self.tree.get_children())
        for i, (key, down, ms) in enumerate(self.macros.get(self.current, [])):
            self.tree.insert("", "end", iid=str(i),
                             values=(keys.name(key), "Presionar" if down else "Soltar", f"{ms} ms"))
        self.tree.selection_set([str(i) for i in select])
        if self.tree.get_children():
            self.tree.see(str(select[0]) if select else self.tree.get_children()[-1])

    def _select_button(self, button):
        self._stop_recording()
        self.button = button
        self._show_macros()

    def _select_macro(self, name):
        self._stop_recording()
        if name in self.macros:
            _, mode, loops = self.assign.get(self.button, (None, 0, 1))
            self.assign[self.button] = name, mode, loops
        else:
            self.assign.pop(self.button, None)
        self._save_macros()
        self._show_macros()

    def _mode_changed(self, label):
        self._stop_recording()
        name, _, loops = self.assign[self.button]
        self.assign[self.button] = name, x3.MODES.index(label), loops
        self._save_macros()
        self._show_macros()

    def _read_loops(self):
        text = self.loops_entry.get()
        if not self.current or not text.isdigit() or not 1 <= int(text) <= 255:
            return False
        name, mode, loops = self.assign[self.button]
        if int(text) != loops:
            self.assign[self.button] = name, mode, int(text)
            self._save_macros()
            self._show_cards()
        return True

    def _ask_name(self, title):
        return self._ask(title, "Nombre de la macro:", [NORMAL, *self.macros])

    def _new_macro(self):
        label = x3.MACRO_BUTTONS[self.button][0]
        if name := self._ask_name(f"Macro para «{label}»"):
            self.macros[name] = []
            self.assign[self.button] = name, 0, 1
            self._save_macros()
            self._show_macros()
            self._say(f"«{name}» quedó en el botón «{label}». Pulsa «Grabar teclas» y escribe la secuencia.")

    def _rename_macro(self):
        old = self.current
        if old and (name := self._ask_name("Renombrar macro")):
            button = self.button
            profiles.rename_macro(self.store, old, name)
            self._load_profile(self.profile)
            self.button = button
            self._save_macros()
            self._show_macros()

    def _delete_macro(self):
        self._stop_recording()
        if self.current:
            name = self.current
            if not tk.messagebox.askyesno("Borrar macro", f"¿Borrar «{name}»? Se quitará de todos los perfiles.", parent=self):
                return
            button = self.button
            profiles.delete_macro(self.store, name)
            self._load_profile(self.profile)
            self.button = button
            self._save_macros()
            self._show_macros()
            self._say(f"«{name}» borrada. Pulsa «Aplicar al mouse» para quitarla también de ahí.")

    # grabación
    def _toggle_recording(self):
        if self.recording:
            return self._stop_recording()
        if not self.current:
            return
        self.recording = {"held": [], "last": None}
        self.macros[self.current] = []
        self._show_events()
        self.record_button.configure(text="Detener", fg_color=BAD)
        self.sink.focus_force()
        self._say("Grabando: escribe la secuencia y pulsa Detener.", BAD)

    def _record(self, event, down):
        rec = self.recording
        key = keys.from_event(event) if rec else None
        if key is None:
            return "break"
        events, held = self.macros[self.current], rec["held"]
        if down == (key in held):  # repetición automática, o soltar algo previo a grabar
            return "break"
        if down and len(events) + len(held) + 2 > x3.MAX_EVENTS:
            self._stop_recording()
            self._say(f"Llegaste al máximo de {x3.MAX_EVENTS} acciones por macro.", BAD)
            return "break"
        now = time.monotonic()
        if events:
            events[-1][2] = x3.real_delay((now - rec["last"]) * 1000)
        rec["last"] = now
        (held.append if down else held.remove)(key)
        events.append([key, down, 10])
        self._show_events()
        return "break"

    def _stop_recording(self):
        if not self.recording:
            return
        held, self.recording = self.recording["held"], None
        events = self.macros[self.current]
        events.extend([key, False, 10] for key in reversed(held))
        self.record_button.configure(text="Grabar teclas", fg_color=ACCENT)
        self._save_macros()
        self._show_events()
        self._say(f"Grabación terminada: {len(events)} acciones.")

    # edición
    def _selected(self):
        self._stop_recording()
        return [int(i) for i in self.tree.selection()]

    def _add_click(self, label):
        self.click_menu.set("Elegir…")
        selected = self._selected()
        if not self.current:
            return
        events = self.macros[self.current]
        if len(events) + 2 > x3.MAX_EVENTS:
            return self._say(f"Máximo {x3.MAX_EVENTS} acciones por macro.", BAD)
        code = next(c for c, n in keys.MOUSE.items() if n == label)
        at = selected[-1] + 1 if selected else len(events)
        events[at:at] = [[code, True, 10], [code, False, 10]]
        self._save_macros()
        self._show_events([at, at + 1])

    def _set_wait(self):
        selected = self._selected()
        if not self.current:
            return
        try:
            ms = int(self.wait_entry.get())
            if not 0 <= ms <= 50000:
                raise ValueError
        except ValueError:
            return self._say("La espera va de 0 a 50000 ms.", BAD)
        if not selected:
            return self._say("Selecciona las acciones que quieres cambiar (Ctrl o Mayús para varias).", BAD)
        real = x3.real_delay(ms)
        for i in selected:
            self.macros[self.current][i][2] = real
        self._save_macros()
        self._show_events(selected)
        self._say(f"Espera de {real} ms." + ("" if real == ms else " El mouse solo guarda pasos de 20 ms: 10, 30, 50…"))

    def _move(self, step):
        selected = self._selected()
        events = self.macros.get(self.current, [])
        if not selected or not 0 <= min(selected) + step or not max(selected) + step < len(events):
            return
        for i in selected if step < 0 else reversed(selected):
            events[i], events[i + step] = events[i + step], events[i]
        self._save_macros()
        self._show_events([i + step for i in selected])

    def _remove_events(self):
        selected = self._selected()
        if selected:
            events = self.macros[self.current]
            events[:] = [e for i, e in enumerate(events) if i not in selected]
            self._save_macros()
            self._show_events()

    def _apply_macros(self):
        self._stop_recording()
        if self.current and self.assign[self.button][1] == 0 and not self._read_loops():
            return self._say("«Veces» va de 1 a 255.", BAD)
        for i, (name, mode, loops) in self.assign.items():
            try:
                x3.macro_packet(i, self.macros[name], mode, loops)
            except ValueError as e:
                return self._say(f"«{x3.MACRO_BUTTONS[i][0]}», macro «{name}»: {e}.", BAD)
        self._save_macros()
        self.sending_macros = self.is_active
        self._commit("macros", self.macro_button)

    # ---------- audífonos ----------
    def _eq_moved(self, _=None):
        gains = [round(s.get()) for s in self.eq]
        for label, g in zip(self.eq_values, gains):
            label.configure(text=f"{g:+d}" if g else "0")
        self.preset.set(next((n for n, p in PRESETS.items() if p == gains), ""))

    def _show_eq(self, gains):
        for slider, g in zip(self.eq, gains):
            slider.set(g)
        self._eq_moved()

    def _side_moved(self, value):
        self.side_label.configure(text=f"Sidetone, oírte a ti mismo: {round(value)} %")

    def _show_side(self, level):
        self.side.set(level)
        self._side_moved(level)

    def _show_headset(self):
        saved = self.store["profiles"][self.profile]["headset"]
        gains, side = (saved["eq"], saved["sidetone"]) if saved else self.head_live or ([0] * 5, 0)
        self._show_eq(gains)
        self._show_side(side)

    def _apply_headset(self):
        self.store["profiles"][self.profile]["headset"] = {"eq": [round(s.get()) for s in self.eq],
                                                            "sidetone": round(self.side.get())}
        self._commit("headset", self.head_button)

    def _watch_headset(self):
        device = None
        while True:
            try:
                if device is None or not device.alive:
                    device = ProX()
                    saved = self.store["profiles"][self.store["active"]]["headset"]
                    if saved:  # el ajuste es temporal en los audífonos: se repone al conectar
                        device.set_eq(saved["eq"])
                        device.set_sidetone(saved["sidetone"])
                    self.events.put(("headset", (device, device.get_eq(), device.get_sidetone())))
            except (OSError, ValueError, KeyError, TypeError) as e:
                device = None
                self.events.put(("headset_off", str(e)))
            time.sleep(2)

    # ---------- micrófono ----------
    def _build_mic(self):
        page = self._page("mic", "Micrófono (igual en todos los perfiles)")
        self.mic_button = self._button(page, "Aplicar al micrófono", self._apply_mic)
        self.mic_button.configure(state="disabled")
        self.mic_button.pack(side="bottom", fill="x", padx=20, pady=20)
        self.mic_level, self.mic_out = (self._level(page, text) for text in
                                        ("Nivel de micrófono (ganancia de entrada)", "Nivel general de salida"))
        self.voice_on = ctk.CTkCheckBox(page, text="Ecualización de voz (Blue VO!CE)", text_color=TEXT,
                                        fg_color=ACCENT, hover_color=HOVER)
        self.voice_on.pack(anchor="w", padx=20, pady=(22, 8))
        bands = ctk.CTkFrame(page, fg_color="transparent")
        bands.pack(fill="both", expand=True, padx=14)
        bands.grid_rowconfigure(1, weight=1)
        self.voice = []
        for i, text in enumerate(("Bajo", "Medio", "Alto")):
            bands.grid_columnconfigure(i, weight=1)
            value = ctk.CTkLabel(bands, text="0.0 dB", text_color=TEXT)
            value.grid(row=0, column=i)
            top = bluevoice.GAIN_MAX
            slider = ctk.CTkSlider(bands, from_=-top, to=top, number_of_steps=20 * top, orientation="vertical",
                                   height=170, fg_color=LINE, progress_color=LINE, button_color=ACCENT,
                                   button_hover_color=HOVER,
                                   command=lambda v, label=value: label.configure(text=f"{v:+.1f} dB"))
            slider.grid(row=1, column=i, sticky="ns", pady=4)
            name = ctk.CTkLabel(bands, text=text, text_color=MUTED)
            name.grid(row=2, column=i)
            self.voice.append((slider, value, name, text))

    def _level(self, page, text):
        label = ctk.CTkLabel(page, text=text, text_color=MUTED, anchor="w")
        label.pack(fill="x", padx=20, pady=(12, 4))
        slider = ctk.CTkSlider(page, from_=0, to=100, number_of_steps=100, fg_color=LINE, progress_color=ACCENT,
                               button_color=ACCENT, button_hover_color=HOVER,
                               command=lambda v: label.configure(text=f"{text}: {round(v)}"))
        slider.pack(fill="x", padx=16)
        slider.show = lambda v: (slider.set(v), label.configure(text=f"{text}: {round(v)}"))
        return slider

    def _refresh_mic(self):
        self.jobs.put((None, lambda: ("mic", (micvol.get(), bluevoice.read()))))

    def _apply_mic(self):
        level, out = round(self.mic_level.get()), round(self.mic_out.get())
        eq_on, gains = bool(self.voice_on.get()), [round(s.get(), 1) + 0.0 for s, *_ in self.voice]

        def job():
            now = bluevoice.write(out, eq_on, gains)
            micvol.set(level)
            return "mic_sent", (micvol.get(), now)

        self._run(self.mic_button, job)

    def _show_mic(self, level, voice):
        self.mic_level.show(level)
        self.mic_out.show(voice["volume"])
        (self.voice_on.select if voice["eq_on"] else self.voice_on.deselect)()
        for (slider, value, name, text), gain, freq in zip(self.voice, voice["gains"], voice["freqs"]):
            slider.set(gain)
            value.configure(text=f"{gain:+.1f} dB")
            name.configure(text=f"{text} · {freq} Hz")
        self.mic_button.configure(state="normal")

    # ---------- infraestructura ----------
    def _run(self, button, job):
        if button:
            button.configure(state="disabled")
        self._say("Aplicando…")
        self.jobs.put((button, job))

    def _worker(self):
        while True:
            button, job = self.jobs.get()
            self.working = True
            try:
                self.events.put(job())
            except (OSError, ValueError) as e:
                self.events.put(("error", str(e)))
            self.working = False
            if button:
                self.events.put(("enable", button))

    def _pump(self):
        while not self.events.empty():
            kind, data = self.events.get()
            if kind == "tray":
                if data == "quit":
                    self.after(0, self._quit)
                    return  # la app se está cerrando
                self._show()
            elif kind == "battery":
                self.mouse_state.configure(text=f"Batería {data} %", text_color=BAD if data <= LOW_BATTERY else OK)
                self._check_battery(data)
                self._retry_sync()
            elif kind == "offline":
                self.mouse_state.configure(text="Mouse apagado o dormido", text_color=MUTED)
            elif kind == "stage":
                if self.is_active:
                    self.stage.set(data)
                self._retry_sync()
            elif kind == "mouse":
                self.mouse_state.configure(text=data[0], text_color=data[1])
            elif kind == "synced":
                self._synced(data)
            elif kind == "target":
                if data in self.store["profiles"] and data != self.store["active"]:
                    self._activate(data)
            elif kind in ("mic", "mic_sent"):
                self._show_mic(*data)
                if kind == "mic_sent":
                    self._say("Micrófono actualizado y verificado.", OK)
            elif kind == "headset":
                self.headset, *self.head_live = data
                self.head_state.configure(text="Conectado", text_color=OK)
                for label, hz in zip(self.eq_names, self.headset.bands):
                    label.configure(text=f"{hz / 1000:.0f} kHz" if hz >= 1000 else f"{hz} Hz")
                self._show_headset()
                self.head_button.configure(state="normal")
            elif kind == "headset_off":
                self.headset = None
                self.head_state.configure(text="Desconectado", text_color=BAD)
                self.head_button.configure(state="disabled")
            elif kind == "error":
                self._say(data, BAD)
            elif kind == "enable" and (data is not self.head_button or self.headset):
                if data is self.macro_button:
                    self.sending_macros = False
                data.configure(state="normal")
        self.after(100, self._pump)

    def _check_battery(self, level):
        """Avisa una vez al 20 % y otra al 10 %; se rearma al cargar el mouse."""
        if level >= LOW_BATTERY + 20:  # margen para no repetir si la lectura oscila
            self.warned = 100
        elif level <= LOW_BATTERY and level < self.warned:
            if self.tray.notify("Batería baja del mouse", f"Al Attack Shark X3 le queda {level} %. Ponlo a cargar."):
                self.warned = level

    def _retry_sync(self):
        if self.retry:
            parts, self.retry = tuple(self.retry), set()
            self._sync(parts)

    def _backup(self):
        try:
            CONFIG.with_name("config_antes_de_perfiles.json").write_bytes(CONFIG.read_bytes())
        except OSError:
            pass

    def _write(self):
        try:
            CONFIG.parent.mkdir(parents=True, exist_ok=True)
            tmp = CONFIG.with_suffix(".tmp")  # si se corta la luz, queda el archivo anterior
            tmp.write_text(json.dumps(self.store, indent=2), "utf-8")
            os.replace(tmp, CONFIG)
        except OSError as e:
            self._say(f"No pude guardar la configuración: {e.strerror}", BAD)

    def _say(self, text, color=MUTED):
        self.status.configure(text=text, text_color=color)


if __name__ == "__main__":
    in_tray = "--bandeja" in sys.argv
    if not tray.already_running(show=not in_tray):
        ctk.set_appearance_mode("dark")
        App(hidden=in_tray).mainloop()
