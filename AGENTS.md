# AGENTS.md — aokihub (Rust, headless build)

> This is the current architecture contract for the shipped Rust app. It does
> not proxy traffic, launch `Growtopia.exe`, edit the hosts file, or use local
> mock servers / simulation arenas.

## 1. What this is

**aokihub** is a single Rust desktop application (egui/eframe) that runs
Growtopia bot logic inside its own process:

- **Bots** — one real login (`server_data.php`) + ENet session per account,
  implemented in `aokihub-rs/src/gt/`.
- **Lua scripts** — sandboxed Lua bound to a selected live bot; commands go
  through that bot's ENet session.
- **Items** — embedded `items.dat` browser.
- **Settings / About** — Growtopia-style local settings and build info.

```text
aokihub-rs/
  Cargo.toml                 # standalone crate, binary: aokihub
  items.dat                  # embedded item database
  assets/LICENSE.aokihub
  scripts/                   # sample Lua scripts
  src/
    main.rs                  # CLI + borderless window options
    ui.rs                    # pages, custom chrome, animations, logs
    bot.rs                   # BotManager + session threads
    gt/                      # login, ENet, world/map, protocol
    scripts.rs               # script lifecycle manager
    lua_host.rs              # rlua sandbox + command queue
    items.rs                 # items.dat decoder
    storage.rs               # log redaction
```

## 2. Architecture rules

- **One process.** Bots, UI, items and Lua all live in the app process.
- **No proxy, no PID game.** Never spawn `Growtopia.exe`, never touch the hosts
  file, never MITM. The headless client owns its own UDP/ENet sockets.
- **Real sessions only.** No mock servers, no simulated arena, no randomized
  fuzzing harness, no hidden fallback transport.
- **Protocol stays in `src/gt/`.** Wire encoding (`gt/protocol/`: variant
  lists, text messages, game packets) is not duplicated in UI code.
- **`BotManager` is the source of truth.** The UI and Lua call
  `BotManager::{connect,say,warp,punch,place_block,teleport,...}`; sessions
  push state back into `Bot` rows in `BotManager::refresh`.
- **Never log passwords or tokens.** `storage::redact_log_line` is applied to
  session and server log lines before they reach the UI/log.
- **Custom chrome is Rust/egui only.** Borderless window, title-bar drag,
  double-click maximize, edge/corner resize, hand-painted minimize/maximize/
  close buttons.

## 3. Pages

`Page::ALL` order is fixed:

**Bots · Scripts · Items · Settings · About**

- Bots: bot list + account editor + world map + command panel + Session and
  Growtopia server log panes.
- Scripts: file list, editor, run-on bot selector, log.
- Items: searchable `items.dat` list + detail card.
- Settings: Options / Account / Video tabs persisted in `aokihub_state.json`.
- About: version, scripting summary, license.

## 4. Commands

```powershell
cd aokihub-rs
cargo check
cargo test
cargo run
cargo build --release          # target\release\aokihub.exe
```

Requires stable Rust. GitHub Actions workflow `.github/workflows/build-rs.yml`
builds, tests, uploads the artifact and attaches it to `v*` tags.

## 5. Lua API

Sandboxed per script (`rlua`, Lua 5.4; `io/os/package/require/dofile/load/
loadstring/debug` removed), bound to one live bot:

| area | calls |
| --- | --- |
| logging | `print`, `log(level, msg)` |
| time | `now()`, `sleep(ms)`, `after(ms, fn)`, `every(ms, fn)`, `stopTimer(id)` |
| bot | `getBot([name])`, `bot:say`, `bot:warp`, `bot:punch`, `bot:place`, `bot:moveTo`, `bot:teleport`, `bot:getX`, `bot:getY`, `bot:getWorld`, `bot:isOnline`, `bot:getTile` |
| world | `getWorld`, `worldName`, `worldWidth`, `worldHeight`, `getTile`, `isWalkable`, `getInfo` |
| files | `file.read`, `file.write`, `file.append` inside `scripts/` only |

## 6. Persistence

- `aokihub_state.json` — nickname, settings, bots (label, login method,
  GrowID, password, ltoken, server, live status/map snapshot fields).
- `scripts/` — Lua scripts.
- `aokihub.log` — redacted session log.
- Location: the app folder — next to `aokihub.exe`, or `aokihub-rs/` when
  running from this repository.

## 7. Known gaps / next work

- Mint provider `ltoken` from `loginurl` / official provider flow instead of
  requiring a pasted token.
- Regenerate client fingerprint fields per install.
- Movement via real character-state packets beyond the current teleport/move
  state command.
- Avatar/inventory updates from `SendInventoryState`, dialog responses,
  optional tray icon and installer.
- Live login success path has not been proven with valid credentials in the
  current environment; server-side `login_rejected` is surfaced in the
  Session log.

## 8. Checklist before a PR

- [ ] `cargo check` is clean (warnings allowed only for unused protocol API)
- [ ] `cargo test` passes
- [ ] no proxy start, no `Growtopia.exe` spawn, no hosts edits, no mock server
- [ ] `aokihub_state.json` round-trips without losing fields
- [ ] no secrets written to logs
- [ ] page order unchanged: Bots · Scripts · Items · Settings · About
- [ ] README screenshots refreshed from the current app
