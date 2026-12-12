# aokimarket · aokihub

**Offline, local-only desktop toolkit** — a benign planning + learning studio
built with Python + Tkinter. A loopback-only **mock bot panel**, a local grid
sandbox, a task planner, sandboxed Lua scripting, an item database viewer, and a
loopback-only **Login Lab**.

> **No malware. No game automation. No networking.** The app never connects to
> an external host, never controls or automates any game, and never handles real
> credentials. The only sockets are mock servers bound to `127.0.0.1`.

![aokihub — Main](docs/screenshots/01-main.png)

A single **pure-black, white-text** theme with a **horizontal top tab bar** and a
**custom black title bar**. Type is Plus Jakarta Sans (UI) and JetBrains Mono
(code). There is no light mode. (The tab-bar *layout* is inspired by dark tooling
UIs; this app is original and is **not** a rebuild of, or affiliated with, any
third-party bot tool.)

---

## Screenshots

### Login (shown at launch)
The app opens on a black login window with a custom title bar (**minimise** and
**close**) and two modes — **Login** and **Register**. The safety notice and the
full MIT License sit alongside the form; registration requires accepting the
terms. Accounts are local (`aokihub_accounts.db`), never sent anywhere.

![Login](docs/screenshots/00-login.png)

### Main — mock bot panel (default page)
The first tab is a loopback-only mock server plus a **multi-client panel**: add
clients, connect them all, log them in, ping (with latency), chat, and watch the
live protocol console and server stats. A **Bot simulation** bar adds a latency
slider (0–1000 ms) and a **lag/jitter** toggle so you can model a slow link — it
only delays local calls, it never changes what bytes are sent and never touches a
real game. It talks only to `127.0.0.1`.

![Main](docs/screenshots/01-main.png)

### World — local grid arena
Robots move, path-find, place and punch tiles inside a local sandbox. Pick a
script and a worker to run them. No game, no network.

![World](docs/screenshots/02-world.png)

### Planner
Farm / Plant / Splice / Rotation tasks with local countdowns; everything is
stored in `aokihub_state.json`.

![Planner](docs/screenshots/03-planner.png)

### Workers
Local Lua job hosts, each with its own sandbox and log.

![Workers](docs/screenshots/04-workers.png)

### Scripts
Write, save and run sandboxed Lua from the `scripts/` folder.

![Scripts](docs/screenshots/05-scripts.png)

### Items
Searchable, read-only browser for an `items.dat` file.

![Items](docs/screenshots/06-items.png)

### Fuzzer
Throws malformed frames at a private loopback server and asserts it survives
every one.

![Fuzzer](docs/screenshots/07-fuzzer.png)

### Settings
Set a local **nickname** — it appears in the title bar and is stored only in
`aokihub_state.json`. The page also carries the offline-only statement.

![Settings](docs/screenshots/08-settings.png)

### Login Lab
A loopback-only mock login surface driven by the same core the Lua scripts use.

![Login Lab](docs/screenshots/09-login.png)

---

## The app

Tabs, left to right: **Main · World · Planner · Workers · Scripts · Items ·
Fuzzer · Settings**.

- **Login / Register** — shown on every launch: a black sign-in window with a
  custom **minimise + close** title bar. Register creates a **local** account
  (SQLite, hashed password) and requires accepting the MIT License; the safety
  notice and full license text sit beside the form.
- **Main** — the default page: a loopback mock server + **multi-client bot
  panel** (connect, login, ping, chat, live console, server stats) with a
  **latency slider and lag/jitter toggle** to model a slow link locally.
- **World** — a local grid arena; robots move, path-find, place/punch tiles.
- **Planner** — Farm / Plant / Splice / Rotation tasks with local countdowns.
- **Workers** — local Lua job hosts, each with its own sandbox/log.
- **Scripts** — write, save and run sandboxed Lua from the `scripts/` folder.
- **Items** — searchable, read-only browser for an `items.dat` file.
- **Fuzzer** — malformed frames against the loopback mock server; asserts it
  survives.
- **Settings** — local nickname (shown in the title bar) + about statement.

### Theme and window chrome
A single **pure-black (`#000000`) theme with white text** (`#ffffff`); cards sit
a hair above black (`#0d0d0d`) so they read. There is **no light theme and no
theme toggle** — the app is always dark. The tab strip scrolls sideways (mouse
wheel) when the window is narrow, and the active tab is always scrolled into
view.

