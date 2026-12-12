# Validation

The tooling has not been compiled in this sandbox: crates.io is unreachable here, so the
commands that build Cargo (the mixins CLI, Cargo on the stage, clippy, the fixture) are
written and reviewed but must be run once on a machine with the caches. What *has* been run
is listed per row.

| Check | State |
|---|---|
| `tools/install.py add` / `fetch` / `names` / `list` / `info` | Run: a packaged bundle, a folder of bundles, mixed with `mixins/` bundles; id, path, size and SHA-256 checks behave as Horizon's reader does |
| `tools/package.py` | Run: both bundles packaged; each archive re-read by a mirror of `horizon_mods::index::native`'s rules (schema 1, path rules, `.rs`/`.toml`/`data/` only, id and revision match) |
| Bundle sources against a stand-in game | Run: `mixins/slow_wear`'s three hooks and `mixins/example_mod`'s hook, with both `runtime.rs` modules, type-checked by rustc 1.100.1 (edition 2024) |
| Both `runtime.rs` files as `crates/runtime-tests` compiles them | Run: type-checked by rustc 1.100.1 with their tests |
| `cargo fmt` / `clippy` / `cargo test --workspace` | Not run here (needs crates) |
| `python3 tools/test_template.py` | Not run here (needs the mixins CLI and Cargo) |
| `python3 tools/test_stage.py` | Not run here (needs the mixins CLI and a Horizon checkout's Cargo cache) |
| `python3 tools/horizon.py check` / `test` / `build` | Not run here (needs Horizon's locked crates) |

The pins in `compatibility.json` were verified against the sources: the four
`source_sha256` entries hash the files at `fdc87aec` (game.rs, game/native_hooks.rs,
mod_api.rs, native-hooks.json), `native_hooks_api` is `NATIVE_HOOKS_API` 411 at that commit,
and the hook names in `mixins/slow_wear/horizon-mixin.toml` are `native-hooks.json`'s
(`settings`, `settings_click`, `item_damaged`, all v1); `item_damaged`'s parameters are
`(player: u128, name: &str, item: &str, amount: &mut i32, cancel: &mut bool)`, as
`game/native_hooks.rs` and its call site in `game/enchant_effects.rs` (`ItemStack.hurtAndBreak`)
have them.
`horizon_mixins_revision` is `5a64af9`, the revision the reference iOS staging installs.

The first full run to do, on a machine with crates.io reachable and a Horizon checkout that
contains `fdc87aec`, is:

```sh
cargo fetch --locked
cargo fmt --all --check && cargo clippy --workspace --all-targets --locked --offline -- -D warnings
cargo test --workspace --locked --offline
python3 tools/install.py fetch https://horizon-rust.github.io/horizon-mods/index.json mods/ slow_wear
python3 tools/test_template.py
python3 tools/test_stage.py --horizon ../horizon
python3 tools/horizon.py check --horizon ../horizon
python3 tools/horizon.py test  --horizon ../horizon
```

`tools/horizon.py` writes a JSON report (stage path, bundles, Cargo command and exit code)
and the raw log to `target/horizon-<action>.log`. A staged edit is refused: every file of a
stage is recorded in `.horizon-mod-template.json`, and a stage whose bytes changed is built
again rather than reused. These are compilation/test checks, not a fresh-build benchmark, and
no game is launched: interactive behavior (the options page's button, a tool actually wearing
out in a world) remains a manual check with prepared resources.

No Minecraft resources, game binaries or exported Horizon sources are committed; the tiny
fixture in `tools/test_template.py` is a stand-in, not the game.
