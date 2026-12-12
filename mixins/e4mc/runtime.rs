// e4mc's logic. This file is both the standalone Cargo library (`Cargo.toml`'s
// `[lib]`) and the `crate::game::e4mc` module this bundle injects, so it names
// no game type: `tick.rs`, `stop.rs`, `list.rs`, `settings.rs` and
// `settings_click.rs` pass in what only the game has.

use std::collections::HashSet;
use std::sync::Mutex;

/// The mod's id: its row in Options > Mods, its settings folder and its setting keys.
pub const ID: &str = "e4mc";
/// The title Options > Mods shows.
pub const NAME: &str = "e4mc";
/// e4mc's own relay, the tunnel's default: `E4MC_RELAY` names another.
pub const DEFAULT_RELAY: &str = "wss://ingress.e4mc.link";

/// The line a player reads when the relay assigned a domain.
pub fn announce_message(domain: &str) -> String {
    format!("[e4mc] Friends can join with: {domain}")
}

/// The line the settings page shows in its buttons list.
pub fn page_button(domain: Option<&str>, tunnel_on: bool) -> String {
    match (tunnel_on, domain) {
        (true, Some(domain)) => format!("Shared at {domain}"),
        (true, None) => "Sharing: asking the relay…".to_string(),
        (false, None) => "Share: off".to_string(),
        (false, Some(domain)) => format!("Share: off (was {domain})"),
    }
}

static ANNOUNCED: Mutex<Option<HashSet<String>>> = Mutex::new(None);

/// True once per key until [`reset`] (so a domain is not repeated to one player).
pub fn should_announce(key: &str) -> bool {
    let mut guard = ANNOUNCED.lock().unwrap();
    guard.get_or_insert_with(HashSet::new).insert(key.to_string())
}

/// Forget who was told: a new domain (or a new server) tells everyone again.
pub fn reset() {
    *ANNOUNCED.lock().unwrap() = None;
}

/// The local port a tunnel carries, from the `E4MC_PORT` environment variable:
/// the port the world is open on (the port the game's LAN status reports).
pub fn lan_port() -> Option<u16> {
    parse_port(std::env::var("E4MC_PORT").ok().as_deref())
}

/// Every text that shares a world says: the address once a tunnel is open, why not when it
/// is not, and the settings page's own button titles.
pub fn start_line(port: Option<u16>) -> String {
    match port {
        Some(port) => format!("[e4mc] Sharing 127.0.0.1:{port} through {}", relay()),
        None => "[e4mc] No port to share: open the world to LAN, or set E4MC_PORT".to_string(),
    }
}

/// What Options > Mods says under the mod's row before any button is pressed.
pub fn description() -> &'static str {
    "Share this world over e4mc: friends join with the address this page shows, through \
     the relay, with no port forwarded. Open the world to LAN first, then Share."
}

/// A port from a setting's text; 0 and anything else unparsable is none.
pub fn parse_port(value: Option<&str>) -> Option<u16> {
    value?.trim().parse::<u16>().ok().filter(|p| *p != 0)
}

/// The relay `E4MC_RELAY` names, else e4mc's own.
pub fn relay() -> String {
    std::env::var("E4MC_RELAY")
        .ok()
        .filter(|relay| !relay.trim().is_empty())
        .unwrap_or_else(|| DEFAULT_RELAY.to_string())
}

/// A tunnel result as the chat line a host reads.
pub fn tunnel_line(result: &Result<String, String>) -> String {
    match result {
        Ok(domain) => announce_message(domain),
        Err(error) => format!("[e4mc] could not share this world: {error}"),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn announces_each_key_once() {
        reset();
        assert!(should_announce("a"));
        assert!(!should_announce("a"));
        assert!(should_announce("b"));
        reset();
        assert!(should_announce("a"));
    }

    #[test]
    fn port_parsing() {
        assert_eq!(parse_port(Some(" 25565 ")), Some(25565));
        assert_eq!(parse_port(Some("0")), None);
        assert_eq!(parse_port(Some("abc")), None);
        assert_eq!(parse_port(None), None);
    }

    #[test]
    fn message_has_domain() {
        assert!(announce_message("x.e4mc.link").contains("x.e4mc.link"));
    }

    #[test]
    fn the_page_says_what_the_tunnel_does() {
        assert!(page_button(Some("x.e4mc.link"), true).contains("x.e4mc.link"));
        assert!(page_button(Some("x.e4mc.link"), false).contains("off"));
        assert_eq!(page_button(None, false), "Share: off");
    }

    #[test]
    fn a_failed_tunnel_says_why() {
        assert!(tunnel_line(&Err("no route".into())).contains("no route"));
        assert!(tunnel_line(&Ok("x.e4mc.link".into())).contains("x.e4mc.link"));
    }

    #[test]
    fn starting_says_the_port_or_why_not() {
        assert!(start_line(Some(25565)).contains("25565"));
        assert!(start_line(None).contains("LAN"));
    }

    #[test]
    fn the_rows_description_says_what_the_page_does() {
        assert!(description().contains("LAN"));
        assert!(description().contains("Share"));
    }
}
