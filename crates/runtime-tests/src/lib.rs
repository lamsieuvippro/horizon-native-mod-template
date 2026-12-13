//! Each bundle's `runtime.rs`, compiled here exactly as Horizon injects it: one module of a
//! crate. The same file is the bundle's `[[module]]` and the code the game runs, so a test
//! that passes here is a test of what the bundle does (`cargo test --workspace`).
//!
//! A bundle whose runtime needs nothing of the game belongs here; one that names a game type
//! would not compile outside it, and that is `tools/horizon.py test`'s job on the pinned source.

#[path = "../../../mixins/example_mod/runtime.rs"]
pub mod example_mod;

#[path = "../../../mixins/slow_wear/runtime.rs"]
pub mod slow_wear;
