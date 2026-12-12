// Slow wear: a player's tools lose less durability, chosen on the mod's own page.
//
// This file is both the `crate::game::slow_wear` module horizon-mixins injects into the
// game and a module of `crates/runtime-tests`, so it names no game type: the helper files
// pass in what only the game has, and only this logic lives here.

/// The mod's id: its row in Options > Mods, its settings folder and its setting keys.
pub const ID: &str = "slow_wear";
/// The title Options > Mods shows.
pub const NAME: &str = "Slow wear";
/// The setting the player's choice is kept in.
pub const KEY: &str = "speed";

/// The speeds, in order: the page's button walks them. 4 keeps every fourth point of wear,
/// 1 keeps all of it (the game's own behavior), 0 stops it altogether.
pub const SPEEDS: [u32; 6] = [1, 2, 3, 4, 8, 0];

/// What Options > Mods says under the mod's row.
pub fn description() -> &'static str {
    "Tools, weapons and armour wear down more slowly: pick how much on this page. \
     Change it any time; every player of the world is affected."
}

/// The index in [`SPEEDS`] a stored setting names: an unknown or empty value is 1 (normal).
pub fn speed_index(stored: Option<&str>) -> usize {
    stored
        .and_then(|text| text.trim().parse::<u32>().ok())
        .and_then(|speed| SPEEDS.iter().position(|candidate| *candidate == speed))
        .unwrap_or(0)
}

/// The next index when the page's button is pressed.
pub fn next(index: usize) -> usize {
    (index + 1) % SPEEDS.len()
}

/// The label of the page's one button.
pub fn button(index: usize) -> String {
    match SPEEDS[index] {
        speed if speed > 1 => format!("Wear: 1/{speed} as fast (click to change)"),
        0 => "Wear: off — nothing wears out (click to change)".to_string(),
        _ => "Wear: normal (click to change)".to_string(),
    }
}

/// What the chat says when the button is pressed.
pub fn chosen_line(index: usize) -> String {
    match SPEEDS[index] {
        speed if speed > 1 => format!("[slow_wear] Wear is now 1/{speed} as fast"),
        0 => "[slow_wear] Wear is off: nothing wears out".to_string(),
        _ => "[slow_wear] Wear is normal again".to_string(),
    }
}

/// The wear a hit costs at `index`: `amount` divided by the speed, but never rounded to
/// nothing when the game said the item was worn — one point per hit at worst. `None` when
/// the item does not wear at all.
pub fn wear(index: usize, amount: i32) -> Option<i32> {
    if amount <= 0 {
        return None;
    }
    let speed = SPEEDS[index];
    if speed == 0 {
        return None;
    }
    Some((amount / speed as i32).max(1))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_setting_falls_back_to_normal() {
        assert_eq!(speed_index(None), 0);
        assert_eq!(speed_index(Some("")), 0);
        assert_eq!(speed_index(Some("nonsense")), 0);
        assert_eq!(speed_index(Some(" 4 ")), 3);
        assert_eq!(speed_index(Some("0")), 5);
    }

    #[test]
    fn the_button_walks_every_speed_and_wraps() {
        let mut index = 0;
        for _ in 0..SPEEDS.len() {
            index = next(index);
        }
        assert_eq!(index, 0);
        assert_eq!(next(SPEEDS.len() - 1), 0);
    }

    #[test]
    fn the_button_says_what_it_does() {
        assert!(button(0).contains("normal"));
        assert!(button(3).contains("1/4"));
        assert!(button(5).contains("off"));
        assert!(chosen_line(3).contains("1/4"));
        assert!(chosen_line(0).contains("normal"));
        assert!(chosen_line(5).contains("off"));
    }

    #[test]
    fn wear_is_divided_but_never_lost_entirely() {
        assert_eq!(wear(0, 1), Some(1)); // normal: unchanged
        assert_eq!(wear(3, 4), Some(1)); // 1/4 of 4
        assert_eq!(wear(3, 1), Some(1)); // 1/4 of 1 is still a point
        assert_eq!(wear(4, 8), Some(1)); // 1/8 of 8
        assert_eq!(wear(5, 64), None); // never
        assert_eq!(wear(0, 0), None); // the game said nothing wore
        assert_eq!(wear(0, -3), None);
    }

    #[test]
    fn the_rows_description_says_what_the_page_does() {
        assert!(description().contains("slow"));
    }
}
