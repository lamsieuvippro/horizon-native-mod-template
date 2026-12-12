// `item_damaged` HEAD: the game is about to take `amount` points off `item` in `player`'s
// hands (`name` is the player). Set `cancel` to leave the item untouched, or `amount` to
// something else — vanilla's `hurtAndBreak` then uses that.
fn slow_wear_item_damaged(
    game: &mut crate::game::Game<'_>,
    player: u128,
    name: &str,
    item: &str,
    amount: &mut i32,
    cancel: &mut bool,
) {
    use crate::game::slow_wear as m;
    let _ = (player, name, item);
    let index = m::speed_index(game.native_setting(m::ID, m::KEY).as_deref());
    match m::wear(index, *amount) {
        Some(points) => *amount = points,
        None => *cancel = true,
    }
}
