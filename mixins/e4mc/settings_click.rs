// Button `button` of the e4mc page was clicked (`native_settings_click`): button 0 shares
// the world, or stops sharing it. The address is kept in the mod's settings folder, so the
// page shows it after the tunnel ends, and said in the chat, so the host can read it.
fn e4mc_settings_click(game: &mut crate::game::Game<'_>, mod_id: &str, button: usize) {
    use crate::game::e4mc as m;
    use crate::mod_api::Text;
    if mod_id != m::ID || button != 0 {
        return;
    }
    if e4mc_tunnel::is_running() {
        e4mc_tunnel::stop();
        game.native_set_setting(m::ID, "domain", "");
        game.native_broadcast(Text::literal("[e4mc] Sharing stopped"));
        return;
    }
    let Some(port) = m::lan_port() else {
        game.native_broadcast(Text::literal(m::start_line(None)));
        return;
    };
    game.native_set_setting(m::ID, "port", &port.to_string());
    game.native_broadcast(Text::literal(m::start_line(Some(port))));
    match e4mc_tunnel::share(port, &m::relay()) {
        Ok(domain) => {
            game.native_set_setting(m::ID, "domain", &domain);
            game.native_broadcast(Text::literal(m::announce_message(&domain)));
        }
        Err(error) => game.native_broadcast(Text::literal(m::tunnel_line(&Err(error)))),
    }
}
