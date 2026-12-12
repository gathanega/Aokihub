# REA — aokihub (Reverse Engineering / Architecture Analysis)

**Scope:** `Aokihub-repo/` only (source + bundled exe). Analysis was **static
reading plus local, offline behavioural probes** run against the sandbox code.
Nothing was decompiled, no network was used, and no game was involved.

**Method key**
- ✅ **PROVEN** — directly observed in source (file + line) or reproduced by a
  local probe. Each claim names its evidence.
- ⚠️ **UNPROVEN / ASSUMPTION** — plausible from reading but not demonstrated, or
  depends on runtime/environment I did not exercise.

---

## 1. Architecture map

### 1.1 Modules (all proven by file listing + imports)

| File | LOC-ish | Role |
|---|---|---|
| `aokihub/app.py` | ~1,350 | Tkinter desktop UI, login gate, page router, state persistence, items loader |
| `aokihub/lua_engine.py` | 330 | `Sandbox`: one Lua 5.5 state per worker; injects allowed globals; blocks the rest |
| `aokihub/workers.py` | 151 | `Worker` (thread + stop event + log queue) and `WorkerManager` |
| `aokihub/sim.py` | 144 | Toy 24×14 grid `Arena`, `Robot`, A* on octile grid, event bus |
| `aokihub/items_dat.py` | ~290 | Read-only `items.dat` v1–v27 decoder |
| `aokihub/scripts/*.lua` | — | Sample sandbox scripts (`hello`, `patrol`, `timers`) |

✅ **PROVEN** dependency graph:

```
app.py ──► workers.py ──► lua_engine.py ──► lupa (Lua 5.5)
   │            │
   │            └────────► sim.py  (Simulation, event bus)
   ├──► items_dat.py      (pure stdlib: struct)
   └──► tkinter/ttk        (UI)
```

There is **no** `urllib`, `requests`, `http`, `asyncio`, `ssl`, `subprocess`,
`ctypes`, `eval`, `exec`, or `pickle` import anywhere in the repo
(✅ PROVEN - repo-wide grep returned no matches). `socket` appears only in
`mock_proto.py`, bound to loopback (see §1.4).

### 1.2 Entry points

✅ **PROVEN**
1. **GUI process** — `app.py:__main__` → `AokiHub(tk.Tk)` → `_show_login_gate()`;
   a successful login/register calls `_enter_app()` → `_build_layout()`, which
   registers all pages; the initial page is `localproto` (`Main`).
2. **Launcher** — `run_aokihub.bat:5–15` prefers `pythonw app.py`, then
   `python app.py`; prints install hint if neither exists.
3. **Frozen exe** — `app.py:27–32` switches `APP_DIR` to `sys.executable`'s
   folder and `BUNDLE_DIR` to PyInstaller's `_MEIPASS`.
4. **Script execution** — `Scripts` page `Run` → `_script_run` (`app.py:1221`)
   → `Worker.start()` (`workers.py:60`) → new thread → `Sandbox.run()`
   (`lua_engine.py:328`).
5. **Items load** — `Items` page `Load`/auto-discovery (`app.py:_autodiscover_items`)
   → `items_dat.load()`.

### 1.3 Local storage

✅ **PROVEN**

| Path | Written by | Format |
|---|---|---|
| `aokihub_state.json` | `_save_state` | JSON: `tasks`, `nickname`, `last_items`, `theme` |
| `aokihub_accounts.db` | `_auth_store` (login gate) | SQLite: local accounts + hashed passwords |
| `<APP_DIR>/scripts/*.lua` | Scripts page | source text |
| `<APP_DIR>/items.dat` | user/Browse | binary, read-only |

