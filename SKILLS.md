# SKILLS.md — aokihub

> Implementation conventions for AI coding agents. Companion to `AGENTS.md`.
> Format follows the [planmd.id](https://github.com/gathanega/planmd.id) skill
> pack: what to reuse, how to test, and what NOT to do.

## Reuse before you add
- **Palette/types**: import from the module globals (`BG`, `PANEL`, `ACCENT`,
  `ui()`, `mono()`). Do not invent new colors or fonts.
- **Cards/buttons**: use the existing `card(parent)` helper and `AokiHub._btn`.
- **Threading**: reuse `_q` / `_lua_q` + `_pump` in the GUI. Never call Tk from a
  worker thread.
- **Lua host API**: add methods to a `*_table()` builder and wrap them with
  `Sandbox._wrap`. Share logic through `LoginCore` — do not fork the state
  machine.
- **Protocol**: reuse `mock_proto` framing/`Reader`/length cap. `auth_proto`
  is a separate handshake that consumes it — keep them decoupled.

## Coding conventions
- Python 3.10+, stdlib-only for the app (plus `lupa`, `argon2-cffi`).
- Keep functions small; comment **why**, not what.
- Tk callbacks: guard `hasattr(self, "widget")` before touching optional widgets.
- Colors: never hardcode a hex equal to a palette value (breaks theme remap).
  Fixed chrome (sidebar text) lives in `SIDEBAR_*` constants.
- Errors: return `(ok: bool, message: str)` from core/commands; surface mapped
  codes in the UI status bar.

## Testing rules
- `pytest`, headless where possible; `login_gui` imports fine without a display.
- Add a regression test for every sandbox or auth change.
- Auth tests: `tests/test_auth.py` (valid login, wrong password, lockout, token
  expiry, reuse after logout, concurrent sessions, GUI→core mapping).
- Sandbox tests must assert **absence** of `__globals__`, `__self__`, `__class__`
  on every host callable.
- Run the whole suite after any change: `python -m pytest tests -q` → 49 passed.

## Anti-slop (do not do)
- Do not "fix" a theme bug by hardcoding colors per widget — fix the role map.
- Do not expose a bound method or bare Python function to Lua.
- Do not add a networking client, a real protocol encoder, or an endpoint
  constant. Ever.
- Do not store passwords; store hashed digests + tokens.
- Do not block the UI thread with `time.sleep`, `socket`, or Lua.
- Do not leave a Lua worker parked after a one-shot script — set `one_shot`.
- Do not re-add the Timers page (removed on request).
- Do not bypass or auto-dismiss the startup license gate; keep the disclaimer +
  MIT text visible before the Dashboard.
- Do not commit build artifacts (`dist/`, `build/`, `*.spec`,
  `aokihub_state.json`, `scripts/out/`).

## When in doubt
- Prefer copying planmd.id's token values and aokimarket's logo over inventing.
- Prefer a small, documented error code over a silent failure.
- Prefer "loopback-only" over "configurable host".
