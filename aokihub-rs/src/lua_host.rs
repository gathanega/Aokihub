//! Lua scripting host bound to a live headless bot.
//!
//! Scripts run on their own thread with a sandboxed `rlua` state. The world
//! table is a read-only snapshot of the bot's real `SendMapData` map plus its
//! live tile position; every action (`say`, `warp`, `punch`, `place`, `move`)
//! is queued as a [`ScriptCommand`] and forwarded to the bot's ENet session by
//! the UI. There is no fake arena.

use std::cell::{Cell, RefCell};
use std::rc::Rc;
use std::path::{Component, Path, PathBuf};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc::{self, Receiver, Sender};
use std::sync::{Arc, Mutex};
use std::thread::{self};
use std::time::{Duration, Instant};

use rlua::{Function, Lua, RegistryKey, Value};

/// Read-only view of the bot's current world, refreshed by the UI each frame.
#[derive(Clone, Debug, Default)]
pub struct WorldView {
    pub name: String,
    pub width: i32,
    pub height: i32,
    pub tiles: Vec<(u16, u16)>,
    pub x: i32,
    pub y: i32,
    pub online: bool,
}

impl WorldView {
    fn tile(&self, x: i32, y: i32) -> Option<(u16, u16)> {
        if x < 0 || y < 0 || x >= self.width || y >= self.height {
            return None;
        }
        self.tiles.get((y * self.width + x) as usize).copied()
    }
}

#[derive(Debug)]
pub enum ScriptCommand {
    Say(String),
    Warp(String),
    Punch(i32, i32),
    Place(i32, i32, u32),
    Move(i32, i32),
}

pub struct ScriptHandle {
    pub stop: Arc<AtomicBool>,
    pub finished: Arc<AtomicBool>,
    pub logs: Arc<Mutex<Vec<String>>>,
    pub world: Arc<Mutex<WorldView>>,
    pub cmds: Receiver<ScriptCommand>,
}

impl ScriptHandle {
    pub fn running(&self) -> bool {
        !self.finished.load(Ordering::Relaxed)
    }

    pub fn stop(&mut self) {
        self.stop.store(true, Ordering::Relaxed);
    }
}

impl Drop for ScriptHandle {
    fn drop(&mut self) {
        self.stop.store(true, Ordering::Relaxed);
    }
}

struct Ctx {
    bot: String,
    world: Arc<Mutex<WorldView>>,
    cmds: Sender<ScriptCommand>,
    logs: Arc<Mutex<Vec<String>>>,
    stop: Arc<AtomicBool>,
    scripts_dir: PathBuf,
    items: Vec<(i32, String)>,
}

struct Timer {
    id: u64,
    next: f64,
    interval: Option<f64>,
    key: RegistryKey,
}

fn push_log(logs: &Arc<Mutex<Vec<String>>>, level: &str, msg: &str) {
    let line = format!(
        "{} {:<5} {}",
        chrono::Local::now().format("%H:%M:%S"),
        level.to_uppercase(),
        msg
    );
    if let Ok(mut v) = logs.lock() {
        v.push(line);
        if v.len() > 2000 {
            let excess = v.len() - 2000;
            v.drain(0..excess);
        }
    }
}

fn now_ms(start: Instant) -> f64 {
    start.elapsed().as_millis() as f64
}

fn sleep_cancellable(stop: &AtomicBool, ms: i64) {
    let mut left = ms.max(0);
    while left > 0 && !stop.load(Ordering::Relaxed) {
        let step = left.min(50);
        thread::sleep(Duration::from_millis(step as u64));
        left -= step;
    }
}

fn resolve_path(root: &Path, path: &str) -> Option<PathBuf> {
    let requested = Path::new(path);
    let full = if requested.is_absolute() {
        requested.to_path_buf()
    } else {
        root.join(requested)
    };
    let mut out = PathBuf::new();
    for comp in full.components() {
        match comp {
            Component::ParentDir => {
                out.pop();
            }
            Component::CurDir => {}
            other => out.push(other.as_os_str()),
        }
    }
    if out.starts_with(root) {
        Some(out)
    } else {
        None
    }
}

