# aokihub

> **Current build: Rust desktop application.** The shipped app lives in
> [`aokihub-rs/`](aokihub-rs/README.md). It is a single egui/eframe process with
> real Growtopia login, live ENet sessions and sandboxed Lua scripts.

![aokihub — Bots](docs/screenshots/app-main.png)

## What it is

**aokihub** manages Growtopia bots directly from Rust. Each bot logs in through
the real `server_data.php` endpoint with a GrowID + password or a provider
`ltoken`, opens its own ENet session, and exposes that live world to Lua
scripts.

It does **not** start `Growtopia.exe`, edit the hosts file, run a proxy, or use
mock servers and local simulation arenas.

## Pages

**Bots · Scripts · Items · Settings · About**

- **Bots** — add bots, save GrowID/password or a provider token, connect or
  disconnect, view the live world map, send chat/warp/punch/place/move commands,
  and watch side-by-side **Session** and **Growtopia server** log panes.
- **Scripts** — create, edit, save and run `.lua` files against the selected
  bot. Scripts can say, warp, punch, place and move through the bot's real ENet
  session.
- **Items** — searchable embedded `items.dat` browser (v27, 16,089 records).
- **Settings** — Growtopia-style Options / Account / Video tabs. Toggle the
  server log pane, log following and interface scale; see saved paths and bot
  counts.
- **About** — app version, scripting summary and license.

All window chrome is drawn in Rust: the app is borderless, drags from its custom
title bar, maximizes on double-click, resizes from the edges, and uses custom
minimize / maximize / close buttons. Buttons, tabs, toasts and log controls use
egui micro-interactions (hover fill, press offset, animated tab underline).

## Screenshots

| Bots | Scripts |
| --- | --- |
| ![Bots](docs/screenshots/app-main.png) | ![Scripts](docs/screenshots/app-scripts.png) |

| Items | Settings |
| --- | --- |
| ![Items](docs/screenshots/app-items.png) | ![Settings](docs/screenshots/app-settings.png) |

## Running

```powershell
cd aokihub-rs
cargo run
cargo test
cargo build --release
```

The release binary is `aokihub-rs\target\release\aokihub.exe`. GitHub Releases
publishes the same `aokihub.exe`.

State (`aokihub_state.json`), the `scripts/` folder and `aokihub.log` live in
the app folder — the folder containing `aokihub.exe`, or `aokihub-rs/` when
running from the repository.

## Lua example

```lua
local bot = getBot()
if not bot or not bot:isOnline() then
  print("bot is not online yet")
  return
end

bot:say("hello from Lua")
bot:warp("START")

every(1000, function()
  print(bot:getWorld(), bot:getX(), bot:getY())
end)
```

The sandbox exposes `print`, `log`, timers (`after`, `every`, `stopTimer`),
`bot:say/warp/punch/place/moveTo`, `getBot`, `getWorld`, `getTile`,
`isWalkable`, `getInfo` and `file.read/write/append` inside `scripts/`.
Passwords and provider tokens are redacted from session logs.

## Design and safety boundaries

- One Rust process and one desktop window.
- Real login and ENet sessions; no proxy, no hosts-file changes, no launched
  game process.
- Use accounts you own and follow the applicable game terms of service.

The original Python files remain in the repository as migration/reference
material; they are not the shipped desktop application.

See [`aokihub-rs/README.md`](aokihub-rs/README.md) for implementation details.
