# Aokihub

A clean, offline, black-themed planning utility — plus defensive tooling
produced from a **static, read-only** triage of the risky third-party
"Lucifer v2.89" tool.

> **This project contains NO malware and NO game automation.** The `aokihub`
> app does not control or automate any game, does not use the network, and does
> not handle credentials.

![aokihub — Items page](docs/screenshots/07-items.png)

---

## Contents

| Path | Description |
|---|---|
| `releases/aokihub.exe` | Standalone Windows build (no Python required) |
| `aokihub/app.py` | Source for the aokihub desktop app (Python + Tkinter) |
| `aokihub/items_dat.py` | Read-only decoder for Growtopia-style `items.dat` files |
| `aokihub/items.dat` | Sample `items.dat` (format v27) used by the Items page |
| `aokihub/mock_proto.py` | Loopback-only mock protocol (framing, dispatch, auth) |
| `aokihub/fuzz.py` | Malformed-frame fuzzer for the mock server |
| `aokihub/proto_docs.py` | Protocol primer text (documentation, no client) |
| `aokihub/sim.py` | Local grid simulation (arena, robots, A* pathfinding) |
| `aokihub/lua_engine.py` | Sandboxed Lua runtime (lupa) for the Simulation/Workers/Scripts pages |
| `aokihub/workers.py` | Local multi-worker job host |
| `aokihub/scripts/` | Sample Lua scripts |
| `aokihub/pack.json` | Sample catalog read by the app |
| `aokihub/run_aokihub.bat` | Run from source |
| `aokihub/build_exe.ps1` | Rebuild the `.exe` with PyInstaller |
| `detection/lucifer_v289.yar` | YARA detection / blocklisting rules |
| `detection/themida_growtopia_rewritten.yar` | Rewritten, configurable Themida/Growtopia rules |
| `examples/yara_scan.py` | Load rules and scan (needs `yara-python`) |
| `examples/detect.py` | Pure-Python detector (no YARA engine needed) |
| `tools/quarantine-lucifer.ps1` | Quarantine / purge / restore helper |
| `docs/lucifer_v2.89_triage_report.md` | Static triage report |
| `docs/screenshots/` | App screenshots used in this README |

---

## Screenshots

### Dashboard
![Dashboard](docs/screenshots/01-dashboard.png)

### Catalog
![Catalog](docs/screenshots/02-catalog.png)

### Planner
![Planner](docs/screenshots/03-planner.png)

### Simulation
![Simulation](docs/screenshots/04-simulation.png)

### Workers
![Workers](docs/screenshots/05-workers.png)

### Scripts
![Scripts](docs/screenshots/06-scripts.png)

### Items
![Items](docs/screenshots/07-items.png)

### Protocol primer
![Protocol primer](docs/screenshots/08-protocol.png)

### Local protocol (mock server)
![Local Protocol](docs/screenshots/09-local-protocol.png)

### Fuzzer
![Fuzzer](docs/screenshots/10-fuzzer.png)

### Detection
![Detection](docs/screenshots/11-detection.png)

---

## aokihub app

A benign, local planner:

- **Dashboard** — status cards
- **Catalog** — read-only browser for a local `pack.json`
- **Items** — searchable, read-only browser for an `items.dat` file
- **Protocol** — a primer on how game clients are layered (documentation only)
- **Local Protocol** — a mock server on `127.0.0.1` for practising framing, dispatch and session state
- **Planner** — Farm / Plant / Splice / Rotation tasks with local countdowns
- **Simulation** — a local grid arena; robots move, path-find, place/punch tiles
- **Workers** — local Lua job hosts, each with its own sandbox, status, progress and log
- **Scripts** — write, save and run sandboxed Lua from the `scripts/` folder
- **Timers** — countdown timer
- **Notes** — saved locally

The **Simulation/Workers/Scripts** pages embed a real **Lua 5.5** runtime
(`lupa`) with a safe, local-only API: `print`, `log`, `sleep`, `now`, `after`,
`every`, `stopTimer`, `file.read/write` (confined to `scripts/`), and a `worker`
table.

