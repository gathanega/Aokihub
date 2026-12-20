//! Runs Lua scripts on live bots. Each bot has at most one active script;
//! script commands are drained into the bot's real ENet session every frame.

use std::collections::HashMap;
use std::path::PathBuf;
use std::sync::{Arc, Mutex};

use crate::bot::{Bot, BotManager};
use crate::items::Item;
use crate::lua_host::{self, ScriptCommand, ScriptHandle, WorldView};

struct ScriptRun {
    script: String,
    handle: ScriptHandle,
}

pub struct ScriptManager {
    runs: HashMap<u32, ScriptRun>,
}

impl Default for ScriptManager {
    fn default() -> Self {
        Self::new()
    }
}

impl ScriptManager {
    pub fn new() -> Self {
        Self {
            runs: HashMap::new(),
        }
    }

    pub fn is_running(&self, bot: u32) -> bool {
        self.runs
            .get(&bot)
            .map(|r| r.handle.running())
            .unwrap_or(false)
    }

    pub fn script_name(&self, bot: u32) -> Option<&str> {
        self.runs.get(&bot).map(|r| r.script.as_str())
    }

    pub fn start(
        &mut self,
        bot: &Bot,
        script: &str,
        code: &str,
        scripts_dir: PathBuf,
        items: Vec<(i32, String)>,
    ) -> Result<(), String> {
        self.stop(bot.id);
        let world = Arc::new(Mutex::new(world_view(bot)));
        let handle = lua_host::spawn(
            bot.name.clone(),
            script.to_string(),
            code.to_string(),
            scripts_dir,
            items,
            world,
        );
        self.runs.insert(
            bot.id,
            ScriptRun {
                script: script.to_string(),
                handle,
            },
        );
        Ok(())
    }

    pub fn stop(&mut self, bot: u32) {
        if let Some(run) = self.runs.get_mut(&bot) {
            run.handle.stop();
        }
    }

    pub fn remove(&mut self, bot: u32) {
        self.runs.remove(&bot);
    }

    pub fn logs(&self, bot: u32) -> Vec<String> {
        self.runs
            .get(&bot)
            .and_then(|r| r.handle.logs.lock().ok().map(|v| v.clone()))
            .unwrap_or_default()
    }

    /// Refresh each script's world view and forward queued commands to the
    /// owning bot's live session.
    pub fn tick(&mut self, bots: &mut BotManager) {
        for (id, run) in self.runs.iter_mut() {
            if let Some(bot) = bots.get(*id) {
                if let Ok(mut world) = run.handle.world.lock() {
                    *world = world_view(bot);
                }
            }
            while let Ok(command) = run.handle.cmds.try_recv() {
                match command {
                    ScriptCommand::Say(text) => {
                        bots.say(*id, &text);
                    }
                    ScriptCommand::Warp(world) => {
                        bots.warp(*id, &world);
                    }
                    ScriptCommand::Punch(x, y) => {
                        bots.punch(*id, x, y);
                    }
                    ScriptCommand::Place(x, y, item) => {
                        bots.place_block(*id, x, y, item);
                    }
                    ScriptCommand::Move(x, y) => {
                        bots.teleport(*id, x, y);
                    }
                }
            }
        }
    }
}

impl Drop for ScriptManager {
    fn drop(&mut self) {
        for (_, run) in self.runs.iter_mut() {
            run.handle.stop();
        }
    }
}

pub fn world_view(bot: &Bot) -> WorldView {
    let (name, width, height, tiles) = match &bot.map {
        Some(map) => (
            map.name.clone(),
            map.width,
            map.height,
            map.tiles.iter().map(|t| (t.fg, t.bg)).collect(),
        ),
        None => (bot.world.clone(), 0, 0, Vec::new()),
    };
    WorldView {
        name,
        width,
        height,
        tiles,
        x: bot.x,
        y: bot.y,
        online: bot.online,
    }
}

pub fn item_table(items: &[Item]) -> Vec<(i32, String)> {
    items.iter().map(|it| (it.id, it.name.clone())).collect()
}
