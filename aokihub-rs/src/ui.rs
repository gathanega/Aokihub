//! egui front-end: real Growtopia bot login plus Lua scripts bound to the
//! bot's live world. No mock servers, no simulation arena, no labs.

use std::path::{Path, PathBuf};
use std::time::{Duration, Instant};

use eframe::egui::{
    self, pos2, vec2, Align, Align2, Color32, CursorIcon, FontFamily, FontId, Layout, Margin,
    RichText, ScrollArea, Sense, Stroke, ViewportCommand,
};
use serde::{Deserialize, Serialize};

use crate::bot::{Bot, BotManager};
use crate::items::{self, Item};
use crate::scripts::{self, ScriptManager};

// ------------------------------- palette ---------------------------------

const BG: Color32 = Color32::from_rgb(0, 0, 0);
const PANEL: Color32 = Color32::from_rgb(14, 14, 14);
const PANEL2: Color32 = Color32::from_rgb(26, 26, 26);
const BORDER: Color32 = Color32::from_rgb(34, 34, 34);
const FG: Color32 = Color32::from_rgb(255, 255, 255);
const MUTED: Color32 = Color32::from_rgb(154, 154, 154);
const FAINT: Color32 = Color32::from_rgb(107, 107, 107);
const OK: Color32 = Color32::from_rgb(120, 220, 150);
const WARN: Color32 = Color32::from_rgb(235, 140, 120);
const INSET: Color32 = Color32::from_rgb(10, 10, 12);

// ------------------------------- fonts -----------------------------------

fn regular(size: f32) -> FontId {
    FontId::new(size, FontFamily::Proportional)
}
fn semibold(size: f32) -> FontId {
    FontId::new(size, FontFamily::Proportional)
}
fn mono(size: f32) -> FontId {
    FontId::new(size, FontFamily::Monospace)
}

// ------------------------------- pages -----------------------------------

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum Page {
    Main,
    Scripts,
    Items,
    Settings,
    About,
}

impl Page {
    pub const ALL: [Page; 5] = [Page::Main, Page::Scripts, Page::Items, Page::Settings, Page::About];

    pub fn title(self) -> &'static str {
        match self {
            Page::Main => "Bots",
            Page::Scripts => "Scripts",
            Page::Items => "Items",
            Page::Settings => "Settings",
            Page::About => "About",
        }
    }

    pub fn from_key(s: &str) -> Option<Page> {
        match s.to_lowercase().as_str() {
            "main" | "bots" => Some(Page::Main),
            "scripts" | "lua" => Some(Page::Scripts),
            "items" => Some(Page::Items),
            "settings" => Some(Page::Settings),
            "about" => Some(Page::About),
            _ => None,
        }
    }
}

// ----------------------------- persisted state ----------------------------

#[derive(Serialize, Deserialize, Default, Clone)]
struct PersistState {
    #[serde(default)]
    nickname: String,
    #[serde(default)]
    settings: Settings,
    #[serde(default)]
    bots: Vec<Bot>,
}

/// Growtopia-style local settings, persisted with the rest of the app state.
#[derive(Serialize, Deserialize, Clone)]
struct Settings {
    show_server_log: bool,
    follow_log: bool,
    ui_scale: f32,
}

impl Default for Settings {
    fn default() -> Self {
        Self {
            show_server_log: true,
            follow_log: true,
            ui_scale: 1.0,
        }
    }
}

#[derive(Clone)]
struct AccountDraft {
    name: String,
    method: String,
    user: String,
    pass: String,
    token: String,
    server: String,
}

impl AccountDraft {
    fn empty() -> Self {
        Self {
            name: String::new(),
            method: "growid".into(),
            user: String::new(),
            pass: String::new(),
            token: String::new(),
            server: "growtopia1".into(),
        }
    }

    fn from_bot(bot: &Bot) -> Self {
        Self {
            name: bot.name.clone(),
            method: if bot.login_method == "provider_token" {
                "provider_token".into()
            } else {
                "growid".into()
            },
            user: bot.username.clone(),
            pass: bot.password.clone(),
            token: bot.ltoken.clone(),
            server: if bot.server.is_empty() {
                "growtopia1".into()
            } else {
                bot.server.clone()
            },
        }
    }

    fn validate(&self) -> Result<(), String> {
        if self.method == "provider_token" {
            if self.token.trim().is_empty() {
                return Err("Enter the provider ltoken first".into());
            }
        } else if self.user.trim().is_empty() || self.pass.is_empty() {
            return Err("Enter GrowID and password first".into());
        }
        Ok(())
    }
}

// ------------------------------- the app ----------------------------------

pub struct App {
    page: Page,
    state_file: PathBuf,
    scripts_dir: PathBuf,

    bot_mgr: BotManager,
    selected_bot: Option<u32>,
    draft: AccountDraft,
    draft_for: Option<u32>,
    new_bot_name: String,
    toast: Option<(String, Instant)>,

    say_text: String,
    warp_to: String,
    punch_x: String,
    punch_y: String,
    place_item: String,
    log_filter: String,
    server_filter: String,
    log_follow: bool,

    scripts: ScriptManager,
    script_files: Vec<String>,
    current_script: Option<String>,
    script_editor: String,
    new_script_name: String,
    script_msg: Option<String>,
    script_ok: bool,
    script_bot: Option<u32>,

    items: Vec<Item>,
    items_version: u16,
    items_query: String,
    items_selected: Option<i32>,

    settings: Settings,
    settings_tab: usize,
    nickname: String,
    settings_nick: String,
    settings_msg: Option<String>,

    screenshot: Option<PathBuf>,
    frames: u32,
}

impl App {
    pub fn new(
        cc: &eframe::CreationContext<'_>,
        start_page: Page,
        screenshot: Option<PathBuf>,
    ) -> Self {
        install_style(&cc.egui_ctx);
        let app_dir = find_app_dir();
        let state_file = app_dir.join("aokihub_state.json");
        let scripts_dir = app_dir.join("scripts");
        let _ = std::fs::create_dir_all(&scripts_dir);

        let state: PersistState = std::fs::read_to_string(&state_file)
            .ok()
            .and_then(|s| serde_json::from_str(&s).ok())
            .unwrap_or_default();

        let (items_version, items) = items::parse_items(include_bytes!("../items.dat"))
            .unwrap_or((0, Vec::new()));

        let log_follow = state.settings.follow_log;
        let mut app = App {
            page: start_page,
            state_file,
            scripts_dir,
            bot_mgr: BotManager::from_bots(state.bots),
            selected_bot: None,
            draft: AccountDraft::empty(),
            draft_for: None,
            new_bot_name: String::new(),
            toast: None,
            say_text: String::new(),
            warp_to: String::new(),
            punch_x: "0".into(),
            punch_y: "0".into(),
            place_item: "242".into(),
            log_filter: String::new(),
            server_filter: String::new(),
            log_follow,
            scripts: ScriptManager::new(),
            script_files: Vec::new(),
            current_script: None,
            script_editor: String::new(),
            new_script_name: String::new(),
            script_msg: None,
            script_ok: true,
            script_bot: None,
            items,
            items_version,
            items_query: String::new(),
            items_selected: None,
            settings: state.settings,
            settings_tab: 0,
            nickname: state.nickname.clone(),
            settings_nick: state.nickname,
            settings_msg: None,
            screenshot,
            frames: 0,
        };
        app.refresh_scripts();
        if let Some(first) = app.script_files.first().cloned() {
            app.open_script(&first);
        }
        if let Some(first) = app.bot_mgr.bots.first() {
            app.selected_bot = Some(first.id);
        }
        app.sync_draft();
        app
    }

    fn toast(&mut self, msg: impl Into<String>) {
        self.toast = Some((msg.into(), Instant::now()));
    }

    fn save_state(&mut self) {
        let state = PersistState {
            nickname: self.nickname.clone(),
            settings: self.settings.clone(),
            bots: self.bot_mgr.bots.clone(),
        };
        if let Ok(text) = serde_json::to_string_pretty(&state) {
            let _ = std::fs::write(&self.state_file, text);
        }
    }

    fn refresh_scripts(&mut self) {
        let mut files = Vec::new();
        if let Ok(dir) = std::fs::read_dir(&self.scripts_dir) {
            for entry in dir.flatten() {
                let name = entry.file_name().to_string_lossy().to_string();
                if name.to_lowercase().ends_with(".lua") {
                    files.push(name);
                }
            }
        }
        files.sort();
        self.script_files = files;
        if self
            .current_script
            .as_ref()
            .map(|n| !self.script_files.contains(n))
            .unwrap_or(true)
        {
            self.current_script = None;
        }
    }

    fn open_script(&mut self, name: &str) {
        match std::fs::read_to_string(self.scripts_dir.join(name)) {
            Ok(text) => {
                self.current_script = Some(name.to_string());
                self.script_editor = text;
            }
            Err(e) => {
                self.script_msg = Some(format!("Could not read {name}: {e}"));
                self.script_ok = false;
            }
        }
    }

