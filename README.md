# Horizon native mod template

A **horizon-mixins** bundle template that works the way
[Horizon Pocket Edition for iOS](https://github.com/vetcuongje-boop/horizon-pocket-edition-ios)
does: a `.hnmod` is fetched from a registry index (size and SHA-256 checked), several
bundles live side by side, and they are all staged onto one pinned Horizon commit and
compiled into its client. The Catalog → Build flow of that repository is the model here:
`compatibility.json` pins the exact Horizon and horizon-mixins revisions, every mod names
the same ones, and the build applies them one after the other.

Two bundles are in this template:

- `mixins/example_mod/`: one HEAD hook before `Game::break_block`, the smallest bundle there is.
- `mixins/slow_wear/`: a small gameplay mod. Four named hooks (`mods`, `settings`,
  `settings_click`, `item_damaged`), a settings page of its own, and pure logic in
  `runtime.rs`. It shows the shape of a real mod: a row in Options > Mods, a page with one
  button, and a hook that changes what the server does (`amount`/`cancel` at
  `ItemStack.hurtAndBreak`).

Both `runtime.rs` files are plain Rust with no game types: `crates/runtime-tests` compiles them
as modules, so `cargo test --workspace` runs both bundles' tests without Horizon, and Horizon
compiles the very same files into the game when the bundle is staged.

## Install mods like the launcher does

A native mod is a `.hnmod`: a zip of `horizon-native.json` (id, version, game, the Horizon
and horizon-mixins revisions it was built for) and its `mixins/<id>/` sources. Horizon's
reader never runs anything, and neither does `tools/install.py`:

```sh
python3 tools/install.py fetch SOURCE mods/ slow_wear fast_trading
python3 tools/install.py add target/bundles/example_mod-0.2.0.hnmod mods/
python3 tools/install.py list https://horizon-rust.github.io/horizon-mods/index.json
python3 tools/install.py info mods/
python3 tools/install.py names mods/
```

`SOURCE` is a registry index (a file or an https URL), a folder of `.hnmod` files, or one
`.hnmod`. Only GitHub release and `dl.playhorizon.dev` URLs are downloaded; size and SHA-256
come from the index and are checked before the file is opened. A bundle is unpacked into
`mods/<id>/` and recorded in `mods/installed.json`, so thousands of bundles can sit side by
side. A bundle this repository writes (`mixins/<id>/`, no `.hnmod` needed) wins over a
downloaded one of the same id, exactly as the launcher prefers a local build.

**Nothing in a bundle is executed**: `install.py` refuses paths, entry counts and file kinds
Horizon's own reader refuses (`.rs`/`.toml`, `data/`, a crate's README/LICENSE only), and
checks the bundle's id and revisions against the manifest.

## Build all of them into the client

The pin is Horizon `fdc87aec` (Nightly `nightly-source/2026-11-08-fdc87ae`, native hooks API
411) with horizon-mixins `5a64af9` (0.6.0, plan schema 6); see
[compatibility.json](compatibility.json). Clone the tool beside the mod, at the exact pinned
revision:

```sh
git clone https://github.com/horizon-rust/horizon ../horizon
git clone https://github.com/horizon-rust/horizon-mixins ../horizon-mixins
git -C ../horizon-mixins checkout "$(python3 -c 'import json; print(json.load(open("compatibility.json"))["horizon_mixins_revision"])')"
cargo fetch --locked --manifest-path ../horizon-mixins/Cargo.toml
```

Horizon stays on its existing branch: staging exports the committed pin with `git archive`,
never checks it out. `tools/horizon.py` verifies the exported files' SHA-256 against
`compatibility.json`, writes `.horizon-revision`, runs `plan`/`apply` of the pinned
horizon-mixins over every bundle of `--mods` (default `mixins/`, and `mods/` for installed
ones), and records every staged file's digest so an edited stage is rebuilt rather than
trusted.

```sh
python3 tools/horizon.py stage --horizon ../horizon --mods mods/
python3 tools/horizon.py check --horizon ../horizon --mods mods/   # cargo check --locked --offline
python3 tools/horizon.py test  --horizon ../horizon --mods mods/   # the bundles' own tests
python3 tools/horizon.py build --horizon ../horizon --mods mods/   # profile fast, the game binary
```

