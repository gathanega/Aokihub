# aokihub-rs — Rust desktop build

**aokihub** is one Rust desktop application (egui/eframe) that runs Growtopia
bot logic inside its own process. No proxy, no hosts-file edits, no launched
`Growtopia.exe`, no mock servers.

```text
aokihub-rs/
  Cargo.toml            standalone crate, binary name: aokihub
  items.dat             embedded items database (v27, 16,089 records)
  scripts/              sample Lua scripts
  assets/LICENSE.aokihub
  src/
    main.rs             CLI flags and borderless window setup
    ui.rs               egui pages, custom title bar, resize, animations, logs
    bot.rs              BotManager + live session threads
    gt/                 server_data.php login + ENet + Growtopia protocol
    scripts.rs          Lua script lifecycle bound to bots
    lua_host.rs         sandboxed rlua runtime + per-script command queue
    items.rs            embedded items.dat decoder
    storage.rs          log redaction helper
```

## Build

```powershell
cd aokihub-rs
cargo check
cargo test
cargo run
cargo build --release
```

The release binary is `target\release\aokihub.exe`.

## First run

1. Start the app. Data lives in the app folder (`aokihub_state.json`,
   `scripts/`, `aokihub.log`).
2. Add a bot label, then save either **GrowID + password** or a **provider
   ltoken** and pick `growtopia1` / `growtopia2`.
3. Press **Connect**. The session posts to the real `server_data.php`
   endpoint, waits for the ENet server hello, sends the login packet and opens
   the game session.
4. Warp to a world, use the command panel or open **Scripts** and press **Run**.

## Pages

- **Bots** — bot list, account editor, live world map with click-to-move,
  command panel (say, warp, tile move/punch, place item) and two log panes:
  *Session* and *Growtopia server*. The server pane can be hidden in Settings.
- **Scripts** — script file list, editor, run-on bot selector, save/reload/
  delete/run/stop and a live script log.
- **Items** — searchable `items.dat` browser with item detail card.
- **Settings** — Growtopia-style Options / Account / Video tabs. Server-log
  visibility, log follow, display name, interface scale and saved paths are
  persisted in `aokihub_state.json`.
- **About** — version, scripting summary and license.

## Window and micro-interactions

Everything is native Rust/egui — no web view, HTML shell or injected CSS.

- Borderless window with a custom-painted title bar.
- Drag the title bar to move; double-click it to maximize/restore.
- Hand-painted minimize, maximize/restore and close buttons with hover fill
  and cursor feedback.
- Drag any window edge or corner to resize (clamped to the monitor, minimum
  size 900 × 560).
- Animated hover fills on buttons and tabs, sliding active-tab underline,
  press offset, fading toast feedback and auto-following log panes.
- Skeleton world grid in the empty state and readable placeholder text on
  every input and empty log/list.

## Lua API

Scripts bind to the selected bot's live session:

```lua
local bot = getBot()
if not bot or not bot:isOnline() then
  print("bot is not online yet")
  return
end

bot:say("hello from Lua")
bot:warp("START")
bot:punch(10, 12)
bot:place(10, 13, 242)
bot:moveTo(11, 13)

every(1000, function()
  print(bot:getWorld(), bot:getX(), bot:getY())
end)
```

Also available: `print`, `log`, `sleep`, `now`, `after`, `every`, `stopTimer`,
`bot:getWorld/getX/getY/isOnline/getTile`, `getWorld`, `worldWidth`,
`worldHeight`, `getTile`, `isWalkable`, `getInfo`, `file.read/write/append`
inside `scripts/`. `io`, `os`, `package`, `require`, `dofile`, `load`,
`loadstring` and `debug` are removed from the sandbox.

## Login flow

1. `POST https://www.growtopia1.com/growtopia/server_data.php` (fallback
   `growtopia2.com`) with `version`, `platform`, `protocol`, `deviceVersion`,
   `country`, `f`, plus credentials or `ltoken`.
2. Parse `server|host`, `port|port` and `meta|...`; connect with ENet.
3. Wait for `ServerHello` (or 350 ms fallback), then send the login text packet.
4. `OnSuperMainStartAcceptLogonHrdxs47254722215a` / `OnRequestWorldSelectMenu`
   marks the session authenticated.
5. `OnSendToServer` hops to the world server with the handoff triplet;
   `SendMapData` fills the live map; `OnSpawn` marks the bot in-world.
6. Commands map to real packets: say → `action|input`, warp →
   `action|join_request`, punch/place → `TileChangeRequest`.

## Known gaps

- `loginurl` from `server_data.php` is parsed but not used to mint provider
  tokens in-app; provider mode expects a token pasted by the user.
- Client fingerprint fields are static retail-style constants rather than
  regenerated per install.
- No proxy/SOCKS5 support and no login pacing gate.

## Warning

Automating accounts can violate Growtopia's terms of use. Use it with your own
accounts and at your own risk.