    fn sync_draft(&mut self) {
        if self.draft_for == self.selected_bot {
            return;
        }
        self.draft_for = self.selected_bot;
        self.draft = self
            .selected_bot
            .and_then(|id| self.bot_mgr.get(id))
            .map(AccountDraft::from_bot)
            .unwrap_or_else(AccountDraft::empty);
    }

    fn save_account(&mut self) {
        let Some(id) = self.selected_bot else {
            return;
        };
        if let Err(e) = self.draft.validate() {
            self.toast(e);
            return;
        }
        let method = if self.draft.method == "provider_token" {
            "provider_token"
        } else {
            "growid"
        };
        self.bot_mgr.set_account_with_method(
            id,
            &self.draft.user,
            &self.draft.pass,
            &self.draft.token,
            &self.draft.server,
            method,
        );
        let label = self.draft.name.trim().to_string();
        if let Some(bot) = self.bot_mgr.bots.iter_mut().find(|b| b.id == id) {
            if !label.is_empty() {
                bot.name = label;
            }
        }
        self.save_state();
        self.draft_for = None;
        self.sync_draft();
        self.toast(format!("Account #{id} saved"));
    }

    fn connect(&mut self, id: u32) {
        if self.bot_mgr.connect(id) {
            self.toast(format!("Bot #{id} connecting"));
        } else {
            self.toast(format!("Bot #{id}: missing credentials"));
        }
    }

    fn disconnect(&mut self, id: u32) {
        self.scripts.stop(id);
        self.bot_mgr.disconnect(id);
        self.toast(format!("Bot #{id} disconnected"));
    }

    fn remove_bot(&mut self, id: u32) {
        self.scripts.remove(id);
        self.bot_mgr.remove(id);
        if self.selected_bot == Some(id) {
            self.selected_bot = None;
        }
        self.save_state();
        self.toast(format!("Bot #{id} removed"));
    }

    // ------------------------------- pages --------------------------------

