# AGENTS.md — aokihub

> Read this before changing anything. It is the PRD an AI coding agent needs to
> work on **aokihub**: what it is, how it is wired, and the rules that must hold.
> Generated in the [planmd.id](https://github.com/gathanega/planmd.id) style —
> structured, priority-tagged, and meant to be read by agents, not guessed at.

## 1. What this is

**aokihub** is an original, **offline**, local-only desktop utility (Python +
Tkinter). It is a safe, benign replacement for risky third-party tooling: a
loopback-only mock bot panel, a local grid sandbox, a task planner, sandboxed Lua
scripting, an item database viewer, and a loopback-only **Login Lab** mock login
surface.

It is branded as **aokimarket · aokihub studio** in a single **pure-black,
white-text** theme with a **horizontal top tab bar** and Plus Jakarta Sans +
JetBrains Mono. There is no light theme and no theme toggle. The tab-bar layout
is inspired by dark tooling UIs; this app is original and is **not** a rebuild
of, or affiliated with, any third-party bot tool.

### Hard boundaries (P0 — never cross)
- **No connection to any external host.** The only socket is a mock server bound
  to `127.0.0.1`. `AuthTransport` refuses any non-loopback host.
- **No game client, no game protocol, no automation of any real game.** The
  protocol here is invented for teaching framing/dispatch. Do not add a real
  wire format, encryption, endpoints, or a client that talks to Growtopia or any
  live service.
- **No credential handling against anything real.** Login Lab accounts are local
  SQLite rows; tokens never leave the machine.
- Do **not** help rebuild/bind Lucifer/Zephyr or any game-interacting client.

## 2. Target users
Developers and learners who want to practise app architecture (state machines,
framing, sandboxing, UI threading) **without** touching a live game or the
network.

## 3. Layout

```
aokihub/
  app.py          # main Tkinter app: pages, theme, chrome, layout, planner, sim
  login_gui.py    # Login Lab GUI (separate launcher: python login_gui.py)
  login_core.py   # Login Lab client state machine + token persistence
  accounts.py     # SQLite account store, hashing (argon2→PBKDF2), tokens, lockout
  auth_proto.py   # loopback-only mock auth handshake (reuses mock_proto framing)
  lua_engine.py   # sandboxed Lua (lupa): globals, closure-wrapped host API, guard
  workers.py      # local Lua job host (Worker, WorkerManager)
  sim.py          # local grid arena + A* pathfinding
  mock_proto.py   # loopback mock protocol (framing, dispatch, session)
  fuzz.py         # malformed-frame fuzzer for the mock server
  items_dat.py    # read-only items.dat decoder
  assets/         # logo.svg + logo.png (aokimarket mark)
  scripts/        # sample Lua scripts (incl. Login Lab examples)
  items.dat, build_exe.ps1, run_aokihub.bat
tests/            # pytest: sandbox, mock_proto, fuzz, auth (49 tests)
docs/             # REA, triage report, screenshots
detection/        # YARA rules; examples/ # detectors; tools/ # quarantine helper
```

## 4. Commands
- Run app: `cd aokihub && python app.py`
- Run Login Lab: `cd aokihub && python login_gui.py`
- Tests: `python -m pytest tests -q` (expect **49 passed**)
- Byte-compile gate mirrors CI: `python -m py_compile aokihub/<file>.py`
- Build exe: `cd aokihub && powershell -ExecutionPolicy Bypass -File .\build_exe.ps1`
- Deps: `pip install -r requirements.txt` (adds `lupa`, `argon2-cffi`)

## 5. UI / theme (P0)
- Single dark palette in `THEMES` (key `"dark"` only): pure-black `BG`/`SIDEBAR`
  (`#000000`), cards `#0d0d0d`, white `FG`, grey `MUTED`, white `ACCENT`.
  **Do not add a light theme or a theme toggle** — it was removed by request.
- Module-level `BG, PANEL, MUTED, ACCENT, …` globals are **rebound** by
  `set_theme()`; ~200 widget call sites keep using the literals unchanged.
- Fonts via `ui(size, weight)` / `mono(size)` helpers (fallback Segoe UI /
  Consolas if Plus Jakarta Sans / JetBrains Mono are absent).
- Navigation is a **horizontal top tab bar** built in `_build_layout`: a brand
  (logo + wordmark) then one tab per page. Tab order (requested): **Main**
  (`localproto`), **World** (`simulation`), Planner, Workers, Scripts, Items,
  Fuzzer, **Settings** (`settings`). Each
  `nav_buttons[name]` is `(button, underline, cell)`; `_show_page` fills the
  active cell + white underline. Tabs live in a Canvas (`_tab_canvas`) with
  fixed-size cells (`pack_propagate(False)`) so the underline is never clipped at
  high DPI, and `_reveal_tab` scrolls the active tab into view. The wheel
  scrolls them sideways.
- The window is **borderless** (`overrideredirect(True)`) with custom chrome from
  `_build_chrome(buttons=...)`: a 36px title bar (logo, centred title, window
  controls) plus a bottom-right resize grip. The app shows **logout next to
  minimise**, then maximise and close; the login gate uses **minimise / close
  only**. Handlers:
  `_start_move` / `_on_move`, `_toggle_max` (`_maxed` + `_restore_geo`),
  `_start_resize` / `_on_resize`, `_minimize` (drops override so the taskbar can
  restore; `_on_map` re-applies it while `_chrome_active`), `_lock` (logout:
  cancel `_tick_id` / `_poll_id`, stop the mock server, destroy pages, show the
  login gate with a "Signed out" status and the nickname chip hidden). The title
  bar is `pack_propagate(False)` so packed children cannot grow it.
- Widgets created by page builders outlive `_lock` only until the gate returns;
  after pages are destroyed, use the `_alive(name)` guard (as
  `_refresh_script_choices` / `_refresh_worker_choices` do) before touching
  cached widget attributes.
- **Startup is gated by a login window** (`_show_login_gate`): custom black chrome
  (minimise / close) with **Login** and **Register** tabs, the local account form,
  the safety disclaimer (`LICENSE_DISCLAIMER`) and the MIT text (`LICENSE_TEXT`).
  Registration requires the license checkbox and creates a row in the local
  `aokihub_accounts.db`. The app body (`_build_layout`, pages, timers) is only
  built after a successful login/register (`_enter_app`). `_accept_license` is
  kept as a script-friendly shortcut for screenshot/test harnesses.
- Pages are `grid`ded into `self.body`, which sets `grid_rowconfigure(0, 1)` /
  `grid_columnconfigure(0, 1)` — **keep these weights**, or the widest page
  forces the body past the window and clips the right edge.
- There is **no Dashboard** (removed by request); the default page is
  `localproto` (tab "Main"). Do not reintroduce a stat/last-session dashboard.
- The **Catalog, Protocol, Detection and Notes** tabs were also removed by
  request; do not re-add them. `proto_docs.py` and `pack.json` are gone with
  them. The `detection/` YARA folder remains as reference tooling, not a page.
- **Settings** (`_page_settings`) replaces the old About page: it stores a local
  `nickname` in `state["nickname"]` (max 24 chars, saved on Save/Enter) shown as
  a chip in the title bar via `_refresh_user_label`, followed by the
  offline-only statement.
- **Local Protocol** (`_page_localproto`, tab "Main") is a loopback-only mock
  *bot panel*: a `Bot simulation` bar (latency slider `lp_latency` + `lp_lag`
  jitter toggle, applied by `_lp_sim_delay` before each `_lp_do_*` call) over a
  multi-client table + live console. Still only ever talks to `MockServer` on
  `127.0.0.1`.

## 6. Login Lab (P0 — must stay loopback-only)
- States: `DISCONNECTED → CONNECTED → AUTHENTICATING → LOGGED_IN → IN_WORLD`.
- Handshake: `hello → version check → auth request → auth result → enter world`.
- Errors are distinct codes (`E_WRONG_PASSWORD`, `E_UNKNOWN_ACCOUNT`,
  `E_LOCKED_OUT`, `E_TOKEN_EXPIRED`, …) — enumeration caveat documented.
- Tokens: issue/verify/refresh/revoke + expiry; **never** store passwords.
- GUI and Lua drive the **same** `LoginCore`; state never diverges.
- Network + Lua run **off** the UI thread; Tk is touched only via `_pump`.
- One-shot Lua worker (`one_shot=True`) exits when the script body returns.

## 7. Lua sandbox (P0)
- No `os`, `io`, `require`, `debug`, `package`, `load*` — verified absent.
- **Every** host callable is wrapped in a Lua closure (`Sandbox._wrap`) so
  `fn.__globals__` / `fn.__self__` are unreachable. Do not expose a raw Python
  function or bound method. Guarded by `test_host_callables_expose_no_python_surface`
  and `test_client_binding_exposes_no_python_surface`.
- Runaway loops are interrupted by a Lua count hook reading a `deque[0]` flag.

## 8. Model / data
- Persisted locally: `aokihub_state.json` (tasks, nickname, last items path,
  theme), `aokihub_accounts.db` (in-app login/register accounts) and the Login
  Lab SQLite DB. No server, no telemetry.
- App and Login Lab each hash passwords locally (argon2id, PBKDF2 fallback);
  no real credentials are ever requested.

## 9. Checklist before a PR
- [ ] `python -m pytest tests -q` → 49 passed
- [ ] every touched `aokihub/*.py` byte-compiles
- [ ] no new external host / no real protocol
- [ ] sandbox still exposes no `__globals__` / `__self__`
- [ ] tab order still Main · World · Planner · Workers · Scripts · Items ·
      Fuzzer · Settings; no re-added deleted pages
- [ ] new Lua example scripts documented in README
