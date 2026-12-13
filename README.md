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

## Install real mods

Horizon's registry publishes mods in two shapes, and `tools/install.py` puts each where
Horizon itself reads it from a game folder (`GAME` below: an instance's folder, the one
holding `options.txt`):

| the registry's file | where it goes | what happens |
|---|---|---|
| `native-mod` **`.hnmod`** | `GAME/horizon-native-mods/<id>.hnmod` | kept whole; the launcher unpacks and compiles it into a game of its own |
| `mod` **content `.hmod`** (capabilities `registries` only) | `GAME/horizon-mods/<id>.hmod` | the game's own browser's folder; loaded with no rebuild |

Either way `mod.<id>:true` goes into `GAME/horizon-mods.txt`, which is what turns a mod
on for the launcher's build and for the game. Nothing in a mod is executed here:

```sh
python3 tools/install.py fetch https://horizon-rust.github.io/horizon-mods/index.json GAME zoom veinminer additional_lights
python3 tools/install.py add target/bundles GAME          # the bundles this repo packages
python3 tools/install.py add demo_mod-1.0.0.hnmod GAME
python3 tools/install.py list https://horizon-rust.github.io/horizon-mods/index.json
python3 tools/install.py info GAME                        # what is installed and on
python3 tools/install.py names GAME
python3 tools/install.py remove GAME zoom
```

`list` prints only the mods a game at this pin can install and groups the rest by reason
(`-v` prints every id). Against the iOS catalog's index it prints 54 content mods and
`221 more (ios-hmod): …`, because that catalog's native mods are all `[native]` packages.

### Why an installed mod is not copied into `mixins/`

`install.py` turns a registry mod on for the game folder; it does not also copy the bundle
into `mixins/`. A bundle that pins **this** pin stages here today, from the game folder
(`tools/horizon.py --mods GAME`), and `mixins/` is this repository's own sources that
`package.py` publishes. Copying a downloaded bundle in would make it this repository's
committed source, under the author's licence (Zoomify's is LGPL-3.0-or-later), with no
update channel and no record of where it came from; the file the game folder keeps is the
one the registry lists, with its SHA-256.

`tools/check_bundle.py` tells you which case a bundle is: `zoomify-1.1.1.hnmod` (pinned to
`fdc87aec`/`5a64af9`) stages here; `baritone`, `fast_trading` and `spotify_hud` pin other
revisions and never will. If you do want one in the tree as a source bundle, copy it and
check it:

```sh
unzip -q demo-1.0.0.hnmod 'mixins/*' -d /tmp/x && cp -r /tmp/x/mixins/demo mixins/
python3 tools/check_bundle.py --horizon ../horizon --mods mixins   # the pin, modules, hooks
```

`SOURCE` is a registry index (a file or an https URL), a folder of `.hnmod`/`.hmod` files,
or one file. Each downloaded file is checked against the index's size and SHA-256 before
it is opened, and against Horizon's own reader rules (`horizon_mods::index::native::
Bundle::read`: paths, entry counts, `.rs`/`.toml`/`data/` only, the id and revision
agreement; `horizon_mods::manifest`: `deny_unknown_fields`, `api = "0.1"|"0.2"|"0.3"`,
`capabilities` naming only `registries`). The author's minisign signature is not checked
here — the launcher checks it — the file is pinned by the SHA-256 that is.

Three files are **refused with the reason** rather than installed dead, because the game
at the pinned revision cannot run them:

- a `.hmod` that carries code (`capabilities` besides `registries`; `mod_registry::needs_port`),
- a `.hmod` with a `[native]` table: the newer SDK/iOS source package, which the pinned
  game reads no such table from and does not build,
- anything with `mod.wasm` (WebAssembly mods do not run any more).

The registry's own address is `https://horizon-rust.github.io/horizon-mods/index.json`;
its source of truth is `horizon-rust/horizon-mods` (`mods/<id>.toml`). An index may be a
*local* file for offline use: its `file` entries may then be `file://` addresses or paths,
and the size and SHA-256 are still checked. A remote index only ever downloads from
`github.com/<owner>/<repo>/releases/download/` or `dl.playhorizon.dev`.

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
`compatibility.json`, writes `.horizon-revision`, unpacks the game folder's
`horizon-native-mods/*.hnmod` into `work/installed/<digest of the set>/<id>/` (as the
launcher's `native_mods::installed_mods` does; the digest keys the folder to the archives,
so a dispatch that names other mods unpacks those instead of staging the previous set), runs
`plan`/`apply` of the pinned horizon-mixins over every bundle of `--mods` (default
`mixins/`), and records every staged file's digest so an edited staged file is rebuilt rather
than trusted. A game folder's `.hnmod` files are all
staged; the launcher itself skips the ones a player turned off in `horizon-mods.txt`.

