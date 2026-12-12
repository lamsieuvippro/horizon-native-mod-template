// The mod's row in Options > Mods (`native_mods`): id, title, description and keys.
fn e4mc_list(mods: &mut Vec<crate::mod_api::NativeMod>) {
    use crate::game::e4mc as m;
    mods.push(crate::mod_api::NativeMod {
        id: m::ID.into(),
        title: format!("{} {}", m::NAME, env!("CARGO_PKG_VERSION")),
        description: m::description().into(),
        keys: Vec::new(),
    });
}