    fn page_main(&mut self, ui: &mut egui::Ui) {
        page_header(
            ui,
            "Bots",
            "Real GrowID/password or provider-token login through server_data.php, then one ENet session per bot.",
        );
        self.sync_draft();

        enum Act {
            Select(u32),
            Add,
            Save,
            Connect(u32),
            Disconnect(u32),
            Remove(u32),
            ConnectAll,
            DisconnectAll,
            Say,
            Warp,
            Move,
            Punch,
            Place,
        }
        let mut act: Option<Act> = None;
        let mut map_click: Option<(i32, i32)> = None;

        ui.horizontal_top(|ui| {
            let height = (ui.available_height() - 4.0).max(300.0);
            ui.allocate_ui_with_layout(vec2(330.0, height), Layout::top_down(Align::LEFT), |ui| {
                ui.set_width(330.0);
                card(ui, |ui| {
                    ui.horizontal(|ui| {
                        small_label(ui, "NEW BOT");
                        text_input(ui, &mut self.new_bot_name, "bot label");
                        if btn(ui, "Add", true).clicked() {
                            act = Some(Act::Add);
                        }
                    });
                    ui.add_space(6.0);
                    ui.horizontal(|ui| {
                        if btn(ui, "Connect all", false).clicked() {
                            act = Some(Act::ConnectAll);
                        }
                        if btn(ui, "Disconnect all", false).clicked() {
                            act = Some(Act::DisconnectAll);
                        }
                    });
                    ui.add_space(8.0);
                    ScrollArea::vertical()
                        .id_salt("bot_list")
                        .max_height((height - 170.0).max(180.0))
                        .auto_shrink([false, false])
                        .show(ui, |ui| {
                            if self.bot_mgr.bots.is_empty() {
                                ui.label(
                                    RichText::new("No bots yet. Add a label, then save GrowID/password or a provider token.")
                                        .font(regular(12.0))
                                        .color(MUTED),
                                );
                            }
                            for bot in &self.bot_mgr.bots {
                                let marker = if bot.online { "\u{25cf}" } else { "\u{25cb}" };
                                let label = format!("{marker}  {}", bot.name);
                                if nav_row(
                                    ui,
                                    self.selected_bot == Some(bot.id),
                                    &label,
                                    ui.available_width(),
                                )
                                .clicked()
                                {
                                    act = Some(Act::Select(bot.id));
                                }
                                ui.label(
                                    RichText::new(format!(
                                        "    {} \u{00b7} {}",
                                        bot.status, bot.world
                                    ))
                                    .font(mono(10.5))
                                    .color(if bot.online { OK } else { FAINT }),
                                );
                            }
                        });
                });
            });
            ui.add_space(8.0);
            ui.vertical(|ui| {
                let right_w = ui.available_width();
                ui.set_width(right_w);
                ui.set_max_width(right_w);
                if self.selected_bot.is_none() {
                    card(ui, |ui| {
                        ui.label(
                            RichText::new("No bot selected")
                                .font(semibold(20.0))
                                .color(FG),
                        );
                        ui.add_space(4.0);
                        ui.label(
                            RichText::new(
                                "Add a bot on the left, save its login, then connect to open a live ENet session.",
                            )
                            .font(regular(13.0))
                            .color(MUTED),
                        );
                        ui.add_space(10.0);
                        for (number, text) in [
                            ("1", "Add a label and press Add."),
                            ("2", "Save GrowID + password, or a provider ltoken."),
                            ("3", "Connect, warp to a world, then run a Lua script."),
                        ] {
                            ui.horizontal(|ui| {
                                ui.label(
                                    RichText::new(number)
                                        .font(semibold(12.0))
                                        .color(FG),
                                );
                                ui.label(RichText::new(text).font(regular(12.5)).color(MUTED));
                            });
                        }
                    });
                    ui.add_space(8.0);
                    card(ui, |ui| {
                        ui.label(
                            RichText::new("World preview")
                                .font(semibold(13.0))
                                .color(FG),
                        );
                        ui.add_space(4.0);
                        skeleton_world(ui, 220.0);
                    });
                    return;
                }

                card(ui, |ui| {
                    ui.horizontal_wrapped(|ui| {
                        small_label(ui, "LABEL");
                        compact_input(ui, &mut self.draft.name, "bot label", 140.0);
                        small_label(ui, "METHOD");
                        egui::ComboBox::from_id_salt("account_method")
                            .selected_text(if self.draft.method == "provider_token" {
                                "Provider token"
                            } else {
                                "GrowID + password"
                            })
                            .width(170.0)
                            .show_ui(ui, |ui| {
                                ui.selectable_value(
                                    &mut self.draft.method,
                                    "growid".to_string(),
                                    "GrowID + password",
                                );
                                ui.selectable_value(
                                    &mut self.draft.method,
                                    "provider_token".to_string(),
                                    "Provider token (ltoken)",
                                );
                            });
                        small_label(ui, "SERVER");
                        egui::ComboBox::from_id_salt("account_server")
                            .selected_text(self.draft.server.clone())
                            .width(120.0)
                            .show_ui(ui, |ui| {
                                for name in ["growtopia1", "growtopia2"] {
                                    ui.selectable_value(
                                        &mut self.draft.server,
                                        name.to_string(),
                                        name,
                                    );
                                }
                            });
                    });
                    ui.add_space(4.0);
                    ui.horizontal_wrapped(|ui| {
                        if self.draft.method == "provider_token" {
                            small_label(ui, "LTOKEN");
                            compact_input(ui, &mut self.draft.token, "paste provider ltoken", 360.0);
                        } else {
                            small_label(ui, "GROWID");
                            compact_input(ui, &mut self.draft.user, "GrowID", 170.0);
                            small_label(ui, "PASSWORD");
                            ui.add(
                                egui::TextEdit::singleline(&mut self.draft.pass)
                                    .password(true)
                                    .hint_text("password")
                                    .font(regular(12.5))
                                    .text_color(FG)
                                    .margin(Margin::symmetric(7, 4))
                                    .desired_width(150.0),
                            );
                        }
                    });
                    ui.add_space(6.0);
                    ui.horizontal(|ui| {
                        if btn(ui, "Save account", true).clicked() {
                            act = Some(Act::Save);
                        }
                        let id = self.selected_bot.unwrap_or(0);
                        let running = self.bot_mgr.has_session(id);
                        if running {
                            if btn(ui, "Disconnect", false).clicked() {
                                act = Some(Act::Disconnect(id));
                            }
                        } else if btn(ui, "Connect", false).clicked() {
                            act = Some(Act::Connect(id));
                        }
                        if btn(ui, "Remove", false).clicked() {
                            act = Some(Act::Remove(id));
                        }
                    });
                });

                ui.add_space(8.0);
                let log_h = 132.0;
                let row_h = (ui.available_height() - log_h - 62.0).clamp(164.0, 330.0);
                ui.horizontal_top(|ui| {
                    let command_w = 270.0;
                    let map_w = (ui.available_width() - command_w - 8.0).max(320.0);
                    ui.allocate_ui_with_layout(
                        vec2(map_w, row_h),
                        Layout::top_down(Align::LEFT),
                        |ui| {
                            ui.set_width(map_w);
                            card(ui, |ui| {
                                ui.horizontal(|ui| {
                                    ui.label(
                                        RichText::new("World")
                                            .font(semibold(13.0))
                                            .color(FG),
                                    );
                                    if let Some(bot) = self
                                        .selected_bot
                                        .and_then(|id| self.bot_mgr.get(id))
                                    {
                                        ui.label(
                                            RichText::new(format!(
                                                "{} \u{00b7} {}x{} \u{00b7} tile {},{}",
                                                bot.world,
                                                bot.map.as_ref().map(|m| m.width).unwrap_or(0),
                                                bot.map.as_ref().map(|m| m.height).unwrap_or(0),
                                                bot.x,
                                                bot.y
                                            ))
                                            .font(mono(11.0))
                                            .color(MUTED),
                                        );
                                    }
                                });
                                ui.add_space(4.0);
                                if let Some(bot) =
                                    self.selected_bot.and_then(|id| self.bot_mgr.get(id))
                                {
                                    map_click = draw_world(ui, bot, row_h - 52.0);
                                }
                            });
                        },
                    );
                    ui.add_space(8.0);
                    ui.allocate_ui_with_layout(
                        vec2(command_w, row_h),
                        Layout::top_down(Align::LEFT),
                        |ui| {
                            ui.set_width(command_w);
                            card(ui, |ui| {
                                ui.spacing_mut().item_spacing.x = 5.0;
                                small_label(ui, "COMMANDS");
                                ui.add_space(2.0);
                                ui.horizontal(|ui| {
                                    small_label(ui, "SAY");
                                    compact_input(ui, &mut self.say_text, "message", 118.0);
                                    if btn(ui, "Say", false).clicked() {
                                        act = Some(Act::Say);
                                    }
                                });
                                ui.horizontal(|ui| {
                                    small_label(ui, "WARP");
                                    compact_input(ui, &mut self.warp_to, "world name", 108.0);
                                    if btn(ui, "Warp", false).clicked() {
                                        act = Some(Act::Warp);
                                    }
                                });
                                ui.horizontal(|ui| {
                                    small_label(ui, "TILE");
                                    compact_input(ui, &mut self.punch_x, "x", 36.0);
                                    compact_input(ui, &mut self.punch_y, "y", 36.0);
                                    if btn(ui, "Move", false).clicked() {
                                        act = Some(Act::Move);
                                    }
                                    if btn(ui, "Punch", false).clicked() {
                                        act = Some(Act::Punch);
                                    }
                                });
                                ui.horizontal(|ui| {
                                    small_label(ui, "PLACE");
                                    compact_input(ui, &mut self.place_item, "item id", 82.0);
                                    if btn(ui, "Place", false).clicked() {
                                        act = Some(Act::Place);
                                    }
                                });
                            });
                        },
                    );
                });

                ui.add_space(8.0);
                card(ui, |ui| {
                    ui.horizontal(|ui| {
                        ui.label(RichText::new("Logs").font(semibold(13.0)).color(FG));
                        ui.label(
                            RichText::new("\u{00b7} session and server")
                                .font(regular(11.5))
                                .color(FAINT),
                        );
                        ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                            ui.checkbox(&mut self.log_follow, "follow");
                            compact_input(ui, &mut self.server_filter, "server filter", 126.0);
                            compact_input(ui, &mut self.log_filter, "session filter", 126.0);
                        });
                    });
                    let (logs, server) = match self.selected_bot.and_then(|id| self.bot_mgr.get(id)) {
                        Some(bot) => (bot.logs.clone(), bot.server_logs.clone()),
                        None => (Vec::new(), Vec::new()),
                    };
                    if self.settings.show_server_log {
                        ui.columns(2, |cols| {
                            log_list(
                                &mut cols[0],
                                "session_log",
                                "Session",
                                &logs,
                                &self.log_filter,
                                self.log_follow,
                                "No session output yet.",
                                log_h,
                            );
                            log_list(
                                &mut cols[1],
                                "server_log",
                                "Growtopia server",
                                &server,
                                &self.server_filter,
                                self.log_follow,
                                "No server messages yet. Connect a bot.",
                                log_h,
                            );
                        });
                    } else {
                        log_list(
                            ui,
                            "session_log",
                            "Session",
                            &logs,
                            &self.log_filter,
                            self.log_follow,
                            "No session output yet.",
                            log_h,
                        );
                    }
                });
            });
        });

        if let Some((x, y)) = map_click {
            if let Some(id) = self.selected_bot {
                self.bot_mgr.teleport(id, x, y);
                self.toast(format!("Moving to {x},{y}"));
            }
        }

        match act {
            Some(Act::Select(id)) => {
                self.selected_bot = Some(id);
                self.draft_for = None;
                self.script_bot = Some(id);
            }
            Some(Act::Add) => {
                let id = self.bot_mgr.add(&self.new_bot_name);
                self.new_bot_name.clear();
                self.selected_bot = Some(id);
                self.script_bot = Some(id);
                self.draft_for = None;
                self.save_state();
                self.toast(format!("Bot #{id} added"));
            }
            Some(Act::Save) => self.save_account(),
            Some(Act::Connect(id)) => self.connect(id),
            Some(Act::Disconnect(id)) => self.disconnect(id),
            Some(Act::Remove(id)) => self.remove_bot(id),
            Some(Act::ConnectAll) => {
                self.bot_mgr.connect_all();
                self.toast("Connecting every bot");
            }
            Some(Act::DisconnectAll) => {
                self.bot_mgr.disconnect_all();
                self.toast("Disconnected every bot");
            }
            Some(Act::Say) => {
                if let Some(id) = self.selected_bot {
                    if self.bot_mgr.say(id, &self.say_text) {
                        self.say_text.clear();
                    } else {
                        self.toast("Say failed: bot is not connected");
                    }
                }
            }
            Some(Act::Warp) => {
                if let Some(id) = self.selected_bot {
                    if !self.bot_mgr.warp(id, &self.warp_to) {
                        self.toast("Warp failed: enter a world name");
                    }
                }
            }
            Some(Act::Move) => {
                if let (Some(id), Ok(x), Ok(y)) = (
                    self.selected_bot,
                    self.punch_x.trim().parse::<i32>(),
                    self.punch_y.trim().parse::<i32>(),
                ) {
                    self.bot_mgr.teleport(id, x, y);
                }
            }
            Some(Act::Punch) => {
                if let (Some(id), Ok(x), Ok(y)) = (
                    self.selected_bot,
                    self.punch_x.trim().parse::<i32>(),
                    self.punch_y.trim().parse::<i32>(),
                ) {
                    self.bot_mgr.punch(id, x, y);
                }
            }
            Some(Act::Place) => {
                if let (Some(id), Ok(x), Ok(y), Ok(item)) = (
                    self.selected_bot,
                    self.punch_x.trim().parse::<i32>(),
                    self.punch_y.trim().parse::<i32>(),
                    self.place_item.trim().parse::<u32>(),
                ) {
                    self.bot_mgr.place_block(id, x, y, item);
                }
            }
            None => {}
        }
    }

    fn page_scripts(&mut self, ui: &mut egui::Ui) {
        page_header(
            ui,
            "Scripts",
            "Lua scripts run against the selected bot's real world: say, warp, punch, place and move go through its ENet session.",
        );
        if self.script_bot.is_none() {
            self.script_bot = self.selected_bot.or_else(|| self.bot_mgr.bots.first().map(|b| b.id));
        }

        let mut open: Option<String> = None;
        let mut create = false;
        let mut save = false;
        let mut delete = false;
        let mut reload = false;
        let mut run = false;
        let mut stop = false;
        let height = (ui.available_height() - 4.0).max(320.0);

        ui.horizontal_top(|ui| {
            ui.allocate_ui_with_layout(vec2(240.0, height), Layout::top_down(Align::LEFT), |ui| {
                ui.set_width(240.0);
                card(ui, |ui| {
                    small_label(ui, "SCRIPTS");
                    ScrollArea::vertical()
                        .id_salt("script_list")
                        .max_height((height - 190.0).max(140.0))
                        .auto_shrink([false, false])
                        .show(ui, |ui| {
                            if self.script_files.is_empty() {
                                ui.label(
                                    RichText::new("No .lua files yet. Create one below.")
                                        .font(regular(11.5))
                                        .color(MUTED),
                                );
                            }
                            for name in &self.script_files {
                                if nav_row(
                                    ui,
                                    self.current_script.as_deref() == Some(name.as_str()),
                                    name,
                                    ui.available_width(),
                                )
                                .clicked()
                                {
                                    open = Some(name.clone());
                                }
                            }
                        });
                    ui.add_space(8.0);
                    small_label(ui, "NEW SCRIPT");
                    ui.horizontal(|ui| {
                        ui.add(
                            egui::TextEdit::singleline(&mut self.new_script_name)
                                .hint_text("farm.lua")
                                .font(regular(12.5))
                                .desired_width(130.0)
                                .margin(Margin::symmetric(8, 5)),
                        );
                        if btn(ui, "New", false).clicked() {
                            create = true;
                        }
                    });
                    ui.add_space(4.0);
                    ui.label(
                        RichText::new("folder: scripts/")
                            .font(mono(10.0))
                            .color(FAINT),
                    )
                    .on_hover_text(self.scripts_dir.to_string_lossy());
                });
            });
            ui.add_space(8.0);
            ui.vertical(|ui| {
                card(ui, |ui| {
                    ui.horizontal_wrapped(|ui| {
                        ui.label(
                            RichText::new(
                                self.current_script
                                    .clone()
                                    .unwrap_or_else(|| "No script selected".into()),
                            )
                            .font(semibold(14.0))
                            .color(FG),
                        );
                        if btn(ui, "Save", true).clicked() {
                            save = true;
                        }
                        if btn(ui, "Reload", false).clicked() {
                            reload = true;
                        }
                        if btn(ui, "Delete", false).clicked() {
                            delete = true;
                        }
                        ui.separator();
                        small_label(ui, "RUN ON");
                        let selected = self
                            .script_bot
                            .and_then(|id| self.bot_mgr.get(id))
                            .map(|b| b.name.clone())
                            .unwrap_or_else(|| "No bot selected".into());
                        egui::ComboBox::from_id_salt("script_bot")
                            .selected_text(selected)
                            .width(150.0)
                            .show_ui(ui, |ui| {
                                for bot in &self.bot_mgr.bots {
                                    ui.selectable_value(
                                        &mut self.script_bot,
                                        Some(bot.id),
                                        &bot.name,
                                    );
                                }
                            });
                        let running = self
                            .script_bot
                            .map(|id| self.scripts.is_running(id))
                            .unwrap_or(false);
                        if running {
                            if btn(ui, "Stop", false).clicked() {
                                stop = true;
                            }
                        } else if btn(ui, "Run", true).clicked() {
                            run = true;
                        }
                    });
                    if let Some(msg) = &self.script_msg {
                        ui.label(
                            RichText::new(msg)
                                .font(regular(12.0))
                                .color(if self.script_ok { OK } else { WARN }),
                        );
                    }
                });
                ui.add_space(8.0);
                let editor_h = (height * 0.46).max(180.0);
                egui::Frame::new()
                    .fill(PANEL)
                    .stroke(Stroke::new(1.0, BORDER))
                    .inner_margin(6)
                    .show(ui, |ui| {
                        ui.add_sized(
                            [ui.available_width() - 8.0, editor_h],
                            egui::TextEdit::multiline(&mut self.script_editor)
                                .font(mono(13.0))
                                .text_color(FG)
                                .frame(egui::Frame::NONE)
                                .code_editor()
                                .desired_width(f32::INFINITY),
                        );
                    });
                ui.add_space(8.0);
                card(ui, |ui| {
                    ui.horizontal(|ui| {
                        ui.label(RichText::new("Script log").font(semibold(13.0)).color(FG));
                        if let Some(id) = self.script_bot {
                            if let Some(name) = self.scripts.script_name(id) {
                                ui.label(
                                    RichText::new(format!("\u{00b7} {name}"))
                                        .font(mono(10.5))
                                        .color(MUTED),
                                );
                            }
                        }
                    });
                    let logs = self.script_bot.map(|id| self.scripts.logs(id)).unwrap_or_default();
                    ScrollArea::vertical()
                        .id_salt("script_log")
                        .stick_to_bottom(true)
                        .max_height(180.0)
                        .auto_shrink([false, false])
                        .show(ui, |ui| {
                            if logs.is_empty() {
                                ui.label(
                                    RichText::new("Run a script to see print() output here.")
                                        .font(regular(11.5))
                                        .color(FAINT),
                                );
                            }
                            for line in logs.iter().rev().take(300).rev() {
                                ui.label(RichText::new(line).font(mono(10.5)).color(MUTED));
                            }
                        });
                });
            });
        });

        if let Some(name) = open {
            self.open_script(&name);
            self.script_msg = None;
        }
        if create {
            let mut name = self.new_script_name.trim().to_string();
            if name.is_empty() {
                self.script_msg = Some("Enter a file name (e.g. farm.lua).".into());
                self.script_ok = false;
            } else if name.contains(['/', '\\', ':', '*', '?', '"', '<', '>', '|'])
                || name.contains("..")
            {
                self.script_msg = Some("Script names cannot contain path characters.".into());
                self.script_ok = false;
            } else {
                if !name.to_lowercase().ends_with(".lua") {
                    name.push_str(".lua");
                }
                let path = self.scripts_dir.join(&name);
                if path.exists() {
                    self.script_msg = Some(format!("{name} already exists."));
                    self.script_ok = false;
                } else {
                    let template = format!(
                        "-- {name}\nlocal bot = getBot()\nif not bot then\n  print(\"no bot bound\")\n  return\nend\nprint(\"running on \" .. bot.name .. \" in \" .. bot:getWorld())\nbot:say(\"hello from {name}\")\n"
                    );
                    match std::fs::write(&path, template) {
                        Ok(()) => {
                            self.new_script_name.clear();
                            self.refresh_scripts();
                            self.open_script(&name);
                            self.script_msg = Some(format!("Created {name}"));
                            self.script_ok = true;
                        }
                        Err(e) => {
                            self.script_msg = Some(format!("Could not create {name}: {e}"));
                            self.script_ok = false;
                        }
                    }
                }
            }
        }
        if save {
            if let Some(name) = self.current_script.clone() {
                match std::fs::write(self.scripts_dir.join(&name), &self.script_editor) {
                    Ok(()) => {
                        self.script_msg = Some(format!("Saved {name}"));
                        self.script_ok = true;
                    }
                    Err(e) => {
                        self.script_msg = Some(format!("Could not save: {e}"));
                        self.script_ok = false;
                    }
                }
            }
        }
        if reload {
            self.refresh_scripts();
            if let Some(name) = self.current_script.clone() {
                self.open_script(&name);
                self.script_msg = Some("Reloaded from disk.".into());
                self.script_ok = true;
            }
        }
        if delete {
            if let Some(name) = self.current_script.clone() {
                match std::fs::remove_file(self.scripts_dir.join(&name)) {
                    Ok(()) => {
                        self.refresh_scripts();
                        self.current_script = None;
                        self.script_editor.clear();
                        self.script_msg = Some(format!("Deleted {name}"));
                        self.script_ok = true;
                    }
                    Err(e) => {
                        self.script_msg = Some(format!("Could not delete: {e}"));
                        self.script_ok = false;
                    }
                }
            }
        }
        if stop {
            if let Some(id) = self.script_bot {
                self.scripts.stop(id);
                self.script_msg = Some("Stop requested.".into());
                self.script_ok = true;
            }
        }
        if run {
            let Some(id) = self.script_bot else {
                self.script_msg = Some("Add and select a bot first.".into());
                self.script_ok = false;
                return;
            };
            let Some(name) = self.current_script.clone() else {
                self.script_msg = Some("No script open.".into());
                self.script_ok = false;
                return;
            };
            let Some(bot) = self.bot_mgr.get(id) else {
                self.script_msg = Some("Selected bot no longer exists.".into());
                self.script_ok = false;
                return;
            };
            let items = scripts::item_table(&self.items);
            match self.scripts.start(
                bot,
                &name,
                &self.script_editor,
                self.scripts_dir.clone(),
                items,
            ) {
                Ok(()) => {
                    self.script_msg = Some(format!("Running {name} on {}", bot.name));
                    self.script_ok = true;
                }
                Err(e) => {
                    self.script_msg = Some(e);
                    self.script_ok = false;
                }
            }
        }
    }

    fn page_items(&mut self, ui: &mut egui::Ui) {
        page_header(
            ui,
            "Items",
            &format!("Embedded items.dat v{} \u{00b7} {} records", self.items_version, self.items.len()),
        );
        ui.horizontal(|ui| {
            text_input(ui, &mut self.items_query, "search id or name");
        });
        ui.add_space(6.0);
        let needle = self.items_query.trim().to_lowercase();
        let height = (ui.available_height() - 40.0).max(240.0);
        ui.horizontal_top(|ui| {
            let list_w = 420.0;
            ui.allocate_ui_with_layout(
                vec2(list_w, height),
                Layout::top_down(Align::LEFT),
                |ui| {
                    ui.set_width(list_w);
                    egui::Frame::new()
                        .fill(PANEL)
                        .stroke(Stroke::new(1.0, BORDER))
                        .inner_margin(8)
                        .show(ui, |ui| {
                    ui.set_min_size(vec2(list_w - 16.0, height));
                    ScrollArea::vertical()
                        .id_salt("item_list")
                        .auto_shrink([false, false])
                        .show(ui, |ui| {
                            let mut shown = 0;
                            for item in &self.items {
                                let hit = needle.is_empty()
                                    || item.name.to_lowercase().contains(&needle)
                                    || item.id.to_string() == needle;
                                if !hit {
                                    continue;
                                }
                                if nav_row(
                                    ui,
                                    self.items_selected == Some(item.id),
                                    &format!("{}  {}", item.id, item.name),
                                    ui.available_width(),
                                )
                                .clicked()
                                {
                                    self.items_selected = Some(item.id);
                                }
                                shown += 1;
                                if shown >= 800 {
                                    break;
                                }
                            }
                            if shown == 0 {
                                ui.label(
                                    RichText::new("No matching items.")
                                        .font(regular(12.0))
                                        .color(MUTED),
                                );
                            }
                        });
                        });
                },
            );
            ui.add_space(8.0);
            ui.vertical(|ui| {
                let right_w = ui.available_width();
                ui.set_width(right_w);
                ui.set_max_width(right_w);
                card(ui, |ui| {
                    match self
                        .items_selected
                        .and_then(|id| self.items.iter().find(|it| it.id == id))
                    {
                        Some(item) => {
                            ui.label(
                                RichText::new(&item.name)
                                    .font(semibold(20.0))
                                    .color(FG),
                            );
                            ui.add_space(4.0);
                            for line in [
                                format!("id: {}", item.id),
                                format!("type: {}", item.item_type),
                                format!("material: {}", item.material),
                                format!("rarity: {}", item.rarity),
                                format!("collision: {}", item.collision),
                                format!("break hits: {}", item.break_hits),
                                format!("grow time: {}", item.grow_time),
                                format!("texture: {}", item.texture),
                            ] {
                                ui.label(RichText::new(line).font(mono(11.5)).color(MUTED));
                            }
                        }
                        None => {
                            ui.label(
                                RichText::new("Select an item to inspect it.")
                                    .font(regular(13.0))
                                    .color(MUTED),
                            );
                        }
                    }
                });
            });
        });
    }

    fn page_settings(&mut self, ui: &mut egui::Ui) {
        page_header(
            ui,
            "Settings",
            "Game-style options. Everything here is stored in aokihub_state.json.",
        );
        let mut save = false;
        let tabs = ["Options", "Account", "Video"];
        self.settings_tab = self.settings_tab.min(tabs.len() - 1);

        egui::Frame::new()
            .fill(PANEL)
            .stroke(Stroke::new(1.0, BORDER))
            .inner_margin(0)
            .show(ui, |ui| {
                ui.set_width(ui.available_width());
                egui::Frame::new()
                    .fill(PANEL2)
                    .inner_margin(Margin::symmetric(16, 10))
                    .show(ui, |ui| {
                        ui.set_width(ui.available_width());
                        ui.label(RichText::new("Settings").font(semibold(15.0)).color(FG));
                    });
                ui.horizontal(|ui| {
                    for (i, name) in tabs.iter().enumerate() {
                        let selected = self.settings_tab == i;
                        let resp = ui.add(
                            egui::Button::new(
                                RichText::new(*name)
                                    .font(if selected { semibold(12.5) } else { regular(12.5) })
                                    .color(if selected { FG } else { MUTED }),
                            )
                            .fill(if selected { PANEL } else { PANEL2 })
                            .stroke(Stroke::NONE)
                            .corner_radius(0)
                            .min_size(vec2(130.0, 32.0)),
                        )
                        .on_hover_cursor(CursorIcon::PointingHand);
                        if resp.clicked() {
                            self.settings_tab = i;
                        }
                    }
                });
                ui.painter().hline(
                    ui.min_rect().x_range(),
                    ui.cursor().top(),
                    Stroke::new(1.0, BORDER),
                );
                egui::Frame::new()
                    .inner_margin(Margin::symmetric(16, 14))
                    .show(ui, |ui| {
                        ui.set_width(ui.available_width());
                        ui.set_min_height(300.0);
                        match self.settings_tab {
                            0 => {
                                setting_row(
                                    ui,
                                    "Growtopia server messages",
                                    "Show the raw server pane next to the session log on the Bots page.",
                                    |ui| {
                                        ui.checkbox(&mut self.settings.show_server_log, "");
                                    },
                                );
                                setting_row(
                                    ui,
                                    "Follow logs",
                                    "Auto-scroll both log panes to the newest line.",
                                    |ui| {
                                        ui.checkbox(&mut self.log_follow, "");
                                    },
                                );
                            }
                            1 => {
                                setting_row(
                                    ui,
                                    "Display name",
                                    "Shown in the top bar next to aokihub.",
                                    |ui| {
                                        text_input(ui, &mut self.settings_nick, "your name");
                                    },
                                );
                                setting_row(
                                    ui,
                                    "Bots",
                                    "Accounts stored with GrowID/password or a provider ltoken.",
                                    |ui| {
                                        ui.label(
                                            RichText::new(format!(
                                                "{} saved \u{00b7} {} online",
                                                self.bot_mgr.bots.len(),
                                                self.bot_mgr.online()
                                            ))
                                            .font(mono(11.5))
                                            .color(MUTED),
                                        );
                                    },
                                );
                                ui.add_space(4.0);
                                for line in [
                                    format!("state: {}", self.state_file.to_string_lossy()),
                                    format!("scripts: {}", self.scripts_dir.to_string_lossy()),
                                    format!("items: {} records", self.items.len()),
                                ] {
                                    ui.label(RichText::new(line).font(mono(10.5)).color(FAINT));
                                }
                            }
                            _ => {
                                setting_row(
                                    ui,
                                    "Interface scale",
                                    "Scales every page. 1.0 is the default.",
                                    |ui| {
                                        ui.add(
                                            egui::Slider::new(&mut self.settings.ui_scale, 0.8..=1.5)
                                                .fixed_decimals(2)
                                                .show_value(true),
                                        );
                                    },
                                );
                                setting_row(ui, "Reset scale", "Back to 100%.", |ui| {
                                    if btn(ui, "Reset", false).clicked() {
                                        self.settings.ui_scale = 1.0;
                                    }
                                });
                            }
                        }
                    });
                egui::Frame::new()
                    .inner_margin(Margin::symmetric(16, 10))
                    .show(ui, |ui| {
                        ui.set_width(ui.available_width());
                        ui.horizontal(|ui| {
                            if let Some(msg) = &self.settings_msg {
                                ui.label(RichText::new(msg).font(regular(12.0)).color(OK));
                            }
                            ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                                if btn(ui, "Save settings", true).clicked() {
                                    save = true;
                                }
                            });
                        });
                    });
            });

        if save {
            self.nickname = self.settings_nick.trim().to_string();
            self.settings.follow_log = self.log_follow;
            self.save_state();
            self.settings_msg = Some("Settings saved.".into());
        }
    }

    fn page_about(&mut self, ui: &mut egui::Ui) {
        let subtitle = format!(
            "aokihub v{} \u{00b7} Growtopia bot login and Lua scripting.",
            env!("CARGO_PKG_VERSION")
        );
        page_header(ui, "About", &subtitle);
        card(ui, |ui| {
            ui.label(
                RichText::new(
                    "Bots log in with GrowID + password or a provider ltoken through the real \
                     server_data.php endpoint and keep one ENet session open per account. Lua \
                     scripts run in a sandbox and act only through the selected bot's session: \
                     say, warp, punch, place and move. Passwords and tokens are redacted from \
                     session logs.",
                )
                .font(regular(13.0))
                .color(MUTED),
            );
            ui.add_space(8.0);
            ui.label(
                RichText::new("Script API: bot, getBot, getWorld, getTile, isWalkable, getInfo, sleep, after, every, file, print.")
                    .font(mono(11.0))
                    .color(FAINT),
            );
        });
        ui.add_space(8.0);
        card(ui, |ui| {
            ui.label(RichText::new("License").font(semibold(13.0)).color(FG));
            ui.add_space(4.0);
            ui.label(
                RichText::new(include_str!("../assets/LICENSE.aokihub"))
                    .font(mono(10.5))
                    .color(FAINT),
            );
        });
    }
}