fn lua_escape(s: &str) -> String {
    let mut out = String::with_capacity(s.len() + 8);
    for c in s.chars() {
        match c {
            '\\' => out.push_str("\\\\"),
            '"' => out.push_str("\\\""),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            _ => out.push(c),
        }
    }
    out
}

/// Spawn one sandboxed script thread for a bot.
pub fn spawn(
    bot_name: String,
    script_name: String,
    code: String,
    scripts_dir: PathBuf,
    items: Vec<(i32, String)>,
    world: Arc<Mutex<WorldView>>,
) -> ScriptHandle {
    let (tx, rx) = mpsc::channel();
    let stop = Arc::new(AtomicBool::new(false));
    let finished = Arc::new(AtomicBool::new(false));
    let logs = Arc::new(Mutex::new(Vec::new()));

    let ctx = Ctx {
        bot: bot_name.clone(),
        world: world.clone(),
        cmds: tx,
        logs: logs.clone(),
        stop: stop.clone(),
        scripts_dir,
        items,
    };
    let done = finished.clone();
    let _ = thread::Builder::new()
        .name(format!("lua-{bot_name}"))
        .spawn(move || {
            run(ctx, script_name, code);
            done.store(true, Ordering::Relaxed);
        });

    ScriptHandle {
        stop,
        finished,
        logs,
        world,
        cmds: rx,
    }
}

fn run(ctx: Ctx, script_name: String, code: String) {
    let lua = Lua::new();
    let timers = Rc::new(RefCell::new(Vec::new()));
    let next_timer = Rc::new(Cell::new(1u64));
    let cancelled = Rc::new(RefCell::new(std::collections::HashSet::new()));
    let start = Instant::now();

    if let Err(e) = install(&lua, &ctx, &timers, &next_timer, &cancelled, start) {
        push_log(&ctx.logs, "error", &format!("lua setup failed: {e}"));
        return;
    }

    push_log(&ctx.logs, "info", &format!("running {script_name}"));
    let result = lua.load(&code).set_name(&script_name).exec();
    if let Err(e) = result {
        push_log(&ctx.logs, "error", &format!("lua error: {e}"));
    }

    // Keep `after`/`every` callbacks alive after the script body returns.
    while !ctx.stop.load(Ordering::Relaxed) && !timers.borrow().is_empty() {
        run_due(&lua, &ctx, &timers, &cancelled, start);
        thread::sleep(Duration::from_millis(25));
    }

    let leftovers: Vec<Timer> = timers.borrow_mut().drain(..).collect();
    for timer in leftovers {
        let _ = lua.remove_registry_value(timer.key);
    }
    push_log(&ctx.logs, "info", &format!("{script_name} stopped"));
}

fn run_due(
    lua: &Lua,
    ctx: &Ctx,
    timers: &Rc<RefCell<Vec<Timer>>>,
    cancelled: &Rc<RefCell<std::collections::HashSet<u64>>>,
    start: Instant,
) {
    loop {
        let now = now_ms(start);
        let index = {
            let list = timers.borrow();
            list.iter().position(|t| t.next <= now)
        };
        let Some(index) = index else {
            return;
        };
        let mut timer = timers.borrow_mut().remove(index);
        let called = lua
            .registry_value::<Function>(&timer.key)
            .and_then(|f| f.call::<_, ()>(()));
        if let Err(e) = called {
            push_log(&ctx.logs, "error", &format!("timer failed: {e}"));
            timer.interval = None;
        }
        match timer.interval {
            Some(interval) => {
                if cancelled.borrow_mut().remove(&timer.id) {
                    let _ = lua.remove_registry_value(timer.key);
                } else {
                    timer.next = now_ms(start) + interval;
                    timers.borrow_mut().push(timer);
                }
            }
            None => {
                cancelled.borrow_mut().remove(&timer.id);
                let _ = lua.remove_registry_value(timer.key);
            }
        }
    }
}

