// `native_settings` HEAD: Slow wear's page (Options > Mods > Slow wear) has one button,
// which names the speed the player chose.
fn slow_wear_settings(game: &mut crate::game::Game<'_>, mod_id: &str, buttons: &mut Vec<String>) {
    use crate::game::slow_wear as m;
    if mod_id != m::ID {
        return;
    }
    let index = m::speed_index(game.native_setting(m::ID, m::KEY).as_deref());
    buttons.push(m::button(index));
}
