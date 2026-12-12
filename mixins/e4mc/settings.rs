// The mod's page (Options > Mods > e4mc): one button that shares the world or stops
// sharing it, titled with the address while it is shared, then the port and the relay.
fn e4mc_settings(game: &mut crate::game::Game<'_>, mod_id: &str, buttons: &mut Vec<String>) {
    use crate::game::e4mc as m;
    if mod_id != m::ID {
        return;
    }
    let port = game.native_setting(m::ID, "port").and_then(|text| m::parse_port(Some(&text)));
    let domain = game.native_setting(m::ID, "domain").filter(|text| !text.trim().is_empty());
    buttons.push(m::page_button(domain.as_deref(), e4mc_tunnel::is_running()));
    buttons.push(match port {
        Some(port) => format!("Port: {port}"),
        None => "Port: none — open the world to LAN, or set E4MC_PORT".to_string(),
    });
    buttons.push(format!("Relay: {}", m::relay()));
}