// ------------------------------ world view --------------------------------

/// A quiet grid used as a skeleton while no bot/map is available.
fn skeleton_world(ui: &mut egui::Ui, height: f32) {
    let (rect, _) = ui.allocate_exact_size(
        vec2(ui.available_width().max(200.0), height),
        Sense::hover(),
    );
    let p = ui.painter_at(rect);
    p.rect_filled(rect, 0.0, INSET);
    p.rect_stroke(
        rect,
        0.0,
        Stroke::new(1.0, BORDER),
        egui::StrokeKind::Inside,
    );
    let grid = Color32::from_rgba_unmultiplied(34, 38, 44, 170);
    let step = 32.0;
    let mut x = rect.left() + step;
    while x < rect.right() {
        p.line_segment(
            [pos2(x, rect.top() + 1.0), pos2(x, rect.bottom() - 1.0)],
            Stroke::new(1.0, grid),
        );
        x += step;
    }
    let mut y = rect.top() + step;
    while y < rect.bottom() {
        p.line_segment(
            [pos2(rect.left() + 1.0, y), pos2(rect.right() - 1.0, y)],
            Stroke::new(1.0, grid),
        );
        y += step;
    }
    p.text(
        rect.center(),
        Align2::CENTER_CENTER,
        "World preview appears after login.",
        regular(12.5),
        FAINT,
    );
}