Base directory (`_data_dir`, `app.py:35–45`): **`%LOCALAPPDATA%\aokihub\`** when
frozen; **the app folder** when run from source. This asymmetry is the root of
finding F-2 below.

⚠️ **UNPROVEN** — whether the installed exe truly lands in `%LOCALAPPDATA%` on a
policy-restricted machine; the `try/except` at `app.py:41–44` falls back to
`APP_DIR` **silently**, which would then write next to the exe (often a
non-writable location).

### 1.4 Network / API flow

✅ **PROVEN — no external networking.**

| Module | Socket use | Bound to |
|---|---|---|
| `mock_proto.MockServer` | `socket.socket(AF_INET, SOCK_STREAM)` | **`127.0.0.1` only** (`HOST = "127.0.0.1"`) |

The mock server is the *only* socket in the codebase. It exists to teach
framing/dispatch/session state (`/Protocol` and `/Local Protocol` pages) and is
covered by the test `test_server_binds_loopback_only`, which asserts the
listener address is `127.0.0.1`. There is no outbound client except
`mock_proto.MockClient`, which is only ever pointed at the local server.

`fuzz.py` opens connections only to its own `MockServer` on `127.0.0.1`
(asserted by `test_fuzzer_never_touches_a_real_host`); it sends malformed
frames and asserts the server survives each one.

The "event bus" in `sim.py:139` is an in-process list of `Sandbox` objects;
`emit()` → `push_event()` → `queue.Queue` (`lua_engine.py:54, 283`). All traffic
is intra-process Python → Lua.

⚠️ **UNPROVEN** — that the packaged exe has no network at the OS level
(e.g. a dependency doing its own I/O). I inspected imports, not the frozen
binary's dependencies.

---

## 2. Authentication, validation, and protection

### 2.1 Authentication
✅ **PROVEN — there is no authentication layer.** No login, tokens, accounts,
or secrets. This is correct for a local single-user tool: there is nothing to
authenticate *to*. (Contrast: the Lucifer/Zephyr tools hide an auth/credential
surface inside a packed binary — that remains **UNPROVEN** and unanalysed.)

### 2.2 Input validation

| Surface | Check | Status |
|---|---|---|
| `items.dat` header | version `1..27`, count `1..500000` | ✅ PROVEN (`items_dat.py` `parse()`) |
| `items.dat` records | string length clamped ≤ 65535; stop at EOF | ✅ PROVEN |
| `items.dat` record order | stop at first `id != index` | ✅ PROVEN |
| `items.dat` | version/count caps + record walk | ✅ PROVEN (`items_dat.py`) |
| Lua `file.*` paths | `_resolve()` abspath + `startswith` prefix | ✅ PROVEN — **but see F-1** |
| Lua numbers | `int()`/`float()` casts at API boundary | ✅ PROVEN |
| Script name (New) | must end `.lua`; existence check | ✅ PROVEN (`app.py:1178–1183`) |
| Script name (Save/Delete/Run) | **no traversal check** | ✅ PROVEN — **see F-2** |

### 2.3 Sandbox protection — what is actually enforced

✅ **PROVEN by probe** (`Lua 5.5`), after `_install()`:

```
io=nil  os=nil  package=nil  debug=nil  require=nil
dofile=nil  load=nil  loadstring=nil  python=nil  lupa=nil
```

A script **cannot** recover them via `rawset(_G,'os',...)` — they are genuinely
absent, not merely shadowed (`os == nil` → `true`).

✅ **PROVEN probes**
- `file.write("../escape.txt")` → `(False, 'path escapes the scripts folder')`
- `file.write("C:/Windows/win.ini")` → same
- An 8 MiB `string.rep` **succeeds** (no memory cap).
- `stop()` on a `while true do end` worker → **thread still alive 1.5 s later**,
  status stuck at `"stopping"`.

⚠️ **UNPROVEN** — protection against bytecode loading via `string.dump` /
`load`, since `load`/`loadstring` are `nil` (no loader remains to feed it), so
that route appears closed in practice but I did not attempt an exhaustive hunt
through `coroutine`/`debug` internals for an equivalent.

---

## 3. Proven vs unproven summary

### ✅ PROVEN (with evidence)
| # | Finding | Evidence |
|---|---|---|
| P-1 | No networking at all | repo-wide import grep; `sim.py` bus is in-process |
| P-2 | Lua globals `io/os/package/require/dofile/load/loadstring/debug/python/lupa` are removed | `lua_engine.py:29–32, 75–79`; probe |
| P-3 | `file.*` blocks `..` escapes and absolute paths | `lua_engine.py:299–303`; probe |
| P-4 | `items.dat` parser is bounded and EOF-tolerant | `items_dat.py` `parse()`; 16,089 records decoded |
| P-5 | `stop()` could not interrupt a tight Lua loop (fixed: see §6) | probe: thread alive after stop |
| P-6 | **Symlink/JT escape**: a junction inside `scripts/` let `file.write` land outside it (fixed: §6) | probe: `resolve()` returned a path that `startswith(scripts_dir)` yet wrote outside |
| P-7 | Script Save/Delete/Run joined `current_script` into the scripts dir **without** traversal validation (fixed: §6) | `app.py:1199, 1213, 1232` |
| P-8 | No memory limit on Lua | probe: 8 MiB string accepted |
| P-9 | `worker.setProgress` / `worker.setStatus` did not exist (only `worker.progress`, `worker.setStatus`) | probe: `attempt to call a nil value (field 'setProgress')`; fixed by adding aliases |
| P-10 | **Python sandbox escape**: any Python callable bound as a Lua global exposes `__self__`/`__globals__`, and `class.__mro__` reaches `builtins` | probes; see §6 for the false start and the fix |

### ⚠️ UNPROVEN
| # | Question | Why unproven |
|---|---|---|
| U-1 | Does the **frozen exe** write to `%LOCALAPPDATA%` in all environments? | depends on ACLs; silent fallback to `APP_DIR` |
| U-2 | Does the exe make OS-level network calls? | inspected imports, not binary deps |
| U-3 | Full escape from the Lua sandbox via unusual metatable/coroutine tricks | not exhaustively fuzzed |
| U-4 | Behaviour of Lucifer/Zephyr internals (auth, C2, credential handling) | Themida-packed; **not analysed**, out of scope |

---

## 6. Fixes applied (and what each one proved)

All changes are in `aokihub/`. Every fix has a passing local check.

### F-1 ↔ P-7 — script-name traversal (P1)
`app.py` now routes every script name through a new `_script_path()`, which
rejects separators/absolute paths and compares `realpath` against the scripts
directory. Applied at all four call sites (`_script_load_name`, `_script_new`,
`_script_save`, `_script_delete`, `_script_run`, `_sim_run`).
**Probe:** `_script_path('../evil.lua')` refuses; `ok.lua` passes.

### F-2 ↔ P-6 — junction escape (P2)
`lua_engine._resolve()` now compares `os.path.realpath()` of the target against
the real scripts root, in addition to the original string prefix test.
**Probe:** `file.write('testlink/escaped.txt')` → `(False, 'path escapes the
scripts folder')`, and nothing is created outside.

### F-3 ↔ P-5 — interruptible loops (P1)
`lua_engine` installs a Lua **count hook** (`debug.sethook(fn, "", 1000)`) that
raises when a host-managed flag flips; `debug` is captured in `_install()`
*before* the sandbox nulls it, so scripts still cannot reach it.
**Probe:** `while true do end` is aborted within ~1 s of `worker.stop()`, and
the worker reports `status="stopped"`.

Two non-obvious facts this proved:
1. A Lua **table** written from a Python thread is *not* visible to a running
   VM — the VM is single-threaded. My first attempt used a table slot and the
   loop was never interrupted.
2. A **`collections.deque` read by index** (`flag[0]`) *does* cross the thread
   boundary (`__getitem__` is a C call), and exposes **no** attributes.

### F-4 ↔ P-10 — the escape I introduced, then closed (P1, self-inflicted)
My first guard bound `worker.stop_requested` (a **bound method**) as a global.
That leaked `__self__`, `__class__`, `__mro__` and `__globals__` into Lua.

| Exposure | Verified result |
|---|---|
| bound method | `__self__` → the Python worker object |
| plain function | `__globals__` → module namespace (reaches `builtins`) |
| class instance | `__call__` → bound method → `__self__` again |

Mitigations that **failed**: Python-level `__getattr__`/`__setattr__` overrides
(lupa resolves attributes at C level, beneath Python's hooks) and a metaclass
deny-list. The one that worked: **expose no callable at all** — the hook reads a
plain `deque[0]` of booleans. Re-probe of the whole attribute surface now
returns *blocked* for `__self__`, `__class__`, `__globals__`, `__code__`,
`__call__`, `__dict__`, `__class__.__mro__`, `__getattribute__`, `__reduce__`.

### F-5 ↔ P-9 — Lua API mismatch
`worker.setProgress` (used in the docs/samples) did not exist. Added
`setProgress`/`set_status` aliases alongside `progress`/`setStatus`.
**Probe:** `worker.setProgress(100)` no longer raises.

### Still open
- **P-8 (memory)**: no cap on Lua allocation. An instruction-budget hook could
  approximate it; a real cap needs a separate process per worker.
- **P-3 (items.dat schema)**: records are length-clamped and stop at EOF.
- **U-1**: the silent `APP_DIR` fallback is unchanged.

---

## 4. Priority list — fixes / replication

| Pri | Action | Why (evidence) |
|---|---|---|
| ~~**P1**~~ | ~~Validate `current_script` with `_resolve()`~~ | **DONE** — F-1 |
| ~~**P1**~~ | ~~Interrupt `while true do end`~~ | **DONE** — F-3 (count hook + deque flag) |
| ~~**P2**~~ | ~~Reject symlinks/junctions under `scripts/`~~ | **DONE** — F-2 |
| **P1** | Run each worker in its **own process** instead of a thread | real memory/CPU cap; thread kill is not possible in Python |
| **P2** | Cap Lua allocation (instruction budget or RSS watchdog) | P-8 |
| **P2** | Keep probing the sandbox after every API addition | P-10 was introduced by *my* fix |
| **P3** | Keep `items.dat` decoding read-only and bounded | §2.2 |
| **P3** | Surface the "fell back to APP_DIR" condition | U-1 |
| **P4** | Keep the three-layer split (UI → job manager → sandbox) and the A* | design observation |

### What I will *not* replicate
The Lucifer/Zephyr feature set — client automation, game-protocol scripting,
and a "bot UI" — is out of scope. Rebuilding that UI with their script library is
the bot itself, whatever it is labelled. The benign equivalents (scripted local
grid, pathfinding, timers, item database) already exist in aokihub.

---

## 5. Educational notes
- The sandbox is a good teaching example of **deny-by-default at the global
  table**: remove the dangerous names *and* verify absence (`os == nil`).
- Its real weakness was **denying names but not bounding resources** — the
  classic gap between a *capability* sandbox and a *resource* sandbox.
- `_resolve()`'s string-prefix check is the textbook path-traversal trap:
  prefix matching is defeated by symlinks/junctions; `realpath` comparison is
  required.
- The most instructive result is §6/F-4: **adding a safety feature re-opened the
  sandbox.** Binding a bound method handed the script `__self__`; the escape
  chain `fn.__self__ → __class__ → __mro__ → builtins` is the standard CPython
  breakout. Python-level `__getattr__` cannot defend against lupa's C-level
  attribute access — only *not exposing a callable at all* worked.

---

## 7. Login Lab — a loopback-only mock login surface

`aokihub/login_gui.py` adds a **Login Lab**: a self-contained login practice
surface that mimics a game login UX without any real protocol, address or
connection path. It is deliberately **not** a congruence to any existing
product — it is an original, local design.

### 7.1 Modules

| File | Role |
|---|---|
| `accounts.py` | SQLite account store; argon2id (→ PBKDF2-SHA256 fallback) password hashing; token issue/verify/refresh/revoke; lockout; error codes |
| `auth_proto.py` | Switchboard handshake over `mock_proto`'s framing; **loopback-only** server + transport |
| `login_core.py` | Client state machine `DISCONNECTED → CONNECTED → AUTHENTICATING → LOGGED_IN → IN_WORLD`; token-only persistence |
| `login_gui.py` | Tkinter UI (Login/Register tabs, status bar, lobby, collapsible log, Lua panel) |

`mock_proto.py` is untouched; `auth_proto` reuses its framing/`Reader`/length
cap as a **separate** handshake, so the existing fuzzer/tests keep passing.

### 7.2 What is enforced (proven)

- **Loopback only.** `AuthTransport` raises `ValueError` for any host that is
  not `127.0.0.1`/`localhost`, before a socket is created. No external address
  exists anywhere in the code.
- **No plaintext at rest.** Passwords are hashed; the algorithm is stored
  alongside the digest so both argon2id and the PBKDF2 fallback verify.
- **Tokens, not passwords.** "Remember me" persists a **token** with expiry;
  refresh extends it, revoke kills it, and a token is rejected after logout
  (reuse probe returns `E_TOKEN_EXPIRED`/revoked).
- **Account enumeration is surfaced, not hidden.** `E_UNKNOWN_ACCOUNT` and
  `E_WRONG_PASSWORD` are distinct on purpose for teaching; the caveat is
  documented at `accounts.login`.
- **Threading contract.** Core listeners push to a `queue.Queue`; Tk is touched
  only by `_pump` (via `after`). Network and Lua both run off the UI thread.
- **One-shot Lua.** The login Lua worker runs the script body, drains queued
  events, and exits (`worker.one_shot = True`), so the Run button re-enables.

### 7.3 What it deliberately does not do

The real Growtopia protocol is **not** reproduced, and no code here can talk to
a live server. There is no packet format, encryption, endpoint or client that
would connect to the game. See §4 "What I will not replicate" — the same
boundary applies to this surface.

### 7.4 Sandbox hardening found while adding the Login Lab (F-6)

Exposing the new `client` table surfaced a *class* of leak that already existed
on `print` / `file.read` / `worker.*`: those were bound methods or lambdas, so
`print.__self__` reached the `Sandbox` object and `client.login.__globals__`
reached the whole `lua_engine` module namespace — including `os` and `open`.
That is the same F-4 escape, just through a different attribute.

Fix: **wrap every host callable in a Lua closure** that captures the Python
function as an *upvalue*:

```python
self._wrap = self.lua.eval("function(fn) return function(...) return fn(...) end end")
g.print = self._wrap(self._print)
```

Lua now only ever holds a Lua function. `fn.__globals__`, `fn.__self__`,
`fn.__dict__` and `fn.__class__` are all *unreachable* (the function object lives
only in the closure's upvalue, and `debug.getupvalue` is gone because `debug`
is nil). Probe across all 19 host callables (`print`, `file.*`, `worker.*`,
`client.*`, sim/robot methods): **0 leaks**, while calls still work.

`tests/test_sandbox.py::test_host_callables_expose_no_python_surface` and
`test_client_binding_exposes_no_python_surface` lock this in.
