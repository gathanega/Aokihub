//! Headless Growtopia client.
//!
//! One [`Session`] owns one ENet peer and one bot account. It talks to the real
//! Growtopia login endpoint with the same text protocol the game client uses,
//! then keeps the ENet connection alive and forwards `say` / `warp` commands.
//! Everything runs inside the app process: no Growtopia.exe, no proxy and no
//! hosts-file edits.
//!
//! The wire format lives in [`super::protocol`] and is shared with the AokiProxy
//! protocol implementation (variant lists, game packets, text packets).

use std::net::{SocketAddr, ToSocketAddrs, UdpSocket};
use std::sync::mpsc::{self, Sender};
use std::sync::{Arc, Mutex};
use std::thread::{self, JoinHandle};
use std::time::{Duration, Instant};

use rusty_enet as enet;

use crate::storage::redact_log_line;

use super::protocol::{
    GamePacketType, GameUpdatePacket, Message, MessageType, Variant, VariantList,
    game_packet::PacketFlags, message::encode_text, text::TextPacket,
};

/// Growtopia protocol number used by the current AokiProxy build.
/// Protocol and client version accepted by the current official login service.
/// These values must match the live client build; older 5.40/225 packets are
/// rejected by the current login gateway before credentials are evaluated.
pub const PROTOCOL: u32 = 227;
/// Client version string sent in the login text packet.
pub const GAME_VERSION: &str = "5.60";
/// User agent the retail PC client sends to `server_data.php`.
pub const USER_AGENT: &str = "UbiServices_SDK_2022.Release.9_PC64_ansi_static";

const MAX_LOG: usize = 600;

#[derive(Clone, Debug)]
pub struct Account {
    pub id: u32,
    pub name: String,
    pub username: String,
    pub password: String,
    pub ltoken: String,
    /// `growtopia1` or `growtopia2`.
    pub server: String,
    /// Authentication mode persisted by the account manager.
    pub login_method: String,
}

impl Account {
    fn login_packet(&self, meta: &str, handoff: Option<&Handoff>) -> String {
        // The official client sends a complete clientData payload. Keep the
        // non-secret device values stable per installation so the gateway sees
        // a consistent client identity, but never log this payload.
        let mut login = String::new();
        // Provider sessions use ltoken on the main login connection. GrowID
        // sessions send the full credential payload as required by the direct
        // GrowID flow; the selected mode remains authoritative.
        if handoff.is_none() && self.login_method == "provider_token" {
            login.push_str(&format!("protocol|{PROTOCOL}\n"));
            login.push_str(&format!("ltoken|{}\n", self.ltoken.trim()));
            login.push_str("platformID|15,1,0\n");
            login.push_str("adc|1\n");
            return login;
        }

        let login_name = handoff
            .map(|value| value.growid.as_str())
            .filter(|value| !value.is_empty())
            .unwrap_or_else(|| self.username.trim());
        login.push_str(&format!("tankIDName|{login_name}\n"));
        login.push_str(&format!("tankIDPass|{}\n", self.password));
        login.push_str(&format!("requestedName|{}\n", self.username.trim()));
        login.push_str("f|1\n");
        login.push_str(&format!("protocol|{PROTOCOL}\n"));
        login.push_str(&format!("game_version|{GAME_VERSION}\n"));
        login.push_str("fz|18274296\n");
        login.push_str("cbits|1536\n");
        login.push_str("hash2|-332772458\n");
        login.push_str("vid|\n");
        login.push_str("aid|\n");
        login.push_str("gid|\n");
        login.push_str(&format!("meta|{}\n", meta.trim()));
        login.push_str("rid|025B42980AFB659E0394C846233653FF\n");
        login.push_str("platformID|15,1,0\n");
        login.push_str("deviceVersion|0\n");
        login.push_str("country|us\n");
        login.push_str("hash|381621508\n");
        login.push_str("mac|74:d4:dd:6c:24:e1\n");
        if let Some(handoff) = handoff {
            login.push_str(&format!("user|{}\n", handoff.user));
            login.push_str(&format!("token|{}\n", handoff.token));
            login.push_str(&format!("doorID|{}\n", handoff.door_id));
        }
        login.push_str("wk|788E366E74D2D098398A35C3F6360DDA\n");
        login.push_str("fhash|-716928004\n");
        login.push_str("GDPR|2\n");
        login.push_str("player_age|25\n");
        login.push_str("category|_16\n");
        login.push_str("totalPlaytime|0\n");
        login.push_str("klv|0\n");
        login.push_str(&format!(
            "lmode|{}\n",
            handoff.map(|h| h.lmode).unwrap_or(0)
        ));
        login.push_str("reconnect|1\n");
        login.push_str("FCMToken|\n");
        if let Some(handoff) = handoff {
            login.push_str(&format!("UUIDToken|{}\n", handoff.uuid_token));
            login.push_str(&format!("aat|0\n"));
        }
        login
    }
}

#[derive(Clone, Debug, Default)]
struct Handoff {
    user: String,
    token: String,
    growid: String,
    uuid_token: String,
    door_id: String,
    lmode: i64,
}