When a worker runs, it is bound to a **local grid simulation** (`sim.py`): a
24×14 arena with `getRobot(s)`, `getTile`, `isWalkable`, `listen/unlisten`
events, and a `robot` object with `move`, `moveTo`, `walkTo`/`findPath` (A*
pathfinding), `place`, `punch`, `say`, `getInventory`, `itemCount`, `addItem`.

There is **no networking, no game protocol and no credential handling** — it is a
local scripting playground, not a bot. The simulation is a self-contained toy
arena that scripts can drive.

### Protocol pages (`mock_proto.py`)

Four pages exist to teach how game clients are structured — and how they are
detected — **without any client to any game**:

- **Protocol** — a written primer: transport, framing, dispatch, sessions, and
  the automation layer bot authors add. Documentation only.
- **Local Protocol** — a working mock server and client on `127.0.0.1`.
- **Fuzzer** — throws ~18 malformed frames at a private server and asserts it
  survives every one: absurd length prefixes, unknown opcodes, truncated
  payloads, string lengths that overrun, and desynced streams.
- **Detection** — the defensive counterpart: timing regularity, impossible
  input, behavioural invariants, static structure, and an honest playbook
  (measure a false-positive rate or don't deploy).

The protocol is invented for this app. Its 6-byte header is `u32 length` +
`u16 opcode`, and it exercises the parts that matter in real protocols: a
length cap, opcode gating on session state, a per-session token, and bounded
payload readers.

```powershell
python -m pytest tests -q     # 24 tests: sandbox + protocol + fuzzer
python aokihub/fuzz.py        # standalone fuzz run
```

What it deliberately does **not** do:

- no connection to Growtopia or any external host (the server binds
  `127.0.0.1` and the tests assert that)
- no real wire format, encryption, or endpoints
- no game account, credential, or session handling

The point is that framing, ordering, session state and error handling are
protocol-independent. You can learn them here; you cannot get banned doing it.

```
aokihub → Start server → Connect → Ping (refused) → Login demo/demo → Say → Who
```

### Items page (`items.dat`)

The **Items** page loads and browses an `items.dat` file. It searches by name or
ID and shows each item's ID, name, rarity, grow time and description. Files are
opened **read-only**; nothing is executed, extracted or uploaded.

`aokihub/items_dat.py` decodes the format directly (little-endian):

| Part | Layout |
|---|---|
| Header | `i16 version`, `i32 item_count` |
| Strings | `u16 length` + bytes; item **names** are XOR-encrypted with `PBG892FXX982ABC*` at `(id + i) % 15` |
| Record | fixed fields, plus version-gated tails for v11–v27 |

Verified byte-exact for format **v27** (sequential IDs, correct names/textures)
on the bundled sample — **16,089 records**. The sample header declares 16,434,
so the file is truncated and the page reports that instead of failing; decoding
stops cleanly at the last complete record. You can point the page at any other
`items.dat` with **Browse**.

### Run the prebuilt app
Download `releases/aokihub.exe` and run it. No install needed.

### Run from source
```powershell
cd aokihub
python app.py
```

### Rebuild the .exe
```powershell
cd aokihub
powershell -ExecutionPolicy Bypass -File .\build_exe.ps1
```
Requires Python 3.10+ (Tkinter included) and PyInstaller.

A GitHub Actions workflow (`.github/workflows/build.yml`) also builds the
`.exe` from source on every push, uploads it as an artifact, and attaches it to
the release when you push a `v*` tag.

State/notes are written to `%LOCALAPPDATA%\aokihub\` when running the `.exe`.

### Dependencies
```powershell
pip install -r requirements.txt       # detection examples
pip install -r requirements-dev.txt   # + PyInstaller (build)
```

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

### Improved rules — `detection/themida_growtopia_rewritten.yar`
Four separately-addressable rules (YARA has no variables, so config = rule
selection):

| Rule | Needs plaintext strings | Confidence |
|---|---|---|
| `THEMIDA_GT_strict` | yes | high |
| `THEMIDA_GT_nostrings` | no (works on encrypted samples) | medium-high |
| `THEMIDA_GT_portable` | no (no modules required) | low-medium |
| `THEMIDA_GT_hash` | — | definitive |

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
excluded** from this repository. Do not run them. Hashes for blocklisting are
in the triage report.

## License
MIT — see `LICENSE`.