The window uses a **custom black title bar** instead of the OS frame: drag it to
move, double-click to maximise, and use the buttons for **logout** (next to
minimise; re-locks the app and returns to the login screen), **minimise**,
**maximise** and **close**. A small grip in the bottom-right corner resizes the
window. The login window uses the same custom chrome, with **minimise** and
**close** only. The bar shows the **aokimarket** logo on a light tile and your
nickname when set.

See `AGENTS.md` §5 for how the theme is wired and `SKILLS.md` for the anti-slop
rules.

### Lua sandbox
The World / Workers / Scripts pages embed a real **Lua 5.5** runtime (`lupa`)
with a safe, local-only API: `print`, `log`, `sleep`, `now`, `after`, `every`,
`stopTimer`, `file.read/write` (confined to `scripts/`), a `worker` table, and a
grid-simulation runner. Sandbox hardening:

- no `os`, `io`, `require`, `debug`, `package`, or `load*` (verified absent)
- **every** host callable is wrapped in a Lua closure, so `__globals__` /
  `__self__` are unreachable (0 leaks across all 19 host callables — see
  `docs/aokihub_rea.md` §7.4)
- runaway loops are interrupted by a Lua count hook

### Mock protocol (`mock_proto.py`)
The protocol is invented for this app: a 6-byte header (`u32 length` +
`u16 opcode`), a length cap, opcode gating on session state, a per-session token,
and bounded payload readers.

The **Main** page pairs a loopback-only mock server with a multi-client panel:
add clients, connect and log them in, ping for latency, send chat, and watch
every frame in the console. `MockServer.stats` counts connections, logins,
messages and rejected frames live.

```powershell
python aokihub/fuzz.py        # standalone fuzz run
```

What it deliberately does **not** do: no connection to Growtopia or any external
host; no real wire format, encryption or endpoints; no game account or
credential handling. Framing, ordering, session state and error handling are
protocol-independent.

### Items page (`items.dat`)
The **Items** page loads and browses an `items.dat` file (search by name/ID;
shows ID, name, rarity, grow time, type). Files are opened **read-only**.
`aokihub/items_dat.py` decodes the format directly; names are XOR-encrypted with
`PBG892FXX982ABC*` at `(id + i) % 15`. Verified byte-exact for format **v27** on
the bundled sample (a truncated header is reported, not failed).

---

## Login Lab (`login_gui.py`)

A self-contained **mock login surface** on `127.0.0.1` that mimics a game login
UX — handshake, states, errors, a lobby — without any real protocol, address or
connection path. Nothing here talks to Growtopia or any external host.

```powershell
cd aokihub
python login_gui.py
```

**Login flow.** State machine:
`DISCONNECTED → CONNECTED → AUTHENTICATING → LOGGED_IN → IN_WORLD`. Handshake:
`hello → version check → auth request → auth result → enter world`. Mapped error
codes:

| Code | Meaning |
|---|---|
| `E_UNKNOWN_ACCOUNT` | no such GrowID |
| `E_WRONG_PASSWORD` | password mismatch |
| `E_ALREADY_LOGGED_IN` | the account already has a live session |
| `E_BANNED` | account is disabled |
| `E_LOCKED_OUT` | too many failed attempts (temporary) |
| `E_TOKEN_EXPIRED` | saved/refreshed token is no longer valid |

**Storage.** SQLite; passwords are hashed (argon2id, with a stdlib
PBKDF2-HMAC-SHA256 fallback) and the algorithm is stored with the digest.
"Remember me" persists a **token** (with expiry, refresh and revoke) — never the
password.

**GUI.** GrowID + masked password with a **show/hide** toggle; **Login**,
**Guest** and **Register**; a register form with **live validation**; **Remember
me** and **Auto-login on start**; a status bar with the connection state and
mapped error text; buttons disabled while authenticating (with a spinner); a
**lobby** view; a **collapsible live event log**; and a **Lua panel**. Network
and Lua run **off the UI thread**.

**Lua API.** Scripts drive the **same** core the GUI does:

```lua
client.connect()                 client.get_state()
client.register(user, pass)      client.on_event(name, fn)
client.login(user, pass)         client.sleep(ms)
client.guest(name)               client.logout()
```

Events: `on_connected`, `on_login_success`, `on_login_failed(reason)`,
`on_disconnect`, `on_message`. Examples:
`aokihub/scripts/login_and_greet.lua`, `auto_reconnect.lua` (retry limit),
`two_accounts.lua` (two independent sessions on separate ports).