#[derive(Clone, Debug)]
struct Target {
    addr: SocketAddr,
    /// Sub-server token from `OnSendToServer`; empty for the main login.
    token: String,
    /// Values returned by the login gateway for the game-server handoff.
    handoff: Option<Handoff>,
    /// Login metadata returned by server_data.php for the main target.
    meta: String,
    label: String,
}

#[derive(Clone, Debug)]
pub struct SessionState {
    pub status: String,
    pub detail: String,
    pub world: String,
    pub level: u32,
    pub gems: u32,
    pub online: bool,
    pub server: String,
    /// Our player's net id once the world says `SendMapData`.
    pub my_id: Option<i32>,
    pub map: Option<super::world::WorldSnapshot>,
    /// Pixel position reported by the local spawn/state packets.
    pub position: Option<(f32, f32)>,
    pub log: Vec<String>,
    /// Raw Growtopia server messages (console, overlays, dialogs, calls).
    pub server_log: Vec<String>,
}

impl Default for SessionState {
    fn default() -> Self {
        Self {
            status: "idle".into(),
            detail: "not connected".into(),
            world: "EXIT".into(),
            level: 1,
            gems: 0,
            online: false,
            server: String::new(),
            my_id: None,
            map: None,
            position: None,
            log: Vec::new(),
            server_log: Vec::new(),
        }
    }
}

#[derive(Debug)]
pub enum Command {
    Say(String),
    Warp(String),
    /// Send a `TileChangeRequest` to punch the tile at `(x, y)`.
    Punch(i32, i32),
    /// Send a `TileChangeRequest` with the PLACE flag to place `item` at `(x, y)`.
    Place(i32, i32, u32),
    /// Move the headless player to a tile selected in the live world renderer.
    Teleport(i32, i32),
    /// Send a `PingReply` so the server keeps the peer alive.
    Pong(i32),
    Stop,
}
pub struct Session {
    pub state: Arc<Mutex<SessionState>>,
    tx: Sender<Command>,
    handle: Option<JoinHandle<()>>,
}

impl Session {
    /// Starts the login thread. The worker logs in as soon as the app has an
    /// account (`GrowID/password` or `ltoken`); without on-demand network
    /// access the session stays offline and says so.
    pub fn start(account: Account) -> Self {
        let state = Arc::new(Mutex::new(SessionState::default()));
        let (tx, rx) = mpsc::channel();
        let shared = state.clone();
        let handle = thread::Builder::new()
            .name(format!("gt-{}", account.name))
            .spawn(move || run(account, shared, rx))
            .ok();
        Self { state, tx, handle }
    }

    pub fn send(&self, command: Command) {
        let _ = self.tx.send(command);
    }

    pub fn stop(&self) {
        let _ = self.tx.send(Command::Stop);
    }
}

impl Drop for Session {
    fn drop(&mut self) {
        self.stop();
        self.handle.take();
    }
}

fn run(account: Account, state: Arc<Mutex<SessionState>>, rx: mpsc::Receiver<Command>) {
    set_status(&state, "connecting", "trying login servers", false);
    log(&state, format!("account '{}' starting", account.name));

    let mut candidates = match fetch_server_targets(&account) {
        Ok(targets) => targets,
        Err(err) => {
            log(&state, format!("login servers unavailable: {err}"));
            set_status(&state, "login failed", &err, false);
            return;
        }
    };

    // Try the resolved servers in order. A server is considered unsuccessful
    // when ENet cannot connect, disconnects before authentication, or does not
    // complete login before the session timeout. Only after all candidates fail
    // do we expose the final `login failed` state to the dashboard.
    let mut candidate_index = 0usize;
    'candidates: loop {
        if candidate_index >= candidates.len() {
            let detail = "all login servers failed";
            log(&state, detail);
            set_status(&state, "login failed", detail, false);
            return;
        }

        let mut target = candidates[candidate_index].clone();
        log(
            &state,
            format!(
                "trying login server {} ({}:{})",
                target.label,
                target.addr.ip(),
                target.addr.port()
            ),
        );

        loop {
            match pump(&account, &target, &state, &rx) {
                Flow::Stop => return,
                Flow::Reconnect(next) => {
                    log(&state, format!("hopping to {}", next.label));
                    target = next;
                }
                Flow::Ended => {
                    set_status(&state, "offline", "connection closed", false);
                    return;
                }
                Flow::Retry => {
                    log(
                        &state,
                        format!("{} failed; trying the next login server", target.label),
                    );
                    candidate_index += 1;
                    continue 'candidates;
                }
                Flow::Resync => match fetch_server_targets(&account) {
                    Ok(fresh) => {
                        candidates = fresh;
                        candidate_index = 0;
                        continue 'candidates;
                    }
                    Err(err) => {
                        log(&state, format!("re-login failed: {err}"));
                        set_status(&state, "login failed", &err, false);
                        return;
                    }
                },
            }
        }
    }
}

enum Flow {
    Stop,
    Reconnect(Target),
    Ended,
    /// The current login server failed before authentication completed.
    Retry,
    /// The login server told us to hop but the reply was unusable: ask
    /// `server_data.php` for a fresh main server.
    Resync,
}

