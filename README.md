# aokimarket · aokihub

**Offline, local-only desktop toolkit** — a benign planning + learning studio
built with Python + Tkinter. Catalog browser, item database viewer, task
planner, local grid simulation, sandboxed Lua scripting, a protocol playground,
a loopback-only **mock bot panel**, and a loopback-only **Login Lab**.

> **No malware. No game automation. No networking.** The app never connects to
> an external host, never controls or automates any game, and never handles
> real credentials. The only sockets are mock servers bound to `127.0.0.1`.

![aokihub — Catalog](docs/screenshots/01-catalog.png)

Branded with the **aokimarket** logo in a **pure-black, white-text** theme, with
navigation as a **horizontal top tab bar**. Type is Plus Jakarta Sans (UI) and
JetBrains Mono (code). It is a single dark theme — there is no light mode. (The
tab-bar *layout* is inspired by dark tooling UIs; this app is original and is
**not** a rebuild of, or affiliated with, any third-party bot tool.)

---

## Screenshots

### License gate (shown at launch)
The app opens with a license screen: a safety disclaimer + the full MIT License,
with **I Agree — Continue** or **Quit**.

![License gate](docs/screenshots/00-license.png)

### Catalog (default page)
Read-only browser for a local `pack.json`. The top tab bar switches pages, with
the active tab filled and underlined.

![Catalog](docs/screenshots/01-catalog.png)

### Local Protocol — mock bot panel
A loopback-only mock server plus a **multi-client panel**: add clients, connect
them all, log them in, ping (with latency), chat, and watch the live protocol
console and server stats. A **Bot simulation** bar adds a latency slider
(0–1000 ms) and a **lag/jitter** toggle so you can model a slow link — it only
delays local calls, it never changes what bytes are sent and never touches a
real game. It talks only to `127.0.0.1`.

![Local Protocol](docs/screenshots/06-local-protocol.png)

### Protocol primer
Tabbed, documentation-only walkthrough of how game clients are layered. The
selected section shows a white accent stripe.

![Protocol primer](docs/screenshots/05-protocol.png)

### Detection
The defensive counterpart: how third-party clients are identified, with an
honest playbook and where the line sits.

![Detection](docs/screenshots/08-detection.png)

### Items
Searchable, read-only browser for an `items.dat` file.

![Items](docs/screenshots/02-items.png)

### Login Lab
A loopback-only mock login surface driven by the same core the Lua scripts use.

![Login Lab](docs/screenshots/13-login.png)

<details>
<summary>More screenshots</summary>

| | |
|---|---|
| **Planner**<br>![Planner](docs/screenshots/03-planner.png) | **Simulation**<br>![Simulation](docs/screenshots/04-simulation.png) |
| **Fuzzer**<br>![Fuzzer](docs/screenshots/07-fuzzer.png) | **Workers**<br>![Workers](docs/screenshots/09-workers.png) |
| **Scripts**<br>![Scripts](docs/screenshots/10-scripts.png) | **Notes**<br>![Notes](docs/screenshots/11-notes.png) |
| **About**<br>![About](docs/screenshots/12-about.png) | |

</details>

---

## Contents

| Path | Description |
|---|---|
| `releases/aokihub.exe` | Standalone Windows build (no Python required) |
| `aokihub/app.py` | Main Tkinter app (theme, license gate, pages, planner, catalog, sim) |
| `aokihub/login_gui.py` | Login Lab GUI (run separately) |
| `aokihub/login_core.py` | Login Lab client state machine + token persistence |
| `aokihub/accounts.py` | SQLite account store, hashing, tokens, lockout |
| `aokihub/auth_proto.py` | Loopback-only mock auth handshake |
| `aokihub/items_dat.py` | Read-only decoder for Growtopia-style `items.dat` |
| `aokihub/items.dat` | Sample `items.dat` (format v27) |
| `aokihub/mock_proto.py` | Loopback-only mock protocol (framing, dispatch, auth) |
| `aokihub/fuzz.py` | Malformed-frame fuzzer for the mock server |
| `aokihub/proto_docs.py` | Protocol primer text (documentation, no client) |
| `aokihub/sim.py` | Local grid simulation (arena, robots, A* pathfinding) |
| `aokihub/lua_engine.py` | Sandboxed Lua runtime (lupa) |
| `aokihub/workers.py` | Local multi-worker job host |
| `aokihub/assets/` | aokimarket logo (`logo.svg`, `logo.png`) |
| `aokihub/scripts/` | Sample Lua scripts |
| `aokihub/pack.json` | Sample catalog read by the app |
| `aokihub/build_exe.ps1` | Rebuild the `.exe` with PyInstaller |
| `AGENTS.md` | PRD for AI coding agents (planmd.id style) |
| `SKILLS.md` | Implementation conventions / anti-slop rules |
| `detection/` | YARA detection / blocklisting rules |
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

