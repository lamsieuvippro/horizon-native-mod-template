# Validation

The tooling has not been compiled in this sandbox: crates.io is unreachable here, so the
commands that build Cargo (the mixins CLI, Cargo on the stage, clippy, the fixture) are
written and reviewed but must be run once on a machine with the caches. What *has* been run
is listed per row, and the real files each run read are named.

| Check | State |
|---|---|
| `tools/install.py` install paths | **Run against real registry files.** A real `.hnmod` bundle (`zoomify-1.1.1.hnmod`, 417,450 B) and a real content `.hmod` (`additional_lights.hmod`, 262,863 B, SHA-256 equal to the registry's `9fc4f2f9…b83`) were installed into a fresh game folder: `horizon-native-mods/zoomify.hnmod` whole, `horizon-mods/additional_lights.hmod`, `mod.zoomify:true` + `mod.additional_lights:true` in `horizon-mods.txt`; `info`/`names` read them back |
| `tools/install.py` refusals | **Run on real files.** `ambientsounds.hmod` (a `[native]` SDK source package, 2.0 MB) and `punchy-code.hnmod` (a wrapped iOS build tree) are refused with the reason and nothing is written; both are formats the game at the pin does not read |
| `tools/test_install.py` | **Run: 18/18 cases pass.** Built fixtures only: both install paths, code-carrying `.hmod`, `[native]` package, `mod.wasm`, escaping paths, a source outside `mixins/<id>/`, manifest/mixin disagreement, non-40-hex revisions, taken-down versions, newest-version choice, a swapped file, non-release addresses, remove/turn-off, a folder of files, and `check_bundle` on a bundle with a hook the pin lacks. `REAL=<dir>` also reads real files and was run on five real `.hnmod`s, one real content `.hmod` and two refused packages |
| `tools/package.py` + `tools/check_bundles.py` | **Run:** both bundles packaged byte-for-byte reproducibly (`example_mod-0.2.0.hnmod` 1,502 B `682ecf6e…bf4`, `slow_wear-0.1.0.hnmod` 4,664 B `99115a1f…b86` — the same digests as before this change), then read back through the installer's reader |
| `tools/check_bundle.py` | **Run on real bundles.** Read against `/tmp/horizon` at `fdc87aec`: `zoomify-1.1.1.hnmod` (5 modules, 23 injections, every hook in the pin's `native-hooks.json`) **passes**; `baritone-1.1.52`, `fast_trading-1.0.0` and `spotify_hud-1.0.0` pin other revisions (6475f62, 3fb4c31, 20186e4) and are reported as such, not failed; `punchy-code.hnmod` is not a bundle this game reads; both bundles here pass |
| `tools/install.py list` | **Run on the 298-project iOS index:** prints 54 candidates, then `221 more (ios-hmod)` with one reason and `twilightforest` with its own. Those 54 are what the *metadata* allows; the list cannot know what is inside a file without downloading it, and dispatches naming `zoom` and `world_atlas` (both listed) were then refused by `fetch` with "it carries mod.wasm: WebAssembly mods don't run any more". The command documents this now. On a folder of real files it reports each file as `add` would treat it |
| Copying a real bundle into `mixins/` | **Run:** `zoomify-1.1.1.hnmod` unpacked into `mixins/zoomify/` (684 KB, 5 modules, 23 injections) passed `check_bundle` and `package.py` produced a valid `.hnmod` from it; it was then removed, since committing an LGPL-3.0 port is a licensing decision, not a tooling one (README says so) |
| `tools/horizon.py` source export | **Run against a real clone of Horizon at the pin:** `stage` exported `fdc87aec` with `git archive` — 5,595 files, every `source_sha256` entry matching, `CLAUDE.md` (a symlink at the pin) materialized as a file, the stage signature `10f24f22f763…`, and deleting the stage and exporting again produced **the same signature and 0 digest mismatches**. Two real bugs found and fixed on the way: `tarfile.extract(..., filter="data")` is Python 3.12-only (3.11 could not stage at all), and a naive filter would have refused the pin's own symlink |
| `tools/horizon.py` plan/apply and Cargo | **Run in CI:** the native job's stage step ran plan and apply with the pinned horizon-mixins and uploaded `staged-source` (48,033,780 B) in [run 49057616008](https://github.com/lamsieuvippro/horizon-native-mod-template/actions/runs/49057616008). Not run in this sandbox: it stops at `cargo` |
| `tools/install.py` → `horizon.py` end to end, up to compile | **Run:** a game folder holding both bundles and `zoomify-1.1.1.hnmod` staged through `horizon.bundles()` as `['example_mod','slow_wear','zoomify']`; the staging then reached Cargo |
| Bundle sources against a stand-in game | Run earlier: both bundles' hooks and `runtime.rs` modules type-checked by rustc 1.100.1 (edition 2024) |
| Both `runtime.rs` files as `crates/runtime-tests` compiles them | Run earlier: type-checked by rustc 1.100.1 with their tests |
| `cargo fmt` / `clippy` / `cargo test --workspace` | **Run in CI:** all three passed in the fixture job of run 49057616008 and of the pull-request run 49057895322. Not run in this sandbox (needs crates) |
| `python3 tools/test_template.py` | **Run in CI:** passed in the same two runs — both bundles compiled on the stand-in fixture, the AST audit ran, the revision and unknown-hook refusals held. It also found a real test bug worth recording: the unknown-hook case inserted `hook`/`hook_version` beside an existing `target`, which the manifest refuses (`E_MANIFEST`, `use either target or hook, not both`), so the expected `E_HOOK_UNKNOWN` never appeared |
| `python3 tools/test_stage.py` | **Run in CI:** passed in the native job of run [49091931573](https://github.com/lamsieuvippro/horizon-native-mod-template/actions/runs/49091931573) and of the run on `main` after #3 merged — the real pinned export staged twice byte-identically (`stage_changed: false`), the plan's schema and ids matching the bundles, the AST audit passing, and the Horizon checkout unchanged in files and `git status`. Wiring it in found four defects: the job never checked the pin out, and the audit compared `prettyplease` output on a 22k-line file whose printer wraps long closure bodies |
| `python3 tools/horizon.py check` / `test` / `build` | **Run in CI:** the native job's last step runs `check` and `test` against the staged source and passes (`continue-on-error`, so staging is never blocked by it). `build` is not in CI. Not run in this sandbox (no cargo) |

## What the registry really serves (checked 2026-12-12)

There are **two** indexes, and they disagree. The one the launcher and the game read is
built by `horizon-rust/horizon-mods`'s `cargo horizon-mod` index step from `mods/<id>.toml`;
the branch the site currently publishes (`deploy/r6-mods`) lists 45 projects: 44
`native-mod` as **`.hnmod` bundles** and one content `mod` as a `.hmod`. `main` has since
been rewritten for `.hmod` native source packages (346 entries, 653 `.hmod` native
versions), but the registry's own README gates that behind a "cutover activation gate":
"do not merge/activate this catalogue removal … until the matching signed game, SDK and
launcher are published and real native and wasm staging/index/install canaries pass". So at
this repository's pin (`fdc87aec`) an `.hnmod` is still what a native mod is.

`horizon-rust/horizon-mods`'s published index at `horizon-rust.github.io/horizon-mods/index.json`
is built from `mods/<id>.toml`; the branch the site publishes (`deploy/r6-mods`) lists 45
projects: 44 `native-mod` as **`.hnmod` bundles** and one content `mod` as a `.hmod`. A
`.hnmod`'s real layout is `horizon-native.json` + `mixins/<id>/{horizon-mixin.toml,*.rs}`,
e.g. `zoomify-1.1.1.hnmod` (417 KB, 41 files, both revisions `fdc87aec`/`5a64af9`).

The iOS catalog (`horizon-pocket-edition-ios`, `packaging/ios/registry/index.json`) is a
*different* index: 221 `native-mod` entries, all `.hmod` source packages with a `[native]`
table (the SDK format: `[native] game/horizon/mixins` inside `horizon-mod.toml`). The game at `fdc87aec` reads neither that table nor `.hmod` native code
(`mod_registry::needs_port`, `horizon_mods::manifest`'s `deny_unknown_fields`), so
`install.py` refuses them, saying so. A native mod is only installable as an `.hnmod` from
the published index.

The installer writes where Horizon reads: `horizon-native-mods/<id>.hnmod`
(`native_mods::INSTALLED`, `launcher/src/native_mods.rs:610`) and `horizon-mods/<id>.hmod`
(`mod_list::DIR`, `crates/horizon-client-render/src/mod_list.rs:14`), turning each on in
`horizon-mods.txt` (`mod.<id>:true`, `browser::java::set_enabled`).

## What could not be run here, and why

No real registry file could be **downloaded** in this sandbox: `release-assets.githubusercontent.com`
and `objects.githubusercontent.com` are TLS-blocked (every release asset fails with
`SSL_ERROR_SYSCALL`/EOF), as are `horizon-rust.github.io` and `raw.githubusercontent.com`.
The real files above came from their source repositories instead — `additional_lights.hmod`
is the exact file the registry lists (SHA-256 matches), and the `.hnmod`s are the real
published bundles from the reference repository. A run of
`install.py fetch https://…/index.json GAME …` must be done on a machine with network access;
its code path is `download()`'s SHA-256/size check, covered by fixtures here.

## The pins

The pins in `compatibility.json` were verified against the sources: the four
`source_sha256` entries hash the files at `fdc87aec` (game.rs, game/native_hooks.rs,
mod_api.rs, native-hooks.json), `native_hooks_api` is `NATIVE_HOOKS_API` 411 at that commit,
and the hook names in `mixins/slow_wear/horizon-mixin.toml` are `native-hooks.json`'s
(`settings`, `settings_click`, `item_damaged`, all v1); `item_damaged`'s parameters are
`(player: u128, name: &str, item: &str, amount: &mut i32, cancel: &mut bool)`, as
`game/native_hooks.rs` and its call site in `game/enchant_effects.rs` (`ItemStack.hurtAndBreak`)
have them. `horizon_mixins_revision` is `5a64af9`, the revision the reference iOS staging
installs.

## The first full run to do, on a machine with crates.io and the network

```sh
cargo fetch --locked
cargo fmt --all --check && cargo clippy --workspace --all-targets --locked --offline -- -D warnings
cargo test --workspace --locked --offline
python3 tools/test_install.py
python3 tools/install.py add target/bundles GAME
python3 tools/install.py fetch https://horizon-rust.github.io/horizon-mods/index.json GAME zoom veinminer
python3 tools/install.py info GAME
python3 tools/test_template.py
python3 tools/test_stage.py --horizon ../horizon
python3 tools/horizon.py check --horizon ../horizon GAME
python3 tools/horizon.py test  --horizon ../horizon GAME
```

`tools/horizon.py` writes a JSON report (stage path, bundles, Cargo command and exit code)
and the raw log to `target/horizon-<action>.log`. A staged edit is refused: every file of a
stage is recorded in `.horizon-mod-template.json`, and a stage whose bytes changed is built
again rather than reused. These are compilation/test checks, not a fresh-build benchmark, and
no game is launched: interactive behavior (the options page's button, a tool actually wearing
out in a world, a registered block appearing) remains a manual check with prepared resources.

A bundle that pins other revisions than this repository stages is refused by horizon-mixins
with `E_REVISION`; `install.py` names that in `revision_note` when it installs such a bundle
(the launcher builds it on its own pin, not this repository's).

No Minecraft resources, game binaries or exported Horizon sources are committed; the tiny
fixture in `tools/test_template.py` is a stand-in, not the game.
