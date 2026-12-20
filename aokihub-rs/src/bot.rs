//! In-app Growtopia accounts and their headless sessions.
//!
//! A [`Bot`] is one GrowID account. `connect` starts a real headless
//! [`crate::gt::Session`] that logs in through `server_data.php` and keeps the
//! ENet connection open. UI pages and Lua scripts both go through this manager,
//! so there is exactly one source of truth for every bot.

use std::collections::HashMap;

use serde::{Deserialize, Serialize};

use crate::gt::{self, Account, Command, Session};

fn default_login_method() -> String {
    "growid".into()
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct Bot {
    pub id: u32,
    pub name: String,
    #[serde(default)]
    pub username: String,
    #[serde(default)]
    pub password: String,
    #[serde(default)]
    pub ltoken: String,
    /// `growid` for GrowID/password or `provider_token` for Google/provider login.
    #[serde(default = "default_login_method")]
    pub login_method: String,
    #[serde(default)]
    pub server: String,
    pub online: bool,
    pub world: String,
    pub level: u32,
    pub gems: u32,
    #[serde(default)]
    pub x: i32,
    #[serde(default)]
    pub y: i32,
    #[serde(default)]
    pub last: String,
    /// Latest status line from the headless session (not persisted).
    #[serde(skip)]
    pub status: String,
    /// Recent session log lines (not persisted).
    #[serde(skip)]
    pub logs: Vec<String>,
    /// Raw Growtopia server messages for this bot (not persisted).
    #[serde(skip)]
    pub server_logs: Vec<String>,
    /// Authoritative map received from the live ENet session (not persisted).
    #[serde(skip)]
    pub map: Option<crate::gt::world::WorldSnapshot>,
    /// Live pixel position reported by movement packets (not persisted).
    #[serde(skip)]
    pub position: Option<(f32, f32)>,
}

pub struct BotManager {
    pub bots: Vec<Bot>,
    pub next_id: u32,
    sessions: HashMap<u32, Session>,
}

impl Default for BotManager {
    fn default() -> Self {
        Self::new()
    }
}

impl BotManager {
    pub fn new() -> Self {
        Self {
            bots: Vec::new(),
            next_id: 1,
            sessions: HashMap::new(),
        }
    }

    pub fn from_bots(bots: Vec<Bot>) -> Self {
        let next_id = bots.iter().map(|b| b.id).max().unwrap_or(0) + 1;
        Self {
            bots,
            next_id,
            sessions: HashMap::new(),
        }
    }

    pub fn add(&mut self, name: &str) -> u32 {
        let id = self.next_id;
        self.next_id += 1;
        let name = if name.trim().is_empty() {
            format!("bot{id}")
        } else {
            name.trim().to_string()
        };
        self.bots.push(Bot {
            id,
            name,
            username: String::new(),
            password: String::new(),
            ltoken: String::new(),
            login_method: default_login_method(),
            server: "growtopia1".into(),
            online: false,
            world: "EXIT".into(),
            level: 1,
            gems: 0,
            x: 0,
            y: 0,
            last: "created - add GrowID credentials".into(),
            status: "idle".into(),
            logs: Vec::new(),            server_logs: Vec::new(),
            map: None,
            position: None,
        });
        id
    }

    pub fn remove(&mut self, id: u32) -> bool {
        if let Some(session) = self.sessions.remove(&id) {
            session.stop();
        }
        let before = self.bots.len();
        self.bots.retain(|b| b.id != id);
        self.bots.len() != before
    }

    pub fn get(&self, id: u32) -> Option<&Bot> {
        self.bots.iter().find(|b| b.id == id)
    }

    pub fn set_account_with_method(
        &mut self,
        id: u32,
        username: &str,
        password: &str,
        ltoken: &str,
        server: &str,
        login_method: &str,
    ) -> bool {
        let Some(bot) = self.bots.iter_mut().find(|b| b.id == id) else {
            return false;
        };
        bot.login_method = if login_method == "provider_token" {
            "provider_token".into()
        } else {
            default_login_method()
        };
        bot.username = if bot.login_method == "provider_token" {
            String::new()
        } else {
            username.trim().to_string()
        };
        bot.password = if bot.login_method == "provider_token" {
            String::new()
        } else {
            password.to_string()
        };
        // Login mode is authoritative: a GrowID account must not retain a
        // stale provider token that could be sent on a later connection.
        bot.ltoken = if bot.login_method == "provider_token" {
            ltoken.trim().to_string()
        } else {
            String::new()
        };
        bot.server = if server.trim().is_empty() {
            "growtopia1".into()
        } else {
            server.trim().to_string()
        };
        bot.last = "account updated".into();
        true
    }

    /// Start a real headless login. Each call owns one ENet session.
    pub fn connect(&mut self, id: u32) -> bool {
        if self.sessions.contains_key(&id) {
            return true;
        }
        let Some(bot) = self.bots.iter().find(|b| b.id == id) else {
            return false;
        };
        let missing_credentials = if bot.login_method == "provider_token" {
            bot.ltoken.trim().is_empty()
        } else {
            bot.username.trim().is_empty() || bot.password.is_empty()
        };
        if missing_credentials {
            if let Some(bot) = self.bots.iter_mut().find(|b| b.id == id) {
                bot.last = if bot.login_method == "provider_token" {
                    "no provider ltoken set"
                } else {
                    "no GrowID/password set"
                }
                .into();
                bot.status = "error".into();
            }
            return false;
        }
        let account = Account {
            id,
            name: bot.name.clone(),
            username: bot.username.clone(),
            password: bot.password.clone(),
            ltoken: bot.ltoken.clone(),
            server: if bot.server.trim().is_empty() {
                "growtopia1".into()
            } else {
                bot.server.clone()
            },
            login_method: if bot.login_method.trim().is_empty() {
                default_login_method()
            } else {
                bot.login_method.clone()
            },
        };
        let session = Session::start(account);
        self.sessions.insert(id, session);
        if let Some(bot) = self.bots.iter_mut().find(|b| b.id == id) {
            bot.online = false;
            bot.status = "connecting".into();
            bot.last = "connecting".into();
        }
        true
    }

    pub fn disconnect(&mut self, id: u32) -> bool {
        let Some(session) = self.sessions.remove(&id) else {
            return false;
        };
        session.stop();
        if let Some(bot) = self.bots.iter_mut().find(|b| b.id == id) {
            bot.online = false;
            bot.status = "offline".into();
            bot.last = "disconnected".into();
        }
        true
    }

    /// Pull status, world, level, gems and logs out of the live sessions.
    pub fn refresh(&mut self) {
        let updates: Vec<(u32, gt::SessionState)> = self
            .sessions
            .iter()
            .filter_map(|(id, session)| session.state.lock().ok().map(|state| (*id, state.clone())))
            .collect();
        for (id, state) in updates {
            let Some(bot) = self.bots.iter_mut().find(|b| b.id == id) else {
                continue;
            };
            bot.online = state.online;
            bot.status = state.status;
            bot.world = state.world;
            bot.level = state.level;
            bot.gems = state.gems;
            bot.last = state.detail;
            bot.logs = state.log;
            bot.server_logs = state.server_log;
            bot.map = state.map;
            bot.position = state.position;
            if let Some((px, py)) = state.position {
                bot.x = (px / 32.0).round() as i32;
                bot.y = (py / 32.0).round() as i32;
            }
        }
    }

    pub fn say(&mut self, id: u32, text: &str) -> bool {
        let Some(session) = self.sessions.get(&id) else {
            return false;
        };
        session.send(Command::Say(text.to_string()));
        if let Some(bot) = self.bots.iter_mut().find(|b| b.id == id) {
            bot.last = format!("say: {text}");
        }
        true
    }

    pub fn warp(&mut self, id: u32, world: &str) -> bool {
        let Some(session) = self.sessions.get(&id) else {
            return false;
        };
        let world = world.trim().to_ascii_uppercase();
        if world.is_empty() {
            return false;
        }
        session.send(Command::Warp(world.clone()));
        if let Some(bot) = self.bots.iter_mut().find(|b| b.id == id) {
            bot.world = world.clone();
            bot.last = format!("joining {world}");
        }
        true
    }

    pub fn online(&self) -> usize {
        self.bots.iter().filter(|b| b.online).count()
    }

    pub fn connect_all(&mut self) {
        let ids: Vec<u32> = self.bots.iter().map(|b| b.id).collect();
        for id in ids {
            self.connect(id);
        }
    }

    pub fn disconnect_all(&mut self) {
        let ids: Vec<u32> = self.bots.iter().map(|b| b.id).collect();
        for id in ids {
            self.disconnect(id);
        }
    }

    /// Whether a live session thread exists for this account.
    pub fn has_session(&self, id: u32) -> bool {
        self.sessions.contains_key(&id)
    }

    /// Send a punch to the tile under the bot (headless `TileChangeRequest`).
    pub fn punch(&mut self, id: u32, x: i32, y: i32) -> bool {
        let Some(session) = self.sessions.get(&id) else {
            return false;
        };
        session.send(Command::Punch(x, y));
        if let Some(bot) = self.bots.iter_mut().find(|b| b.id == id) {
            bot.last = format!("punch {x},{y}");
        }
        true
    }

    /// Place `item` on the tile at `(x, y)` through the live session.
    pub fn place_block(&mut self, id: u32, x: i32, y: i32, item: u32) -> bool {
        let Some(session) = self.sessions.get(&id) else {
            return false;
        };
        session.send(Command::Place(x, y, item));
        if let Some(bot) = self.bots.iter_mut().find(|b| b.id == id) {
            bot.last = format!("place {item} at {x},{y}");
        }
        true
    }

    /// Send a click-to-teleport movement packet to the live ENet session.
    pub fn teleport(&mut self, id: u32, x: i32, y: i32) -> bool {
        let Some(session) = self.sessions.get(&id) else {
            return false;
        };
        session.send(Command::Teleport(x, y));
        if let Some(bot) = self.bots.iter_mut().find(|b| b.id == id) {
            bot.x = x;
            bot.y = y;
            bot.last = format!("teleport to {x},{y}");
        }
        true
    }
}
