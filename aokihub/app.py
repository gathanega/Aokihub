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
BG      = "#08080a"
SIDEBAR = "#0f0f12"
PANEL   = "#141418"
PANEL2  = "#1c1c22"
BORDER  = "#26262e"
FG      = "#ececf1"
MUTED   = "#8b8b96"
ACCENT  = "#ff2d55"
ACCENT2 = "#ff5c7a"
OK      = "#31d07a"
WARN    = "#ffb020"
BAD     = "#ff4d4f"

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


def card(parent, **kw):
    return tk.Frame(parent, bg=PANEL, highlightbackground=BORDER,
                    highlightthickness=1, bd=0, **kw)


class AokiHub(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("aokihub")
        self.geometry("1120x700")
        self.minsize(940, 580)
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

        self._timer_total = 0
        self._timer_left = 0
        self._timer_running = False
        self._timer_job = None

        self._setup_style()
        self._build_layout()
        self._load_notes()
        self._autodiscover_catalog()
        self._autodiscover_items()
        self._show_page("dashboard")
        self.after(1000, self._tick)
        self.after(500, self._poll_workers)

    # ----------------------------- styling ----------------------------------
    def _setup_style(self):
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure(".", background=BG, foreground=FG,
                        fieldbackground=PANEL2, bordercolor=BORDER,
                        focuscolor=ACCENT, font=("Segoe UI", 10))
        style.configure("TCombobox", fieldbackground=PANEL2, background=PANEL2,
                        foreground=FG, arrowcolor=FG, selectbackground=PANEL2,
                        selectforeground=FG)
        style.map("TCombobox",
                  fieldbackground=[("readonly", PANEL2)],
                  foreground=[("readonly", FG)])
        style.configure("Treeview", background=PANEL, fieldbackground=PANEL,
                        foreground=FG, bordercolor=BORDER, rowheight=27,
                        borderwidth=0)
        style.configure("Treeview.Heading", background=PANEL2, foreground=MUTED,
                        relief="flat", font=("Segoe UI Semibold", 10))
        style.map("Treeview",
                  background=[("selected", ACCENT)],
                  foreground=[("selected", "#ffffff")])
        style.map("Treeview.Heading", background=[("active", PANEL2)])
        style.configure("TScrollbar", background=PANEL2, troughcolor=BG,
                        bordercolor=BG, arrowcolor=MUTED)
        style.configure("TSpinbox", fieldbackground=PANEL2, foreground=FG,
                        arrowcolor=FG, background=PANEL2)

    # ----------------------------- layout -----------------------------------
    def _build_layout(self):
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)

        side = tk.Frame(self, bg=SIDEBAR, width=224)
        side.grid(row=0, column=0, sticky="ns")
        side.grid_propagate(False)

        brand = tk.Frame(side, bg=SIDEBAR)
        brand.pack(fill="x", padx=20, pady=(22, 18))
        tk.Label(brand, text="aokihub", bg=SIDEBAR, fg=ACCENT,
                 font=("Segoe UI Semibold", 20)).pack(anchor="w")
        tk.Label(brand, text="offline planner", bg=SIDEBAR, fg=MUTED,
                 font=("Segoe UI", 9)).pack(anchor="w")

        self.nav_buttons = {}
        for name, label in [("dashboard", "Dashboard"), ("catalog", "Catalog"),
                            ("items", "Items"), ("planner", "Planner"),
                            ("timers", "Timers"),
                            ("simulation", "Simulation"),
                            ("protocol", "Protocol"),
                            ("localproto", "Local Protocol"),
                            ("fuzzer", "Fuzzer"),
                            ("detection", "Detection"),
                            ("workers", "Workers"), ("scripts", "Scripts"),
                            ("notes", "Notes"), ("about", "About")]:
            b = tk.Button(side, text="  " + label, anchor="w", bd=0,
                          bg=SIDEBAR, fg=MUTED, activebackground=PANEL2,
                          activeforeground=FG, font=("Segoe UI", 11),
                          padx=14, pady=9, cursor="hand2",
                          command=lambda n=name: self._show_page(n))
            b.pack(fill="x", padx=10, pady=1)
            self.nav_buttons[name] = b

        tk.Label(side, text="local only  •  loopback lab  •  no game", bg=SIDEBAR,
                 fg="#55555f", font=("Segoe UI", 8)).pack(side="bottom",
                                                          pady=14)

        self.main = tk.Frame(self, bg=BG)
        self.main.grid(row=0, column=1, sticky="nsew", padx=22, pady=20)

        self.pages = {}
        for name, builder in [("dashboard", self._page_dashboard),
                              ("catalog", self._page_catalog),
                              ("items", self._page_items),
                              ("planner", self._page_planner),
                              ("timers", self._page_timers),
                              ("simulation", self._page_simulation),
                              ("protocol", self._page_protocol),
                              ("localproto", self._page_localproto),
                              ("fuzzer", self._page_fuzzer),
                              ("detection", self._page_detection),
                              ("workers", self._page_workers),
                              ("scripts", self._page_scripts),
                              ("notes", self._page_notes),
                              ("about", self._page_about)]:
            f = tk.Frame(self.main, bg=BG)
            f.grid(row=0, column=0, sticky="nsew")
            self.pages[name] = f
            builder(f)

    def _show_page(self, name):
        self.pages[name].tkraise()
        for n, b in self.nav_buttons.items():
            if n == name:
                b.configure(bg=PANEL, fg=FG)
            else:
                b.configure(bg=SIDEBAR, fg=MUTED)

    # --------------------------- helpers ------------------------------------
    def _load_state(self):
        default = {"tasks": [], "last_catalog": "", "last_items": "", "notes": ""}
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
        if hasattr(self, "dash_packs"):
            self.dash_packs.configure(text=str(len(packs)))

    # --------------------------- dashboard ----------------------------------
    def _page_dashboard(self, f):
        tk.Label(f, text="Dashboard", bg=BG, fg=FG,
                 font=("Segoe UI Semibold", 22)).pack(anchor="w")
        tk.Label(f, text="Local planning only  •  no game control  •  no networking",
                 bg=BG, fg=MUTED, font=("Segoe UI", 10)).pack(anchor="w",
                                                              pady=(2, 16))

        row = tk.Frame(f, bg=BG)
        row.pack(fill="x")

        def stat(parent, label, value, color):
            c = card(parent)
            c.pack(side="left", fill="both", expand=True, padx=(0, 12))
            tk.Label(c, text=label, bg=PANEL, fg=MUTED,
                     font=("Segoe UI", 9)).pack(anchor="w", padx=16, pady=(14, 0))
            v = tk.Label(c, text=value, bg=PANEL, fg=color,
                         font=("Segoe UI Semibold", 26))
            v.pack(anchor="w", padx=16, pady=(0, 14))
            return v

        row2 = tk.Frame(f, bg=BG)
        row2.pack(fill="x")
        self.dash_packs = stat(row, "PACKS LOADED", str(len(self.packs)), ACCENT)
        self.dash_tasks = stat(row, "PLANNER TASKS", str(len(self.state["tasks"])), FG)
        stat(row, "NETWORK ACCESS", "OFF", OK)

        c = card(f)
        c.pack(fill="x", pady=(16, 0))
        tk.Label(c, text="Quick start", bg=PANEL, fg=FG,
                 font=("Segoe UI Semibold", 12)).pack(anchor="w", padx=16, pady=(14, 6))
        for line in [
            "• Catalog — load a pack.json to browse item packs (read-only).",
            "• Planner — add Farm / Plant / Splice / Rotation tasks with local countdowns.",
            "• Workers — local Lua job hosts, each with its own sandbox and log.",
            "• Scripts — write and run sandboxed Lua from the scripts folder.",
            "• Timers — a simple countdown timer.",
            "• Notes — scratch pad saved next to the app.",
        ]:
            tk.Label(c, text=line, bg=PANEL, fg=MUTED,
                     font=("Segoe UI", 10)).pack(anchor="w", padx=16)
        tk.Frame(c, bg=PANEL, height=12).pack()

    # ---------------------------- catalog -----------------------------------
    def _page_catalog(self, f):
        tk.Label(f, text="Catalog", bg=BG, fg=FG,
                 font=("Segoe UI Semibold", 22)).pack(anchor="w")
        tk.Label(f, text="Read-only view of a local pack.json config",
                 bg=BG, fg=MUTED, font=("Segoe UI", 10)).pack(anchor="w",
                                                              pady=(2, 14))

        bar = tk.Frame(f, bg=BG)
        bar.pack(fill="x", pady=(0, 10))
        self.catalog_entry = tk.Entry(bar, bg=PANEL2, fg=FG, bd=0,
                                      insertbackground=FG, font=("Segoe UI", 10))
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
                 font=("Segoe UI Semibold", 22)).pack(anchor="w")
        self.items_status = tk.Label(
            f, text="Read-only item database — no file is ever modified",
            bg=BG, fg=MUTED, font=("Segoe UI", 10))
        self.items_status.pack(anchor="w", pady=(2, 14))

        bar = tk.Frame(f, bg=BG)
        bar.pack(fill="x", pady=(0, 8))
        self.items_entry = tk.Entry(bar, bg=PANEL2, fg=FG, bd=0,
                                    insertbackground=FG, font=("Segoe UI", 10))
        self.items_entry.pack(side="left", fill="x", expand=True, ipady=7,
                              padx=(0, 8))
        if self.items_path:
            self.items_entry.insert(0, self.items_path)
        self._btn(bar, "Browse", self._browse_items).pack(side="left", padx=4)
        self._btn(bar, "Load", self._reload_items, accent=True).pack(side="left", padx=4)

        search = tk.Frame(f, bg=BG)
        search.pack(fill="x", pady=(0, 10))
        tk.Label(search, text="Search", bg=BG, fg=MUTED,
                 font=("Segoe UI", 9)).pack(side="left", padx=(0, 8))
        self.items_search = tk.Entry(search, bg=PANEL2, fg=FG, bd=0,
                                     insertbackground=FG, font=("Segoe UI", 10))
        self.items_search.pack(side="left", fill="x", expand=True, ipady=6)
        self.items_search.bind("<KeyRelease>", lambda _e: self._filter_items())
        self.items_count = tk.Label(search, text="", bg=BG, fg=MUTED,
                                    font=("Segoe UI", 9))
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
                                   bg=PANEL, fg=MUTED, font=("Segoe UI", 10),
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
                 font=("Segoe UI Semibold", 22)).pack(anchor="w")
        tk.Label(f, text="Local countdown reminders only — nothing is sent anywhere",
                 bg=BG, fg=MUTED, font=("Segoe UI", 10)).pack(anchor="w",
                                                              pady=(2, 14))

        form = card(f)
        form.pack(fill="x", pady=(0, 12))
        inner = tk.Frame(form, bg=PANEL)
        inner.pack(fill="x", padx=16, pady=14)

        tk.Label(inner, text="Type", bg=PANEL, fg=MUTED,
                 font=("Segoe UI", 9)).grid(row=0, column=0, sticky="w")
        self.p_type = ttk.Combobox(inner, values=TASK_TYPES, state="readonly", width=12)
        self.p_type.current(0)
        self.p_type.grid(row=1, column=0, padx=(0, 10))

        tk.Label(inner, text="Target / item", bg=PANEL, fg=MUTED,
                 font=("Segoe UI", 9)).grid(row=0, column=1, sticky="w")
        self.p_target = tk.Entry(inner, bg=PANEL2, fg=FG, bd=0, width=24,
                                 insertbackground=FG)
        self.p_target.grid(row=1, column=1, padx=(0, 10), ipady=5)

        tk.Label(inner, text="Qty", bg=PANEL, fg=MUTED,
                 font=("Segoe UI", 9)).grid(row=0, column=2, sticky="w")
        self.p_qty = ttk.Spinbox(inner, from_=1, to=9999, width=6)
        self.p_qty.set(1)
        self.p_qty.grid(row=1, column=2, padx=(0, 10))

        tk.Label(inner, text="Interval (sec)", bg=PANEL, fg=MUTED,
                 font=("Segoe UI", 9)).grid(row=0, column=3, sticky="w")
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
                                 font=("Segoe UI", 10))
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
                 font=("Segoe UI", 9)).pack(anchor="w", pady=(10, 2))
        self.log = tk.Text(f, height=6, bg=PANEL, fg=FG, bd=0,
                           insertbackground=FG, font=("Consolas", 9),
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
        if hasattr(self, "dash_tasks"):
            self.dash_tasks.configure(text=str(len(self.state["tasks"])))

    def _remove_task(self):
        sel = self.task_tree.selection()
        if not sel:
            return
        idx = int(self.task_tree.index(sel[0]))
        del self.state["tasks"][idx]
        self._save_state()
        self._refresh_tasks()
        if hasattr(self, "dash_tasks"):
            self.dash_tasks.configure(text=str(len(self.state["tasks"])))

    def _clear_tasks(self):
        if not self.state["tasks"]:
            return
        if messagebox.askyesno("aokihub", "Remove all tasks?"):
            self.state["tasks"] = []
            self._save_state()
            self._refresh_tasks()
            if hasattr(self, "dash_tasks"):
                self.dash_tasks.configure(text="0")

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

    # ----------------------------- timers -----------------------------------
    def _page_timers(self, f):
        tk.Label(f, text="Timers", bg=BG, fg=FG,
                 font=("Segoe UI Semibold", 22)).pack(anchor="w")
        tk.Label(f, text="A simple, local countdown timer",
                 bg=BG, fg=MUTED, font=("Segoe UI", 10)).pack(anchor="w",
                                                              pady=(2, 18))

        c = card(f)
        c.pack(fill="x")
        inner = tk.Frame(c, bg=PANEL)
        inner.pack(pady=28)

        self.timer_label = tk.Label(inner, text="00:00", bg=PANEL, fg=FG,
                                    font=("Consolas", 52))
        self.timer_label.pack(pady=(0, 77 - 60))

        row = tk.Frame(inner, bg=PANEL)
        row.pack(pady=(4, 16))
        tk.Label(row, text="Minutes", bg=PANEL, fg=MUTED,
                 font=("Segoe UI", 9)).grid(row=0, column=0, padx=(0, 6))
        tk.Label(row, text="Seconds", bg=PANEL, fg=MUTED,
                 font=("Segoe UI", 9)).grid(row=0, column=1, padx=(0, 6))
        self.t_min = ttk.Spinbox(row, from_=0, to=999, width=6)
        self.t_min.set(5)
        self.t_min.grid(row=1, column=0, padx=(0, 6))
        self.t_sec = ttk.Spinbox(row, from_=0, to=59, width=6)
        self.t_sec.set(0)
        self.t_sec.grid(row=1, column=1, padx=(0, 6))

        btns = tk.Frame(inner, bg=PANEL)
        btns.pack()
        self._btn(btns, "Start", self._timer_start, accent=True).pack(side="left", padx=5)
        self._btn(btns, "Pause", self._timer_pause).pack(side="left", padx=5)
        self._btn(btns, "Reset", self._timer_reset).pack(side="left", padx=5)

    def _fmt(self, sec):
        return "%02d:%02d" % (sec // 60, sec % 60)

    def _timer_start(self):
        if self._timer_left <= 0:
            try:
                self._timer_total = int(self.t_min.get()) * 60 + int(self.t_sec.get())
            except ValueError:
                self._timer_total = 0
            self._timer_left = self._timer_total
        if self._timer_left <= 0:
            messagebox.showinfo("aokihub", "Set a duration first.")
            return
        self._timer_running = True
        self._timer_step()

    def _timer_pause(self):
        self._timer_running = False
        if self._timer_job:
            self.after_cancel(self._timer_job)
            self._timer_job = None

    def _timer_reset(self):
        self._timer_pause()
        self._timer_left = 0
        self.timer_label.configure(text="00:00", fg=FG)

    def _timer_step(self):
        if not self._timer_running:
            return
        self.timer_label.configure(text=self._fmt(self._timer_left),
                                   fg=ACCENT if self._timer_left <= 10 else FG)
        if self._timer_left <= 0:
            self._timer_running = False
            self.timer_label.configure(text="00:00", fg=OK)
            self.bell()
            return
        self._timer_left -= 1
        self._timer_job = self.after(1000, self._timer_step)

    # ----------------------------- notes ------------------------------------
    def _page_notes(self, f):
        tk.Label(f, text="Notes", bg=BG, fg=FG,
                 font=("Segoe UI Semibold", 22)).pack(anchor="w")
        tk.Label(f, text="Saved locally to aokihub_notes.txt",
                 bg=BG, fg=MUTED, font=("Segoe UI", 10)).pack(anchor="w",
                                                              pady=(2, 14))
        bar = tk.Frame(f, bg=BG)
        bar.pack(fill="x", pady=(0, 8))
        self._btn(bar, "Save", self._save_notes, accent=True).pack(side="left", padx=(0, 6))
        self._btn(bar, "Reload", self._load_notes_into).pack(side="left", padx=6)
        self._btn(bar, "Clear", self._clear_notes).pack(side="left", padx=6)

        self.notes = tk.Text(f, bg=PANEL, fg=FG, bd=0, insertbackground=FG,
                             font=("Consolas", 10), wrap="word",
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
                 font=("Segoe UI Semibold", 22)).pack(anchor="w")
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
                 font=("Segoe UI", 10)).pack(anchor="w", padx=18, pady=18)

    # --------------------------- simulation ---------------------------------
    def _page_simulation(self, f):
        tk.Label(f, text="Simulation", bg=BG, fg=FG,
                 font=("Segoe UI Semibold", 22)).pack(anchor="w")
        tk.Label(f, text="A local grid arena for the Lua sandbox — no game, no network",
                 bg=BG, fg=MUTED, font=("Segoe UI", 10)).pack(anchor="w",
                                                              pady=(2, 14))

        bar = tk.Frame(f, bg=BG)
        bar.pack(fill="x", pady=(0, 10))
        tk.Label(bar, text="Script", bg=BG, fg=MUTED,
                 font=("Segoe UI", 9)).pack(side="left", padx=(0, 4))
        self.sim_script = ttk.Combobox(bar, state="readonly", width=20)
        self.sim_script.pack(side="left", padx=4)
        tk.Label(bar, text="Run on", bg=BG, fg=MUTED,
                 font=("Segoe UI", 9)).pack(side="left", padx=(12, 4))
        self.sim_worker = ttk.Combobox(bar, state="readonly", width=16)
        self.sim_worker.pack(side="left", padx=4)
        self._btn(bar, "Run", self._sim_run, accent=True).pack(side="left", padx=6)
        self._btn(bar, "Stop", self._sim_stop).pack(side="left", padx=6)
        self._btn(bar, "Clear arena", self._sim_clear).pack(side="left", padx=6)

        self.sim_canvas = tk.Canvas(f, bg="#0d0d10", highlightbackground=BORDER,
                                    highlightthickness=1, bd=0)
        self.sim_canvas.pack(anchor="w")
        self.sim_info = tk.Label(f, text="", bg=BG, fg=MUTED, font=("Segoe UI", 9))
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
                               fill="#0a0a0c", font=("Segoe UI", 8, "bold"))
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

    def _refresh_script_choices(self):
        names = self._list_scripts()
        if hasattr(self, "w_script_combo"):
            self.w_script_combo["values"] = names
            if names and not self.w_script_combo.get():
                self.w_script_combo.current(0)
        if hasattr(self, "sim_script"):
            self.sim_script["values"] = names
            if names and not self.sim_script.get():
                self.sim_script.current(0)
        if hasattr(self, "script_list"):
            self.script_list.delete(0, "end")
            for n in names:
                self.script_list.insert("end", n)

    def _refresh_worker_choices(self):
        names = self.manager.names()
        if hasattr(self, "run_worker_combo"):
            self.run_worker_combo["values"] = names
            if names and not self.run_worker_combo.get():
                self.run_worker_combo.current(0)
        if hasattr(self, "sim_worker"):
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
                 font=("Segoe UI Semibold", 22)).pack(anchor="w")
        tk.Label(f, text="How game clients are layered — documentation only, "
                         "no client to any game",
                 bg=BG, fg=MUTED, font=("Segoe UI", 10)).pack(anchor="w",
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
            b = tk.Button(left, text="  " + label, anchor="w", bd=0,
                          bg=SIDEBAR, fg=MUTED, activebackground=PANEL2,
                          activeforeground=FG, font=("Segoe UI", 10),
                          padx=10, pady=8, cursor="hand2",
                          command=lambda k=key: self._proto_show(k))
            b.pack(fill="x", pady=1)
            self.proto_tabs[key] = b

        right = tk.Frame(body, bg=BG)
        right.pack(side="left", fill="both", expand=True)
        self.proto_title = tk.Label(right, text="", bg=BG, fg=ACCENT,
                                    font=("Segoe UI Semibold", 14), anchor="w")
        self.proto_title.pack(anchor="w", pady=(0, 8))
        wrap = tk.Frame(right, bg=BG)
        wrap.pack(fill="both", expand=True)
        self.proto_text = tk.Text(wrap, bg=PANEL, fg=FG, bd=0,
                                  font=("Consolas", 10), wrap="word",
                                  highlightbackground=BORDER,
                                  highlightthickness=1, padx=14, pady=12)
        vs = ttk.Scrollbar(wrap, orient="vertical", command=self.proto_text.yview)
        self.proto_text.configure(yscrollcommand=vs.set, state="disabled")
        self.proto_text.pack(side="left", fill="both", expand=True)
        vs.pack(side="right", fill="y")

        self._proto_sections = sections
        self._proto_show(sections[0][0])

    def _proto_show(self, key):
        for k, b in self.proto_tabs.items():
            b.configure(bg=PANEL if k == key else SIDEBAR,
                        fg=FG if k == key else MUTED)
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
                 font=("Segoe UI Semibold", 22)).pack(anchor="w")
        tk.Label(f, text="Throw malformed frames at a private loopback server — "
                         "does it survive every one?",
                 bg=BG, fg=MUTED, font=("Segoe UI", 10)).pack(anchor="w",
                                                              pady=(2, 12))

        bar = tk.Frame(f, bg=BG)
        bar.pack(fill="x", pady=(0, 10))
        self._btn(bar, "Run fuzz", self._fuzz_run, accent=True).pack(
            side="left", padx=(0, 6))
        self._btn(bar, "Clear", self._fuzz_clear).pack(side="left", padx=6)
        self.fuzz_summary = tk.Label(bar, text="", bg=BG, fg=MUTED,
                                     font=("Segoe UI Semibold", 10))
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
                                font=("Consolas", 9), wrap="word",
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
                 font=("Segoe UI Semibold", 22)).pack(anchor="w")
        tk.Label(f, text="How third-party clients are actually identified — "
                         "the defensive counterpart",
                 bg=BG, fg=MUTED, font=("Segoe UI", 10)).pack(anchor="w",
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
            b = tk.Button(left, text="  " + label, anchor="w", bd=0,
                          bg=SIDEBAR, fg=MUTED, activebackground=PANEL2,
                          activeforeground=FG, font=("Segoe UI", 10),
                          padx=10, pady=8, cursor="hand2",
                          command=lambda k=key: self._detect_show(k))
            b.pack(fill="x", pady=1)
            self.detect_tabs[key] = b

        right = tk.Frame(body, bg=BG)
        right.pack(side="left", fill="both", expand=True)
        self.detect_title = tk.Label(right, text="", bg=BG, fg=ACCENT,
                                     font=("Segoe UI Semibold", 14),
                                     anchor="w")
        self.detect_title.pack(anchor="w", pady=(0, 8))
        wrap = tk.Frame(right, bg=BG)
        wrap.pack(fill="both", expand=True)
        self.detect_text = tk.Text(wrap, bg=PANEL, fg=FG, bd=0,
                                   font=("Consolas", 10), wrap="word",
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
        for k, b in self.detect_tabs.items():
            b.configure(bg=PANEL if k == key else SIDEBAR,
                        fg=FG if k == key else MUTED)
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
                 font=("Segoe UI Semibold", 22)).pack(anchor="w")
        self.lp_status = tk.Label(
            f, text="Mock server — binds 127.0.0.1 only. Not Growtopia.",
            bg=BG, fg=MUTED, font=("Segoe UI", 10))
        self.lp_status.pack(anchor="w", pady=(2, 12))

        bar = tk.Frame(f, bg=BG)
        bar.pack(fill="x", pady=(0, 10))
        self._btn(bar, "Start server", self._lp_start).pack(side="left",
                                                            padx=(0, 6))
        self._btn(bar, "Stop server", self._lp_stop).pack(side="left", padx=6)
        self._btn(bar, "Connect", self._lp_connect).pack(side="left", padx=6)
        self._btn(bar, "Disconnect", self._lp_disconnect).pack(side="left",
                                                               padx=6)

        form = card(f)
        form.pack(fill="x", pady=(0, 10))
        inner = tk.Frame(form, bg=PANEL)
        inner.pack(fill="x", padx=14, pady=10)

        tk.Label(inner, text="Port", bg=PANEL, fg=MUTED,
                 font=("Segoe UI", 9)).grid(row=0, column=0, sticky="w")
        self.lp_port = tk.Entry(inner, bg=PANEL2, fg=FG, bd=0, width=8,
                                insertbackground=FG, font=("Segoe UI", 10))
        self.lp_port.grid(row=1, column=0, padx=(0, 12), ipady=4)
        self.lp_port.insert(0, "(auto)")

        tk.Label(inner, text="User", bg=PANEL, fg=MUTED,
                 font=("Segoe UI", 9)).grid(row=0, column=1, sticky="w")
        self.lp_user = tk.Entry(inner, bg=PANEL2, fg=FG, bd=0, width=14,
                                insertbackground=FG, font=("Segoe UI", 10))
        self.lp_user.grid(row=1, column=1, padx=(0, 12), ipady=4)
        self.lp_user.insert(0, "demo")

        tk.Label(inner, text="Password", bg=PANEL, fg=MUTED,
                 font=("Segoe UI", 9)).grid(row=0, column=2, sticky="w")
        self.lp_pass = tk.Entry(inner, bg=PANEL2, fg=FG, bd=0, width=14,
                                insertbackground=FG, font=("Segoe UI", 10),
                                show="*")
        self.lp_pass.grid(row=1, column=2, padx=(0, 12), ipady=4)
        self.lp_pass.insert(0, "demo")

        self._btn(inner, "Login", self._lp_login, accent=True).grid(
            row=1, column=3, padx=(0, 8))

        tk.Label(inner, text="Say", bg=PANEL, fg=MUTED,
                 font=("Segoe UI", 9)).grid(row=0, column=4, sticky="w")
        self.lp_say = tk.Entry(inner, bg=PANEL2, fg=FG, bd=0, width=26,
                               insertbackground=FG, font=("Segoe UI", 10))
        self.lp_say.grid(row=1, column=4, padx=(0, 8), ipady=4)
        self.lp_say.insert(0, "hello")
        self._btn(inner, "Send", self._lp_say_send).grid(row=1, column=5,
                                                         padx=(0, 8))
        self._btn(inner, "Ping", self._lp_ping).grid(row=1, column=6,
                                                     padx=(0, 8))
        self._btn(inner, "Who", self._lp_who).grid(row=1, column=7)

        self.lp_log = tk.Text(f, bg=PANEL, fg=FG, bd=0,
                              font=("Consolas", 9), wrap="none",
                              highlightbackground=BORDER, highlightthickness=1,
                              state="disabled")
        self.lp_log.pack(fill="both", expand=True)

        self._lp_server = None
        self._lp_client = None
        self._lp_queue = []

    # ---- local protocol actions -------------------------------------------
    def _lp_write(self, line):
        self.lp_log.configure(state="normal")
        self.lp_log.insert("end", line + "\n")
        self.lp_log.see("end")
        self.lp_log.configure(state="disabled")

    def _lp_log(self, line):
        """Thread-safe log entry: server threads call this.

        Tk widgets may only be touched from the main thread, so background
        threads append here and `_drain_proto_log` (driven by the UI tick)
        does the actual widget work.
        """
        self._lp_queue.append(line)

    def _drain_proto_log(self):
        if not self._lp_queue or not hasattr(self, "lp_log"):
            return
        pending = self._lp_queue[:]
        del self._lp_queue[:]
        self.lp_log.configure(state="normal")
        for line in pending:
            self.lp_log.insert("end", str(line) + "\n")
        self.lp_log.see("end")
        self.lp_log.configure(state="disabled")

    def _lp_start(self):
        if self._lp_server and self._lp_server.running:
            self._lp_write("server already running")
            return
        self._lp_server = mock_proto.MockServer(log=self._lp_log)
        ok, msg = self._lp_server.start()
        if not ok:
            self._lp_write("start failed: " + msg)
            return
        self.lp_port.delete(0, "end")
        self.lp_port.insert(0, str(self._lp_server.port))
        self.lp_status.configure(text="Mock server listening on 127.0.0.1:%d"
                                      % self._lp_server.port, fg=OK)
        self._drain_proto_log()

    def _lp_stop(self):
        if self._lp_server and self._lp_server.running:
            self._lp_server.stop()
        self.lp_status.configure(text="Mock server stopped — 127.0.0.1 only",
                                 fg=MUTED)

    def _lp_connect(self):
        if not (self._lp_server and self._lp_server.running):
            self._lp_write("start the server first")
            return
        self._lp_client = mock_proto.MockClient()
        try:
            ok, msg = self._lp_client.connect(port=self._lp_server.port)
        except OSError as exc:
            self._lp_write("connect failed: %s" % exc)
            return
        self._lp_write(msg)

    def _lp_disconnect(self):
        if self._lp_client:
            self._lp_client.close()
            self._lp_write("disconnected")

    def _lp_login(self):
        if not (self._lp_client and self._lp_client.connected):
            self._lp_write("connect first")
            return
        try:
            ok, msg = self._lp_client.login(self.lp_user.get().strip(),
                                            self.lp_pass.get())
        except OSError as exc:
            self._lp_write("login failed: %s" % exc)
            return
        self._lp_write(("ok: " if ok else "denied: ") + str(msg))

    def _lp_ping(self):
        if not (self._lp_client and self._lp_client.connected):
            self._lp_write("connect first")
            return
        try:
            ok, msg = self._lp_client.ping()
        except OSError as exc:
            self._lp_write("ping failed: %s" % exc)
            return
        self._lp_write(("pong tick=%s" % msg) if ok else str(msg))

    def _lp_say_send(self):
        if not (self._lp_client and self._lp_client.connected):
            self._lp_write("connect first")
            return
        try:
            ok, msg = self._lp_client.say(self.lp_say.get())
        except OSError as exc:
            self._lp_write("say failed: %s" % exc)
            return
        self._lp_write(str(msg))

    def _lp_who(self):
        if not (self._lp_client and self._lp_client.connected):
            self._lp_write("connect first")
            return
        try:
            ok, msg = self._lp_client.who()
        except OSError as exc:
            self._lp_write("who failed: %s" % exc)
            return
        self._lp_write("online: " + (", ".join(msg) if ok and msg else str(msg)))

    # --------------------------- protocol primer ----------------------------

    def _page_workers(self, f):
        tk.Label(f, text="Workers", bg=BG, fg=FG,
                 font=("Segoe UI Semibold", 22)).pack(anchor="w")
        tk.Label(f, text="Local Lua job hosts — own sandbox, own thread, no network",
                 bg=BG, fg=MUTED, font=("Segoe UI", 10)).pack(anchor="w",
                                                              pady=(2, 14))

        bar = tk.Frame(f, bg=BG)
        bar.pack(fill="x", pady=(0, 8))
        self._btn(bar, "Add worker", self._add_worker).pack(side="left", padx=(0, 6))
        self._btn(bar, "Remove", self._remove_worker).pack(side="left", padx=6)
        tk.Label(bar, text="Script", bg=BG, fg=MUTED,
                 font=("Segoe UI", 9)).pack(side="left", padx=(16, 4))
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
                 font=("Segoe UI", 9)).pack(anchor="w", pady=(10, 2))
        self.worker_log = tk.Text(f, height=10, bg=PANEL, fg=FG, bd=0,
                                  insertbackground=FG, font=("Consolas", 9),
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
        self.after(500, self._poll_workers)

    # ---------------------------- scripts -----------------------------------
    def _page_scripts(self, f):
        tk.Label(f, text="Scripts", bg=BG, fg=FG,
                 font=("Segoe UI Semibold", 22)).pack(anchor="w")
        tk.Label(f, text="Lua files in the scripts folder — sandboxed, local only",
                 bg=BG, fg=MUTED, font=("Segoe UI", 10)).pack(anchor="w",
                                                              pady=(2, 4))
        tk.Label(f, text="Available globals: print, log, sleep, now, after, every, "
                         "stopTimer, file.read/write, worker.*", bg=BG, fg="#5f5f6a",
                 font=("Segoe UI", 8)).pack(anchor="w", pady=(0, 12))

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
                 font=("Segoe UI", 9)).pack(side="left", padx=(16, 4))
        self.run_worker_combo = ttk.Combobox(rbar, state="readonly", width=18)
        self.run_worker_combo.pack(side="left", padx=4)
        self._btn(rbar, "Run", self._script_run).pack(side="left", padx=6)

        self.script_editor = tk.Text(right, bg=PANEL, fg=FG, bd=0,
                                     insertbackground=FG, font=("Consolas", 10),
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
        fg = "#ffffff" if accent else FG
        hover = ACCENT2 if accent else BORDER
        b = tk.Button(parent, text=text, command=cmd, bg=bg, fg=fg, bd=0,
                      activebackground=hover, activeforeground="#ffffff",
                      font=("Segoe UI Semibold", 10), padx=14, pady=6,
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
        self.after(1000, self._tick)


if __name__ == "__main__":
    AokiHub().mainloop()