/// Paints the bot's authoritative map and returns a clicked tile.
fn draw_world(ui: &mut egui::Ui, bot: &Bot, height: f32) -> Option<(i32, i32)> {
    let height = height.max(96.0);
    let (rect, response) = ui.allocate_exact_size(
        vec2(ui.available_width().max(200.0), height),
        Sense::click(),
    );
    let painter = ui.painter_at(rect);
    painter.rect_filled(rect, 0.0, INSET);
    painter.rect_stroke(
        rect,
        0.0,
        Stroke::new(1.0, BORDER),
        egui::StrokeKind::Inside,
    );

    let Some(map) = &bot.map else {
        painter.text(
            rect.center(),
            Align2::CENTER_CENTER,
            "No map yet. Connect and enter a world.",
            regular(13.0),
            FAINT,
        );
        return None;
    };
    if map.width <= 0 || map.height <= 0 {
        return None;
    }

    let pad = 6.0;
    let inner = rect.shrink(pad);
    let cell = (inner.width() / map.width as f32)
        .min(inner.height() / map.height as f32)
        .max(1.0);
    let origin = pos2(
        inner.center().x - cell * map.width as f32 / 2.0,
        inner.center().y - cell * map.height as f32 / 2.0,
    );

    if (map.width * map.height) <= 24_000 {
        for y in 0..map.height {
            for x in 0..map.width {
                let tile = &map.tiles[(y * map.width + x) as usize];
                let color = if tile.fg == 0 && tile.bg == 0 {
                    Color32::from_rgb(14, 16, 20)
                } else {
                    let n = tile.fg as u32;
                    Color32::from_rgb(
                        (40 + (n * 37) % 150) as u8,
                        (50 + (n * 61) % 140) as u8,
                        (60 + (n * 97) % 130) as u8,
                    )
                };
                painter.rect_filled(
                    egui::Rect::from_min_size(
                        pos2(origin.x + x as f32 * cell, origin.y + y as f32 * cell),
                        vec2(cell, cell),
                    ),
                    0.0,
                    color,
                );
            }
        }
    }

    // Live player position in pixels -> tile space.
    if let Some((px, py)) = bot.position {
        let cx = origin.x + (px / 32.0) * cell;
        let cy = origin.y + (py / 32.0) * cell;
        painter.circle_filled(pos2(cx, cy), (cell * 0.6).max(3.0), Color32::WHITE);
    }

    if response.clicked() {
        if let Some(pointer) = response.interact_pointer_pos() {
            let tx = ((pointer.x - origin.x) / cell).floor() as i32;
            let ty = ((pointer.y - origin.y) / cell).floor() as i32;
            if tx >= 0 && ty >= 0 && tx < map.width && ty < map.height {
                return Some((tx, ty));
            }
        }
    }
    None
}

