// `native_player_logged_in` HEAD: a player who just joined is told the address in the chat,
// once per player and domain (`native_tell` only reaches players on this server).
fn e4mc_player_logged_in(game: &mut crate::game::Game<'_>, player: u128) {
    use crate::game::e4mc as m;
    use crate::mod_api::Text;
    let Some(domain) = e4mc_tunnel::domain() else {
        return;
    };
    let key = format!("{player}@{domain}");
    if m::should_announce(&key) {
        let _ = game.native_tell(player, Text::literal(m::announce_message(&domain)));
    }
}