/// Accepts a new packet into the bot's world: keeps one ENet host alive until
/// the peer closes or the session is stopped.
fn pump(
    account: &Account,
    target: &Target,
    state: &Arc<Mutex<SessionState>>,
    rx: &mpsc::Receiver<Command>,
) -> Flow {
    let socket = match UdpSocket::bind("0.0.0.0:0") {
        Ok(socket) => socket,
        Err(err) => {
            set_status(
                state,
                "connecting",
                &format!("server attempt failed: bind: {err}"),
                false,
            );
            return Flow::Retry;
        }
    };
    let mut host = match enet::Host::new(
        socket,
        enet::HostSettings {
            peer_limit: 1,
            channel_limit: 2,
            compressor: Some(Box::new(enet::RangeCoder::new())),
            checksum: Some(Box::new(enet::crc32)),
            using_new_packet: true,
            ..Default::default()
        },
    ) {
        Ok(host) => host,
        Err(_) => {
            set_status(
                state,
                "connecting",
                "server attempt failed: could not create ENet host",
                false,
            );
            return Flow::Retry;
        }
    };

    if host.connect(target.addr, 2, 0).is_err() {
        set_status(
            state,
            "connecting",
            "server attempt failed: no free ENet peer",
            false,
        );
        return Flow::Retry;
    }

    lock(state, |s| {
        s.server = target.label.clone();
        s.online = false;
        s.status = "connecting".into();
        s.detail = format!("connecting to {}", target.addr);
    });

    let mut connected = false;
    let mut login_sent = false;
    let mut login_rejected = false;
    let mut connected_at = Instant::now();
    let mut login_started: Option<Instant> = None;
    let mut authenticated = false;
    let mut next: Option<Target> = None;
    let mut stop = false;
    let mut requested_world = String::new();
    let mut my_net_id: Option<i32> = None;
    let mut resync = false;

    while !stop {
        // window / Lua commands
        while let Ok(command) = rx.try_recv() {
            match command {
                Command::Stop => {
                    stop = true;
                }
                Command::Say(text) => {
                    if connected && login_sent {
                        send_text(
                            &mut host,
                            MessageType::GenericText,
                            &format!("action|input\n|text|{text}\n"),
                        );
                        log(state, format!("say: {text}"));
                    } else {
                        log(state, "say ignored: not logged in");
                    }
                }
                Command::Warp(world) => {
                    let world = world.trim().to_ascii_uppercase();
                    if world.is_empty() {
                        continue;
                    }
                    if connected && login_sent {
                        requested_world = world.clone();
                        send_text(
                            &mut host,
                            MessageType::GameMessage,
                            &format!("action|join_request\nname|{world}\ninvitedWorld|0\n"),
                        );
                        lock(state, |s| {
                            s.world = world.clone();
                            s.detail = format!("joining {world}");
                        });
                        log(state, format!("join request: {world}"));
                    } else {
                        log(state, "warp ignored: not logged in");
                    }
                }
                Command::Punch(x, y) => {
                    if connected && login_sent && my_net_id.is_some() {
                        let mut pkt = GameUpdatePacket::new_packet(
                            GamePacketType::TileChangeRequest,
                            my_net_id.unwrap_or(-1),
                            x,
                            y,
                            PacketFlags::PUNCH,
                        );
                        pkt.vec_x = x as f32 * 32.0;
                        pkt.vec_y = y as f32 * 32.0;
                        send_game(&mut host, &pkt);
                        lock(state, |s| s.detail = format!("punching {x},{y}"));
                        log(state, format!("punch {x},{y}"));
                    } else {
                        log(state, "punch ignored: not in a world");
                    }
                }
                Command::Place(x, y, item) => {
                    if connected && login_sent && my_net_id.is_some() {
                        let pkt = place_packet(my_net_id.unwrap_or(-1), x, y, item);
                        send_game(&mut host, &pkt);
                        lock(state, |s| {
                            s.detail = format!("placing {item} at {x},{y}")
                        });
                        log(state, format!("place {item} at {x},{y}"));
                    } else {
                        log(state, "place ignored: not in a world");
                    }
                }
                Command::Teleport(x, y) => {
                    if connected && login_sent && my_net_id.is_some() {
                        let mut pkt = GameUpdatePacket::new_packet(
                            GamePacketType::State,
                            my_net_id.unwrap_or(-1),
                            -1,
                            -1,
                            PacketFlags::WALK | PacketFlags::STANDING,
                        );
                        pkt.vec_x = x as f32 * 32.0;
                        pkt.vec_y = y as f32 * 32.0;
                        send_game(&mut host, &pkt);
                        lock(state, |s| s.detail = format!("teleporting to {x},{y}"));
                        log(state, format!("tile teleport {x},{y}"));
                    } else {
                        log(state, "tile teleport ignored: not in a world");
                    }
                }
                Command::Pong(id) => {
                    if connected && login_sent {
                        let mut pkt = GameUpdatePacket::new_packet(
                            GamePacketType::PingReply,
                            my_net_id.unwrap_or(-1),
                            0,
                            0,
                            PacketFlags::empty(),
                        );
                        pkt.int_x = id;
                        send_game(&mut host, &pkt);
                    }
                }
            }
        }
        if stop {
            break;
        }

        loop {
            let event = match host.service() {
                Ok(Some(event)) => event,
                Ok(None) => break,
                Err(err) => {
                    log(state, format!("ENet: {err}"));
                    if !authenticated {
                        set_status(
                            state,
                            "connecting",
                            "server attempt failed: socket error",
                            false,
                        );
                        return Flow::Retry;
                    }
                    set_status(state, "offline", "socket error", false);
                    return Flow::Ended;
                }
            };
            match event {
                enet::Event::Connect { peer, .. } => {
                    connected = true;
                    connected_at = Instant::now();
                    let _ = peer;
                    set_status(
                        state,
                        "connected",
                        "ENet connected, waiting for hello",
                        false,
                    );
                }
                enet::Event::Disconnect { .. } => {
                    log(state, "server closed the connection");
                    if !authenticated {
                        set_status(
                            state,
                            "connecting",
                            "server attempt failed: disconnected before login",
                            false,
                        );
                        return Flow::Retry;
                    }
                    set_status(state, "offline", "server disconnected", false);
                    return Flow::Ended;
                }
                enet::Event::Receive {
                    peer,
                    channel_id,
                    packet,
                } => {
                    let data = packet.data();
                    match Message::decode(data) {
                        Some(Message::ServerHello) => {
                            if !login_sent {
                                let login = if target.token.is_empty() {
                                    account.login_packet(&target.meta, target.handoff.as_ref())
                                } else {
                                    sub_login(&target.token)
                                };
                                let raw = encode_text(MessageType::GenericText, &login);
                                let _ = peer.send(channel_id, &enet::Packet::reliable(raw));
                                login_sent = true;
                                login_started = Some(Instant::now());
                                set_status(state, "connecting", "login packet sent", false);
                                log(state, "login packet sent");
                            }
                        }
                        Some(Message::Text { text, .. }) => {
                            handle_text(
                                state,
                                &text,
                                &mut requested_world,
                                &mut authenticated,
                                &mut login_rejected,
                            );
                        }
                        Some(Message::Game(pkt)) => match pkt.packet_type {
                            GamePacketType::CallFunction => {
                                if let Some(vl) = VariantList::parse(&pkt.extra) {
                                    handle_call(
                                        state,
                                        &vl,
                                        &mut requested_world,
                                        &mut next,
                                        &mut resync,
                                        &mut authenticated,
                                    );
                                }
                            }
                            GamePacketType::PingRequest => {
                                let id = pkt.int_x;
                                let mut reply = GameUpdatePacket::new_packet(
                                    GamePacketType::PingReply,
                                    my_net_id.unwrap_or(-1),
                                    0,
                                    0,
                                    PacketFlags::empty(),
                                );
                                reply.int_x = id;
                                let raw = Message::Game(reply).encode();
                                let _ = peer.send(channel_id, &enet::Packet::reliable(raw));
                            }
                            GamePacketType::SendMapData => {
                                if my_net_id.is_none() {
                                    my_net_id = Some(pkt.net_id);
                                    lock(state, |s| {
                                        s.my_id = Some(pkt.net_id);
                                        s.detail = format!("net id {}", pkt.net_id);
                                    });
                                }
                                if let Some(map) = super::world::parse(&pkt.extra) {
                                    let map_name = map.name.clone();
                                    lock(state, |s| {
                                        s.map = Some(map);
                                        if !map_name.is_empty() {
                                            s.world = map_name.clone();
                                            s.detail = format!("live map {map_name}");
                                        }
                                    });
                                    log(state, format!("live map loaded: {map_name}"));
                                    server_log(state, format!("SendMapData {map_name}"));
                                } else {
                                    log(state, "live map packet could not be decoded");
                                    server_log(state, "SendMapData (decode failed)");
                                }
                            }
                            GamePacketType::State => {
                                if pkt.net_id == my_net_id.unwrap_or(i32::MIN) {
                                    lock(state, |s| s.position = Some((pkt.vec_x, pkt.vec_y)));
                                }
                            }
                            GamePacketType::SendTileUpdateData => {
                                if let Some((fg, bg)) = super::world::parse_tile_update(&pkt.extra)
                                {
                                    let x = pkt.int_x;
                                    let y = pkt.int_y;
                                    lock(state, |s| {
                                        if let Some(map) = s.map.as_mut() {
                                            if x >= 0 && y >= 0 && x < map.width && y < map.height {
                                                let index = (y * map.width + x) as usize;
                                                if let Some(tile) = map.tiles.get_mut(index) {
                                                    tile.fg = fg;
                                                    tile.bg = bg;
                                                }
                                            }
                                        }
                                    });
                                }
                            }
                            GamePacketType::UpdateStatus => {
                                let text = String::from_utf8_lossy(&pkt.extra);
                                if text.contains("Fail to login")
                                    || text.contains("action|logon_fail")
                                {
                                    login_rejected = true;
                                    set_status(
                                        state,
                                        "login failed",
                                        "server rejected the login",
                                        false,
                                    );
                                    log(state, "server rejected login");
                                    server_log(state, "UpdateStatus: login rejected");
                                } else if !text.trim().is_empty() {
                                    let line: String = text.chars().take(160).collect();
                                    log(state, line.clone());
                                    server_log(state, format!("UpdateStatus: {line}"));
                                }
                            }
                            _ => {}
                        },
                        Some(Message::Other { kind, body }) => {
                            log(state, format!("packet {kind:?} ({} bytes)", body.len()));
                            server_log(
                                state,
                                format!("packet {kind:?} ({} bytes)", body.len()),
                            );
                        }
                        None => {}
                    }
                }
            }
            if next.is_some() {
                break;
            }
        }

        if let Some(target) = next.take() {
            return Flow::Reconnect(target);
        }
        if resync {
            return Flow::Resync;
        }

        if connected && !login_sent && connected_at.elapsed() > Duration::from_millis(350) {
            let login = if target.token.is_empty() {
                account.login_packet(&target.meta, target.handoff.as_ref())
            } else {
                sub_login(&target.token)
            };
            send_text(&mut host, MessageType::GenericText, &login);
            login_sent = true;
            login_started = Some(Instant::now());
            set_status(state, "connecting", "login packet sent", false);
            log(state, "login packet sent (server did not send hello)");
        }

        if login_rejected {
            return Flow::Retry;
        }
        if login_sent && !authenticated {
            if let Some(started) = login_started {
                if started.elapsed() > Duration::from_secs(12) {
                    set_status(
                        state,
                        "connecting",
                        "server attempt failed: login timeout",
                        false,
                    );
                    return Flow::Retry;
                }
            }
        }

        if my_net_id.is_none() {
            // A fresh world server: if a warp is pending, join now that the
            // connection has come up.
            if !requested_world.is_empty() && connected && login_sent {
                send_text(
                    &mut host,
                    MessageType::GameMessage,
                    &format!(
                        "action|join_request\nname|{}\ninvitedWorld|0\n",
                        requested_world.to_ascii_uppercase()
                    ),
                );
                log(
                    state,
                    format!("joining {}", requested_world.to_ascii_uppercase()),
                );
            }
        }

        host.flush();
        thread::sleep(Duration::from_millis(5));
    }

    Flow::Stop
}