// ------------------------------- helpers ---------------------------------

fn find_app_dir() -> PathBuf {
    if let Ok(exe) = std::env::current_exe() {
        if let Some(dir) = exe.parent() {
            let mut cur = Some(dir);
            while let Some(d) = cur {
                if d.join("pack.json").exists() || d.join("scripts").exists() {
                    return d.to_path_buf();
                }
                if d.file_name().map(|n| n == "target").unwrap_or(false) {
                    break;
                }
                cur = d.parent();
            }
        }
    }
    let manifest = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
    if manifest.exists() {
        return manifest;
    }
    std::env::current_dir().unwrap_or_else(|_| PathBuf::from("."))
}

fn install_style(ctx: &egui::Context) {
    ctx.set_theme(egui::Theme::Dark);
    let mut v = egui::Visuals::dark();
    v.panel_fill = BG;
    v.window_fill = PANEL;
    v.extreme_bg_color = PANEL2;
    v.faint_bg_color = Color32::from_rgb(16, 16, 20);
    v.selection.bg_fill = Color32::WHITE;
    v.selection.stroke = Stroke::new(1.0, Color32::WHITE);
    v.hyperlink_color = Color32::WHITE;

    let w = &mut v.widgets;
    w.noninteractive.bg_fill = PANEL;
    w.noninteractive.weak_bg_fill = PANEL;
    w.noninteractive.bg_stroke = Stroke::new(1.0, BORDER);
    w.noninteractive.fg_stroke = Stroke::new(1.0, MUTED);
    w.inactive.bg_fill = PANEL2;
    w.inactive.weak_bg_fill = PANEL2;
    w.inactive.bg_stroke = Stroke::new(1.0, BORDER);
    w.inactive.fg_stroke = Stroke::new(1.0, FG);
    w.inactive.corner_radius = 0.into();
    w.hovered.bg_fill = Color32::from_rgb(36, 36, 36);
    w.hovered.weak_bg_fill = Color32::from_rgb(36, 36, 36);
    w.hovered.bg_stroke = Stroke::new(1.0, Color32::from_rgb(90, 90, 90));
    w.hovered.fg_stroke = Stroke::new(1.0, FG);
    w.hovered.corner_radius = 0.into();
    w.active.bg_fill = Color32::from_rgb(45, 45, 45);
    w.active.weak_bg_fill = Color32::from_rgb(45, 45, 45);
    w.active.bg_stroke = Stroke::new(1.0, Color32::WHITE);
    w.active.fg_stroke = Stroke::new(1.0, Color32::WHITE);
    w.active.corner_radius = 0.into();
    w.open = w.inactive;

    ctx.set_visuals_of(egui::Theme::Dark, v);
    ctx.all_styles_mut(|style| {
        style.spacing.item_spacing = vec2(8.0, 7.0);
        style.spacing.button_padding = vec2(12.0, 5.0);
        style.spacing.interact_size.y = 26.0;
        style.text_styles.insert(egui::TextStyle::Body, regular(13.5));
        style.text_styles.insert(egui::TextStyle::Button, semibold(12.5));
        style.text_styles.insert(egui::TextStyle::Small, regular(11.0));
        style.text_styles.insert(egui::TextStyle::Monospace, mono(12.5));
        style.text_styles.insert(egui::TextStyle::Heading, semibold(22.0));
    });
}

/// A Growtopia-style settings row: label and hint on the left, control on the
/// right.
fn setting_row(
    ui: &mut egui::Ui,
    label: &str,
    hint: &str,
    add: impl FnOnce(&mut egui::Ui),
) {
    ui.horizontal(|ui| {
        ui.vertical(|ui| {
            ui.label(RichText::new(label).font(semibold(13.0)).color(FG));
            ui.label(RichText::new(hint).font(regular(11.5)).color(FAINT));
        });
        ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
            add(ui);
        });
    });
    ui.add_space(6.0);
}

fn page_header(ui: &mut egui::Ui, title: &str, subtitle: &str) {
    ui.label(RichText::new(title).font(semibold(29.0)).color(FG));
    ui.add_space(2.0);
    ui.label(RichText::new(subtitle).font(regular(14.0)).color(MUTED));
    ui.add_space(12.0);
}

fn card<R>(ui: &mut egui::Ui, add: impl FnOnce(&mut egui::Ui) -> R) -> R {
    egui::Frame::new()
        .fill(PANEL)
        .stroke(Stroke::new(1.0, BORDER))
        .inner_margin(14)
        .show(ui, |ui| {
            ui.set_width(ui.available_width());
            add(ui)
        })
        .inner
}

/// One scrolling log pane with a small caption and an optional filter.
fn log_list(
    ui: &mut egui::Ui,
    id: &str,
    title: &str,
    lines: &[String],
    filter: &str,
    follow: bool,
    empty: &str,
    max_height: f32,
) {
    ui.label(RichText::new(title).font(semibold(11.0)).color(MUTED));
    let needle = filter.to_lowercase();
    ScrollArea::vertical()
        .id_salt(id)
        .stick_to_bottom(follow)
        .max_height(max_height)
        .auto_shrink([false, false])
        .show(ui, |ui| {
            let mut shown = 0;
            for line in lines.iter().rev().take(400).rev() {
                if !needle.is_empty() && !line.to_lowercase().contains(&needle) {
                    continue;
                }
                ui.label(RichText::new(line).font(mono(10.5)).color(MUTED));
                shown += 1;
            }
            if shown == 0 {
                ui.label(RichText::new(empty).font(regular(11.5)).color(FAINT));
            }
        });
}