What staging generates lives in `work/`, not `target/`: CI caches `target/` (Cargo's
artifacts) and a cache can restore a half-written `target/mixins`, which a stage then has to
tell apart from a real one. `work/` is generated every run and ignored by Git.

```sh
python3 tools/horizon.py stage --horizon ../horizon --mods GAME
python3 tools/horizon.py check --horizon ../horizon --mods GAME   # cargo check --locked --offline
python3 tools/horizon.py test  --horizon ../horizon --mods GAME   # the bundles' own tests
python3 tools/horizon.py build --horizon ../horizon --mods GAME   # profile fast, the game binary
```

The compiled command is the launcher's (docs/native-mods.md, "Compile"): `cargo build
--locked --profile fast -p horizon-client`, with `--features horizon-client/mods` added only
while the revision still has that feature. Raw logs are `target/horizon-*.log`; `--target-dir`
puts Cargo's output elsewhere. Build with every bundle of a player's build together: they all
name the same Horizon and horizon-mixins revisions, and the launcher refuses a mix that does
not.

## Build it in CI, the way the reference repository does

`.github/workflows/ci.yml` follows the reference iOS repository's `ios.yml`: the pinned
source, the mods fetched and checked, `horizon-mixins apply`, and **what was staged kept as
an artifact** (`staged-source`, with `stage.json` and the file count), before any build that
could fail. A dispatch names the mods:

```sh
gh workflow run ci.yml -f mods="zoomify slow_wear"      # registry ids → a game folder → staged
gh workflow run ci.yml -f game=my-instance              # a game folder's installed .hnmod files
```

With no `mods`, it stages this repository's `mixins/`. The registry index is fetched at its
own address; a dispatch that cannot reach it says so and fetches nothing. The `check`/`test`
steps after the staging need Horizon's locked crates and are allowed to fail without failing
the run — the staging is not.

Against the reference repository's `ios.yml`, two things are deliberately different: the
staging target is **Horizon** (a desktop game built from the pinned source), not the iOS
app; and the mods are fetched into a game folder with `tools/install.py` and staged from
there, rather than into `native/bundles/<id>/`. The steps, the pin, the checks and the kept
artifact correspond one to one.

## Does a real bundle stage on this pin?

A registry bundle builds here only if it names this repository's pin. `check_bundle.py`
answers that **without compiling anything**, reading the pin's own files:

```sh
python3 tools/check_bundle.py --horizon ../horizon --mods GAME       # a game folder's .hnmod files
python3 tools/check_bundle.py --horizon ../horizon target/bundles/*.hnmod
```

It reports, per bundle: whether `[compatibility] horizon_revision` and the `.hnmod`'s
`mixins` are `compatibility.json`'s (horizon-mixins refuses anything else with
`E_REVISION`), whether every `[[module]]` target file is at the pin and every module's
`source` is inside the bundle, and whether every `hook = "…"` is a hook of the pin's
`native-hooks.json` at the version the bundle asks (an exact `target = "…"` is looked up as
a `fn` in that module's file). A bundle for another pin is reported as such, not failed:
the launcher builds it on its own pin, this repository does not.

Checked this way, `zoomify-1.1.1.hnmod` — a real registry bundle, pinned to the same
`fdc87aec`/`5a64af9` — passes with 5 modules and 23 injections; `baritone`, `fast_trading`
and `spotify_hud` pin other revisions and are reported as such; both bundles here pass.

## Write a bundle

```text
Cargo.toml                         Standalone runtime library + source audit workspace
compatibility.json                 Exact upstream/tool revisions and source hashes
mixins/<id>/
  horizon-mixin.toml                [mod], [compatibility], [[module]], [[injection]], [[crate]]
  *.rs                              one helper per injection, and runtime.rs
  <crate>/Cargo.toml                a bundle crate's own package, when it needs one
tools/install.py                   Registry fetch → game folder, as the launcher and game install
tools/test_install.py              Installs built fixtures and reads real files back; no network
tools/check_bundle.py              A bundle against the pin: revisions, modules, hooks; no compile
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
python3 tools/test_install.py          # the installer's rules, no network needed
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
pristine source; `test_stage.py` runs it on a real pinned export. `test_install.py` needs
neither: it builds each file it installs. CI runs the standalone checks, the installer's
tests and the tiny fixture; the full native build needs Horizon's crates cached on the
runner. See [VALIDATION.md](VALIDATION.md), which names which check was actually run and
on which real files.

Build/staging tooling is adapted from the MIT-licensed Veinminer port. This repository
includes no Minecraft assets, game binaries or exported Horizon sources.
License: [MIT](LICENSE).
