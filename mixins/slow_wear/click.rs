// `native_settings_click` HEAD: button 0 turns the speed to the next one, keeps it in the
// mod's settings folder and says it in the chat (whoever opened the page reads it).
fn slow_wear_click(game: &mut crate::game::Game<'_>, mod_id: &str, button: usize) {
    use crate::game::slow_wear as m;
    use crate::mod_api::Text;
    if mod_id != m::ID || button != 0 {
        return;
    }
    let index = m::next(m::speed_index(game.native_setting(m::ID, m::KEY).as_deref()));
    game.native_set_setting(m::ID, m::KEY, &m::SPEEDS[index].to_string());
    game.native_broadcast(Text::literal(m::chosen_line(index)));
}