The compiled command is the launcher's (docs/native-mods.md, "Compile"): `cargo build
--locked --profile fast -p horizon-client`, with `--features horizon-client/mods` added only
while the revision still has that feature. Raw logs are `target/horizon-*.log`; `--target-dir`
puts Cargo's output elsewhere. Build with every bundle of a player's build together: they all
name the same Horizon and horizon-mixins revisions, and the launcher refuses a mix that does
not.

## Write a bundle

```text
Cargo.toml                         Standalone runtime library + source audit workspace
compatibility.json                 Exact upstream/tool revisions and source hashes
mixins/<id>/
  horizon-mixin.toml                [mod], [compatibility], [[module]], [[injection]], [[crate]]
  *.rs                              one helper per injection, and runtime.rs
  <crate>/Cargo.toml                a bundle crate's own package, when it needs one
tools/install.py                   Provider-style fetch/add/list of `.hnmod` bundles
tools/horizon.py                   Export → plan → apply → check/build/test, all bundles at once
tools/package.py                   Every bundle → target/bundles/<id>-<version>.hnmod
tools/test_template.py             Tiny compiled fixture; no Horizon checkout/assets needed
tools/test_stage.py                Real pinned source audit and repeatability test
tools/audit/                       Rust AST comparison against the pristine export
```

Copy `mixins/example_mod/` to `mixins/<your_id>/` (lowercase letters, digits and `_`; the
registry finds a bundle by its folder), then:

1. `[mod] id`/`version` name it; `[compatibility] horizon_revision` is the pin.
2. Name a hook from Horizon's `native-hooks.json` (`hook = "..."`, `hook_version = 1`) or an
   exact target (`target = "horizon_client::game::Game<'_>::..."`).
3. Write one private helper function per injection with one binding per parameter; the
   manifest's `bindings` say which argument each gets (`&mut *self`, `player`, ...).
4. Put pure logic in `runtime.rs`: it is the `[[module]]` injected as `crate::game::<name>`
   and the repository's own `[lib]`. No inner `//!` attributes, external `mod` files or
   `include!`; ordinary comments and inline modules are fine.
5. A bundle that needs a crate of its own adds one under `mixins/<id>/<crate>/` and a
   `[[crate]]` entry (`id`, `path`); the crate's dependencies must already be in Horizon's
   `Cargo.lock` (docs/native-mods.md, "The mod's crate"). Neither bundle here needs one:
   `slow_wear` is all standard library.

`[[crate]]` takes registry dependencies only, in Horizon's lock (tungstenite 0.30, rustls
0.23, mysql 28, serde_json, sha1 0.10 and the like). A feature that would pull a crate the
lock lacks fails staging (`E_CRATE_DEPENDENCY`) or `cargo fetch --locked`; check the feature
list against `Cargo.lock` before adding one.

## Package and publish

```sh
python3 tools/package.py                 # every bundle, into target/bundles/
python3 tools/package.py --mod slow_wear # one of them
```

Each file is byte-for-byte reproducible (`horizon-native.json` with the schema, id, version,
game and both revisions, then `mixins/<id>/`), and the command prints its size and SHA-256
for a registry entry. Submit it to [horizon-mods](https://github.com/horizon-rust/horizon-mods)
as a `native-mod`; a maintainer reads the source before it is listed, and the launcher
compiles it with its own Rust on the pinned commit.

To move to a newer Nightly, put its commit in `compatibility.json` and in every bundle's
`[compatibility] horizon_revision`, update `source_sha256` (`git -C ../horizon show
<commit>:<path> | sha256sum`), and run the checks below. When a hook moved, `plan` names it
(`E_TARGET_NOT_FOUND`); fix the target or hook name in that bundle.

## Validation

```sh
cargo fmt --all --check
cargo clippy --workspace --all-targets --locked --offline -- -D warnings
cargo test --workspace --locked --offline
python3 tools/test_template.py
# With a Horizon Git clone containing the pin:
python3 tools/test_stage.py --horizon ../horizon
python3 tools/horizon.py check --horizon ../horizon
python3 tools/horizon.py test  --horizon ../horizon
```

The tiny fixture compiles every bundle against a stand-in game (the hook points and helpers,
one crate target) and runs the shared runtime tests, without a Horizon checkout or assets.
Wrong revisions and unknown hooks fail before anything is replaced. The Rust audit removes
only the planned HEAD calls, helpers and modules, then compares the remaining AST with the
pristine source; `test_stage.py` runs it on a real pinned export. CI runs the standalone
checks and the tiny fixture; the full native build needs Horizon's crates cached on the
runner. See [VALIDATION.md](VALIDATION.md).

Build/staging tooling is adapted from the MIT-licensed Veinminer port. This repository
includes no Minecraft assets, game binaries or exported Horizon sources.
License: [MIT](LICENSE).