### Dependencies
```powershell
pip install -r requirements.txt       # lupa, argon2-cffi, detection examples
pip install -r requirements-dev.txt   # + PyInstaller (build)
```

### Tests
```powershell
python -m pytest tests -q     # 49 tests: sandbox + protocol + fuzzer + auth
```

---

## The app

- **License gate** — shown first on every launch: the safety disclaimer and the
  full MIT License, with **I Agree — Continue** or **Quit**.
- **Top tab bar** — pages are switched from a horizontal tab strip; the active
  tab is filled and underlined.
- **Catalog** — read-only browser for a local `pack.json` (the default page).
- **Items** — searchable, read-only browser for an `items.dat` file.
- **Planner** — Farm / Plant / Splice / Rotation tasks with local countdowns.
- **Simulation** — a local grid arena; robots move, path-find, place/punch tiles.
- **Protocol** — a primer on how game clients are layered (documentation only).
- **Local Protocol** — a loopback mock server + **multi-client bot panel**
  (connect, login, ping, chat, live console, server stats) with a **latency
  slider and lag/jitter toggle** to model a slow link locally.
- **Fuzzer** — throws malformed frames at a private server and asserts it
  survives every one.
- **Detection** — the defensive counterpart: timing, behavioural invariants.
- **Workers** — local Lua job hosts, each with its own sandbox/log.
- **Scripts** — write, save and run sandboxed Lua from the `scripts/` folder.
- **Notes** — saved locally.
- **About** — credits and local-only statement.

### Theme and branding
A single **pure-black (`#000000`) theme with white text** (`#ffffff`); cards sit
a hair above black (`#0d0d0d`) so they read. There is **no light theme and no
theme toggle** — the app is always dark. Navigation is a **horizontal top tab
bar** with the active tab filled and underlined; the strip scrolls sideways
(mouse wheel) if the window is too narrow, and the active tab is always scrolled
into view. Type is Plus Jakarta Sans (UI) and JetBrains Mono (code).

The window uses a **custom black title bar** instead of the OS frame:
drag it to move, double-click to maximise, and use the buttons for
**minimise**, **maximise**, **logout** (re-locks the app and returns to the
license screen) and **close**. A small grip in the bottom-right corner resizes
the window. The bar shows the **aokimarket** logo on a light tile. See
`AGENTS.md` §5 for how the theme is wired and `SKILLS.md` for the anti-slop
rules.

### Lua sandbox
The Simulation/Workers/Scripts pages embed a real **Lua 5.5** runtime (`lupa`)
with a safe, local-only API: `print`, `log`, `sleep`, `now`, `after`, `every`,
`stopTimer`, `file.read/write` (confined to `scripts/`), a `worker` table, and a
grid-simulation runner. Sandbox hardening:

- no `os`, `io`, `require`, `debug`, `package`, or `load*` (verified absent)
- **every** host callable is wrapped in a Lua closure, so `__globals__` /
  `__self__` are unreachable (0 leaks across all 19 host callables — see
  `docs/aokihub_rea.md` §7.4)
- runaway loops are interrupted by a Lua count hook

### Protocol pages (`mock_proto.py`)
The protocol pages teach how game clients are structured — and detected —
**without any client to any game**. The protocol is invented for this app: a
6-byte header (`u32 length` + `u16 opcode`), a length cap, opcode gating on
session state, a per-session token, and bounded payload readers.

The **Local Protocol** page pairs a loopback-only mock server with a
multi-client panel: add clients, connect and log them in, ping for latency,
send chat, and watch every frame in the console. `MockServer.stats` counts
connections, logins, messages and rejected frames live.

```powershell
python aokihub/fuzz.py        # standalone fuzz run
```

What it deliberately does **not** do: no connection to Growtopia or any
external host; no real wire format, encryption or endpoints; no game account or
credential handling. Framing, ordering, session state and error handling are
protocol-independent — learn them here, and you cannot get banned doing it.

### Items page (`items.dat`)
The **Items** page loads and browses an `items.dat` file (search by name/ID;
shows ID, name, rarity, grow time, type). Files are opened **read-only**.
`aokihub/items_dat.py` decodes the format directly; names are XOR-encrypted with
`PBG892FXX982ABC*` at `(id + i) % 15`. Verified byte-exact for format **v27** on
the bundled sample (truncated header is reported, not failed).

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
`hello → version check → auth request → auth result → enter world`. Mapped
error codes:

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