fn install(
    lua: &Lua,
    ctx: &Ctx,
    timers: &Rc<RefCell<Vec<Timer>>>,
    next_timer: &Rc<Cell<u64>>,
    cancelled: &Rc<RefCell<std::collections::HashSet<u64>>>,
    start: Instant,
) -> rlua::Result<()> {
    let g = lua.globals();

    let logs = ctx.logs.clone();
    g.set(
        "_aokihub_log",
        lua.create_function(move |_, (level, msg): (String, String)| {
            push_log(&logs, &level, &msg);
            Ok(())
        })?,
    )?;

    let stop = ctx.stop.clone();
    g.set(
        "_aokihub_sleep",
        lua.create_function(move |_, ms: i64| {
            sleep_cancellable(&stop, ms);
            Ok(())
        })?,
    )?;

    g.set(
        "_aokihub_now",
        lua.create_function(move |_, ()| Ok(now_ms(start)))?,
    )?;

    // after/every keep a registry reference so callbacks survive the body.
    let timers_after = timers.clone();
    let next_after = next_timer.clone();
    g.set(
        "_aokihub_after",
        lua.create_function(move |lua, (ms, f): (f64, Function)| {
            let key = lua.create_registry_value(f)?;
            let id = next_after.get();
            next_after.set(id + 1);
            timers_after.borrow_mut().push(Timer {
                id,
                next: now_ms(start) + ms.max(0.0),
                interval: None,
                key,
            });
            Ok(id)
        })?,
    )?;

    let timers_every = timers.clone();
    let next_every = next_timer.clone();
    g.set(
        "_aokihub_every",
        lua.create_function(move |lua, (ms, f): (f64, Function)| {
            let key = lua.create_registry_value(f)?;
            let id = next_every.get();
            next_every.set(id + 1);
            timers_every.borrow_mut().push(Timer {
                id,
                next: now_ms(start) + ms.max(1.0),
                interval: Some(ms.max(1.0)),
                key,
            });
            Ok(id)
        })?,
    )?;

    let timers_stop = timers.clone();
    let cancelled_stop = cancelled.clone();
    g.set(
        "_aokihub_stop_timer",
        lua.create_function(move |lua, id: u64| {
            let mut list = timers_stop.borrow_mut();
            if let Some(index) = list.iter().position(|t| t.id == id) {
                let timer = list.remove(index);
                let _ = lua.remove_registry_value(timer.key);
            } else {
                // The timer may be running its callback right now; run_due
                // checks this set before re-arming it.
                cancelled_stop.borrow_mut().insert(id);
            }
            Ok(true)
        })?,
    )?;

    let cmds = ctx.cmds.clone();
    g.set(
        "_aokihub_say",
        lua.create_function(move |_, text: String| {
            let _ = cmds.send(ScriptCommand::Say(text));
            Ok(true)
        })?,
    )?;

    let cmds = ctx.cmds.clone();
    g.set(
        "_aokihub_warp",
        lua.create_function(move |_, world: String| {
            let _ = cmds.send(ScriptCommand::Warp(world));
            Ok(true)
        })?,
    )?;

    let cmds = ctx.cmds.clone();
    g.set(
        "_aokihub_punch",
        lua.create_function(move |_, (x, y): (i32, i32)| {
            let _ = cmds.send(ScriptCommand::Punch(x, y));
            Ok(true)
        })?,
    )?;

    let cmds = ctx.cmds.clone();
    g.set(
        "_aokihub_place",
        lua.create_function(move |_, (x, y, item): (i32, i32, u32)| {
            let _ = cmds.send(ScriptCommand::Place(x, y, item));
            Ok(true)
        })?,
    )?;

    let cmds = ctx.cmds.clone();
    g.set(
        "_aokihub_move",
        lua.create_function(move |_, (x, y): (i32, i32)| {
            let _ = cmds.send(ScriptCommand::Move(x, y));
            Ok(true)
        })?,
    )?;

    let world = ctx.world.clone();
    g.set(
        "_aokihub_x",
        lua.create_function(move |_, ()| {
            Ok(world.lock().map(|w| w.x).unwrap_or(0))
        })?,
    )?;

    let world = ctx.world.clone();
    g.set(
        "_aokihub_y",
        lua.create_function(move |_, ()| {
            Ok(world.lock().map(|w| w.y).unwrap_or(0))
        })?,
    )?;

    let world = ctx.world.clone();
    g.set(
        "_aokihub_world",
        lua.create_function(move |_, ()| {
            Ok(world
                .lock()
                .map(|w| w.name.clone())
                .unwrap_or_default())
        })?,
    )?;

    let world = ctx.world.clone();
    g.set(
        "_aokihub_online",
        lua.create_function(move |_, ()| {
            Ok(world.lock().map(|w| w.online).unwrap_or(false))
        })?,
    )?;

    let world = ctx.world.clone();
    g.set(
        "_aokihub_width",
        lua.create_function(move |_, ()| {
            Ok(world.lock().map(|w| w.width).unwrap_or(0))
        })?,
    )?;

    let world = ctx.world.clone();
    g.set(
        "_aokihub_height",
        lua.create_function(move |_, ()| {
            Ok(world.lock().map(|w| w.height).unwrap_or(0))
        })?,
    )?;

    let world = ctx.world.clone();
    g.set(
        "_aokihub_tile",
        lua.create_function(move |_, (x, y): (i32, i32)| {
            let tile = world.lock().ok().and_then(|w| w.tile(x, y));
            Ok(match tile {
                Some((fg, bg)) => (fg as i64, bg as i64),
                None => (-1i64, -1i64),
            })
        })?,
    )?;

    let world = ctx.world.clone();
    g.set(
        "_aokihub_walkable",
        lua.create_function(move |_, (x, y): (i32, i32)| {
            let tile = world.lock().ok().and_then(|w| w.tile(x, y));
            Ok(matches!(tile, Some((0, _))))
        })?,
    )?;

    let items = ctx.items.clone();
    g.set(
        "_aokihub_info",
        lua.create_function(move |lua, key: Value| {
            let found = match key {
                Value::Integer(id) => items
                    .iter()
                    .find(|(item_id, _)| *item_id as i64 == id)
                    .cloned(),
                Value::Number(n) => items
                    .iter()
                    .find(|(item_id, _)| *item_id as i64 == n as i64)
                    .cloned(),
                Value::String(s) => {
                    let name = s.to_str()?.to_string();
                    let needle = name.to_lowercase();
                    items
                        .iter()
                        .find(|(_, item)| item.to_lowercase() == needle)
                        .cloned()
                }
                _ => None,
            };
            match found {
                Some((id, name)) => {
                    let t = lua.create_table()?;
                    t.set("id", id)?;
                    t.set("name", name)?;
                    Ok(Some(t))
                }
                None => Ok(None),
            }
        })?,
    )?;

    let root = ctx.scripts_dir.clone();
    g.set(
        "_aokihub_file_read",
        lua.create_function(move |_, path: String| {
            let Some(full) = resolve_path(&root, &path) else {
                return Ok((String::new(), "path is outside the scripts folder".to_string()));
            };
            match std::fs::read_to_string(full) {
                Ok(text) => Ok((text, String::new())),
                Err(e) => Ok((String::new(), e.to_string())),
            }
        })?,
    )?;

    let root = ctx.scripts_dir.clone();
    g.set(
        "_aokihub_file_write",
        lua.create_function(move |_, (path, text): (String, String)| {
            let Some(full) = resolve_path(&root, &path) else {
                return Ok((false, "path is outside the scripts folder".to_string()));
            };
            if let Some(parent) = full.parent() {
                let _ = std::fs::create_dir_all(parent);
            }
            match std::fs::write(full, text) {
                Ok(()) => Ok((true, String::new())),
                Err(e) => Ok((false, e.to_string())),
            }
        })?,
    )?;

    let root = ctx.scripts_dir.clone();
    g.set(
        "_aokihub_file_append",
        lua.create_function(move |_, (path, text): (String, String)| {
            use std::io::Write;
            let Some(full) = resolve_path(&root, &path) else {
                return Ok((false, "path is outside the scripts folder".to_string()));
            };
            if let Some(parent) = full.parent() {
                let _ = std::fs::create_dir_all(parent);
            }
            let result = std::fs::OpenOptions::new()
                .create(true)
                .append(true)
                .open(full)
                .and_then(|mut f| f.write_all(text.as_bytes()));
            match result {
                Ok(()) => Ok((true, String::new())),
                Err(e) => Ok((false, e.to_string())),
            }
        })?,
    )?;

    let mut bootstrap = String::from(BOOTSTRAP);
    bootstrap = bootstrap.replace("__BOT__", &lua_escape(&ctx.bot));
    lua.load(&bootstrap).set_name("aokihub-api").exec()?;
    Ok(())
}