/// Builds the real place packet: `TileChangeRequest` with the PLACE flag, the
/// item id in `value` (the client's int_data field) and the tile position in
/// `int_x`/`int_y` plus the pixel vector.
fn place_packet(net_id: i32, x: i32, y: i32, item: u32) -> GameUpdatePacket {
    let mut pkt = GameUpdatePacket::new_packet(
        GamePacketType::TileChangeRequest,
        net_id,
        x,
        y,
        PacketFlags::PLACE,
    );
    pkt.value = item;
    pkt.vec_x = x as f32 * 32.0;
    pkt.vec_y = y as f32 * 32.0;
    pkt
}

fn sub_login(token: &str) -> String {
    format!("protocol|{PROTOCOL}\nltoken|{token}\nplatformID|15,1,0\nadc|1\n")
}

fn send_text(host: &mut enet::Host<UdpSocket>, kind: MessageType, text: &str) {
    for peer in host.connected_peers_mut() {
        let raw = encode_text(kind, text);
        let _ = peer.send(0, &enet::Packet::reliable(raw));
    }
}

/// Sends one game packet (type 4) on the reliable channel.
fn send_game(host: &mut enet::Host<UdpSocket>, pkt: &GameUpdatePacket) {
    let raw = Message::Game(pkt.clone()).encode();
    for peer in host.connected_peers_mut() {
        let _ = peer.send(0, &enet::Packet::reliable(raw.clone()));
    }
}

