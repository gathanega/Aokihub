# AGENTS.md — aokihub

> Read this before changing anything. It is the PRD an AI coding agent needs to
> work on **aokihub**: what it is, how it is wired, and the rules that must hold.
> Generated in the [planmd.id](https://github.com/gathanega/planmd.id) style —
> structured, priority-tagged, and meant to be read by agents, not guessed at.

## 1. What this is

**aokihub** is an original, **offline**, local-only desktop utility (Python +
Tkinter). It is a safe, benign replacement for risky third-party tooling: a
catalog browser, an item database viewer, a task planner, a local grid
simulation, sandboxed Lua scripting, a protocol playground, and a
loopback-only **Login Lab** mock login surface.

It is branded as **aokimarket · aokihub studio** and its UI follows the
[planmd.id](https://github.com/gathanega/planmd.id) design system (teal + coral,
Plus Jakarta Sans + JetBrains Mono, light/dark themes).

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
  app.py          # main Tkinter app: pages, theme, layout, planner, catalog
  login_gui.py    # Login Lab GUI (separate launcher: python login_gui.py)
  login_core.py   # Login Lab client state machine + token persistence
  accounts.py     # SQLite account store, hashing (argon2→PBKDF2), tokens, lockout
  auth_proto.py   # loopback-only mock auth handshake (reuses mock_proto framing)
  lua_engine.py   # sandboxed Lua (lupa): globals, closure-wrapped host API, guard
  workers.py      # local Lua job host (Worker, WorkerManager)
  sim.py          # local grid arena + A* pathfinding
  mock_proto.py   # loopback mock protocol (framing, dispatch, session)
  fuzz.py         # malformed-frame fuzzer for the mock server
  proto_docs.py   # protocol primer text (documentation only)
  items_dat.py    # read-only items.dat decoder
  assets/         # logo.svg + logo.png (aokimarket mark)
  scripts/        # sample Lua scripts (incl. Login Lab examples)
  pack.json, items.dat, build_exe.ps1, run_aokihub.bat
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
- Palette + type scale follow planmd.id tokens in `THEMES` (dark + light).
- Module-level `BG, PANEL, MUTED, ACCENT, …` globals are **rebound** by
  `set_theme()`; ~200 widget call sites keep using the literals unchanged.
- `recolor_tree()` repaints widgets on a theme switch using the roles captured
  by `_install_theme_hooks()` (wraps Tk widget constructors). **Never** hardcode
  a hex that duplicates a palette value — it will be mis-mapped on a switch.
  Sidebar text uses fixed `SIDEBAR_FG` / `SIDEBAR_MUTED` / `SIDEBAR_ACTIVE`.
- Fonts via `ui(size, weight)` / `mono(size)` helpers (fallback Segoe UI /
  Consolas if Plus Jakarta Sans / JetBrains Mono are absent).
- The sidebar shows the **aokimarket logo** on a light tile (`assets/logo.png`).
- The header has a **light/dark toggle** persisted in `aokihub_state.json`.
- **Startup is gated by a license screen** (`_show_license_gate`): it shows the
  safety disclaimer (`LICENSE_DISCLAIMER`) + the MIT text (`LICENSE_TEXT`), with
  **I Agree — Continue** (`_accept_license`) or **Quit**. The app body
  (`_build_layout`, pages, timers) is only built after acceptance, so
  `_toggle_theme` must tolerate `self.pages` not existing yet.
- Pages are `grid`ded into `self.body`, which sets `grid_rowconfigure(0, 1)` /
  `grid_columnconfigure(0, 1)` — **keep these weights**, or the widest page
  forces the body past the window and clips the right edge.
- **Dashboard** (`_page_dashboard`) scrolls inside a Canvas: 3 stat cards, a
  Quick-start card (left), a Jump-to grid + a **Last session** card (right).
  `_last_session_text` reads `state["last_session"]` (written by `_on_close`);
  `_activity_text` shows the live `_activity` log; `_refresh_dashboard` updates
  both. Call `_note_activity(...)` for any new local action worth surfacing.
- Primer pages (`_page_protocol` / `_page_detection`) are tabbed: each tab is
  `(button, stripe, row)`; the active one shows a teal `ACCENT` stripe.
- **Local Protocol** (`_page_localproto`) is a loopback-only mock *bot panel*:
  a `Bot simulation` bar (latency slider `lp_latency` + `lp_lag` jitter toggle,
  applied by `_lp_sim_delay` before each `_lp_do_*` call) over a multi-client
  table + live console. Still only ever talks to `MockServer` on `127.0.0.1`.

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
- Persisted locally: `aokihub_state.json` (tasks, notes, theme, last paths),
  `aokihub_notes.txt`, Login Lab SQLite DB. No server, no telemetry.

## 9. Checklist before a PR
- [ ] `python -m pytest tests -q` → 49 passed
- [ ] every touched `aokihub/*.py` byte-compiles
- [ ] no new external host / no real protocol
- [ ] sandbox still exposes no `__globals__` / `__self__`
- [ ] theme switch keeps sidebar text legible in both modes
- [ ] new Lua example scripts documented in README
