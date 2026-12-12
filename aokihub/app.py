#!/usr/bin/env python3
"""
aokihub - a clean, offline, black-themed planning utility.

This is an ORIGINAL, benign application. It:
  * does NOT control, inject into, or automate any game client
  * does NOT connect to any external host (the only socket is a mock server
    bound to 127.0.0.1, used to teach framing/dispatch locally)
  * does NOT collect or store credentials

It exists as a safe replacement for the risky "Lucifer" tooling: a catalog
browser, a local task planner with countdowns, a countdown timer, notes, and a
local protocol playground.
"""

import json
import os
import sys
import threading
import time
import tkinter as tk
from tkinter import ttk, filedialog, messagebox, simpledialog

import items_dat
import fuzz as proto_fuzz
import mock_proto
import proto_docs
from lua_engine import HAVE_LUA, LUA_IMPL
from sim import Simulation
from workers import WorkerManager

if getattr(sys, "frozen", False):
    APP_DIR = os.path.dirname(sys.executable)
    BUNDLE_DIR = getattr(sys, "_MEIPASS", APP_DIR)
else:
    APP_DIR = os.path.dirname(os.path.abspath(__file__))
    BUNDLE_DIR = APP_DIR


def _data_dir():
    """Writable location for state/notes (works next to the exe or in %LOCALAPPDATA%)."""
    if getattr(sys, "frozen", False):
        base = os.path.join(os.environ.get("LOCALAPPDATA", APP_DIR), "aokihub")
    else:
        base = APP_DIR
    try:
        os.makedirs(base, exist_ok=True)
    except Exception:
        base = APP_DIR
    return base


DATA_DIR = _data_dir()
STATE_FILE = os.path.join(DATA_DIR, "aokihub_state.json")
NOTES_FILE = os.path.join(DATA_DIR, "aokihub_notes.txt")

# ------------------------------- theme -------------------------------------
# Single, dark-only palette: pure-black background with white text.
# (The former light theme and its header toggle were removed by request.)
THEMES = {
    "dark": {
        "BG":      "#000000",   # pure black
        "SIDEBAR": "#000000",   # black sidebar
        "PANEL":   "#0d0d0d",   # cards, a hair above black so they read
        "PANEL2":  "#1a1a1a",   # secondary surface / buttons
        "BORDER":  "#2e2e2e",   # border
        "FG":      "#ffffff",   # white text
        "MUTED":   "#a6a6a6",   # grey secondary text
        "ACCENT":  "#ffffff",   # white accent (selected stripe / buttons)
        "ACCENT2": "#d0d0d0",   # accent hover
        "BRAND":   "#ffffff",
        "OK":      "#d9d9d9",
        "WARN":    "#b3b3b3",
        "BAD":     "#f2f2f2",
        "LOGO_TILE": "#ffffff",
    },
}

# Type scale: planMD uses Plus Jakarta Sans (UI) + JetBrains Mono (code).
FONT_UI = "Plus Jakarta Sans"
FONT_MONO = "JetBrains Mono"

# Fixed sidebar text colors (light on the black sidebar).
SIDEBAR_FG = "#eef7f9"        # fixed light text
SIDEBAR_MUTED = "#7fa0a8"     # fixed light-muted
SIDEBAR_ACTIVE = "#1e1e1e"   # neutral highlight on the black sidebar

# Active palette is a set of module-level names so the ~200 literal call sites
# keep working unchanged. `set_theme()` rebinds them from THEMES.
BG = SIDEBAR = PANEL = PANEL2 = BORDER = FG = MUTED = ""
ACCENT = ACCENT2 = BRAND = OK = WARN = BAD = LOGO_TILE = ""

# Role -> palette key, used to recolor existing widgets on a theme switch.
_THEME_KEYS = ("BG", "SIDEBAR", "PANEL", "PANEL2", "BORDER", "FG", "MUTED",
               "ACCENT", "ACCENT2", "BRAND", "OK", "WARN", "BAD", "LOGO_TILE")
_COLOR_TO_KEY = {}      # current color hex -> role key
_widget_roles = []      # [(widget, kind, role_key)] captured at build time


def set_theme(name="dark"):
    """Rebind the module-level palette globals from THEMES (dark-only)."""
    global _COLOR_TO_KEY
    pal = THEMES.get(name, THEMES["dark"])
    g = globals()
    for k in _THEME_KEYS:
        g[k] = pal[k]
    _COLOR_TO_KEY = {pal[k]: k for k in _THEME_KEYS}
    return name


def resolve_color(value, kind):
    """Map a literal color to a role key so it can be re-themed later."""
    if value in _COLOR_TO_KEY:
        return _COLOR_TO_KEY[value]
    return None


set_theme("dark")


# --- theme-aware widgets ---------------------------------------------------
# Instead of editing every call site, wrap the Tk widget constructors once so
# each widget remembers the palette ROLE of its bg/fg. `recolor_tree()` can then
# repaint the whole UI when the theme flips.
def _install_theme_hooks():
    import functools

    kinds = ["Frame", "Label", "Button", "Entry", "Text", "Checkbutton",
             "Canvas", "Listbox", "Menubutton", "Radiobutton", "Spinbox",
             "Toplevel"]
    for kind in kinds:
        cls = getattr(tk, kind, None)
        if cls is None:
            continue
        orig_init = cls.__init__

        def make(orig_init=orig_init, kind=kind):
            @functools.wraps(orig_init)
            def wrapper(self, *args, **kw):
                roles = {}
                for opt in ("bg", "background"):
                    k = resolve_color(kw.get(opt), "bg")
                    if k:
                        roles["bg"] = k
                for opt in ("fg", "foreground"):
                    k = resolve_color(kw.get(opt), "fg")
                    if k:
                        roles["fg"] = k
                orig_init(self, *args, **kw)
                if roles:
                    self._aoki_roles = roles
                    _widget_roles.append((self, kind, roles))
            return wrapper

        cls.__init__ = make()


def recolor_tree(root):
    """Repaint every hooked widget from the active palette."""
    for w, kind, roles in list(_widget_roles):
        try:
            if not w.winfo_exists():
                continue
            opts = {}
            if "bg" in roles:
                opts["bg"] = globals()[roles["bg"]]
            if "fg" in roles:
                opts["fg"] = globals()[roles["fg"]]
            if opts:
                w.configure(**opts)
        except Exception:
            pass


_install_theme_hooks()

TASK_TYPES = ["Farm", "Plant", "Splice", "Rotation", "Harvest", "Other"]

CATALOG_CANDIDATES = [
    os.path.join(BUNDLE_DIR, "pack.json"),
    os.path.join(APP_DIR, "pack.json"),
    os.path.join(DATA_DIR, "pack.json"),
]

ITEMS_CANDIDATES = [
    os.path.join(BUNDLE_DIR, "items.dat"),
    os.path.join(APP_DIR, "items.dat"),
    os.path.join(DATA_DIR, "items.dat"),
]

RARITY_NAMES = {0: "Common", 1: "Uncommon", 2: "Rare", 3: "Legendary"}

# Shown on the startup license gate, before the app is revealed.
LICENSE_DISCLAIMER = (
    "aokihub is an original, offline, local-only learning tool. It does NOT\n"
    "connect to any external host, does NOT control or automate any game, and\n"
    "does NOT handle real credentials. The only network socket is a mock\n"
    "server bound to 127.0.0.1."
)

LICENSE_TEXT = """MIT License

Copyright (c) 2026 Gathan Ega Fyandhika

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE."""


def fonts_available():
    """Return (ui_font, mono_font) actually present, with safe fallbacks."""
    try:
        import tkinter.font as tkfont
        fams = set(tkfont.families())
    except Exception:
        fams = set()
    ui = FONT_UI if FONT_UI in fams else "Segoe UI"
    mono = FONT_MONO if FONT_MONO in fams else "Consolas"
    return ui, mono


UI_FONT, MONO_FONT = "Segoe UI", "Consolas"


def ui(size=10, weight="normal"):
    return (UI_FONT, size, weight)


def mono(size=10, weight="normal"):  # noqa: F811 - shadows the palette name
    return (MONO_FONT, size, weight)


def card(parent, **kw):
    return tk.Frame(parent, bg=PANEL, highlightbackground=BORDER,
                    highlightthickness=1, bd=0, **kw)