fn handle_text(
    state: &Arc<Mutex<SessionState>>,
    text: &str,
    requested_world: &mut String,
    authenticated: &mut bool,
    login_rejected: &mut bool,
) {
    let text = text.trim();
    if text.is_empty() {
        return;
    }
    if text.contains("Fail to login") || text.contains("action|logon_fail") {
        *login_rejected = true;
        set_status(state, "login failed", "server rejected the login", false);
        log(state, "server rejected login");
        server_log(state, "login rejected (Fail to login)");
        return;
    }
    if text.contains("OnSuperMainStartAccept") || text.contains("OnRequestWorldSelectMenu") {
        *authenticated = true;
        set_status(state, "online", "logged in - world select", true);
        log(state, "login accepted");
        server_log(
            state,
            if text.contains("OnSuperMainStartAccept") {
                "OnSuperMainStartAccept"
            } else {
                "OnRequestWorldSelectMenu"
            },
        );
        return;
    }
    if text.contains("OnFailedToEnterWorld") {
        set_status(state, "online", "join failed", true);
        log(state, "could not enter world");
        server_log(state, "OnFailedToEnterWorld");
        return;
    }
    if text.contains("OnSpawn") || text.starts_with("spawn|") {
        *authenticated = true;
        let spawn = TextPacket::parse(text);
        let position = spawn.get("posXY").and_then(parse_position);
        let world = requested_world.clone();
        lock(state, |s| {
            s.online = true;
            s.status = "in world".into();
            if let Some(position) = position {
                s.position = Some(position);
            }
            if !world.is_empty() {
                s.world = world;
                s.detail = format!("in {}", s.world);
            }
        });
        log(state, "spawned");
        return;
    }
    if text.starts_with("OnTextOverlay") {
        let msg = text
            .lines()
            .find_map(|line| line.strip_prefix("|text|"))
            .unwrap_or_default();
        log(state, msg);
        server_log(state, format!("OnTextOverlay: {msg}"));
        return;
    }
    if text.contains("OnConsoleMessage") || text.contains("OnDialogRequest") {
        log(state, "server dialog");
        let line: String = text.chars().take(200).collect();
        server_log(state, line);
        return;
    }
    let line: String = text.chars().take(160).collect();
    log(state, line.clone());
    server_log(state, line);
}

