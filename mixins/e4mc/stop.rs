// `native_server_stopping` HEAD: the server begins an orderly stop, so close the tunnel
// (every player's connection through it ends) and forget who was told the address.
fn e4mc_server_stopping(game: &mut crate::game::Game<'_>) {
    use crate::game::e4mc as m;
    if e4mc_tunnel::is_running() {
        e4mc_tunnel::stop();
    }
    game.native_set_setting(m::ID, "domain", "");
    m::reset();
}