const BOOTSTRAP: &str = r#"-- aokihub scripting API, bound to the selected live bot
for _, n in ipairs({"io","os","package","require","dofile","load","loadstring","debug"}) do
  rawset(_G, n, nil)
end

print = function(...)
  local n = select('#', ...)
  local parts = {}
  for i = 1, n do parts[i] = tostring(select(i, ...)) end
  _aokihub_log("info", table.concat(parts, "\t"))
end
log = function(level, msg) _aokihub_log(level, msg) end
sleep = function(ms) _aokihub_sleep(ms) end
now = function() return _aokihub_now() end
after = function(ms, fn) return _aokihub_after(ms, fn) end
every = function(ms, fn) return _aokihub_every(ms, fn) end
stopTimer = function(id) return _aokihub_stop_timer(id) end

file = {
  read = function(p) local c, e = _aokihub_file_read(p) return c, e end,
  write = function(p, c) local ok, e = _aokihub_file_write(p, c) return ok, e end,
  append = function(p, c) local ok, e = _aokihub_file_append(p, c) return ok, e end,
}

local Bot = {}
Bot.__index = Bot
function Bot:say(text) return _aokihub_say(tostring(text)) end
function Bot:warp(world) return _aokihub_warp(tostring(world)) end
function Bot:punch(x, y) return _aokihub_punch(x, y) end
function Bot:place(x, y, item) return _aokihub_place(x, y, item) end
function Bot:moveTo(x, y) return _aokihub_move(x, y) end
function Bot:teleport(x, y) return _aokihub_move(x, y) end
function Bot:getX() return _aokihub_x() end
function Bot:getY() return _aokihub_y() end
function Bot:getWorld() return _aokihub_world() end
function Bot:isOnline() return _aokihub_online() end
function Bot:getTile(x, y) return _aokihub_tile(x, y) end