fn parse_position(value: &str) -> Option<(f32, f32)> {
    let (x, y) = value.split_once('|')?;
    Some((x.parse().ok()?, y.parse().ok()?))
}

fn variant_text(value: Option<&Variant>) -> String {
    match value {
        Some(Variant::String(value)) => value.clone(),
        Some(value) => value
            .as_i64()
            .map(|number| number.to_string())
            .unwrap_or_default(),
        None => String::new(),
    }
}

fn handle_call(
    state: &Arc<Mutex<SessionState>>,
    vl: &VariantList,
    requested_world: &mut String,
    next: &mut Option<Target>,
    resync: &mut bool,
    authenticated: &mut bool,
) {
    let Some(function) = vl.function() else {
        return;
    };
    match function {
        "OnSendToServer" => {
            let port = vl.get(1).and_then(Variant::as_i64).unwrap_or(0) as u16;
            let field = vl.get(4).and_then(Variant::as_str).unwrap_or_default();
            let mut parts = field.split('|');
            let host = parts.next().unwrap_or_default();
            let door_id = parts.next().unwrap_or_default().to_string();
            let uuid_token = parts.next().unwrap_or_default().to_string();
            let token = variant_text(vl.get(2));
            let user = variant_text(vl.get(3));
            let lmode = vl.get(5).and_then(Variant::as_i64).unwrap_or(0);
            let growid = vl
                .get(6)
                .and_then(Variant::as_str)
                .unwrap_or_default()
                .to_string();
            if let Some(addr) = resolve(host, port) {
                let label = format!("{host}:{port}");
                log(state, format!("world server: {label}"));
                server_log(state, format!("OnSendToServer: world server {label}"));
                lock(state, |s| s.detail = format!("entering world via {label}"));
                *next = Some(Target {
                    addr,
                    token: String::new(),
                    handoff: Some(Handoff {
                        user,
                        token,
                        growid,
                        uuid_token,
                        door_id,
                        lmode,
                    }),
                    meta: String::new(),
                    label,
                });
            } else {
                log(
                    state,
                    format!("could not use world server {host}:{port} (empty or unresolvable)"),
                );
                lock(state, |s| s.detail = "login hop unusable - re-login".into());
                *resync = true;
            }
        }
        "OnSpawn" => {
            *authenticated = true;
            let spawn = vl.get(1).and_then(Variant::as_str).map(TextPacket::parse);
            let position = spawn
                .as_ref()
                .and_then(|packet| packet.get("posXY"))
                .and_then(parse_position);
            let world = requested_world.clone();
            lock(state, |s| {
                s.online = true;
                s.status = "in world".into();
                if let Some(position) = position {
                    s.position = Some(position);
                }
                if !world.is_empty() {
                    s.world = world.clone();
                    s.detail = format!("in {world}");
                }
            });
            log(state, "spawned");
        }
        "OnConsoleMessage" => {
            if let Some(msg) = vl.get(1).and_then(Variant::as_str) {
                log(state, msg.to_string());
                server_log(state, format!("OnConsoleMessage: {msg}"));
            }
        }
        "OnSetBux" => {
            if let Some(gems) = vl.get(1).and_then(Variant::as_i64) {
                lock(state, |s| s.gems = gems.max(0) as u32);
            }
        }
        "OnSetLevel" => {
            if let Some(level) = vl.get(1).and_then(Variant::as_i64) {
                lock(state, |s| s.level = level.max(1) as u32);
            }
        }
        "OnGrantedItems" => {}
        "OnSuperMainStartAccept" => {
            // This is the main-server acceptance event shown by the retail
            // client before it opens the world-select screen. Treat it as a
            // successful GrowID/provider authentication even if the world
            // menu event arrives in a later packet.
            *authenticated = true;
            set_status(state, "online", "login accepted - world select", true);
            log(state, "login accepted");
        }
        "OnRequestWorldSelectMenu" => {
            *authenticated = true;
            set_status(state, "online", "world select", true);
        }
        "OnFailedToEnterWorld" => {
            log(state, "could not enter world");
            lock(state, |s| {
                s.status = "online".into();
                s.detail = "world join failed - still in menu".into();
            });
        }
        "OnTextOverlay" => {
            if let Some(msg) = vl.get(1).and_then(Variant::as_str) {
                if !msg.trim().is_empty() {
                    log(
                        state,
                        format!("overlay: {}", msg.chars().take(120).collect::<String>()),
                    );
                }
            }
        }
        other => {
            let line = format!("call {other}");
            log(state, line.clone());
            server_log(state, line);
        }
    }
}

