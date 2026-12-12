"""
aokihub login GUI — an original Tkinter login screen for the mock auth system.

Everything here talks to the *local* AuthServer on 127.0.0.1. There is no real
game, no real protocol, and no reachable external service.

Threading contract (this is the part that bites people)
-------------------------------------------------------
Tk may only be touched from the main thread. Network operations run on worker
threads inside LoginCore; Lua runs on its own worker thread. So:

    * the GUI registers a listener on LoginCore;
    * that listener is called from *whatever thread* changed the state;
    * it does NOT touch Tk -- it appends to a thread-safe queue;
    * `_pump` runs on the Tk main loop (via after()) and drains the queue.

Same for the Lua output console. This is why the window stays responsive.

Layout
------
    +----------------------------------------------------------+
    |  Login        |  Register                                 |  tabs
    |----------------------------------------------------------|
    |  (login form or register form)                            |
    |----------------------------------------------------------|
    |  status bar:  STATE · user · message                      |
    |----------------------------------------------------------|
    |  Lobby: username / session / [Logout]   (after login)     |
    |----------------------------------------------------------|
    |  [ Show event log ]   (collapsible, live handshake trace) |
    |----------------------------------------------------------|
    |  Lua: script box, Load.., Run, Stop, output console       |
    +----------------------------------------------------------+
"""

import json
import os
import queue
import threading
import tkinter as tk
from tkinter import filedialog, ttk

import accounts
import auth_proto
import login_core

# ---- theme (matches the rest of aokihub: pure black + white) -------------- #
BG = "#000000"
PANEL = "#0d0d0d"
PANEL2 = "#1a1a1a"
BORDER = "#2e2e2e"
FG = "#ffffff"
MUTED = "#a6a6a6"
ACCENT = "#ffffff"
ACCENT2 = "#d0d0d0"
OK = "#d9d9d9"
WARN = "#b3b3b3"
BAD = "#f2f2f2"

FONT_UI = "Plus Jakarta Sans"
FONT_MONO = "JetBrains Mono"


def _pick_fonts():
    try:
        import tkinter.font as tkfont
        fams = set(tkfont.families())
    except Exception:
        fams = set()
    return (FONT_UI if FONT_UI in fams else "Segoe UI",
            FONT_MONO if FONT_MONO in fams else "Consolas")


UI_FONT, MONO_FONT = FONT_UI, FONT_MONO

SPINNER_FRAMES = "|/-\\"


def error_text(code, fallback=""):
    """Map a server error code to a human string."""
    return accounts.ERROR_NAMES.get(code, fallback or "error %s" % code)


