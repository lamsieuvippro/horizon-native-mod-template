// `native_mods` HEAD: Slow wear's row in Options > Mods, which is also the way into the
// page its button lives on.
fn slow_wear_list(mods: &mut Vec<crate::mod_api::NativeMod>) {
    use crate::game::slow_wear as m;
    mods.push(crate::mod_api::NativeMod {
        id: m::ID.into(),
        title: format!("{} {}", m::NAME, env!("CARGO_PKG_VERSION")),
        description: m::description().into(),
        keys: Vec::new(),
    });
}