/// Hand-painted button with animated hover fill, press offset and cursor
/// feedback; accent buttons use the inverted white style.
fn btn(ui: &mut egui::Ui, text: &str, accent: bool) -> egui::Response {
    let galley = ui
        .painter()
        .layout_no_wrap(text.to_string(), semibold(12.0), Color32::WHITE);
    let size = vec2(galley.size().x + 24.0, 30.0);
    let (rect, resp) = ui.allocate_exact_size(size, Sense::click());
    let resp = resp.on_hover_cursor(CursorIcon::PointingHand);
    let t = ui
        .ctx()
        .animate_bool_with_time(resp.id.with("hover"), resp.hovered(), 0.10);
    let p = ui.painter_at(rect);
    let fill = if accent {
        lerp_color(Color32::WHITE, Color32::from_rgb(214, 214, 214), t)
    } else {
        lerp_color(PANEL2, Color32::from_rgb(46, 46, 46), t)
    };
    p.rect_filled(rect, 0.0, fill);
    if !accent {
        p.rect_stroke(
            rect,
            0.0,
            Stroke::new(
                1.0,
                lerp_color(BORDER, Color32::from_rgb(104, 104, 104), t),
            ),
            egui::StrokeKind::Inside,
        );
    }
    let press = if resp.is_pointer_button_down_on() {
        1.0
    } else {
        0.0
    };
    p.text(
        rect.center() + vec2(0.0, press),
        Align2::CENTER_CENTER,
        text,
        semibold(12.0),
        if accent { Color32::BLACK } else { FG },
    );
    resp
}

fn text_input(ui: &mut egui::Ui, value: &mut String, hint: &str) -> egui::Response {
    ui.add(
        egui::TextEdit::singleline(value)
            .hint_text(hint)
            .font(regular(13.0))
            .text_color(FG)
            .margin(Margin::symmetric(8, 6)),
    )
}

fn compact_input(
    ui: &mut egui::Ui,
    value: &mut String,
    hint: &str,
    width: f32,
) -> egui::Response {
    ui.add(
        egui::TextEdit::singleline(value)
            .hint_text(hint)
            .font(regular(12.5))
            .text_color(FG)
            .margin(Margin::symmetric(7, 4))
            .desired_width(width),
    )
}

fn small_label(ui: &mut egui::Ui, text: &str) {
    ui.label(RichText::new(text).font(semibold(10.0)).color(MUTED));
}

fn nav_row(ui: &mut egui::Ui, selected: bool, label: &str, width: f32) -> egui::Response {
    let h = 26.0;
    let (rect, resp) = ui.allocate_exact_size(vec2(width, h), Sense::click());
    let resp = resp.on_hover_cursor(CursorIcon::PointingHand);
    let t = ui.ctx().animate_bool_with_time(
        resp.id.with("hover"),
        selected || resp.hovered(),
        0.12,
    );
    let p = ui.painter_at(rect);
    if t > 0.0 {
        p.rect_filled(
            rect,
            0.0,
            Color32::from_rgba_unmultiplied(26, 26, 26, (t * 255.0) as u8),
        );
    }
    p.text(
        rect.min + vec2(10.0, h * 0.5),
        Align2::LEFT_CENTER,
        label,
        if selected {
            semibold(12.5)
        } else {
            regular(12.5)
        },
        if selected { FG } else { lerp_color(MUTED, FG, t) },
    );
    resp
}

// ----------------------------- eframe::App --------------------------------

impl eframe::App for App {
    fn ui(&mut self, ui: &mut egui::Ui, _frame: &mut eframe::Frame) {
        let ctx = ui.ctx().clone();
        self.bot_mgr.refresh();
        self.scripts.tick(&mut self.bot_mgr);
        ctx.set_zoom_factor(self.settings.ui_scale);
        ctx.request_repaint_after(Duration::from_millis(300));
        handle_resize(&ctx);

        // Custom borderless title bar: drag anywhere on it, double-click to
        // maximize/restore, and three hand-painted window buttons.
        let is_max = ctx.input(|i| i.viewport().maximized.unwrap_or(false));
        egui::Panel::top("titlebar")
            .exact_size(32.0)
            .frame(egui::Frame::new().fill(PANEL).inner_margin(Margin::ZERO))
            .show_separator_line(false)
            .show(ui, |ui| {
                let (rect, drag) = ui.allocate_exact_size(
                    vec2(ui.available_width(), 32.0),
                    Sense::click_and_drag(),
                );
                if drag.drag_started() {
                    ctx.send_viewport_cmd(ViewportCommand::StartDrag);
                }
                if drag.double_clicked() {
                    ctx.send_viewport_cmd(ViewportCommand::Maximized(!is_max));
                }
                let title = if self.nickname.is_empty() {
                    "aokihub".to_string()
                } else {
                    format!("aokihub  \u{00b7}  {}", self.nickname)
                };
                ui.painter().text(
                    rect.left_center() + vec2(14.0, 0.0),
                    Align2::LEFT_CENTER,
                    title,
                    semibold(12.5),
                    MUTED,
                );

                let w = 40.0;
                let h = rect.height();
                let close_rect =
                    egui::Rect::from_min_size(pos2(rect.right() - w, rect.top()), vec2(w, h));
                let max_rect = close_rect.translate(vec2(-w, 0.0));
                let min_rect = max_rect.translate(vec2(-w, 0.0));
                if chrome_button(ui, min_rect, ChromeButton::Minimize).clicked() {
                    ctx.send_viewport_cmd(ViewportCommand::Minimized(true));
                }
                if chrome_button(
                    ui,
                    max_rect,
                    if is_max {
                        ChromeButton::Restore
                    } else {
                        ChromeButton::Maximize
                    },
                )
                .clicked()
                {
                    ctx.send_viewport_cmd(ViewportCommand::Maximized(!is_max));
                }
                if chrome_button(ui, close_rect, ChromeButton::Close).clicked() {
                    ctx.send_viewport_cmd(ViewportCommand::Close);
                }
            });

        egui::Panel::top("nav")
            .exact_size(42.0)
            .frame(
                egui::Frame::new()
                    .fill(BG)
                    .inner_margin(Margin::symmetric(14, 0)),
            )
            .show_separator_line(false)
            .show(ui, |ui| {
                ui.horizontal_centered(|ui| {
                    for page in Page::ALL {
                        if tab_button(ui, page.title(), self.page == page).clicked() {
                            self.page = page;
                        }
                    }
                    ui.with_layout(Layout::right_to_left(Align::Center), |ui| {
                        ui.label(
                            RichText::new(format!(
                                "{} online / {} bots",
                                self.bot_mgr.online(),
                                self.bot_mgr.bots.len()
                            ))
                            .font(mono(11.0))
                            .color(MUTED),
                        );
                    });
                });
            });

        egui::CentralPanel::default()
            .frame(
                egui::Frame::new()
                    .fill(BG)
                    .inner_margin(Margin::symmetric(22, 16)),
            )
            .show(ui, |ui| match self.page {
                Page::Main => self.page_main(ui),
                Page::Scripts => self.page_scripts(ui),
                Page::Items => self.page_items(ui),
                Page::Settings => self.page_settings(ui),
                Page::About => self.page_about(ui),
            });

        // Toast feedback: slides up and fades out over three seconds.
        if let Some((msg, at)) = self.toast.clone() {
            let age = at.elapsed().as_secs_f32();
            if age > 3.0 {
                self.toast = None;
            } else {
                let fade = if age < 0.15 {
                    age / 0.15
                } else if age > 2.5 {
                    ((3.0 - age) / 0.5).clamp(0.0, 1.0)
                } else {
                    1.0
                };
                egui::Area::new(egui::Id::new("toast"))
                    .order(egui::Order::Foreground)
                    .anchor(
                        Align2::RIGHT_BOTTOM,
                        vec2(-20.0, -18.0 + (1.0 - fade) * 10.0),
                    )
                    .show(&ctx, |ui| {
                        egui::Frame::new()
                            .fill(Color32::from_rgba_unmultiplied(26, 26, 26, (fade * 250.0) as u8))
                            .stroke(Stroke::new(
                                1.0,
                                Color32::from_rgba_unmultiplied(96, 96, 96, (fade * 255.0) as u8),
                            ))
                            .inner_margin(Margin::symmetric(14, 9))
                            .show(ui, |ui| {
                                ui.label(
                                    RichText::new(&msg)
                                        .font(regular(12.5))
                                        .color(Color32::from_rgba_unmultiplied(
                                            255,
                                            255,
                                            255,
                                            (fade * 255.0) as u8,
                                        )),
                                );
                            });
                    });
                ctx.request_repaint_after(Duration::from_millis(16));
            }
        }

        // `--screenshot`: let the UI settle, ask eframe for the framebuffer,
        // write it as a 24-bit BMP and exit.
        if let Some(path) = self.screenshot.clone() {
            self.frames += 1;
            if self.frames == 20 {
                ctx.request_screenshot(move |img| {
                    let _ = write_bmp(&path, &img);
                });
                ctx.request_repaint();
            } else if self.frames > 45 {
                self.screenshot = None;
                ctx.send_viewport_cmd(ViewportCommand::Close);
            } else {
                ctx.request_repaint();
            }
        }
    }
}

// ------------------------------ custom chrome ------------------------------

#[derive(Clone, Copy)]
enum ChromeButton {
    Minimize,
    Maximize,
    Restore,
    Close,
}

impl ChromeButton {
    fn key(self) -> &'static str {
        match self {
            ChromeButton::Minimize => "min",
            ChromeButton::Maximize => "max",
            ChromeButton::Restore => "restore",
            ChromeButton::Close => "close",
        }
    }
}