class LoginApp(tk.Tk):
    """Standalone login window. Owns its own server + core for the lab."""

    def __init__(self, config_path=None, store_path=None, auto_start=True):
        super().__init__()
        global UI_FONT, MONO_FONT
        UI_FONT, MONO_FONT = _pick_fonts()
        self.title("aokihub — Login Lab (local only)")
        self.configure(bg=BG)
        self.geometry("900x1000")
        self.minsize(820, 780)
        try:
            self.tk.call("tk", "scaling", 1.5)
        except tk.TclError:
            pass

        self._q = queue.Queue()          # UI events from any thread
        self._lua_q = queue.Queue()      # Lua output lines
        self._lua_worker = None

        store_path = store_path or os.path.join(
            os.path.dirname(config_path or "."), "accounts.db")
        if store_path == "accounts.db":
            base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
            os.makedirs(os.path.join(base, "aokihub"), exist_ok=True)
            store_path = os.path.join(base, "aokihub", "accounts.db")

        self.store = accounts.AccountStore(store_path)
        self.server = auth_proto.AuthServer(store=self.store,
                                            log=self._srv_log)
        self.core = login_core.LoginCore(config_path=config_path,
                                         log=lambda lvl, m: self._srv_log(m))
        self.core.add_listener(self._on_core_event)

        self._build_styles()
        self._build_widgets()

        if auto_start:
            ok, msg = self.server.start()
            self._append_log("server: %s" % msg)
        self._seed_lua_example()
        self._pump()
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    # ------------------------------ style ---------------------------------
    def _build_styles(self):
        style = ttk.Style(self)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure("TNotebook", background=BG, borderwidth=0)
        style.configure("TNotebook.Tab", background=PANEL2, foreground=MUTED,
                        padding=(16, 8))
        style.map("TNotebook.Tab",
                  background=[("selected", PANEL)],
                  foreground=[("selected", FG)])
        style.configure("TFrame", background=BG)
        style.configure("TEntry", fieldbackground=PANEL2, foreground=FG,
                        insertcolor=FG)

    def _entry(self, parent, show=None, width=28):
        e = tk.Entry(parent, bg=PANEL2, fg=FG, bd=0, insertbackground=FG,
                     font=(UI_FONT, 11), width=width, show=show or "")
        e.configure(highlightbackground=BORDER, highlightthickness=1)
        return e

    def _label(self, parent, text, fg=MUTED, font=(UI_FONT, 10)):
        return tk.Label(parent, text=text, bg=BG, fg=fg, font=font)

    def _button(self, parent, text, command, accent=False, width=12):
        b = tk.Button(parent, text=text, command=command, bd=0,
                      bg=ACCENT if accent else PANEL2,
                      fg=BG if accent else FG,
                      activebackground=ACCENT2 if accent else BORDER,
                      activeforeground=BG if accent else FG,
                      font=(UI_FONT, 10, "bold"),
                      padx=14, pady=7, cursor="hand2", width=width,
                      disabledforeground=MUTED)
        return b

    # ----------------------------- widgets --------------------------------
    def _build_widgets(self):
        head = tk.Frame(self, bg=BG)
        head.pack(fill="x", padx=20, pady=(16, 4))
        tk.Label(head, text="Login Lab", bg=BG, fg=FG,
                 font=(UI_FONT, 20, "bold")).pack(side="left")
        tk.Label(head, text="  loopback only · no real service",
                 bg=BG, fg=MUTED, font=(UI_FONT, 9)).pack(side="left",
                                                              pady=(6, 0))

        self.nb = ttk.Notebook(self)
        self.nb.pack(fill="x", padx=20, pady=(8, 0))
        self._build_login_tab()
        self._build_register_tab()
        self.nb.bind("<<NotebookTabChanged>>", lambda e: self._refresh_buttons())
        # Let the notebook size to its tallest tab (the register form) so no
        # field is ever clipped. The Lua panel below takes the remaining
        # vertical space via expand=True.
        self.nb.configure(height=self._nb_req_height())

        # status bar
        st = tk.Frame(self, bg=PANEL)
        st.pack(fill="x", padx=20, pady=(10, 0))
        self.state_dot = tk.Label(st, text="●", bg=PANEL, fg=MUTED,
                                  font=(UI_FONT, 12))
        self.state_dot.pack(side="left", padx=(12, 6), pady=8)
        self.status_label = tk.Label(st, text="", bg=PANEL, fg=FG,
                                     font=(MONO_FONT, 10), anchor="w")
        self.status_label.pack(side="left", fill="x", expand=True)
        self.spinner = tk.Label(st, text="", bg=PANEL, fg=WARN,
                                font=(MONO_FONT, 11), width=3)
        self.spinner.pack(side="right", padx=12)

        # lobby
        self.lobby = tk.Frame(self, bg=PANEL)
        self.lobby.pack(fill="x", padx=20, pady=(10, 0))
        tk.Label(self.lobby, text="Lobby", bg=PANEL, fg=ACCENT,
                 font=(UI_FONT, 12, "bold")).pack(side="left",
                                                      padx=12, pady=10)
        self.lobby_user = tk.Label(self.lobby, text="-", bg=PANEL, fg=FG,
                                   font=(MONO_FONT, 11))
        self.lobby_user.pack(side="left", padx=8)
        self.lobby_state = tk.Label(self.lobby, text="-", bg=PANEL, fg=MUTED,
                                    font=(MONO_FONT, 10))
        self.lobby_state.pack(side="left", padx=8)
        self.logout_btn = self._button(self.lobby, "Logout",
                                       self._do_logout, width=8)
        self.logout_btn.pack(side="right", padx=12, pady=6)
        self.world_btn = self._button(self.lobby, "Enter world",
                                      self._do_enter_world, width=11)
        self.world_btn.pack(side="right", padx=4, pady=6)

        # collapsible event log
        ev = tk.Frame(self, bg=BG)
        ev.pack(fill="x", padx=20, pady=(10, 0))
        self.log_toggle = tk.Button(ev, text="▸ Show event log", bd=0, bg=BG,
                                    fg=MUTED, activebackground=BG,
                                    activeforeground=FG, font=(UI_FONT, 10),
                                    cursor="hand2", command=self._toggle_log)
        self.log_toggle.pack(anchor="w")
        self.log_frame = tk.Frame(ev, bg=PANEL)
        self.log_text = tk.Text(self.log_frame, height=6, bg=PANEL, fg=MUTED,
                                bd=0, font=(MONO_FONT, 9), wrap="word",
                                highlightbackground=BORDER,
                                highlightthickness=1, state="disabled")
        self.log_text.pack(fill="both", expand=True)
        self._log_shown = False

        # Lua panel
        self._build_lua_panel()

    def _nb_req_height(self):
        """Notebook height in pixels, sized to the tallest tab (register)."""
        self.update_idletasks()
        need = 0
        for tab in self.nb.tabs():
            child = self.nb.nametowidget(tab)
            need = max(need, child.winfo_reqheight())
        # ttk.Notebook adds the tab strip height on top of the page content.
        return max(need + 34, 260)

    def _build_login_tab(self):
        tab = tk.Frame(self.nb, bg=PANEL)
        self.nb.add(tab, text="  Login  ")
        inner = tk.Frame(tab, bg=PANEL)
        inner.pack(fill="x", padx=18, pady=16)

        self._label(inner, "GrowID").grid(row=0, column=0, sticky="w")
        self.login_user = self._entry(inner)
        self.login_user.grid(row=1, column=0, sticky="we", pady=(2, 10),
                             ipady=5)

        self._label(inner, "Password").grid(row=2, column=0, sticky="w")
        pwrow = tk.Frame(inner, bg=PANEL)
        pwrow.grid(row=3, column=0, sticky="we", pady=(2, 6))
        self.login_pass = self._entry(pwrow, show="•", width=23)
        self.login_pass.pack(side="left", ipady=5)
        self.show_btn = tk.Button(pwrow, text="show", bd=0, bg=PANEL,
                                  fg=ACCENT, activebackground=PANEL,
                                  activeforeground=ACCENT2,
                                  font=(UI_FONT, 9), cursor="hand2",
                                  command=self._toggle_password)
        self.show_btn.pack(side="left", padx=6)

        opts = tk.Frame(inner, bg=PANEL)
        opts.grid(row=4, column=0, sticky="w", pady=(4, 10))
        self.remember_var = tk.IntVar(value=0)
        tk.Checkbutton(opts, text="Remember me", variable=self.remember_var,
                       bg=PANEL, fg=MUTED, selectcolor=PANEL2,
                       activebackground=PANEL, activeforeground=FG,
                       font=(UI_FONT, 9)).pack(side="left")
        self.autologin_var = tk.IntVar(value=0)
        tk.Checkbutton(opts, text="Auto-login on start",
                       variable=self.autologin_var, bg=PANEL, fg=MUTED,
                       selectcolor=PANEL2, activebackground=PANEL,
                       activeforeground=FG,
                       font=(UI_FONT, 9)).pack(side="left", padx=12)

        btns = tk.Frame(inner, bg=PANEL)
        btns.grid(row=5, column=0, sticky="w")
        self.login_btn = self._button(btns, "Login", self._do_login,
                                      accent=True)
        self.login_btn.pack(side="left")
        self.guest_btn = self._button(btns, "Guest", self._do_guest)
        self.guest_btn.pack(side="left", padx=8)
        self.login_err = tk.Label(inner, text="", bg=PANEL, fg=BAD,
                                  font=(UI_FONT, 9), anchor="w")
        self.login_err.grid(row=6, column=0, sticky="w", pady=(8, 0))

    def _build_register_tab(self):
        tab = tk.Frame(self.nb, bg=PANEL)
        self.nb.add(tab, text="  Register  ")
        inner = tk.Frame(tab, bg=PANEL)
        inner.pack(fill="x", padx=18, pady=16)

        self._label(inner, "GrowID").grid(row=0, column=0, sticky="w")
        self.reg_user = self._entry(inner)
        self.reg_user.grid(row=1, column=0, sticky="we", pady=(2, 2), ipady=5)
        self.reg_user_hint = self._label(inner, "3–24 chars, start with a "
                                                 "letter, letters/digits/_.-",
                                         fg=MUTED, font=(UI_FONT, 8))
        self.reg_user_hint.grid(row=2, column=0, sticky="w", pady=(0, 8))

        self._label(inner, "Password").grid(row=3, column=0, sticky="w")
        self.reg_pass = self._entry(inner, show="•")
        self.reg_pass.grid(row=4, column=0, sticky="we", pady=(2, 2), ipady=5)
        self.reg_pass_hint = self._label(inner, "at least 8 characters",
                                         fg=MUTED, font=(UI_FONT, 8))
        self.reg_pass_hint.grid(row=5, column=0, sticky="w", pady=(0, 8))

        self._label(inner, "Confirm password").grid(row=6, column=0,
                                                    sticky="w")
        self.reg_confirm = self._entry(inner, show="•")
        self.reg_confirm.grid(row=7, column=0, sticky="we", pady=(2, 8),
                              ipady=5)

        self.reg_btn = self._button(inner, "Create account",
                                    self._do_register, accent=True)
        self.reg_btn.grid(row=8, column=0, sticky="w")
        self.reg_err = tk.Label(inner, text="", bg=PANEL, fg=BAD,
                                font=(UI_FONT, 9), anchor="w")
        self.reg_err.grid(row=9, column=0, sticky="w", pady=(8, 0))

        for w in (self.reg_user, self.reg_pass, self.reg_confirm):
            w.bind("<KeyRelease>", lambda e: self._validate_register())

    def _build_lua_panel(self):
        wrap = tk.Frame(self, bg=BG)
        wrap.pack(fill="both", expand=True, padx=20, pady=(12, 16))
        bar = tk.Frame(wrap, bg=BG)
        bar.pack(fill="x")
        tk.Label(bar, text="Lua", bg=BG, fg=FG,
                 font=(UI_FONT, 12, "bold")).pack(side="left")
        self.run_btn = self._button(bar, "Run", self._do_run_lua, accent=True,
                                    width=6)
        self.run_btn.pack(side="right")
        self.stop_btn = self._button(bar, "Stop", self._do_stop_lua, width=6)
        self.stop_btn.pack(side="right", padx=6)
        self._button(bar, "Load…", self._load_lua, width=8).pack(side="right",
                                                                 padx=6)
        self._button(bar, "Examples", self._insert_example,
                     width=9).pack(side="right", padx=6)

        self.lua_editor = tk.Text(wrap, height=5, bg=PANEL, fg=FG, bd=0,
                                  insertbackground=FG, font=(MONO_FONT, 10),
                                  wrap="none", highlightbackground=BORDER,
                                  highlightthickness=1)
        self.lua_editor.pack(fill="both", expand=True, pady=(6, 6))
        # seeded later, once the server has a port (_seed_lua_example)

        tk.Label(wrap, text="Output", bg=BG, fg=MUTED,
                 font=(UI_FONT, 9)).pack(anchor="w")
        self.lua_out = tk.Text(wrap, height=6, bg=PANEL, fg=MUTED, bd=0,
                               font=(MONO_FONT, 9), wrap="word",
                               highlightbackground=BORDER,
                               highlightthickness=1, state="disabled")
        self.lua_out.pack(fill="both", expand=True)

    # --------------------------- validation -------------------------------
    def _validate_register(self):
        """Live validation; returns True if the form is submittable."""
        user = self.reg_user.get().strip()
        pw = self.reg_pass.get()
        confirm = self.reg_confirm.get()

        u_ok, _ = accounts.validate_username(user)
        p_ok, _ = accounts.validate_password(pw)
        match = (pw == confirm) and bool(pw)

        self.reg_user_hint.configure(
            text=("✓ username ok" if u_ok else
                  "3–24 chars, start with a letter, letters/digits/_.-"),
            fg=OK if u_ok else MUTED)
        self.reg_pass_hint.configure(
            text=("✓ password ok" if p_ok else "at least 8 characters"),
            fg=OK if p_ok else MUTED)
        if confirm and not match:
            self.reg_err.configure(text="passwords do not match", fg=BAD)
        else:
            self.reg_err.configure(text="")
        return u_ok and p_ok and match

    # ----------------------------- actions --------------------------------
    def _toggle_password(self):
        if self.login_pass.cget("show"):
            self.login_pass.configure(show="")
            self.show_btn.configure(text="hide")
        else:
            self.login_pass.configure(show="•")
            self.show_btn.configure(text="show")

    def _toggle_log(self):
        if self._log_shown:
            self.log_frame.pack_forget()
            self.log_toggle.configure(text="▸ Show event log")
        else:
            self.log_frame.pack(fill="x", pady=(4, 0))
            self.log_toggle.configure(text="▾ Hide event log")
        self._log_shown = not self._log_shown

    def _busy(self, on):
        self._busy_depth = getattr(self, "_busy_depth", 0)
        self._busy_depth = max(0, self._busy_depth + (1 if on else -1))
        self._apply_busy()

    def _apply_busy(self):
        disabled = "disabled" if getattr(self, "_busy_depth", 0) else "normal"
        for b in (self.login_btn, self.guest_btn, self.reg_btn):
            try:
                b.configure(state=disabled)
            except tk.TclError:
                pass
        # Logout/Enter-world are governed by state, not by the busy flag.
        self._refresh_buttons()

    def _refresh_buttons(self):
        logged_in = self.core.state in (login_core.LOGGED_IN,
                                        login_core.IN_WORLD)
        try:
            self.logout_btn.configure(state="normal" if logged_in
                                      else "disabled")
            self.world_btn.configure(
                state="normal" if self.core.state == login_core.LOGGED_IN
                else "disabled")
        except tk.TclError:
            pass

    def _ensure_connected(self):
        if self.core.state == login_core.DISCONNECTED:
            code, msg = self.core.connect(self.server.port, wait=True)
            if code != accounts.E_OK:
                self._append_log("connect failed: %s" % msg)
                return False
        return True

    def _do_login(self):
        if not self._ensure_connected():
            return
        user = self.login_user.get().strip()
        pw = self.login_pass.get()
        if not user or not pw:
            self.login_err.configure(text="enter a username and password")
            return
        self._busy(True)
        self._append_log("login attempt: %s" % user)

        def done(result):
            code, msg = result
            self._q.put(("login_result", (code, msg)))

        # run async so the UI never blocks
        self.core._run_async(
            lambda: self.core.login(user, pw, wait=True), done)

    def _do_guest(self):
        if not self._ensure_connected():
            return
        self._busy(True)
        self._append_log("guest login")

        def done(result):
            self._q.put(("login_result", result))

        self.core._run_async(lambda: self.core.guest(wait=True), done)

    def _do_register(self):
        if not self._validate_register():
            self.reg_err.configure(text="fix the highlighted fields")
            return
        if not self._ensure_connected():
            return
        user = self.reg_user.get().strip()
        pw = self.reg_pass.get()
        self._busy(True)
        self._append_log("register: %s" % user)

        def done(result):
            self._q.put(("register_result", result))

        self.core._run_async(
            lambda: self.core.register(user, pw, wait=True), done)

    def _do_logout(self):
        self._busy(True)
        self._append_log("logout")

        def done(result):
            self._q.put(("logout_result", result))

        self.core._run_async(lambda: self.core.logout(wait=True), done)

    def _do_enter_world(self):
        self._busy(True)
        self._append_log("enter world")

        def done(result):
            self._q.put(("world_result", result))

        self.core._run_async(lambda: self.core.enter_world(wait=True), done)

    # ------------------------------ Lua -----------------------------------
    def _load_lua(self):
        path = filedialog.askopenfilename(
            title="Open Lua script", filetypes=[("Lua", "*.lua"),
                                                ("All files", "*.*")])
        if not path:
            return
        try:
            with open(path, "r", encoding="utf-8") as fh:
                self.lua_editor.delete("1.0", "end")
                self.lua_editor.insert("1.0", fh.read())
        except OSError as exc:
            self._lua_line("load failed: %s" % exc)

    def _insert_example(self):
        self.lua_editor.delete("1.0", "end")
        self.lua_editor.insert("1.0", self._example_source())

    def _example_source(self):
        port = self.server.port or 0
        return DEFAULT_LUA.replace("%PORT%", str(port))

    def _seed_lua_example(self):
        if not self.lua_editor.get("1.0", "end").strip():
            self.lua_editor.insert("1.0", self._example_source())

    def _lua_line(self, line):
        self._lua_q.put(str(line))

    def _do_run_lua(self):
        if self._lua_worker is not None:
            self._lua_line("a script is already running")
            return
        code = self.lua_editor.get("1.0", "end")
        self._lua_line("── run ──")
        self._busy(True)
        try:
            from workers import Worker, WorkerManager  # local import; lupa opt.
        except Exception as exc:  # pragma: no cover
            self._lua_line("workers unavailable: %s" % exc)
            self._busy(False)
            return

        manager = WorkerManager(os.path.join(os.path.dirname(__file__),
                                             "scripts"),
                                login_core=self.core)
        worker = manager.add("login-lua")
        worker.one_shot = True
        # The sandbox is constructed with this core, so `client.*` drives the
        # same state machine the GUI does.
        ok, msg = worker.start(code, "inline.lua")
        if not ok:
            self._lua_line("start failed: %s" % msg)
            self._busy(False)
            return
        self._lua_worker = {"manager": manager, "worker": worker}
        self._lua_line("started (scripts and GUI share one core)")

    def _do_stop_lua(self):
        if self._lua_worker is None:
            self._lua_line("nothing running")
            return
        self._lua_worker["worker"].stop()
        self._lua_line("stop requested")
        self._lua_worker = None

    # ---------------------------- UI pump ---------------------------------
    def _on_core_event(self, event, payload):
        # Called from a worker thread: never touch Tk here.
        self._q.put(("core_event", (event, payload)))

    def _srv_log(self, line):
        self._q.put(("srv_log", str(line)))

    def _pump(self):
        # core/server events
        try:
            while True:
                kind, data = self._q.get_nowait()
                self._handle_event(kind, data)
        except queue.Empty:
            pass
        # lua output
        got = False
        try:
            while True:
                line = self._lua_q.get_nowait()
                self._write_lua(line)
                got = True
        except queue.Empty:
            pass
        # worker logs
        if self._lua_worker is not None:
            worker = self._lua_worker["worker"]
            for _t, lvl, msg in worker.drain_logs():
                self._write_lua("[%s] %s" % (lvl, msg))
            if not worker.is_running():
                self._write_lua("── finished (%s) ──" % worker.status)
                self._lua_worker = None
                self._busy(False)
        self._update_state_ui()
        self.after(120, self._pump)

    def _handle_event(self, kind, data):
        if kind == "srv_log":
            self._append_log("srv: " + data)
        elif kind == "core_event":
            event, payload = data
            self._append_log("evt: %s %s" % (event, self._fmt(payload)))
        elif kind == "login_result":
            code, msg = data
            self._busy(False)
            if code == accounts.E_OK:
                self._append_log("login ok")
                self._maybe_remember()
            else:
                self.login_err.configure(text=error_text(code, msg))
        elif kind == "register_result":
            code, msg = data
            self._busy(False)
            if code == accounts.E_OK:
                self._append_log("registered — switch to Login to sign in")
                self.login_user.delete(0, "end")
                self.login_user.insert(0, self.reg_user.get().strip())
                self.nb.select(0)
            else:
                self.reg_err.configure(text=error_text(code, msg))
        elif kind in ("logout_result", "world_result"):
            self._busy(False)

    @staticmethod
    def _fmt(payload):
        try:
            return json.dumps({k: v for k, v in payload.items()
                               if k != "token"}, default=str)
        except Exception:
            return str(payload)

    def _maybe_remember(self):
        if self.remember_var.get() and self.core.token:
            self.core.remember(self.core.username, self.core.token)
            self._append_log("token saved (password not stored)")

    def _update_state_ui(self):
        snap = self.core.snapshot()
        # Reconcile the busy counter with reality. A stale increment (e.g. an
        # event that arrived after a state flip) must not leave the buttons
        # dead forever.
        if not getattr(self, "_busy_depth", 0) == 0 and \
                snap["state"] != login_core.AUTHENTICATING and \
                self._lua_worker is None:
            self._busy_depth = 0
            self._apply_busy()
        self.status_label.configure(text=self.core.status_line())
        self.lobby_state.configure(text=snap["state"])
        self.lobby_user.configure(
            text=snap["username"] or "-",
            fg=FG if snap["username"] else MUTED)
        color = {login_core.DISCONNECTED: MUTED,
                 login_core.CONNECTED: WARN,
                 login_core.AUTHENTICATING: WARN,
                 login_core.LOGGED_IN: OK,
                 login_core.IN_WORLD: OK}.get(snap["state"], MUTED)
        self.state_dot.configure(fg=color)
        self._refresh_buttons()

    def _append_log(self, line):
        self.log_text.configure(state="normal")
        self.log_text.insert("end", str(line) + "\n")
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def _write_lua(self, line):
        self.lua_out.configure(state="normal")
        self.lua_out.insert("end", str(line) + "\n")
        self.lua_out.see("end")
        self.lua_out.configure(state="disabled")

    def _on_close(self):
        try:
            self.core.disconnect()
        except Exception:
            pass
        try:
            self.server.stop()
        except Exception:
            pass
        self.destroy()


DEFAULT_LUA = """\
-- Login Lab: scripts drive the SAME client the GUI does.
-- Everything is local (127.0.0.1). There is no real service.
local port = %PORT%

local ok, msg = client.connect(port)
print("connect:", tostring(ok), msg)
print("state:", client.get_state())

local a, am = client.login("demo", "demopass1")
print("login:", tostring(a), am)
print("state:", client.get_state())

if a then
  client.logout()
  print("state:", client.get_state())
end
"""


def main():
    import argparse
    ap = argparse.ArgumentParser(description="aokihub Login Lab (local only)")
    ap.add_argument("--config", default=None)
    ap.add_argument("--store", default=None)
    args = ap.parse_args()
    app = LoginApp(config_path=args.config, store_path=args.store)
    app.mainloop()


if __name__ == "__main__":
    main()