fn fetch_server_targets(account: &Account) -> Result<Vec<Target>, String> {
    let client = reqwest::blocking::Client::builder()
        .timeout(Duration::from_secs(12))
        .build()
        .map_err(|e| format!("http client: {e}"))?;

    let mut hosts = Vec::new();
    if account.server.trim() == "2" || account.server.to_lowercase().contains("growtopia2") {
        hosts.push((
            "growtopia2",
            "https://www.growtopia2.com/growtopia/server_data.php",
        ));
        hosts.push((
            "growtopia1",
            "https://www.growtopia1.com/growtopia/server_data.php",
        ));
    } else {
        hosts.push((
            "growtopia1",
            "https://www.growtopia1.com/growtopia/server_data.php",
        ));
        hosts.push((
            "growtopia2",
            "https://www.growtopia2.com/growtopia/server_data.php",
        ));
    }

    let mut targets = Vec::new();
    let mut errors = Vec::new();
    for (server_name, endpoint) in hosts {
        let mut form: Vec<(&str, String)> = vec![
            ("version", GAME_VERSION.to_string()),
            ("platform", "0".into()),
            ("protocol", PROTOCOL.to_string()),
            ("deviceVersion", "0.1".into()),
            ("country", "us".into()),
            ("f", "1".into()),
        ];
        if account.login_method == "provider_token" {
            if account.ltoken.trim().is_empty() {
                errors.push(format!("{server_name}: provider token is empty"));
                continue;
            }
            form.push(("ltoken", account.ltoken.trim().to_string()));
        } else {
            if !account.username.trim().is_empty() {
                form.push(("tankIDName", account.username.trim().to_string()));
                form.push(("tankIDPass", account.password.clone()));
                form.push(("requestedName", account.username.trim().to_string()));
            }
            // GrowID mode is authoritative. Do not attach a stale provider
            // token to server_data.php; the web validation below mints the
            // in-memory ltoken for this connection.
        }
        let response = match client
            .post(endpoint)
            .header("User-Agent", USER_AGENT)
            .header("Accept", "*/*")
            .form(&form)
            .send()
        {
            Ok(response) => response,
            Err(err) => {
                errors.push(format!("{server_name}: {err}"));
                continue;
            }
        };
        let status = response.status();
        let text = match response.text() {
            Ok(text) => text,
            Err(err) => {
                errors.push(format!("{server_name}: {err}"));
                continue;
            }
        };
        if !status.is_success() {
            errors.push(format!("{server_name}: HTTP {status}"));
            continue;
        }
        let mut server = String::new();
        let mut port = 0u16;
        let mut message = String::new();
        let mut maintenance = String::new();
        for line in text.lines() {
            let Some((key, value)) = line.split_once('|') else {
                continue;
            };
            match key.trim() {
                "server" => server = value.trim().to_string(),
                "port" => port = value.trim().parse().unwrap_or(0),
                // The live endpoint currently uses `#maint|...`; older
                // responses used `maint|...` or `message|...`.
                "#maint" | "maint" | "message" => {
                    message = value.trim().to_string();
                    if key.trim() == "#maint" || key.trim() == "maint" {
                        maintenance = message.clone();
                    }
                }
                _ => {}
            }
        }
        // Some live responses include `#maint|...` together with a usable
        // server/port. The retail client may still complete login after a
        // transient retry (as observed in the supplied screenshot), so the
        // notice must not discard a concrete target. Only reject maintenance
        // responses that do not provide a target at all.
        if server.is_empty() || port == 0 {
            errors.push(if !maintenance.is_empty() {
                format!("{server_name}: server maintenance: {maintenance}")
            } else if message.is_empty() {
                format!(
                    "{server_name}: unexpected reply {:?}",
                    text.chars().take(90).collect::<String>()
                )
            } else {
                format!("{server_name}: server message: {message}")
            });
            continue;
        }
        let Some(addr) = resolve(&server, port) else {
            errors.push(format!("{server_name}: cannot resolve {server}:{port}"));
            continue;
        };
        if !maintenance.is_empty() {
            errors.push(format!(
                "{server_name}: maintenance notice; attempting advertised target"
            ));
        }
        targets.push(Target {
            addr,
            token: String::new(),
            handoff: None,
            meta: text
                .lines()
                .find_map(|line| line.strip_prefix("meta|"))
                .unwrap_or_default()
                .trim()
                .to_string(),
            label: if maintenance.is_empty() {
                format!("{server_name} ({server}:{port})")
            } else {
                format!("{server_name} ({server}:{port}, maintenance notice)")
            },
        });
    }
    if targets.is_empty() {
        Err(if errors.is_empty() {
            "no login server answered".to_string()
        } else {
            errors.join("; ")
        })
    } else {
        Ok(targets)
    }
}

