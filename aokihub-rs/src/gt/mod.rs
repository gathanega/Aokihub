//! Headless Growtopia runtime.
//!
//! The app runs one [`client::Session`] per bot. Sessions speak the real game
//! protocol over ENet and the real `server_data.php` login endpoint, but they
//! live entirely inside the aokihub process. Nothing is injected into a running
//! game and no proxy is started.
//!
//! The protocol encoding is shared with the AokiProxy engine implementation
//! (variant lists, text packets, game packets) and kept here so the desktop app
//! can build without pulling in the proxy engine.

pub mod client;
pub mod protocol;
pub mod world;

pub use client::{Account, Command, Session, SessionState};