/// Hand-painted window button with animated hover fill and cursor feedback.
fn chrome_button(
    ui: &mut egui::Ui,
    rect: egui::Rect,
    kind: ChromeButton,
) -> egui::Response {
    let id = ui.id().with(("chrome", kind.key()));
    let resp = ui
        .interact(rect, id, Sense::click())
        .on_hover_cursor(CursorIcon::PointingHand);
    let t = ui
        .ctx()
        .animate_bool_with_time(id.with("hover"), resp.hovered() || resp.is_pointer_button_down_on(), 0.10);
    let p = ui.painter_at(rect);
    if t > 0.0 {
        let bg = if matches!(kind, ChromeButton::Close) && resp.hovered() {
            Color32::from_rgba_unmultiplied(196, 43, 28, (t * 255.0) as u8)
        } else {
            Color32::from_rgba_unmultiplied(46, 46, 46, (t * 255.0) as u8)
        };
        p.rect_filled(rect, 0.0, bg);
    }
    let c = rect.center();
    let stroke = Stroke::new(1.25, FG);
    match kind {
        ChromeButton::Minimize => {
            p.line_segment([pos2(c.x - 5.0, c.y + 3.0), pos2(c.x + 5.0, c.y + 3.0)], stroke);
        }
        ChromeButton::Maximize => {
            p.rect_stroke(
                egui::Rect::from_center_size(c, vec2(10.0, 10.0)),
                0.0,
                stroke,
                egui::StrokeKind::Inside,
            );
        }
        ChromeButton::Restore => {
            p.rect_stroke(
                egui::Rect::from_center_size(c + vec2(-1.5, -1.5), vec2(8.0, 8.0)),
                0.0,
                stroke,
                egui::StrokeKind::Inside,
            );
            p.rect_stroke(
                egui::Rect::from_center_size(c + vec2(1.5, 1.5), vec2(8.0, 8.0)),
                0.0,
                stroke,
                egui::StrokeKind::Inside,
            );
        }
        ChromeButton::Close => {
            p.line_segment(
                [c + vec2(-4.5, -4.5), c + vec2(4.5, 4.5)],
                stroke,
            );
            p.line_segment(
                [c + vec2(4.5, -4.5), c + vec2(-4.5, 4.5)],
                stroke,
            );
        }
    }
    resp
}

/// Dragging the borderless window's edges sends winit resize requests.
fn handle_resize(ctx: &egui::Context) {
    if ctx.input(|i| i.viewport().maximized.unwrap_or(false)) {
        return;
    }
    let Some(pos) = ctx.pointer_hover_pos() else {
        return;
    };
    let r = ctx.content_rect();
    let e = 6.0;
    let left = pos.x <= r.left() + e;
    let right = pos.x >= r.right() - e;
    let top = pos.y <= r.top() + e;
    let bottom = pos.y >= r.bottom() - e;
    let hit = match (left, right, top, bottom) {
        (true, _, true, _) => (egui::viewport::ResizeDirection::NorthWest, CursorIcon::ResizeNorthWest),
        (_, true, true, _) => (egui::viewport::ResizeDirection::NorthEast, CursorIcon::ResizeNorthEast),
        (true, _, _, true) => (egui::viewport::ResizeDirection::SouthWest, CursorIcon::ResizeSouthWest),
        (_, true, _, true) => (egui::viewport::ResizeDirection::SouthEast, CursorIcon::ResizeSouthEast),
        (true, _, _, _) => (egui::viewport::ResizeDirection::West, CursorIcon::ResizeHorizontal),
        (_, true, _, _) => (egui::viewport::ResizeDirection::East, CursorIcon::ResizeHorizontal),
        (_, _, true, _) => (egui::viewport::ResizeDirection::North, CursorIcon::ResizeVertical),
        (_, _, _, true) => (egui::viewport::ResizeDirection::South, CursorIcon::ResizeVertical),
        _ => return,
    };
    ctx.set_cursor_icon(hit.1);
    if ctx.input(|i| i.pointer.any_pressed()) {
        ctx.send_viewport_cmd(ViewportCommand::BeginResize(hit.0));
    }
}

fn lerp_color(a: Color32, b: Color32, t: f32) -> Color32 {
    let t = t.clamp(0.0, 1.0);
    let mix = |x: u8, y: u8| (x as f32 + (y as f32 - x as f32) * t) as u8;
    Color32::from_rgb(mix(a.r(), b.r()), mix(a.g(), b.g()), mix(a.b(), b.b()))
}

/// Animated top navigation tab with a sliding underline on the active page.
fn tab_button(ui: &mut egui::Ui, label: &str, selected: bool) -> egui::Response {
    let font = if selected { semibold(13.0) } else { regular(13.0) };
    let galley = ui
        .painter()
        .layout_no_wrap(label.to_string(), font.clone(), Color32::WHITE);
    let size = vec2(galley.size().x + 26.0, 34.0);
    let (rect, resp) = ui.allocate_exact_size(size, Sense::click());
    let resp = resp.on_hover_cursor(CursorIcon::PointingHand);
    let t = ui.ctx().animate_bool_with_time(
        ui.id().with(("tab", label)),
        resp.hovered() || selected,
        0.12,
    );
    let p = ui.painter_at(rect);
    if t > 0.0 {
        p.rect_filled(
            rect,
            0.0,
            Color32::from_rgba_unmultiplied(26, 26, 26, (t * 255.0) as u8),
        );
    }
    let color = if selected { FG } else { lerp_color(MUTED, FG, t) };
    p.text(rect.center(), Align2::CENTER_CENTER, label, font, color);
    if selected {
        let y = rect.bottom() - 1.0;
        p.line_segment(
            [
                pos2(rect.center().x - 10.0, y),
                pos2(rect.center().x + 10.0, y),
            ],
            Stroke::new(2.0, FG),
        );
    }
    resp
}

/// Writes an RGBA egui screenshot as a 24-bit bottom-up BMP without extra deps.
fn write_bmp(path: &Path, img: &egui::ColorImage) -> std::io::Result<()> {
    let [w, h] = img.resolution();
    let raw = img.as_raw();
    let row = (w * 3 + 3) & !3;
    let size = 54 + row * h;
    let mut out = Vec::with_capacity(size);
    out.extend_from_slice(b"BM");
    out.extend_from_slice(&(size as u32).to_le_bytes());
    out.extend_from_slice(&0u32.to_le_bytes());
    out.extend_from_slice(&54u32.to_le_bytes());
    out.extend_from_slice(&40u32.to_le_bytes());
    out.extend_from_slice(&(w as i32).to_le_bytes());
    out.extend_from_slice(&(h as i32).to_le_bytes());
    out.extend_from_slice(&1u16.to_le_bytes());
    out.extend_from_slice(&24u16.to_le_bytes());
    out.extend_from_slice(&0u32.to_le_bytes());
    out.extend_from_slice(&((row * h) as u32).to_le_bytes());
    out.extend_from_slice(&2835i32.to_le_bytes());
    out.extend_from_slice(&2835i32.to_le_bytes());
    out.extend_from_slice(&0u32.to_le_bytes());
    out.extend_from_slice(&0u32.to_le_bytes());
    for y in (0..h).rev() {
        let line = &raw[y * w * 4..(y + 1) * w * 4];
        for px in line.chunks_exact(4) {
            out.extend_from_slice(&[px[2], px[1], px[0]]);
        }
        out.resize(out.len() + (row - w * 3), 0);
    }
    std::fs::write(path, out)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn persist_state_round_trips_bot_accounts() {
        let bot = Bot {
            id: 3,
            name: "farm".into(),
            username: "GrowUser".into(),
            password: "secret".into(),
            ltoken: String::new(),
            login_method: "growid".into(),
            server: "growtopia1".into(),
            online: false,
            world: "EXIT".into(),
            level: 1,
            gems: 0,
            x: 0,
            y: 0,
            last: "created".into(),
            status: String::new(),
            logs: Vec::new(),
            server_logs: Vec::new(),
            map: None,
            position: None,
        };
        let state = PersistState {
            nickname: "op".into(),
            settings: Settings::default(),
            bots: vec![bot],
        };
        let text = serde_json::to_string(&state).unwrap();
        let back: PersistState = serde_json::from_str(&text).unwrap();
        assert_eq!(back.bots.len(), 1);
        assert_eq!(back.bots[0].username, "GrowUser");
        assert_eq!(back.nickname, "op");
        assert!(back.settings.show_server_log);
    }

    #[test]
    fn draft_validation_requires_the_selected_methods_secret() {
        let mut draft = AccountDraft::empty();
        assert!(draft.validate().is_err());
        draft.user = "name".into();
        draft.pass = "pw".into();
        assert!(draft.validate().is_ok());
        draft.method = "provider_token".into();
        assert!(draft.validate().is_err());
        draft.token = "ltoken".into();
        assert!(draft.validate().is_ok());
    }

    #[test]
    fn page_keys_round_trip() {
        for page in Page::ALL {
            assert_eq!(Page::from_key(page.title()), Some(page));
        }
    }
}