fn resolve(host: &str, port: u16) -> Option<SocketAddr> {
    if host.trim().is_empty() || port == 0 {
        return None;
    }
    (host, port)
        .to_socket_addrs()
        .ok()
        .and_then(|mut addrs| addrs.find(SocketAddr::is_ipv4))
        .or_else(|| (host, port).to_socket_addrs().ok()?.next())
}

fn set_status(state: &Arc<Mutex<SessionState>>, status: &str, detail: &str, online: bool) {
    lock(state, |s| {
        s.status = status.to_string();
        s.detail = detail.to_string();
        s.online = online;
    });
}

fn log(state: &Arc<Mutex<SessionState>>, line: impl Into<String>) {
    // Keep the session stream compatible with the app log. This replaces the
    // old separate headless.log file and makes the Settings path authoritative.
    // The message is redacted before it reaches either disk or the UI.
    let line = redact_log_line(&line.into());
    let stamped = format!("{} [session] {line}", clock());
    if let Ok(mut file) = std::fs::OpenOptions::new()
        .create(true)
        .append(true)
        .open("aokihub.log")
    {
        use std::io::Write;
        let _ = writeln!(file, "{stamped}");
    }
    lock(state, |s| {
        s.log.push(stamped);
        if s.log.len() > MAX_LOG {
            let excess = s.log.len() - MAX_LOG;
            s.log.drain(0..excess);
        }
    });
}

/// Raw Growtopia server traffic kept separate from the session log so the Bots
/// page can show what the server actually sent.
fn server_log(state: &Arc<Mutex<SessionState>>, line: impl Into<String>) {
    let line = redact_log_line(&line.into());
    let stamped = format!("{} {line}", clock());
    lock(state, |s| {
        s.server_log.push(stamped);
        if s.server_log.len() > MAX_LOG {
            let excess = s.server_log.len() - MAX_LOG;
            s.server_log.drain(0..excess);
        }
    });
}

fn clock() -> String {
    use std::time::{SystemTime, UNIX_EPOCH};
    let secs = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs() % 86_400)
        .unwrap_or(0);
    format!(
        "{:02}:{:02}:{:02}",
        secs / 3600,
        (secs % 3600) / 60,
        secs % 60
    )
}

fn lock(state: &Arc<Mutex<SessionState>>, f: impl FnOnce(&mut SessionState)) {
    if let Ok(mut guard) = state.lock() {
        f(&mut guard);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn account(method: &str) -> Account {
        Account {
            id: 1,
            name: "test".into(),
            username: "GrowUser".into(),
            password: "secret-value".into(),
            ltoken: "stale-token".into(),
            server: "growtopia1".into(),
            login_method: method.into(),
        }
    }

    #[test]
    fn place_packet_sets_place_flag_item_and_position() {
        let pkt = place_packet(7, 12, 4, 242);
        assert_eq!(pkt.packet_type, GamePacketType::TileChangeRequest);
        assert!(pkt.flags.contains(PacketFlags::PLACE));
        assert!(!pkt.flags.contains(PacketFlags::PUNCH));
        assert_eq!(pkt.value, 242);
        assert_eq!((pkt.int_x, pkt.int_y), (12, 4));
        assert_eq!((pkt.vec_x, pkt.vec_y), (384.0, 128.0));
    }

    #[test]
    fn provider_packet_is_token_only_and_authoritative() {
        let packet = account("provider_token").login_packet("meta", None);
        assert!(packet.contains("protocol|227\n"));
        assert!(packet.contains("ltoken|stale-token\n"));
        assert!(packet.contains("platformID|15,1,0\n"));
        assert!(!packet.contains("tankIDPass|"));
    }

    #[test]
    fn growid_packet_uses_credentials_and_not_stale_token() {
        let packet = account("growid").login_packet("meta-value", None);
        assert!(packet.contains("tankIDName|GrowUser\n"));
        assert!(packet.contains("tankIDPass|secret-value\n"));
        assert!(packet.contains("protocol|227\n"));
        assert!(packet.contains("game_version|5.60\n"));
        assert!(packet.contains("meta|meta-value\n"));
        assert!(!packet.contains("ltoken|stale-token"));
    }

    #[test]
    fn handoff_packet_contains_transfer_fields_without_ltoken() {
        let handoff = Handoff {
            user: "42".into(),
            token: "transfer".into(),
            growid: "GrowUser".into(),
            uuid_token: "uuid".into(),
            door_id: "door".into(),
            lmode: 0,
        };
        let packet = account("growid").login_packet("meta", Some(&handoff));
        assert!(packet.contains("user|42\n"));
        assert!(packet.contains("token|transfer\n"));
        assert!(packet.contains("UUIDToken|uuid\n"));
        assert!(packet.contains("doorID|door\n"));
        assert!(!packet.contains("ltoken|"));
    }
}