class AokiHub(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("aokimarket · aokihub")
        self.geometry("1160x720")
        self.minsize(960, 600)

        global UI_FONT, MONO_FONT
        UI_FONT, MONO_FONT = fonts_available()

        # Load persisted theme (falls back to dark).
        try:
            self._theme_name = self._load_state().get("theme", "dark")
        except Exception:
            self._theme_name = "dark"
        if self._theme_name not in THEMES:
            self._theme_name = "dark"
        set_theme(self._theme_name)
        _widget_roles.clear()
        self.configure(bg=BG)

        self.state = self._load_state()
        self.packs = []
        self.catalog_path = self.state.get("last_catalog", "")

        self.items_path = self.state.get("last_items", "")
        self.items = []
        self.items_version = 0
        self.items_declared = 0
        self.items_filtered = []

        self.scripts_dir = os.path.join(APP_DIR, "scripts")
        os.makedirs(self.scripts_dir, exist_ok=True)
        self.sim = Simulation()
        self.manager = WorkerManager(self.scripts_dir, self.sim)
        self.worker_logs = {}
        self.selected_worker = None
        self.current_script = None
        if not self.manager.all():
            self.manager.add("worker1")

        self.planner_running = False

        self._setup_style()
        # The license gate is shown first; accepting it builds the real UI.
        self._show_license_gate()

    # --------------------------- license gate -------------------------------
    def _show_license_gate(self):
        """Render the startup license screen. `_accept_license()` opens the app."""
        self.license_frame = tk.Frame(self, bg=BG)
        self.license_frame.pack(fill="both", expand=True)

        wrap = tk.Frame(self.license_frame, bg=BG)
        wrap.pack(fill="both", expand=True, padx=40, pady=32)

        head = tk.Frame(wrap, bg=BG)
        head.pack(fill="x")
        img = self._load_logo(40)
        if img is not None:
            self._license_logo = img  # keep a reference alive
            tile = tk.Frame(head, bg=LOGO_TILE)
            tile.pack(side="left")
            tk.Label(tile, image=img, bg=LOGO_TILE, bd=0).pack(padx=11, pady=11)
        title = tk.Frame(head, bg=BG)
        title.pack(side="left", padx=(14, 0))
        tk.Label(title, text="aokimarket · aokihub", bg=BG, fg=FG,
                 font=ui(20, "bold")).pack(anchor="w")
        tk.Label(title, text="License & Terms", bg=BG, fg=MUTED,
                 font=ui(10)).pack(anchor="w")

        # Disclaimer callout.
        note = card(wrap)
        note.pack(fill="x", pady=(18, 12))
        tk.Label(note, text="Safety & usage disclaimer", bg=PANEL, fg=BRAND,
                 font=ui(11, "bold")).pack(anchor="w", padx=16, pady=(12, 4))
        tk.Label(note, text=LICENSE_DISCLAIMER, bg=PANEL, fg=MUTED, justify="left",
                 font=ui(10)).pack(anchor="w", padx=16, pady=(0, 14))

        # Scrollable MIT license body.
        box = card(wrap)
        box.pack(fill="both", expand=True)
        tk.Label(box, text="MIT License", bg=PANEL, fg=FG,
                 font=ui(12, "bold")).pack(anchor="w", padx=16, pady=(12, 4))
        body = tk.Frame(box, bg=PANEL)
        body.pack(fill="both", expand=True, padx=8, pady=(0, 12))
        sb = ttk.Scrollbar(body, orient="vertical")
        sb.pack(side="right", fill="y")
        txt = tk.Text(body, bg=PANEL2, fg=FG, bd=0, wrap="word", height=12,
                      font=mono(9), padx=12, pady=10, relief="flat",
                      insertbackground=FG, yscrollcommand=sb.set)
        txt.insert("1.0", LICENSE_TEXT)
        txt.configure(state="disabled")
        txt.pack(side="left", fill="both", expand=True)
        sb.configure(command=txt.yview)

        # Actions.
        actions = tk.Frame(wrap, bg=BG)
        actions.pack(fill="x", pady=(16, 0))
        self._btn(actions, "I Agree — Continue", self._accept_license,
                  accent=True).pack(side="right")
        self._btn(actions, "Quit", self.destroy).pack(side="right", padx=(0, 8))
        tk.Label(actions,
                 text="aokihub is provided under the MIT License. By continuing you accept its terms.",
                 bg=BG, fg=MUTED, font=ui(9)).pack(side="left")

    def _accept_license(self):
        """Dismiss the gate and start the app."""
        try:
            self.license_frame.destroy()
        except Exception:
            pass
        self._widget_roles = [r for r in _widget_roles
                              if r[0] is not self.license_frame]
        self._build_layout()
        self._load_notes()
        self._autodiscover_catalog()
        self._autodiscover_items()
        self._show_page("catalog")
        self._tick_id = self.after(1000, self._tick)
        self._poll_id = self.after(500, self._poll_workers)
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    def _on_close(self):
        """Persist local state, then close."""
        self._save_state()
        self.destroy()

    # ----------------------------- styling ----------------------------------
    def _setup_style(self):
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure(".", background=BG, foreground=FG,
                        fieldbackground=PANEL2, bordercolor=BORDER,
                        focuscolor=ACCENT, font=ui(10))
        style.configure("TCombobox", fieldbackground=PANEL2, background=PANEL2,
                        foreground=FG, arrowcolor=FG, selectbackground=PANEL2,
                        selectforeground=FG)
        style.map("TCombobox",
                  fieldbackground=[("readonly", PANEL2)],
                  foreground=[("readonly", FG)])
        style.configure("Treeview", background=PANEL, fieldbackground=PANEL,
                        foreground=FG, bordercolor=BORDER, rowheight=28,
                        borderwidth=0)
        style.configure("Treeview.Heading", background=PANEL2, foreground=MUTED,
                        relief="flat", font=ui(10, "bold"))
        style.map("Treeview",
                  background=[("selected", ACCENT)],
                  foreground=[("selected", "#000000")])
        style.map("Treeview.Heading", background=[("active", PANEL2)])
        style.configure("TScrollbar", background=PANEL2, troughcolor=BG,
                        bordercolor=BG, arrowcolor=MUTED)
        style.configure("TSpinbox", fieldbackground=PANEL2, foreground=FG,
                        arrowcolor=FG, background=PANEL2)

    # ----------------------------- layout -----------------------------------
    def _build_layout(self):
        self.overrideredirect(True)      # borderless, custom black chrome
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(2, weight=1)
        self._current_page = "catalog"
        self._maxed = False
        self._restore_geo = self.geometry()

        # ---- custom title bar: logo, centered title, window controls ------
        titlebar = tk.Frame(self, bg=PANEL2, height=36)
        titlebar.grid(row=0, column=0, sticky="ew")
        # Children are pack-managed, so freeze the frame's own height (a
        # grid_propagate call would not stop pack from growing it).
        titlebar.pack_propagate(False)
        self._titlebar = titlebar

        self.logo_img = self._load_logo(20)
        if self.logo_img is not None:
            tk.Label(titlebar, image=self.logo_img, bg=LOGO_TILE,
                     bd=0).pack(side="left", padx=(8, 7), pady=5)
        tk.Label(titlebar, text="aokihub", bg=PANEL2, fg=FG,
                 font=ui(10, "bold")).pack(side="left")
        center = tk.Label(titlebar, text="aokimarket · aokihub", bg=PANEL2,
                          fg=MUTED, font=ui(9))
        center.place(relx=0.5, rely=0.5, anchor="center")

        def ctrl(text, cmd, color=MUTED):
            b = tk.Button(titlebar, text=text, command=cmd, bd=0, bg=PANEL2,
                          fg=color, activebackground=BORDER,
                          activeforeground=FG, font=ui(10), padx=10, pady=0,
                          cursor="hand2", highlightthickness=0, takefocus=0)
            b.pack(side="right", fill="y")
            return b
        ctrl("✕", self._on_close, BAD)      # close
        ctrl("⏻", self._lock)               # logout / re-lock
        ctrl("▢", self._toggle_max)         # maximize / restore
        ctrl("—", self._minimize)           # minimize

        for w in (titlebar, center):
            w.bind("<ButtonPress-1>", self._start_move)
            w.bind("<B1-Motion>", self._on_move)
            w.bind("<Double-Button-1>", lambda e: self._toggle_max())
        self.bind("<Map>", self._on_map)

        # ---- horizontal tab strip (scrollable at any width) ----------------
        tabbar = tk.Frame(self, bg=BG)
        tabbar.grid(row=1, column=0, sticky="ew")
        tabrow = tk.Frame(tabbar, bg=BG)
        tabrow.pack(fill="x")
        tcan = tk.Canvas(tabrow, bg=BG, height=1, highlightthickness=0, bd=0)
        tcan.pack(side="left", fill="x", expand=True)
        self._tab_canvas = tcan
        tabs = tk.Frame(tcan, bg=BG)
        tcan.create_window((0, 0), window=tabs, anchor="nw")
        tabs.bind("<Configure>",
                  lambda e: tcan.configure(scrollregion=tcan.bbox("all")))

        def _tabwheel(ev, c=tcan):
            c.xview_scroll(-1 if ev.delta > 0 else 1, "units")
            return "break"

        self.nav_buttons = {}
        NAV = [("catalog", "Catalog"), ("items", "Items"),
               ("planner", "Planner"), ("simulation", "Simulation"),
               ("protocol", "Protocol"), ("localproto", "Local Proto"),
               ("fuzzer", "Fuzzer"), ("detection", "Detection"),
               ("workers", "Workers"), ("scripts", "Scripts"),
               ("notes", "Notes"), ("about", "About")]
        cell_h = 0
        for name, label in NAV:
            cell = tk.Frame(tabs, bg=BG)
            cell.pack(side="left")
            b = tk.Button(cell, text=label, bd=0, bg=BG, fg=MUTED,
                          activebackground=PANEL2, activeforeground=FG,
                          font=ui(8), padx=8, pady=6, cursor="hand2",
                          highlightthickness=0,
                          command=lambda n=name: self._show_page(n))
            b.pack(fill="both", expand=True)
            ind = tk.Frame(cell, bg=BG, height=2)
            ind.pack(side="bottom", fill="x")
            # Fix each tab to its natural size so the 2px underline is never
            # clipped when Tk's scaling is large (e.g. 150%/200% displays).
            need_h = b.winfo_reqheight() + 2
            cell.configure(width=b.winfo_reqwidth(), height=need_h)
            cell.pack_propagate(False)
            cell_h = max(cell_h, need_h)
            for w in (cell, b):
                w.bind("<MouseWheel>", _tabwheel)
            self.nav_buttons[name] = (b, ind, cell)
        tcan.configure(height=cell_h)
        tabs.bind("<MouseWheel>", _tabwheel)

        tk.Frame(tabbar, bg=BORDER, height=1).pack(fill="x")

        # ---- page body -----------------------------------------------------
        self.main = tk.Frame(self, bg=BG)
        self.main.grid(row=2, column=0, sticky="nsew")

        self.body = tk.Frame(self.main, bg=BG)
        self.body.pack(fill="both", expand=True, padx=24, pady=(18, 20))
        # Let pages expand to fill, and shrink with the window (without these
        # weights grid sizes the body to the widest page, overflowing the window).
        self.body.grid_rowconfigure(0, weight=1)
        self.body.grid_columnconfigure(0, weight=1)

        self.pages = {}
        for name, builder in [("catalog", self._page_catalog),
                              ("items", self._page_items),
                              ("planner", self._page_planner),
                              ("simulation", self._page_simulation),
                              ("protocol", self._page_protocol),
                              ("localproto", self._page_localproto),
                              ("fuzzer", self._page_fuzzer),
                              ("detection", self._page_detection),
                              ("workers", self._page_workers),
                              ("scripts", self._page_scripts),
                              ("notes", self._page_notes),
                              ("about", self._page_about)]:
            f = tk.Frame(self.body, bg=BG)
            f.grid(row=0, column=0, sticky="nsew")
            self.pages[name] = f
            builder(f)

        # Resize grip at the bottom-right (borderless windows have no border).
        grip = tk.Label(self, text="◢", bg=BG, fg=MUTED, font=ui(11),
                        cursor="bottom_right_corner")
        grip.place(relx=1.0, rely=1.0, anchor="se")
        grip.bind("<ButtonPress-1>", self._start_resize)
        grip.bind("<B1-Motion>", self._on_resize)

    # ---- custom window chrome (borderless) -------------------------------
    def _start_move(self, event):
        self._drag_off = (event.x_root - self.winfo_x(),
                          event.y_root - self.winfo_y())

    def _on_move(self, event):
        if not hasattr(self, "_drag_off"):
            return
        self.geometry("+%d+%d" % (event.x_root - self._drag_off[0],
                                  event.y_root - self._drag_off[1]))

    def _start_resize(self, event):
        self._resize_from = (event.x_root, event.y_root,
                             self.winfo_width(), self.winfo_height())

    def _on_resize(self, event):
        if not hasattr(self, "_resize_from"):
            return
        minw, minh = self.minsize()
        w = max(minw, self._resize_from[2] + event.x_root - self._resize_from[0])
        h = max(minh, self._resize_from[3] + event.y_root - self._resize_from[1])
        self.geometry("%dx%d" % (w, h))

    def _minimize(self):
        # Disable the borderless flag so the window can minimise/restore via
        # the taskbar; _on_map turns it back on when it is restored.
        try:
            self.overrideredirect(False)
            self.iconify()
        except Exception:
            pass

    def _on_map(self, event=None):
        # <Map> also fires for every child widget; only react to the window.
        if event is not None and event.widget is not self:
            return
        if getattr(self, "pages", None):   # chrome only exists after the gate
            try:
                if not self.overrideredirect():
                    self.after(30, lambda: self.overrideredirect(True))
            except Exception:
                pass

    def _toggle_max(self):
        try:
            if getattr(self, "_maxed", False):
                self.geometry(self._restore_geo)
                self._maxed = False
            else:
                self._restore_geo = self.geometry()
                sw = self.winfo_screenwidth()
                sh = self.winfo_screenheight()
                self.geometry("%dx%d+0+0" % (sw, sh))
                self._maxed = True
        except Exception:
            pass

    def _lock(self):
        """Logout / re-lock: stop timers + server and show the license gate."""
        for attr in ("_tick_id", "_poll_id"):
            try:
                self.after_cancel(getattr(self, attr))
            except Exception:
                pass
        try:
            self._lp_stop()
        except Exception:
            pass
        self.planner_running = False
        try:
            self._save_state()
        except Exception:
            pass
        for w in list(self.winfo_children()):
            w.destroy()
        self.pages = {}
        self.nav_buttons = {}
        self.overrideredirect(False)
        self._show_license_gate()

    def _load_logo(self, size):
        """Load the aokimarket mark as a Tk image, or None if unavailable."""
        path = os.path.join(BUNDLE_DIR, "assets", "logo.png")
        try:
            if not os.path.exists(path):
                path = os.path.join(APP_DIR, "assets", "logo.png")
            img = tk.PhotoImage(file=path)
            factor = max(1, round(img.width() / size))
            if factor > 1:
                img = img.subsample(factor, factor)
            return img
        except Exception:
            return None

    def _show_page(self, name):
        self._current_page = name
        self.pages[name].tkraise()
        active = None
        for n, (b, ind, cell) in self.nav_buttons.items():
            if n == name:
                b.configure(bg=PANEL2, fg=FG)
                ind.configure(bg=ACCENT)
                cell.configure(bg=PANEL2)
                active = cell
            else:
                b.configure(bg=BG, fg=MUTED)
                ind.configure(bg=BG)
                cell.configure(bg=BG)
        self._reveal_tab(active)

    def _reveal_tab(self, cell):
        """Scroll the tab strip so the active tab is fully visible."""
        can = getattr(self, "_tab_canvas", None)
        if cell is None or can is None:
            return
        try:
            tabs = cell.master
            total = tabs.winfo_width()
            if total <= 1:
                return
            x, w = cell.winfo_x(), cell.winfo_width()
            view_w = can.winfo_width()
            left = can.canvasx(0)
            if x < left:
                can.xview_moveto(x / total)
            elif x + w > left + view_w:
                can.xview_moveto(max(0, x + w - view_w) / total)
        except Exception:
            pass

    # --------------------------- helpers ------------------------------------
    def _load_state(self):
        default = {"tasks": [], "last_catalog": "", "last_items": "", "notes": "",
                   "theme": "dark", "last_session": {}}
        try:
            with open(STATE_FILE, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            for k, v in default.items():
                data.setdefault(k, v)
            return data
        except Exception:
            return default

    def _save_state(self):
        try:
            with open(STATE_FILE, "w", encoding="utf-8") as fh:
                json.dump(self.state, fh, indent=2)
        except Exception as exc:
            print("state save failed:", exc)

    def _load_notes(self):
        if os.path.exists(NOTES_FILE):
            try:
                with open(NOTES_FILE, "r", encoding="utf-8") as fh:
                    self.state["notes"] = fh.read()
            except Exception:
                pass

    def _autodiscover_catalog(self):
        if self.catalog_path and os.path.exists(self.catalog_path):
            self._load_catalog(self.catalog_path)
            return
        for cand in CATALOG_CANDIDATES:
            if os.path.exists(cand):
                self._load_catalog(cand)
                return

    def _load_catalog(self, path):
        try:
            with open(path, "r", encoding="utf-8") as fh:
                raw = json.load(fh)
        except Exception as exc:
            messagebox.showerror("aokihub", "Could not read config:\n%s" % exc)
            return
        packs = []
        if isinstance(raw, dict):
            for name, val in raw.items():
                if isinstance(val, dict) and ("items" in val or "id" in val):
                    packs.append({
                        "name": name,
                        "id": val.get("id", ""),
                        "items": ", ".join(str(x) for x in val.get("items", [])),
                        "price": val.get("price", ""),
                    })
        packs.sort(key=lambda p: str(p["name"]).lower())
        self.packs = packs
        self.catalog_path = path
        self.state["last_catalog"] = path
        self._save_state()
        if hasattr(self, "catalog_tree"):
            self._refresh_catalog()

    # ---------------------------- catalog -----------------------------------
    def _page_catalog(self, f):
        tk.Label(f, text="Catalog", bg=BG, fg=FG,
                 font=ui(22, "bold")).pack(anchor="w")
        tk.Label(f, text="Read-only view of a local pack.json config",
                 bg=BG, fg=MUTED, font=ui(10)).pack(anchor="w",
                                                              pady=(2, 14))

        bar = tk.Frame(f, bg=BG)
        bar.pack(fill="x", pady=(0, 10))
        self.catalog_entry = tk.Entry(bar, bg=PANEL2, fg=FG, bd=0,
                                      insertbackground=FG, font=ui(10))
        self.catalog_entry.pack(side="left", fill="x", expand=True, ipady=7, padx=(0, 8))
        if self.catalog_path:
            self.catalog_entry.insert(0, self.catalog_path)
        self._btn(bar, "Browse", self._browse_catalog).pack(side="left", padx=4)
        self._btn(bar, "Load", self._reload_catalog, accent=True).pack(side="left", padx=4)

        wrap = tk.Frame(f, bg=BG)
        wrap.pack(fill="both", expand=True)
        cols = ("name", "id", "items", "price")
        self.catalog_tree = ttk.Treeview(wrap, columns=cols, show="headings")
        for c, t, w in [("name", "Pack", 340), ("id", "ID", 200),
                        ("items", "Item IDs", 260), ("price", "Price", 110)]:
            self.catalog_tree.heading(c, text=t)
            self.catalog_tree.column(c, width=w, anchor="w")
        vs = ttk.Scrollbar(wrap, orient="vertical", command=self.catalog_tree.yview)
        self.catalog_tree.configure(yscrollcommand=vs.set)
        self.catalog_tree.pack(side="left", fill="both", expand=True)
        vs.pack(side="right", fill="y")
        self._refresh_catalog()

    def _refresh_catalog(self):
        for i in self.catalog_tree.get_children():
            self.catalog_tree.delete(i)
        for p in self.packs:
            self.catalog_tree.insert("", "end",
                                     values=(p["name"], p["id"], p["items"], p["price"]))

    def _browse_catalog(self):
        p = filedialog.askopenfilename(title="Select pack.json",
                                       filetypes=[("JSON", "*.json"), ("All", "*.*")])
        if p:
            self.catalog_entry.delete(0, "end")
            self.catalog_entry.insert(0, p)
            self._load_catalog(p)

    def _reload_catalog(self):
        p = self.catalog_entry.get().strip()
        if p:
            self._load_catalog(p)

    # ----------------------------- items ------------------------------------
    def scaling(self):
        """Tk's current pixels-per-point scale (1.33 at 96 DPI)."""
        return float(self.tk.call("tk", "scaling"))

    def _page_items(self, f):
        tk.Label(f, text="Items", bg=BG, fg=FG,
                 font=ui(22, "bold")).pack(anchor="w")
        self.items_status = tk.Label(
            f, text="Read-only item database — no file is ever modified",
            bg=BG, fg=MUTED, font=ui(10))
        self.items_status.pack(anchor="w", pady=(2, 14))

        bar = tk.Frame(f, bg=BG)
        bar.pack(fill="x", pady=(0, 8))
        self.items_entry = tk.Entry(bar, bg=PANEL2, fg=FG, bd=0,
                                    insertbackground=FG, font=ui(10))
        self.items_entry.pack(side="left", fill="x", expand=True, ipady=7,
                              padx=(0, 8))
        if self.items_path:
            self.items_entry.insert(0, self.items_path)
        self._btn(bar, "Browse", self._browse_items).pack(side="left", padx=4)
        self._btn(bar, "Load", self._reload_items, accent=True).pack(side="left", padx=4)

        search = tk.Frame(f, bg=BG)
        search.pack(fill="x", pady=(0, 10))
        tk.Label(search, text="Search", bg=BG, fg=MUTED,
                 font=ui(9)).pack(side="left", padx=(0, 8))
        self.items_search = tk.Entry(search, bg=PANEL2, fg=FG, bd=0,
                                     insertbackground=FG, font=ui(10))
        self.items_search.pack(side="left", fill="x", expand=True, ipady=6)
        self.items_search.bind("<KeyRelease>", lambda _e: self._filter_items())
        self.items_count = tk.Label(search, text="", bg=BG, fg=MUTED,
                                    font=ui(9))
        self.items_count.pack(side="left", padx=(10, 0))

        wrap = tk.Frame(f, bg=BG)
        wrap.pack(fill="both", expand=True)
        cols = ("id", "name", "rarity", "grow", "type")
        self.items_tree = ttk.Treeview(wrap, columns=cols, show="headings")
        style = ttk.Style(self)
        # Tk scales fonts but not style metrics, so match the row height to DPI.
        style.configure("Items.Treeview", rowheight=int(24 * self.scaling()))
        self.items_tree.configure(style="Items.Treeview")
        for c, t, w, a in [("id", "ID", 80, "e"), ("name", "Name", 300, "w"),
                           ("rarity", "Rarity", 110, "w"),
                           ("grow", "Grow time", 110, "e"),
                           ("type", "Type", 90, "e")]:
            self.items_tree.heading(c, text=t)
            self.items_tree.column(c, width=w, anchor=a)
        vs = ttk.Scrollbar(wrap, orient="vertical", command=self.items_tree.yview)
        self.items_tree.configure(yscrollcommand=vs.set)
        self.items_tree.pack(side="left", fill="both", expand=True)
        vs.pack(side="right", fill="y")
        self.items_tree.bind("<<TreeviewSelect>>", self._show_item_info)

        info = card(f)
        info.pack(fill="x", pady=(10, 0))
        self.items_info = tk.Label(info, text="Select an item to see its info.",
                                   bg=PANEL, fg=MUTED, font=ui(10),
                                   anchor="w", justify="left", wraplength=900)
        self.items_info.pack(fill="x", padx=16, pady=10)

        self._refresh_items()

    def _autodiscover_items(self):
        if self.items_path and os.path.exists(self.items_path):
            self._load_items(self.items_path)
            return
        for cand in ITEMS_CANDIDATES:
            if os.path.exists(cand):
                self._load_items(cand)
                return

    def _load_items(self, path):
        try:
            version, declared, items = items_dat.load(path)
        except (items_dat.ItemsDatError, OSError) as exc:
            messagebox.showerror("aokihub", "Could not read items.dat:\n%s" % exc)
            return
        self.items = items
        self.items_version = version
        self.items_declared = declared
        self.items_path = path
        self.state["last_items"] = path
        self._save_state()

        note = ""
        if len(items) < declared:
            note = "  ·  file is truncated (%d of %d records present)" % (
                len(items), declared)
        self.items_status.configure(
            text="Format v%d  ·  %d items loaded%s  ·  read-only"
                 % (version, len(items), note),
            fg=WARN if note else MUTED)
        if hasattr(self, "items_entry"):
            self.items_entry.delete(0, "end")
            self.items_entry.insert(0, path)
        if hasattr(self, "items_search"):
            self.items_search.delete(0, "end")
        self._refresh_items()

    def _browse_items(self):
        p = filedialog.askopenfilename(title="Select items.dat",
                                       filetypes=[("items.dat", "*.dat"),
                                                  ("All", "*.*")])
        if p:
            self._load_items(p)

    def _reload_items(self):
        p = self.items_entry.get().strip()
        if p:
            self._load_items(p)

    def _refresh_items(self):
        if not hasattr(self, "items_tree"):
            return
        for i in self.items_tree.get_children():
            self.items_tree.delete(i)
        self.items_filtered = list(self.items[:2000])
        self._fill_items_tree()
        self._update_items_count()

    def _filter_items(self):
        if not hasattr(self, "items_tree"):
            return
        needle = self.items_search.get().strip().lower()
        if not needle:
            self.items_filtered = list(self.items[:2000])
        elif needle.isdigit():
            exact = [it for it in self.items if it.id == int(needle)]
            pref = [it for it in self.items
                    if it.id != int(needle) and str(it.id).startswith(needle)]
            self.items_filtered = (exact + pref)[:2000]
        else:
            self.items_filtered = [
                it for it in self.items
                if needle in (it.name or "").lower()][:2000]
        self._fill_items_tree()
        self._update_items_count()

    def _update_items_count(self):
        shown, total = len(self.items_filtered), len(self.items)
        cap = 2000
        if shown >= cap and total > cap:
            self.items_count.configure(
                text="showing first %d of %d — type to narrow" % (cap, total))
        else:
            self.items_count.configure(text="%d of %d shown" % (shown, total))

    def _fill_items_tree(self):
        for i in self.items_tree.get_children():
            self.items_tree.delete(i)
        for it in self.items_filtered:
            grow = "" if it.grow_time is None else str(it.grow_time)
            kind = "Seed" if (it.type or 0) == 19 else "Item"
            self.items_tree.insert(
                "", "end", iid=str(it.id),
                values=(it.id, it.name, RARITY_NAMES.get(it.rarity, it.rarity),
                        grow, kind))

    def _show_item_info(self, _event=None):
        sel = self.items_tree.selection()
        if not sel:
            return
        iid = int(sel[0])
        item = next((it for it in self.items if it.id == iid), None)
        if item is None:
            return
        tool = "Seed" if (item.type or 0) == 19 else "Item"
        lines = [
            "#%d  %s   —   Type: %s (%d)   Rarity: %s   Grow time: %ss   Max stack: %s"
            % (item.id, item.name, tool, item.type or 0,
               RARITY_NAMES.get(item.rarity, item.rarity), item.grow_time,
               item.max_amount),
            "",
            (item.info or "").strip() or "No info.",
        ]
        self.items_info.configure(text="\n".join(lines), fg=FG)

    # ---------------------------- planner -----------------------------------
    def _page_planner(self, f):
        tk.Label(f, text="Planner", bg=BG, fg=FG,
                 font=ui(22, "bold")).pack(anchor="w")
        tk.Label(f, text="Local countdown reminders only — nothing is sent anywhere",
                 bg=BG, fg=MUTED, font=ui(10)).pack(anchor="w",
                                                              pady=(2, 14))

        form = card(f)
        form.pack(fill="x", pady=(0, 12))
        inner = tk.Frame(form, bg=PANEL)
        inner.pack(fill="x", padx=16, pady=14)

        tk.Label(inner, text="Type", bg=PANEL, fg=MUTED,
                 font=ui(9)).grid(row=0, column=0, sticky="w")
        self.p_type = ttk.Combobox(inner, values=TASK_TYPES, state="readonly", width=12)
        self.p_type.current(0)
        self.p_type.grid(row=1, column=0, padx=(0, 10))

        tk.Label(inner, text="Target / item", bg=PANEL, fg=MUTED,
                 font=ui(9)).grid(row=0, column=1, sticky="w")
        self.p_target = tk.Entry(inner, bg=PANEL2, fg=FG, bd=0, width=24,
                                 insertbackground=FG)
        self.p_target.grid(row=1, column=1, padx=(0, 10), ipady=5)

        tk.Label(inner, text="Qty", bg=PANEL, fg=MUTED,
                 font=ui(9)).grid(row=0, column=2, sticky="w")
        self.p_qty = ttk.Spinbox(inner, from_=1, to=9999, width=6)
        self.p_qty.set(1)
        self.p_qty.grid(row=1, column=2, padx=(0, 10))

        tk.Label(inner, text="Interval (sec)", bg=PANEL, fg=MUTED,
                 font=ui(9)).grid(row=0, column=3, sticky="w")
        self.p_interval = ttk.Spinbox(inner, from_=1, to=86400, width=8)
        self.p_interval.set(60)
        self.p_interval.grid(row=1, column=3, padx=(0, 10))

        self._btn(inner, "Add task", self._add_task, accent=True).grid(row=1, column=4, padx=4)
        self._btn(inner, "Remove", self._remove_task).grid(row=1, column=5, padx=4)

        ctrl = tk.Frame(f, bg=BG)
        ctrl.pack(fill="x", pady=(0, 8))
        self.p_start = self._btn(ctrl, "Start", self._start_planner, accent=True)
        self.p_start.pack(side="left", padx=(0, 6))
        self.p_stop = self._btn(ctrl, "Stop", self._stop_planner)
        self.p_stop.pack(side="left", padx=6)
        self._btn(ctrl, "Clear all", self._clear_tasks).pack(side="left", padx=6)
        self.p_status = tk.Label(ctrl, text="stopped", bg=BG, fg=MUTED,
                                 font=ui(10))
        self.p_status.pack(side="right")

        wrap = tk.Frame(f, bg=BG)
        wrap.pack(fill="both", expand=True)
        cols = ("type", "target", "qty", "interval", "remaining", "active")
        self.task_tree = ttk.Treeview(wrap, columns=cols, show="headings", height=8)
        for c, t, w in [("type", "Type", 110), ("target", "Target", 220),
                        ("qty", "Qty", 70), ("interval", "Interval (s)", 110),
                        ("remaining", "Next in (s)", 110), ("active", "Active", 80)]:
            self.task_tree.heading(c, text=t)
            self.task_tree.column(c, width=w, anchor="w")
        self.task_tree.pack(side="left", fill="both", expand=True)
        vs = ttk.Scrollbar(wrap, orient="vertical", command=self.task_tree.yview)
        self.task_tree.configure(yscrollcommand=vs.set)
        vs.pack(side="right", fill="y")

        tk.Label(f, text="Log", bg=BG, fg=MUTED,
                 font=ui(9)).pack(anchor="w", pady=(10, 2))
        self.log = tk.Text(f, height=6, bg=PANEL, fg=FG, bd=0,
                           insertbackground=FG, font=mono(9),
                           highlightbackground=BORDER, highlightthickness=1)
        self.log.pack(fill="x")
        self.log.configure(state="disabled")

        self._refresh_tasks()

    def _add_task(self):
        target = self.p_target.get().strip()
        if not target:
            messagebox.showinfo("aokihub", "Enter a target / item name.")
            return
        try:
            qty = int(self.p_qty.get())
            interval = max(1, int(self.p_interval.get()))
        except ValueError:
            messagebox.showinfo("aokihub", "Qty and interval must be numbers.")
            return
        self.state["tasks"].append({
            "type": self.p_type.get(), "target": target, "qty": qty,
            "interval": interval, "remaining": interval, "active": True})
        self.p_target.delete(0, "end")
        self._save_state()
        self._refresh_tasks()

    def _remove_task(self):
        sel = self.task_tree.selection()
        if not sel:
            return
        idx = int(self.task_tree.index(sel[0]))
        del self.state["tasks"][idx]
        self._save_state()
        self._refresh_tasks()

    def _clear_tasks(self):
        if not self.state["tasks"]:
            return
        if messagebox.askyesno("aokihub", "Remove all tasks?"):
            self.state["tasks"] = []
            self._save_state()
            self._refresh_tasks()

    def _refresh_tasks(self):
        for i in self.task_tree.get_children():
            self.task_tree.delete(i)
        for t in self.state["tasks"]:
            self.task_tree.insert("", "end", values=(
                t["type"], t["target"], t["qty"], t["interval"],
                t.get("remaining", t["interval"]),
                "yes" if t.get("active", True) else "no"))

    def _start_planner(self):
        if not self.state["tasks"]:
            messagebox.showinfo("aokihub", "Add at least one task first.")
            return
        self.planner_running = True
        self.p_status.configure(text="running", fg=OK)

    def _stop_planner(self):
        self.planner_running = False
        self.p_status.configure(text="stopped", fg=MUTED)

    def _log(self, msg):
        self.log.configure(state="normal")
        self.log.insert("end", "%s  %s\n" % (__import__("time").strftime("%H:%M:%S"), msg))
        self.log.see("end")
        self.log.configure(state="disabled")

    # ----------------------------- notes ------------------------------------
    def _page_notes(self, f):
        tk.Label(f, text="Notes", bg=BG, fg=FG,
                 font=ui(22, "bold")).pack(anchor="w")
        tk.Label(f, text="Saved locally to aokihub_notes.txt",
                 bg=BG, fg=MUTED, font=ui(10)).pack(anchor="w",
                                                              pady=(2, 14))
        bar = tk.Frame(f, bg=BG)
        bar.pack(fill="x", pady=(0, 8))
        self._btn(bar, "Save", self._save_notes, accent=True).pack(side="left", padx=(0, 6))
        self._btn(bar, "Reload", self._load_notes_into).pack(side="left", padx=6)
        self._btn(bar, "Clear", self._clear_notes).pack(side="left", padx=6)

        self.notes = tk.Text(f, bg=PANEL, fg=FG, bd=0, insertbackground=FG,
                             font=mono(10), wrap="word",
                             highlightbackground=BORDER, highlightthickness=1)
        self.notes.pack(fill="both", expand=True)
        self.notes.insert("1.0", self.state.get("notes", ""))

    def _load_notes_into(self):
        self._load_notes()
        self.notes.delete("1.0", "end")
        self.notes.insert("1.0", self.state.get("notes", ""))

    def _save_notes(self):
        data = self.notes.get("1.0", "end-1c")
        self.state["notes"] = data
        try:
            with open(NOTES_FILE, "w", encoding="utf-8") as fh:
                fh.write(data)
            self._save_state()
            messagebox.showinfo("aokihub", "Notes saved.")
        except Exception as exc:
            messagebox.showerror("aokihub", "Could not save: %s" % exc)

    def _clear_notes(self):
        if messagebox.askyesno("aokihub", "Clear the notes pad?"):
            self.notes.delete("1.0", "end")

    # ----------------------------- about ------------------------------------
    def _page_about(self, f):
        tk.Label(f, text="About aokihub", bg=BG, fg=FG,
                 font=ui(22, "bold")).pack(anchor="w")
        c = card(f)
        c.pack(fill="x", pady=(14, 0))
        text = (
            "aokihub is an original, benign, offline utility.\n\n"
            "It is NOT the 'Lucifer' bot and shares no code with it.\n"
            "It does not control or automate any game, does not use the network,\n"
            "and does not touch credentials.\n\n"
            "Everything stays on this machine:\n"
            "  • aokihub_state.json  — planner tasks\n"
            "  • aokihub_notes.txt   — your notes\n\n"
            "Use it as a safe alternative for planning and reminders."
        )
        tk.Label(c, text=text, bg=PANEL, fg=MUTED, justify="left",
                 font=ui(10)).pack(anchor="w", padx=18, pady=18)

    # --------------------------- simulation ---------------------------------
    def _page_simulation(self, f):
        tk.Label(f, text="Simulation", bg=BG, fg=FG,
                 font=ui(22, "bold")).pack(anchor="w")
        tk.Label(f, text="A local grid arena for the Lua sandbox — no game, no network",
                 bg=BG, fg=MUTED, font=ui(10)).pack(anchor="w",
                                                              pady=(2, 14))

        bar = tk.Frame(f, bg=BG)
        bar.pack(fill="x", pady=(0, 10))
        tk.Label(bar, text="Script", bg=BG, fg=MUTED,
                 font=ui(9)).pack(side="left", padx=(0, 4))
        self.sim_script = ttk.Combobox(bar, state="readonly", width=20)
        self.sim_script.pack(side="left", padx=4)
        tk.Label(bar, text="Run on", bg=BG, fg=MUTED,
                 font=ui(9)).pack(side="left", padx=(12, 4))
        self.sim_worker = ttk.Combobox(bar, state="readonly", width=16)
        self.sim_worker.pack(side="left", padx=4)
        self._btn(bar, "Run", self._sim_run, accent=True).pack(side="left", padx=6)
        self._btn(bar, "Stop", self._sim_stop).pack(side="left", padx=6)
        self._btn(bar, "Clear arena", self._sim_clear).pack(side="left", padx=6)

        self.sim_canvas = tk.Canvas(f, bg="#0d0d10", highlightbackground=BORDER,
                                    highlightthickness=1, bd=0)
        self.sim_canvas.pack(anchor="w")
        self.sim_info = tk.Label(f, text="", bg=BG, fg=MUTED, font=ui(9))
        self.sim_info.pack(anchor="w", pady=(8, 0))

        self._refresh_script_choices()
        self._refresh_worker_choices()
        self._render_simulation()

    def _sim_run(self):
        name = self.sim_script.get().strip()
        wname = self.sim_worker.get().strip()
        if not name or not wname:
            messagebox.showinfo("aokihub", "Pick a script and a worker.")
            return
        path = self._script_path(name)
        if path is None:
            return
        try:
            with open(path, "r", encoding="utf-8") as fh:
                code = fh.read()
        except Exception as exc:
            messagebox.showerror("aokihub", "Cannot read script:\n%s" % exc)
            return
        worker = self.manager.get(wname)
        if not worker:
            return
        ok, why = worker.start(code, name)
        if not ok:
            messagebox.showinfo("aokihub", why)
        self.selected_worker = wname
        self._refresh_worker_tree()

    def _sim_stop(self):
        wname = self.sim_worker.get().strip()
        worker = self.manager.get(wname) if wname else None
        if worker:
            worker.stop()

    def _sim_clear(self):
        self.sim.arena.clear()
        self._render_simulation()

    def _render_simulation(self):
        if not hasattr(self, "sim_canvas"):
            return
        canvas = self.sim_canvas
        canvas.delete("all")
        arena = self.sim.arena
        cell = 28
        w, h = arena.width * cell, arena.height * cell
        if int(canvas["width"]) != w or int(canvas["height"]) != h:
            canvas.configure(width=w, height=h)
        for y in range(arena.height):
            for x in range(arena.width):
                x0, y0 = x * cell, y * cell
                fill = "#131317"
                tile = arena.get(x, y)
                if tile and tile.fg:
                    fill = "#3a2f5a"
                elif tile and tile.bg:
                    fill = "#213040"
                canvas.create_rectangle(x0, y0, x0 + cell, y0 + cell,
                                        fill=fill, outline="#1b1b21")
        palette = ["#ff2d55", "#31d07a", "#4aa3ff", "#ffb020", "#b06bff", "#00d4d4"]
        for i, robot in enumerate(self.sim.robots.values()):
            x0, y0 = robot.x * cell, robot.y * cell
            col = palette[i % len(palette)]
            canvas.create_oval(x0 + 4, y0 + 4, x0 + cell - 4, y0 + cell - 4,
                               fill=col, outline="")
            canvas.create_text(x0 + cell / 2, y0 + cell / 2, text=robot.name[:2],
                               fill="#0a0a0c", font=ui(8, "bold"))
        if hasattr(self, "sim_info"):
            self.sim_info.configure(text="arena %dx%d  •  robots: %d" % (
                arena.width, arena.height, len(self.sim.robots)))

    # ---------------------------- workers -----------------------------------
    def _list_scripts(self):
        try:
            return sorted(n for n in os.listdir(self.scripts_dir)
                          if n.lower().endswith(".lua"))
        except Exception:
            return []

    def _alive(self, name):
        """True if the named widget attribute still exists (not destroyed)."""
        w = getattr(self, name, None)
        try:
            return w is not None and int(w.winfo_exists()) == 1
        except Exception:
            return False

    def _refresh_script_choices(self):
        names = self._list_scripts()
        if self._alive("w_script_combo"):
            self.w_script_combo["values"] = names
            if names and not self.w_script_combo.get():
                self.w_script_combo.current(0)
        if self._alive("sim_script"):
            self.sim_script["values"] = names
            if names and not self.sim_script.get():
                self.sim_script.current(0)
        if self._alive("script_list"):
            self.script_list.delete(0, "end")
            for n in names:
                self.script_list.insert("end", n)

    def _refresh_worker_choices(self):
        names = self.manager.names()
        if self._alive("run_worker_combo"):
            self.run_worker_combo["values"] = names
            if names and not self.run_worker_combo.get():
                self.run_worker_combo.current(0)
        if self._alive("sim_worker"):
            self.sim_worker["values"] = names
            if names and not self.sim_worker.get():
                self.sim_worker.current(0)

    def _selected_worker_name(self):
        if not hasattr(self, "worker_tree"):
            return None
        sel = self.worker_tree.selection()
        if not sel:
            return None
        return self.worker_tree.item(sel[0], "values")[0]

    def _on_worker_select(self):
        self.selected_worker = self._selected_worker_name()
        self._render_worker_log()

    # --------------------------- protocol primer ----------------------------
    def _page_protocol(self, f):
        tk.Label(f, text="Protocol primer", bg=BG, fg=FG,
                 font=ui(22, "bold")).pack(anchor="w")
        tk.Label(f, text="How game clients are layered — documentation only, "
                         "no client to any game",
                 bg=BG, fg=MUTED, font=ui(10)).pack(anchor="w",
                                                              pady=(2, 12))

        body = tk.Frame(f, bg=BG)
        body.pack(fill="both", expand=True)

        left = tk.Frame(body, bg=BG)
        left.pack(side="left", fill="y", padx=(0, 12))
        self.proto_tabs = {}
        sections = ([(title.split(". ", 1)[1], title, text)
                     for title, text in proto_docs.LAYERS]
                    + [("Limits", "What a client is not", proto_docs.WHY_NOT_REAL),
                       ("Try it", "Try it locally", proto_docs.AUTH_DEMO),
                       ("Defence", "The defensive view",
                        proto_docs.DEFENSIVE_NOTES)])
        for key, label, _text in sections:
            row = tk.Frame(left, bg=SIDEBAR)
            row.pack(fill="x", pady=1)
            stripe = tk.Frame(row, bg=SIDEBAR, width=3)
            stripe.pack(side="left", fill="y")
            b = tk.Button(row, text="  " + label, anchor="w", bd=0,
                          bg=SIDEBAR, fg=MUTED, activebackground=PANEL2,
                          activeforeground=FG, font=ui(10),
                          padx=10, pady=8, cursor="hand2",
                          command=lambda k=key: self._proto_show(k))
            b.pack(side="left", fill="x", expand=True)
            self.proto_tabs[key] = (b, stripe, row)

        right = tk.Frame(body, bg=BG)
        right.pack(side="left", fill="both", expand=True)
        self.proto_title = tk.Label(right, text="", bg=BG, fg=ACCENT,
                                    font=ui(14, "bold"), anchor="w")
        self.proto_title.pack(anchor="w", pady=(0, 8))
        wrap = tk.Frame(right, bg=BG)
        wrap.pack(fill="both", expand=True)
        self.proto_text = tk.Text(wrap, bg=PANEL, fg=FG, bd=0,
                                  font=mono(10), wrap="word",
                                  highlightbackground=BORDER,
                                  highlightthickness=1, padx=14, pady=12)
        vs = ttk.Scrollbar(wrap, orient="vertical", command=self.proto_text.yview)
        self.proto_text.configure(yscrollcommand=vs.set, state="disabled")
        self.proto_text.pack(side="left", fill="both", expand=True)
        vs.pack(side="right", fill="y")

        self._proto_sections = sections
        self._proto_show(sections[0][0])

    def _proto_show(self, key):
        for k, (b, stripe, row) in self.proto_tabs.items():
            active = k == key
            b.configure(bg=PANEL if active else SIDEBAR,
                        fg=FG if active else MUTED)
            row.configure(bg=PANEL if active else SIDEBAR)
            stripe.configure(bg=ACCENT if active else SIDEBAR)
        for k, label, text in self._proto_sections:
            if k == key:
                self.proto_title.configure(text=label)
                self.proto_text.configure(state="normal")
                self.proto_text.delete("1.0", "end")
                self.proto_text.insert("1.0", text.strip())
                self.proto_text.configure(state="disabled")
                return

    # ------------------------------- fuzzer ---------------------------------
    def _page_fuzzer(self, f):
        tk.Label(f, text="Fuzzer", bg=BG, fg=FG,
                 font=ui(22, "bold")).pack(anchor="w")
        tk.Label(f, text="Throw malformed frames at a private loopback server — "
                         "does it survive every one?",
                 bg=BG, fg=MUTED, font=ui(10)).pack(anchor="w",
                                                              pady=(2, 12))

        bar = tk.Frame(f, bg=BG)
        bar.pack(fill="x", pady=(0, 10))
        self._btn(bar, "Run fuzz", self._fuzz_run, accent=True).pack(
            side="left", padx=(0, 6))
        self._btn(bar, "Clear", self._fuzz_clear).pack(side="left", padx=6)
        self.fuzz_summary = tk.Label(bar, text="", bg=BG, fg=MUTED,
                                     font=ui(10, "bold"))
        self.fuzz_summary.pack(side="left", padx=12)

        cols = ("ok", "category", "name", "outcome", "detail")
        heads = ("", "Category", "Case", "Behaviour", "Detail")
        widths = (60, 110, 320, 100, 420)
        wrap = tk.Frame(f, bg=BG)
        wrap.pack(fill="both", expand=True)
        style = ttk.Style()
        row_height = int(20 * max(1.0, float(self.tk.call("tk", "scaling"))))
        style.configure("Fuzz.Treeview", rowheight=row_height,
                        background=PANEL, fieldbackground=PANEL, foreground=FG)
        style.configure("Fuzz.Treeview.Heading", background=PANEL2,
                        foreground=FG)
        self.fuzz_tree = ttk.Treeview(wrap, columns=cols, show="headings",
                                      height=11, style="Fuzz.Treeview")
        for col, head, width in zip(cols, heads, widths):
            self.fuzz_tree.heading(col, text=head)
            self.fuzz_tree.column(col, width=width, minwidth=width,
                                  anchor="w" if col in ("name", "detail")
                                  else "center",
                                  stretch=col in ("name", "detail"))
        self.fuzz_tree.tag_configure("bad", foreground=BAD)
        self.fuzz_tree.tag_configure("good", foreground=OK)
        vs = ttk.Scrollbar(wrap, orient="vertical",
                           command=self.fuzz_tree.yview)
        self.fuzz_tree.configure(yscrollcommand=vs.set)
        self.fuzz_tree.pack(side="left", fill="both", expand=True)
        vs.pack(side="right", fill="y")
        self.fuzz_log = tk.Text(f, height=4, bg=PANEL, fg=MUTED, bd=0,
                                font=mono(9), wrap="word",
                                highlightbackground=BORDER,
                                highlightthickness=1, state="disabled")
        self.fuzz_log.pack(fill="x", pady=(10, 0))

    def _fuzz_clear(self):
        for item in self.fuzz_tree.get_children():
            self.fuzz_tree.delete(item)
        self.fuzz_log.configure(state="normal")
        self.fuzz_log.delete("1.0", "end")
        self.fuzz_log.configure(state="disabled")
        self.fuzz_summary.configure(text="")

    def _fuzz_run(self):
        """Run the suite on a worker thread; marshal results back to Tk."""
        self._fuzz_clear()
        self.fuzz_summary.configure(text="running...", fg=MUTED)
        self._fuzz_results = None

        def work():
            lines = []
            results, alive = proto_fuzz.run_all(log=lines.append)
            self._fuzz_results = (results, alive, lines)

        threading.Thread(target=work, daemon=True).start()
        self.after(120, self._fuzz_poll)

    def _fuzz_poll(self):
        if self._fuzz_results is None:
            self.after(120, self._fuzz_poll)
            return
        results, alive, lines = self._fuzz_results
        self._fuzz_results = None
        passed = 0
        for r in results:
            if r.ok:
                passed += 1
            self.fuzz_tree.insert("", "end", tags=("good" if r.ok else "bad",),
                                  values=("PASS" if r.ok else "FAIL",
                                          r.category, r.name, r.outcome,
                                          r.detail))
        self.fuzz_log.configure(state="normal")
        self.fuzz_log.insert("1.0", "\n".join(l for l in lines if l))
        self.fuzz_log.configure(state="disabled")
        ok = passed == len(results) and alive
        self.fuzz_summary.configure(
            text="%d/%d behaved · server alive: %s" % (passed, len(results),
                                                       "yes" if alive else "NO"),
            fg=OK if ok else BAD)

    # ------------------------------ detection -------------------------------
    def _page_detection(self, f):
        tk.Label(f, text="Detection", bg=BG, fg=FG,
                 font=ui(22, "bold")).pack(anchor="w")
        tk.Label(f, text="How third-party clients are actually identified — "
                         "the defensive counterpart",
                 bg=BG, fg=MUTED, font=ui(10)).pack(anchor="w",
                                                              pady=(2, 12))

        body = tk.Frame(f, bg=BG)
        body.pack(fill="both", expand=True)

        left = tk.Frame(body, bg=BG)
        left.pack(side="left", fill="y", padx=(0, 12))
        self.detect_tabs = {}
        sections = ([("Intro", "Detection vs blocking", proto_docs.DETECTION_INTRO)]
                    + [(title, title, text)
                       for title, text in proto_docs.DETECTION_SIGNALS]
                    + [("Playbook", "An honest playbook",
                        proto_docs.DETECTION_PLAYBOOK),
                       ("Ethics", "Where the line sits",
                        proto_docs.DETECTION_ETHICS)])
        for key, label, _text in sections:
            row = tk.Frame(left, bg=SIDEBAR)
            row.pack(fill="x", pady=1)
            stripe = tk.Frame(row, bg=SIDEBAR, width=3)
            stripe.pack(side="left", fill="y")
            b = tk.Button(row, text="  " + label, anchor="w", bd=0,
                          bg=SIDEBAR, fg=MUTED, activebackground=PANEL2,
                          activeforeground=FG, font=ui(10),
                          padx=10, pady=8, cursor="hand2",
                          command=lambda k=key: self._detect_show(k))
            b.pack(side="left", fill="x", expand=True)
            self.detect_tabs[key] = (b, stripe, row)

        right = tk.Frame(body, bg=BG)
        right.pack(side="left", fill="both", expand=True)
        self.detect_title = tk.Label(right, text="", bg=BG, fg=ACCENT,
                                     font=ui(14, "bold"),
                                     anchor="w")
        self.detect_title.pack(anchor="w", pady=(0, 8))
        wrap = tk.Frame(right, bg=BG)
        wrap.pack(fill="both", expand=True)
        self.detect_text = tk.Text(wrap, bg=PANEL, fg=FG, bd=0,
                                   font=mono(10), wrap="word",
                                   highlightbackground=BORDER,
                                   highlightthickness=1, padx=14, pady=12)
        vs = ttk.Scrollbar(wrap, orient="vertical",
                           command=self.detect_text.yview)
        self.detect_text.configure(yscrollcommand=vs.set, state="disabled")
        self.detect_text.pack(side="left", fill="both", expand=True)
        vs.pack(side="right", fill="y")

        self._detect_sections = sections
        self._detect_show(sections[0][0])

    def _detect_show(self, key):
        for k, (b, stripe, row) in self.detect_tabs.items():
            active = k == key
            b.configure(bg=PANEL if active else SIDEBAR,
                        fg=FG if active else MUTED)
            row.configure(bg=PANEL if active else SIDEBAR)
            stripe.configure(bg=ACCENT if active else SIDEBAR)
        for k, label, text in self._detect_sections:
            if k == key:
                self.detect_title.configure(text=label)
                self.detect_text.configure(state="normal")
                self.detect_text.delete("1.0", "end")
                self.detect_text.insert("1.0", text.strip())
                self.detect_text.configure(state="disabled")
                return

    # --------------------------- local protocol -----------------------------
    def _page_localproto(self, f):
        tk.Label(f, text="Local Protocol", bg=BG, fg=FG,
                 font=ui(22, "bold")).pack(anchor="w")
        tk.Label(f, text="Loopback-only mock server + multi-client bot panel — "
                         "binds 127.0.0.1, never Growtopia",
                 bg=BG, fg=MUTED, font=ui(10)).pack(anchor="w",
                                                     pady=(2, 12))

        # ---- server status strip ------------------------------------------
        statusbar = card(f)
        statusbar.pack(fill="x", pady=(0, 10))
        srow = tk.Frame(statusbar, bg=PANEL)
        srow.pack(fill="x", padx=14, pady=10)
        self.lp_status = tk.Label(
            srow, text="● server stopped — 127.0.0.1 only", bg=PANEL,
            fg=MUTED, font=ui(10, "bold"), anchor="w")
        self.lp_status.pack(side="left")
        self.lp_stats = tk.Label(
            srow, text="connections 0 · logins 0 · messages 0 · rejected 0",
            bg=PANEL, fg=MUTED, font=mono(9), anchor="e")
        self.lp_stats.pack(side="right", fill="x", expand=True)

        # ---- actions -------------------------------------------------------
        bar = tk.Frame(f, bg=BG)
        bar.pack(fill="x", pady=(0, 10))
        self._btn(bar, "Start", self._lp_start, accent=True).pack(
            side="left", padx=(0, 4))
        self._btn(bar, "Stop", self._lp_stop).pack(side="left", padx=4)
        self._btn(bar, "+ Client", self._lp_add_client).pack(
            side="left", padx=(14, 4))
        self._btn(bar, "Connect all", self._lp_connect_all).pack(
            side="left", padx=4)
        self._btn(bar, "Login all", self._lp_login_all).pack(side="left", padx=4)
        self._btn(bar, "Disconnect all", self._lp_disconnect_all).pack(
            side="left", padx=4)

        # ---- bot simulation controls (latency / lag) -----------------------
        simbar = card(f)
        simbar.pack(fill="x", pady=(0, 10))
        simrow = tk.Frame(simbar, bg=PANEL)
        simrow.pack(fill="x", padx=14, pady=10)
        tk.Label(simrow, text="\u2699 Bot simulation", bg=PANEL, fg=FG,
                 font=ui(10, "bold")).pack(side="left")
        tk.Label(simrow, text="Latency", bg=PANEL, fg=MUTED,
                 font=ui(9)).pack(side="left", padx=(16, 6))
        self.lp_latency = tk.IntVar(value=0)
        ttk.Scale(simrow, from_=0, to=1000, orient="horizontal",
                  length=180, variable=self.lp_latency,
                  command=lambda v: self._lp_latency_label()).pack(
                      side="left", padx=(0, 8))
        self.lp_lat_val = tk.Label(simrow, text="0 ms", bg=PANEL, fg=ACCENT,
                                   font=mono(9), width=7, anchor="w")
        self.lp_lat_val.pack(side="left")
        self.lp_lag = tk.BooleanVar(value=False)
        tk.Checkbutton(simrow, text="Simulate lag (jitter)", variable=self.lp_lag,
                       bg=PANEL, fg=MUTED, selectcolor=PANEL2,
                       activebackground=PANEL, activeforeground=FG,
                       font=ui(9), bd=0,
                       command=self._lp_lag_toggled).pack(side="left", padx=(16, 0))
        self.lp_lag_hint = tk.Label(simrow, text="off", bg=PANEL, fg=MUTED,
                                    font=ui(9))
        self.lp_lag_hint.pack(side="left", padx=(6, 0))

        # ---- body: cl client list | right: console + tools -----------------
        body = tk.Frame(f, bg=BG)
        body.pack(fill="both", expand=True)
        body.grid_columnconfigure(0, weight=3, minsize=380)
        body.grid_columnconfigure(1, weight=2, minsize=340)
        body.grid_rowconfigure(0, weight=1)

        # Left: multi-client tree.
        left = card(body)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 12))
        left.grid_columnconfigure(0, weight=1)
        tk.Label(left, text="Mock clients", bg=PANEL, fg=FG,
                 font=ui(11, "bold")).pack(anchor="w", padx=14, pady=(12, 6))
        treewrap = tk.Frame(left, bg=PANEL)
        treewrap.pack(fill="both", expand=True, padx=8, pady=(0, 10))
        cols = ("name", "state", "latency", "msgs")
        self.lp_tree = ttk.Treeview(treewrap, columns=cols, show="headings",
                                    height=8)
        for c, t, w, a in [("name", "Client", 74, "w"),
                           ("state", "State", 100, "w"),
                           ("latency", "Latency", 84, "center"),
                           ("msgs", "Msgs", 58, "center")]:
            self.lp_tree.heading(c, text=t)
            self.lp_tree.column(c, width=w, minwidth=46, anchor=a,
                                stretch=True)
        self.lp_tree.tag_configure("off", foreground=MUTED)
        self.lp_tree.tag_configure("on", foreground=OK)
        self.lp_tree.tag_configure("auth", foreground=ACCENT)
        vs = ttk.Scrollbar(treewrap, orient="vertical",
                           command=self.lp_tree.yview)
        self.lp_tree.configure(yscrollcommand=vs.set)
        self.lp_tree.pack(side="left", fill="both", expand=True)
        vs.pack(side="right", fill="y")
        self.lp_tree.bind("<<TreeviewSelect>>", lambda e: self._lp_refresh_tools())

        # Right: per-client tools + console.
        right = card(body)
        right.grid(row=0, column=1, sticky="nsew")
        tk.Label(right, text="Selected client", bg=PANEL, fg=FG,
                 font=ui(11, "bold")).pack(anchor="w", padx=14, pady=(12, 6))
        tools = tk.Frame(right, bg=PANEL)
        tools.pack(fill="x", padx=14)
        for i, (label, act) in enumerate(
                [("Connect", "connect"), ("Login", "login"),
                 ("Ping", "ping"), ("Disc.", "disconnect")]):
            b = self._btn(tools, label,
                          lambda a=act: self._lp_client_action(a))
            b.grid(row=0, column=i, sticky="ew", padx=2)
            tools.grid_columnconfigure(i, weight=1)

        sayrow = tk.Frame(right, bg=PANEL)
        sayrow.pack(fill="x", padx=14, pady=(8, 0))
        self.lp_say = tk.Entry(sayrow, bg=PANEL2, fg=FG, bd=0,
                               insertbackground=FG, font=ui(10))
        self.lp_say.pack(side="left", fill="x", expand=True, ipady=4,
                         padx=(0, 6))
        self.lp_say.insert(0, "hello")
        self._btn(sayrow, "Say", lambda: self._lp_client_action("say")
                  ).pack(side="left")

        # Credentials for new clients.
        creds = tk.Frame(right, bg=PANEL)
        creds.pack(fill="x", padx=14, pady=(8, 0))
        tk.Label(creds, text="User", bg=PANEL, fg=MUTED,
                 font=ui(9)).pack(side="left")
        self.lp_user = tk.Entry(creds, bg=PANEL2, fg=FG, bd=0, width=10,
                                insertbackground=FG, font=ui(10))
        self.lp_user.pack(side="left", padx=(4, 10), ipady=3)
        self.lp_user.insert(0, "demo")
        tk.Label(creds, text="Pass", bg=PANEL, fg=MUTED,
                 font=ui(9)).pack(side="left")
        self.lp_pass = tk.Entry(creds, bg=PANEL2, fg=FG, bd=0, width=10,
                                insertbackground=FG, font=ui(10), show="*")
        self.lp_pass.pack(side="left", padx=(4, 0), ipady=3)
        self.lp_pass.insert(0, "demo")

        tk.Label(right, text="Console", bg=PANEL, fg=MUTED,
                 font=ui(9, "bold")).pack(anchor="w", padx=14, pady=(10, 2))
        self.lp_log = tk.Text(right, bg=PANEL2, fg=FG, bd=0,
                              font=mono(9), wrap="none", height=10,
                              highlightbackground=BORDER, highlightthickness=1,
                              state="disabled")
        self.lp_log.pack(fill="both", expand=True, padx=14, pady=(0, 12))

        self._lp_server = None
        self._lp_queue = []
        self._lp_clients = []          # list of dict: {name, client, state}
        self._lp_counter = 0
        self._lp_refresh_tree()

    # ---- local protocol actions -------------------------------------------
    def _lp_write(self, line):
        self.lp_log.configure(state="normal")
        self.lp_log.insert("end", line + "\n")
        self.lp_log.see("end")
        self.lp_log.configure(state="disabled")

    def _lp_log(self, line):
        """Thread-safe log entry: server/client threads call this.

        Tk widgets may only be touched from the main thread, so background
        threads append here and `_drain_proto_log` (driven by the UI tick)
        does the actual widget work.
        """
        self._lp_queue.append(line)

    def _drain_proto_log(self):
        if not hasattr(self, "lp_log"):
            return
        if self._lp_queue:
            pending = self._lp_queue[:]
            del self._lp_queue[:]
            self.lp_log.configure(state="normal")
            for line in pending:
                self.lp_log.insert("end", str(line) + "\n")
            self.lp_log.see("end")
            self.lp_log.configure(state="disabled")
        self._lp_update_stats()

    def _lp_update_stats(self):
        s = getattr(self._lp_server, "stats", None) if self._lp_server else None
        if s and hasattr(self, "lp_stats"):
            self.lp_stats.configure(
                text="connections %d · logins %d · messages %d · rejected %d"
                % (s["connections"], s["logins"], s["messages"], s["rejected"]))

    # ---- server -----------------------------------------------------------
    def _lp_start(self):
        if self._lp_server and self._lp_server.running:
            self._lp_write("server already running")
            return
        self._lp_server = mock_proto.MockServer(log=self._lp_log)
        try:
            ok, msg = self._lp_server.start()
        except OSError as exc:
            self._lp_write("start failed: %s" % exc)
            return
        if not ok:
            self._lp_write("start failed: " + msg)
            return
        self.lp_status.configure(
            text="● listening on 127.0.0.1:%d" % self._lp_server.port, fg=OK)
        self._drain_proto_log()

    def _lp_stop(self):
        if self._lp_server and self._lp_server.running:
            self._lp_server.stop()
        for c in self._lp_clients:
            if c["client"]:
                c["client"].close()
            c["client"] = None
            c["state"] = "offline"
        self.lp_status.configure(text="● server stopped — 127.0.0.1 only",
                                 fg=MUTED)
        self._lp_refresh_tree()

    # ---- clients ----------------------------------------------------------
    def _lp_add_client(self):
        self._lp_counter += 1
        self._lp_clients.append({"name": "client%d" % self._lp_counter,
                                 "client": None, "state": "offline",
                                 "latency": "—", "msgs": 0})
        self._lp_refresh_tree()

    def _selected_lp_client(self):
        sel = self.lp_tree.selection()
        if not sel:
            return None
        idx = int(sel[0])
        if 0 <= idx < len(self._lp_clients):
            return idx
        return None

    def _lp_refresh_tools(self):
        pass  # stateless buttons read the selection at click time

    def _lp_refresh_tree(self):
        if not hasattr(self, "lp_tree"):
            return
        sel_idx = self._selected_lp_client()
        for i in self.lp_tree.get_children():
            self.lp_tree.delete(i)
        for idx, c in enumerate(self._lp_clients):
            state = c["state"]
            tag = ("auth" if state == "logged in"
                   else "on" if state == "connected" else "off")
            self.lp_tree.insert("", "end", iid=str(idx), tags=(tag,),
                                values=(c["name"], state, c["latency"], c["msgs"]))
        if sel_idx is not None and str(sel_idx) in self.lp_tree.get_children():
            self.lp_tree.selection_set(str(sel_idx))
        self._lp_update_stats()

    def _lp_require_server(self):
        if not (self._lp_server and self._lp_server.running):
            self._lp_write("start the server first")
            return False
        return True

    def _lp_do_connect(self, c):
        if not self._lp_require_server():
            return
        if c["client"] and c["client"].connected:
            self._lp_write("%s already connected" % c["name"])
            return
        client = mock_proto.MockClient()
        try:
            ok, msg = client.connect(port=self._lp_server.port)
        except OSError as exc:
            self._lp_write("%s connect failed: %s" % (c["name"], exc))
            return
        c["client"] = client
        c["state"] = "connected"
        c["latency"] = "—"
        self._lp_write("%s: %s" % (c["name"], msg))
        self._lp_refresh_tree()

    def _lp_do_login(self, c):
        if not (c["client"] and c["client"].connected):
            self._lp_write("%s: connect first" % c["name"])
            return
        user = self.lp_user.get().strip() or "demo"
        self._lp_sim_delay()
        try:
            ok, msg = c["client"].login(user, self.lp_pass.get())
        except OSError as exc:
            self._lp_write("%s login failed: %s" % (c["name"], exc))
            return
        c["state"] = "logged in" if ok else "connected"
        c["msgs"] += 1
        self._lp_write("%s: %s" % (c["name"], ("ok: " if ok else "denied: ") + str(msg)))
        self._lp_refresh_tree()

    # ---- latency / lag simulation (local only) ---------------------------
    def _lp_latency_label(self):
        if hasattr(self, "lp_lat_val"):
            try:
                v = int(self.lp_latency.get())
            except Exception:
                v = 0
            self.lp_lat_val.configure(text="%d ms" % v,
                                      fg=BAD if v >= 400 else WARN if v else ACCENT)

    def _lp_lag_toggled(self):
        on = bool(self.lp_lag.get())
        if hasattr(self, "lp_lag_hint"):
            self.lp_lag_hint.configure(text="on (jitter)" if on else "off",
                                       fg=WARN if on else MUTED)
        self._lp_write("lag simulation %s" % ("ON" if on else "OFF"))

    def _lp_sim_delay(self):
        """Sleep the configured simulated latency (+jitter) — local only.

        This never changes what bytes are sent; it only models a slow link so a
        learner can watch a client under lag. Bounded so the UI stays responsive.
        """
        try:
            base = int(self.lp_latency.get())
        except Exception:
            base = 0
        if base <= 0:
            return
        delay = base
        if getattr(self, "lp_lag", None) and self.lp_lag.get():
            import random
            delay = base + random.randint(0, max(1, base // 2))
        time.sleep(min(delay, 1000) / 1000.0)

    def _lp_do_ping(self, c):
        if not (c["client"] and c["client"].connected):
            self._lp_write("%s: connect first" % c["name"])
            return
        self._lp_sim_delay()
        t0 = time.monotonic()
        try:
            ok, msg = c["client"].ping()
        except OSError as exc:
            self._lp_write("%s ping failed: %s" % (c["name"], exc))
            return
        ms = (time.monotonic() - t0) * 1000.0
        try:
            base = int(self.lp_latency.get())
        except Exception:
            base = 0
        shown = ms + base          # show simulated round-trip
        c["latency"] = "%.1f ms" % shown
        c["msgs"] += 1
        self._lp_write("%s: %s" % (c["name"], ("pong tick=%s" % msg) if ok else str(msg)))
        self._lp_refresh_tree()

    def _lp_do_say(self, c):
        if not (c["client"] and c["client"].connected):
            self._lp_write("%s: connect first" % c["name"])
            return
        self._lp_sim_delay()
        try:
            ok, msg = c["client"].say(self.lp_say.get())
        except OSError as exc:
            self._lp_write("%s say failed: %s" % (c["name"], exc))
            return
        c["msgs"] += 1
        self._lp_write("%s: %s" % (c["name"], msg))
        self._lp_refresh_tree()

    def _lp_do_disconnect(self, c):
        if c["client"]:
            c["client"].close()
        c["client"] = None
        c["state"] = "offline"
        c["latency"] = "—"
        self._lp_write("%s: disconnected" % c["name"])
        self._lp_refresh_tree()

    def _lp_client_action(self, action):
        idx = self._selected_lp_client()
        if idx is None:
            self._lp_write("select a client first")
            return
        c = self._lp_clients[idx]
        fn = {"connect": self._lp_do_connect, "login": self._lp_do_login,
              "ping": self._lp_do_ping, "say": self._lp_do_say,
              "disconnect": self._lp_do_disconnect}[action]
        fn(c)

    def _lp_connect_all(self):
        for c in self._lp_clients:
            if not (c["client"] and c["client"].connected):
                self._lp_do_connect(c)

    def _lp_login_all(self):
        for c in self._lp_clients:
            if c["client"] and c["client"].connected:
                self._lp_do_login(c)

    def _lp_disconnect_all(self):
        for c in self._lp_clients:
            if c["client"]:
                self._lp_do_disconnect(c)

    # --------------------------- protocol primer ----------------------------

    def _page_workers(self, f):
        tk.Label(f, text="Workers", bg=BG, fg=FG,
                 font=ui(22, "bold")).pack(anchor="w")
        tk.Label(f, text="Local Lua job hosts — own sandbox, own thread, no network",
                 bg=BG, fg=MUTED, font=ui(10)).pack(anchor="w",
                                                              pady=(2, 14))

        bar = tk.Frame(f, bg=BG)
        bar.pack(fill="x", pady=(0, 8))
        self._btn(bar, "Add worker", self._add_worker).pack(side="left", padx=(0, 6))
        self._btn(bar, "Remove", self._remove_worker).pack(side="left", padx=6)
        tk.Label(bar, text="Script", bg=BG, fg=MUTED,
                 font=ui(9)).pack(side="left", padx=(16, 4))
        self.w_script_combo = ttk.Combobox(bar, state="readonly", width=24)
        self.w_script_combo.pack(side="left", padx=4)
        self._btn(bar, "Start", self._start_worker, accent=True).pack(side="left", padx=6)
        self._btn(bar, "Stop", self._stop_worker).pack(side="left", padx=6)

        wrap = tk.Frame(f, bg=BG)
        wrap.pack(fill="x")
        cols = ("name", "status", "script", "progress", "uptime")
        self.worker_tree = ttk.Treeview(wrap, columns=cols, show="headings", height=6)
        for c, t, w in [("name", "Worker", 150), ("status", "Status", 100),
                        ("script", "Script", 260), ("progress", "Progress", 90),
                        ("uptime", "Uptime (s)", 90)]:
            self.worker_tree.heading(c, text=t)
            self.worker_tree.column(c, width=w, anchor="w")
        self.worker_tree.pack(side="left", fill="x", expand=True)
        self.worker_tree.bind("<<TreeviewSelect>>", lambda e: self._on_worker_select())

        tk.Label(f, text="Log (selected worker)", bg=BG, fg=MUTED,
                 font=ui(9)).pack(anchor="w", pady=(10, 2))
        self.worker_log = tk.Text(f, height=10, bg=PANEL, fg=FG, bd=0,
                                  insertbackground=FG, font=mono(9),
                                  highlightbackground=BORDER, highlightthickness=1)
        self.worker_log.pack(fill="both", expand=True)
        self.worker_log.configure(state="disabled")

        self._refresh_script_choices()
        self._refresh_worker_choices()
        self._refresh_worker_tree()

    def _add_worker(self):
        name = simpledialog.askstring("aokihub", "Worker name:", parent=self)
        w = self.manager.add(name)
        self.worker_logs.setdefault(w.name, [])
        self._refresh_worker_tree()
        self._refresh_worker_choices()

    def _remove_worker(self):
        name = self._selected_worker_name()
        if not name:
            return
        self.manager.remove(name)
        self.worker_logs.pop(name, None)
        self.selected_worker = None
        self._refresh_worker_tree()
        self._refresh_worker_choices()
        self._render_worker_log()

    def _start_worker(self):
        name = self._selected_worker_name()
        if not name:
            messagebox.showinfo("aokihub", "Select a worker first.")
            return
        script = self.w_script_combo.get().strip()
        if not script:
            messagebox.showinfo("aokihub", "Choose a script (see the Scripts page).")
            return
        path = os.path.join(self.scripts_dir, script)
        try:
            with open(path, "r", encoding="utf-8") as fh:
                code = fh.read()
        except Exception as exc:
            messagebox.showerror("aokihub", "Cannot read script:\n%s" % exc)
            return
        worker = self.manager.get(name)
        ok, why = worker.start(code, script)
        if not ok:
            messagebox.showinfo("aokihub", why)
        self.selected_worker = name
        self._refresh_worker_tree()

    def _stop_worker(self):
        name = self._selected_worker_name()
        if name:
            w = self.manager.get(name)
            if w:
                w.stop()

    def _refresh_worker_tree(self):
        if not hasattr(self, "worker_tree"):
            return
        target = self.selected_worker
        for i in self.worker_tree.get_children():
            self.worker_tree.delete(i)
        for w in self.manager.all():
            self.worker_tree.insert("", "end", values=(
                w.name, w.status, w.script or "-", "%d%%" % w.progress, w.uptime()))
        if target:
            for i in self.worker_tree.get_children():
                if self.worker_tree.item(i, "values")[0] == target:
                    self.worker_tree.selection_set(i)
                    break

    def _render_worker_log(self):
        if not hasattr(self, "worker_log"):
            return
        self.worker_log.configure(state="normal")
        self.worker_log.delete("1.0", "end")
        if self.selected_worker:
            for ts, level, msg in self.worker_logs.get(self.selected_worker, []):
                self.worker_log.insert(
                    "end", "%s [%-5s] %s\n" % (time.strftime("%H:%M:%S", time.localtime(ts)), level, msg))
            self.worker_log.see("end")
        self.worker_log.configure(state="disabled")

    def _poll_workers(self):
        for w in self.manager.all():
            lines = w.drain_logs()
            if lines:
                buf = self.worker_logs.setdefault(w.name, [])
                buf.extend(lines)
                del buf[:-500]
        self._refresh_worker_tree()
        self._render_worker_log()
        self._render_simulation()
        self._poll_id = self.after(500, self._poll_workers)

    # ---------------------------- scripts -----------------------------------
    def _page_scripts(self, f):
        tk.Label(f, text="Scripts", bg=BG, fg=FG,
                 font=ui(22, "bold")).pack(anchor="w")
        tk.Label(f, text="Lua files in the scripts folder — sandboxed, local only",
                 bg=BG, fg=MUTED, font=ui(10)).pack(anchor="w",
                                                              pady=(2, 4))
        tk.Label(f, text="Available globals: print, log, sleep, now, after, every, "
                         "stopTimer, file.read/write, worker.*", bg=BG, fg="#5f5f6a",
                 font=ui(8)).pack(anchor="w", pady=(0, 12))

        body = tk.Frame(f, bg=BG)
        body.pack(fill="both", expand=True)

        left = tk.Frame(body, bg=BG)
        left.pack(side="left", fill="y")
        self.script_list = tk.Listbox(left, bg=PANEL, fg=FG, bd=0, width=26,
                                      highlightbackground=BORDER, highlightthickness=1,
                                      selectbackground=ACCENT, activestyle="none")
        self.script_list.pack(fill="y", expand=True)
        self.script_list.bind("<<ListboxSelect>>", lambda e: self._script_open())
        lbtns = tk.Frame(left, bg=BG)
        lbtns.pack(fill="x", pady=6)
        self._btn(lbtns, "New", self._script_new).pack(side="left", padx=(0, 4))
        self._btn(lbtns, "Delete", self._script_delete).pack(side="left", padx=4)

        right = tk.Frame(body, bg=BG)
        right.pack(side="left", fill="both", expand=True, padx=(12, 0))
        rbar = tk.Frame(right, bg=BG)
        rbar.pack(fill="x", pady=(0, 6))
        self._btn(rbar, "Save", self._script_save, accent=True).pack(side="left", padx=(0, 6))
        self._btn(rbar, "Reload", self._script_open).pack(side="left", padx=6)
        tk.Label(rbar, text="Run on", bg=BG, fg=MUTED,
                 font=ui(9)).pack(side="left", padx=(16, 4))
        self.run_worker_combo = ttk.Combobox(rbar, state="readonly", width=18)
        self.run_worker_combo.pack(side="left", padx=4)
        self._btn(rbar, "Run", self._script_run).pack(side="left", padx=6)

        self.script_editor = tk.Text(right, bg=PANEL, fg=FG, bd=0,
                                     insertbackground=FG, font=mono(10),
                                     wrap="none", highlightbackground=BORDER,
                                     highlightthickness=1)
        self.script_editor.pack(fill="both", expand=True)

        self._refresh_script_choices()
        self._refresh_worker_choices()

    def _script_load_name(self, name):
        path = self._script_path(name)
        if path is None:
            return
        try:
            with open(path, "r", encoding="utf-8") as fh:
                code = fh.read()
        except Exception as exc:
            messagebox.showerror("aokihub", "Cannot open:\n%s" % exc)
            return
        self.script_editor.delete("1.0", "end")
        self.script_editor.insert("1.0", code)
        self.current_script = name

    def _script_path(self, name):
        """Resolve a script name inside the scripts folder, or None if unsafe.

        Mirrors lua_engine._resolve(): names must stay inside scripts/ and
        must not be absolute or contain separators.
        """
        if not name:
            return None
        if os.path.basename(name) != name or os.path.isabs(name):
            messagebox.showerror("aokihub", "Invalid script name: %s" % name)
            return None
        base = os.path.realpath(self.scripts_dir)
        path = os.path.realpath(os.path.join(base, name))
        if not path.startswith(base + os.sep):
            messagebox.showerror("aokihub", "Invalid script name: %s" % name)
            return None
        return path

    def _script_open(self):
        sel = self.script_list.curselection()
        if not sel:
            return
        self._script_load_name(self.script_list.get(sel[0]))

    def _script_new(self):
        name = simpledialog.askstring("aokihub", "New script name:", parent=self,
                                      initialvalue="my_script.lua")
        if not name:
            return
        if not name.lower().endswith(".lua"):
            name += ".lua"
        path = self._script_path(name)
        if path is None:
            return
        if os.path.exists(path):
            messagebox.showinfo("aokihub", "That script already exists.")
            return
        with open(path, "w", encoding="utf-8") as fh:
            fh.write('-- %s\nprint("hello from " .. worker.name)\n' % name)
        self._refresh_script_choices()
        self._script_load_name(name)

    def _script_save(self):
        name = self.current_script
        if not name:
            sel = self.script_list.curselection()
            if sel:
                name = self.script_list.get(sel[0])
        if not name:
            messagebox.showinfo("aokihub", "Select or create a script first.")
            return
        path = self._script_path(name)
        if path is None:
            return
        try:
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(self.script_editor.get("1.0", "end-1c"))
            messagebox.showinfo("aokihub", "Saved %s" % name)
        except Exception as exc:
            messagebox.showerror("aokihub", "Save failed:\n%s" % exc)

    def _script_delete(self):
        sel = self.script_list.curselection()
        if not sel:
            return
        name = self.script_list.get(sel[0])
        if not messagebox.askyesno("aokihub", "Delete %s?" % name):
            return
        path = self._script_path(name)
        if path is None:
            return
        try:
            os.remove(path)
        except Exception as exc:
            messagebox.showerror("aokihub", "Delete failed:\n%s" % exc)
        if self.current_script == name:
            self.current_script = None
            self.script_editor.delete("1.0", "end")
        self._refresh_script_choices()

    def _script_run(self):
        name = self.current_script
        if not name:
            sel = self.script_list.curselection()
            if sel:
                name = self.script_list.get(sel[0])
        wname = self.run_worker_combo.get()
        if not name or not wname:
            messagebox.showinfo("aokihub", "Pick a script and a worker.")
            return
        path = self._script_path(name)
        if path is None:
            return
        try:
            with open(path, "r", encoding="utf-8") as fh:
                code = fh.read()
        except Exception as exc:
            messagebox.showerror("aokihub", "Cannot read script:\n%s" % exc)
            return
        worker = self.manager.get(wname)
        if not worker:
            return
        ok, why = worker.start(code, name)
        if not ok:
            messagebox.showinfo("aokihub", why)
        else:
            self.selected_worker = wname
            self._show_page("workers")
        self._refresh_worker_tree()

    # ---------------------------- utilities ---------------------------------
    def _btn(self, parent, text, cmd, accent=False):
        bg = ACCENT if accent else PANEL2
        fg = BG if accent else FG          # black text on the white accent
        hover = ACCENT2 if accent else BORDER
        b = tk.Button(parent, text=text, command=cmd, bg=bg, fg=fg, bd=0,
                      activebackground=hover, activeforeground=fg,
                      font=ui(10, "bold"), padx=14, pady=6,
                      cursor="hand2")
        return b

    # ------------------------------ tick ------------------------------------
    def _tick(self):
        if self.planner_running and self.state["tasks"]:
            for t in self.state["tasks"]:
                if not t.get("active", True):
                    continue
                t["remaining"] = t.get("remaining", t["interval"]) - 1
                if t["remaining"] <= 0:
                    self._log("%s -> %s (x%s)" % (t["type"], t["target"], t["qty"]))
                    t["remaining"] = t["interval"]
            self._refresh_tasks()
        self._drain_proto_log()
        self._tick_id = self.after(1000, self._tick)


if __name__ == "__main__":
    AokiHub().mainloop()