bot = setmetatable({ name = "__BOT__" }, Bot)
getBot = function(name)
  if name == nil or name == bot.name then return bot end
  return nil
end

getWorld = function()
  return { name = _aokihub_world(), width = _aokihub_width(), height = _aokihub_height() }
end
worldName = function() return _aokihub_world() end
worldWidth = function() return _aokihub_width() end
worldHeight = function() return _aokihub_height() end
getTile = function(x, y) return _aokihub_tile(x, y) end
isWalkable = function(x, y) return _aokihub_walkable(x, y) end
getInfo = function(key) return _aokihub_info(key) end
"#;

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn world_tile_lookup_is_bounds_checked() {
        let world = WorldView {
            width: 2,
            height: 2,
            tiles: vec![(1, 0), (0, 2), (0, 0), (3, 0)],
            ..Default::default()
        };
        assert_eq!(world.tile(0, 0), Some((1, 0)));
        assert_eq!(world.tile(1, 1), Some((3, 0)));
        assert_eq!(world.tile(2, 0), None);
        assert_eq!(world.tile(-1, 0), None);
    }

    #[test]
    fn script_reads_world_and_queues_commands() {
        let world = Arc::new(Mutex::new(WorldView {
            name: "FARM".into(),
            width: 2,
            height: 1,
            tiles: vec![(1, 0), (0, 2)],
            x: 1,
            y: 0,
            online: true,
        }));
        let dir = std::env::temp_dir().join("aokihub_lua_host_test");
        let _ = std::fs::create_dir_all(&dir);
        let code = r#"
            local b = getBot()
            assert(b.name == "bot1")
            assert(b:getWorld() == "FARM")
            assert(worldWidth() == 2 and worldHeight() == 1)
            local fg, bg = b:getTile(0, 0)
            assert(fg == 1 and bg == 0)
            assert(isWalkable(1, 0) == true)
            assert(getInfo(242).name == "Dirt")
            b:say("hi")
            b:punch(1, 0)
            b:place(0, 0, 242)
            b:warp("EXIT")
            b:moveTo(1, 0)
            print("done " .. b:getX() .. "," .. b:getY())
        "#;
        let mut handle = spawn(
            "bot1".into(),
            "test.lua".into(),
            code.into(),
            dir,
            vec![(242, "Dirt".into())],
            world,
        );
        let mut finished = false;
        for _ in 0..200 {
            if !handle.running() {
                finished = true;
                break;
            }
            std::thread::sleep(Duration::from_millis(10));
        }
        assert!(finished, "script thread did not finish");
        let mut cmds = Vec::new();
        while let Ok(cmd) = handle.cmds.try_recv() {
            cmds.push(cmd);
        }
        assert_eq!(cmds.len(), 5, "expected five bot commands, got {cmds:?}");
        assert!(matches!(&cmds[0], ScriptCommand::Say(t) if t == "hi"));
        assert!(matches!(cmds[1], ScriptCommand::Punch(1, 0)));
        assert!(matches!(cmds[2], ScriptCommand::Place(0, 0, 242)));
        assert!(matches!(&cmds[3], ScriptCommand::Warp(w) if w == "EXIT"));
        assert!(matches!(cmds[4], ScriptCommand::Move(1, 0)));
        let logs = handle.logs.lock().unwrap().join("\n");
        assert!(logs.contains("done 1,0"), "logs: {logs}");
        handle.stop();
    }

    #[test]
    fn repeating_timer_can_stop_itself() {
        let world = Arc::new(Mutex::new(WorldView::default()));
        let dir = std::env::temp_dir().join("aokihub_lua_host_test");
        let _ = std::fs::create_dir_all(&dir);
        let code = r#"
            local n = 0
            local h
            h = every(20, function()
                n = n + 1
                print("tick " .. n)
                if n >= 2 then stopTimer(h) end
            end)
            after(10, function() print("oneshot") end)
        "#;
        let mut handle = spawn(
            "bot1".into(),
            "timers.lua".into(),
            code.into(),
            dir,
            Vec::new(),
            world,
        );
        let mut finished = false;
        for _ in 0..300 {
            if !handle.running() {
                finished = true;
                break;
            }
            std::thread::sleep(Duration::from_millis(10));
        }
        assert!(finished, "timer script did not stop");
        let logs = handle.logs.lock().unwrap().join("\n");
        assert!(logs.contains("tick 1"), "logs: {logs}");
        assert!(logs.contains("tick 2"), "logs: {logs}");
        assert!(logs.contains("oneshot"), "logs: {logs}");
        assert!(!logs.contains("tick 3"), "timer kept firing: {logs}");
        handle.stop();
    }

    #[test]
    fn file_paths_stay_inside_scripts_dir() {
        let root = Path::new("/tmp/scripts");
        assert!(resolve_path(root, "../etc/passwd").is_none());
        assert_eq!(
            resolve_path(root, "sub/farm.lua"),
            Some(PathBuf::from("/tmp/scripts/sub/farm.lua"))
        );
    }
}