**Design decisions.** Loopback is enforced in code; the mock handshake is a
*separate* module (`auth_proto.py`) reusing `mock_proto`'s framing; distinct
`E_UNKNOWN_ACCOUNT` / `E_WRONG_PASSWORD` codes are kept on purpose for teaching;
"two accounts at once" is honest — `client.session(port)` returns an independent
core + transport.

---

## Contents

| Path | Description |
|---|---|
| `releases/aokihub.exe` | Standalone Windows build (no Python required) |
| `aokihub/app.py` | Main Tkinter app (theme, chrome, login/register, pages, planner, sim) |
| `aokihub/login_gui.py` | Login Lab GUI (run separately) |
| `aokihub/login_core.py` | Login Lab client state machine + token persistence |
| `aokihub/accounts.py` | SQLite account store, hashing, tokens, lockout |
| `aokihub/auth_proto.py` | Loopback-only mock auth handshake |
| `aokihub/items_dat.py` | Read-only decoder for Growtopia-style `items.dat` |
| `aokihub/items.dat` | Sample `items.dat` (format v27) |
| `aokihub/mock_proto.py` | Loopback-only mock protocol (framing, dispatch, auth) |
| `aokihub/fuzz.py` | Malformed-frame fuzzer for the mock server |
| `aokihub/sim.py` | Local grid simulation (arena, robots, A* pathfinding) |
| `aokihub/lua_engine.py` | Sandboxed Lua runtime (lupa) |
| `aokihub/workers.py` | Local multi-worker job host |
| `aokihub/assets/` | aokimarket logo (`logo.svg`, `logo.png`) |
| `aokihub/scripts/` | Sample Lua scripts |
| `aokihub/build_exe.ps1` | Rebuild the `.exe` with PyInstaller |
| `AGENTS.md` | PRD for AI coding agents (planmd.id style) |
| `SKILLS.md` | Implementation conventions / anti-slop rules |
| `detection/` | YARA detection / blocklisting rules (reference, no UI tab) |
| `examples/` | Pure-Python + YARA scan examples |
| `tools/` | Quarantine / purge / restore helper |
| `docs/` | REA, triage report, screenshots |

---

## Run

### Prebuilt app
Download `releases/aokihub.exe` and run it. No install needed.

### From source
```powershell
cd aokihub
python app.py         # main app
python login_gui.py   # Login Lab
```

### Rebuild the .exe
```powershell
cd aokihub
powershell -ExecutionPolicy Bypass -File .\build_exe.ps1
```
Requires Python 3.10+ (Tkinter included) and PyInstaller. A GitHub Actions
workflow (`.github/workflows/build.yml`) also builds the `.exe` on every push.

### Tests
```powershell
python -m pytest tests -q     # 49 tests: sandbox + protocol + fuzzer + auth
```

---

## Working with AI agents

This repo ships an agent context pack in the [planmd.id](https://github.com/gathanega/planmd.id)
style:

- **`AGENTS.md`** — the PRD: what the app is, how it is wired, hard boundaries,
  the UI/theme contract, Login Lab flow, sandbox rules, and a PR checklist.
- **`SKILLS.md`** — implementation conventions and anti-slop rules (reuse the
  palette/helpers, keep the sandbox closed, never block the UI thread).

Point any coding agent at these two files first; they are kept in sync with the
code.

---

## Defensive tooling

### YARA rules — `detection/lucifer_v289.yar`
```powershell
yara -r .\detection\lucifer_v289.yar "C:\path\to\samples"
```
Requires YARA 4.2+ (`pe`, `math`, `hash` modules).

### Quarantine helper — `tools/quarantine-lucifer.ps1`
```powershell
powershell -ExecutionPolicy Bypass -File .\tools\quarantine-lucifer.ps1 -WhatIf
powershell -ExecutionPolicy Bypass -File .\tools\quarantine-lucifer.ps1 -Force
```
Never executes a sample; records SHA-256 manifests and can restore.

### Scan examples
```powershell
pip install yara-python          # for yara_scan.py
python examples\yara_scan.py "C:\path\to\scan"

pip install pefile               # for detect.py (no YARA engine)
python examples\detect.py "C:\path\to\scan"
```

> Packer heuristics can false-positive on legitimate Themida-protected software.
> Treat `THEMIDA_GT_nostrings` / `THEMIDA_GT_portable` as triage signals; the
> hash rules are the only definitive ones.

---

## ⚠️ Malware samples are NOT included
The original `Lucifer v2.89.exe` and its `items.dat` are **deliberately
excluded** from this repository. Do not run them. Hashes for blocklisting are in
the triage report.

## License
MIT — see `LICENSE`.
