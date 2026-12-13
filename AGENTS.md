# Working on a native Horizon mod

Read README.md and compatibility.json before editing. Keep this repository separate from
Horizon and horizon-mixins. Only export committed pinned Horizon sources into ignored target
trees; never modify the original checkout or player resources. Do not commit binaries,
exported sources, Minecraft assets or downloaded `.hnmod` bundles.

The Cargo library and the injected runtime module share `mixins/<id>/runtime.rs`. Keep helper
functions small and gameplay logic testable there. All AST changes go through horizon-mixins
plan/apply; do not add string-based Rust source rewriting.

Bundles are additive: a new mod is a new `mixins/<id>/` folder with `horizon-mixin.toml`,
one helper file per injection, and (when it needs code of its own) a crate under
`mixins/<id>/<crate>/` whose dependencies are already in Horizon's `Cargo.lock`. Every bundle
must pin the same `[compatibility] horizon_revision` as `compatibility.json` and name hooks
that exist in that commit's `native-hooks.json`.

Validate with `cargo fmt`, clippy with warnings denied, `cargo test` and
`python3 tools/test_template.py`. For bundle/compatibility changes also run
`python3 tools/test_stage.py` and `python3 tools/horizon.py check`/`test` against the pinned
source export. Keep validation claims and supported revisions honest: say which command was
actually run, and which was not.
