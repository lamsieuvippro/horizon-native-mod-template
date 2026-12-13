#!/usr/bin/env python3
"""Compile every bundle on a tiny source fixture that stands in for the pinned game.

The fixture is not Horizon: it is one crate whose `game.rs` declares the hook points the
bundles name in `native-hooks.json` and the helpers they call, so the mixin CLI's plan, the
apply, the AST audit and Cargo all run here in seconds. What it does not prove (the real
game's own names, types and dispatch) is what `tools/horizon.py check|build|test` proves on
the pinned revision.
"""
import json
from pathlib import Path
import subprocess
import tempfile
import tomllib
import horizon


def run(command, **kwargs):
    result = subprocess.run(command, capture_output=True, text=True, **kwargs)
    if result.returncode:
        raise RuntimeError(result.stdout + result.stderr)
    return result


def snapshot(root):
    return {str(p.relative_to(root)): (horizon.digest(p.read_bytes()), p.stat().st_mtime_ns)
            for p in root.rglob('*') if p.is_file()}


def audit(original, stage, plan):
    run(['cargo', 'run', '--quiet', '--locked', '--offline', '-p', 'native-mod-source-audit',
         '--', str(original), str(stage), str(plan)], cwd=horizon.ROOT)


# `crates/horizon-client/src/game.rs` of the fixture: the hook points of every
# `native-hooks.json` name the bundles use, and the helpers their hooks call. The hook
# points only log, so a bundle's test can see its helper run.
GAME = '''\
//! Stand-in for Horizon's game module: the hook points the catalog names.
use crate::mod_api::NativeMod;

pub struct Game<'a> {
    pub log: &'a mut Vec<String>,
    settings: std::collections::BTreeMap<String, String>,
}
impl Game<'_> {
    // ---- hook points (one per catalog name the bundles name) ----
    pub fn native_mods(&mut self, mods: &mut Vec<NativeMod>) {
        self.log.push(format!("mods {}", mods.len()));
    }
    pub fn native_settings(&mut self, mod_id: &str, buttons: &mut Vec<String>) {
        self.log.push(format!("settings {mod_id} {}", buttons.len()));
    }
    pub fn native_settings_click(&mut self, mod_id: &str, button: usize) {
        self.log.push(format!("clicked {mod_id} {button}"));
    }
    pub fn native_player_logged_in(&mut self, player: u128, _name: &str) {
        self.log.push(format!("joined {player}"));
    }
    pub fn native_item_damaged(
        &mut self,
        player: u128,
        name: &str,
        item: &str,
        amount: &mut i32,
        cancel: &mut bool,
    ) {
        self.log.push(format!("wore {item} by {amount} for {name} at {player}{}",
                              if *cancel { " (cancelled)" } else { "" }));
    }
    pub fn native_server_stopping(&mut self, _dedicated: bool) {
        self.log.push("server stopping".to_string());
    }
    pub fn native_tick(&mut self) {
        self.log.push("tick".to_string());
    }
    pub fn break_block(&mut self, pos: [i32; 3]) {
        self.log.push(format!("broke {pos:?}"));
    }

    // ---- helpers the bundles call ----
    pub fn native_setting(&self, mod_id: &str, key: &str) -> Option<String> {
        self.settings.get(&format!("{mod_id}/{key}")).cloned()
    }
    pub fn native_set_setting(&mut self, mod_id: &str, key: &str, value: &str) {
        self.settings.insert(format!("{mod_id}/{key}"), value.to_string());
    }
    pub fn native_tell(&mut self, player: u128, line: crate::mod_api::Text) -> bool {
        self.log.push(format!("told {player}: {}", line.text));
        true
    }
    pub fn native_broadcast(&self, line: crate::mod_api::Text) {
        let _ = line.text;
    }
}
'''

# `crates/horizon-client/src/mod_api.rs` of the fixture: the types a bundle's helper names.
MOD_API = '''\
//! Stand-in for Horizon's mod API: the mod's row and the chat text.
pub struct NativeMod {
    pub id: String,
    pub title: String,
    pub description: String,
    pub keys: Vec<[String; 3]>,
}

#[derive(Clone, Debug, PartialEq)]
pub struct Text {
    pub text: String,
}

impl Text {
    pub fn literal(text: impl Into<String>) -> Self {
        Text { text: text.into() }
    }
}
'''


HOOKS = """
{
  "hooks": [
    {"name": "mods", "version": 1,
     "target": "horizon_client::game::Game<'_>::native_mods"},
    {"name": "settings", "version": 1,
     "target": "horizon_client::game::Game<'_>::native_settings"},
    {"name": "settings_click", "version": 1,
     "target": "horizon_client::game::Game<'_>::native_settings_click"},
    {"name": "player_logged_in", "version": 1,
     "target": "horizon_client::game::Game<'_>::native_player_logged_in"},
    {"name": "server_stopping", "version": 1,
     "target": "horizon_client::game::Game<'_>::native_server_stopping"},
    {"name": "tick", "version": 1,
     "target": "horizon_client::game::Game<'_>::native_tick"},
    {"name": "item_damaged", "version": 1,
     "target": "horizon_client::game::Game<'_>::native_item_damaged"}
  ]
}
"""


def fixture(root, scratch):
    """A tiny workspace holding the stand-in game; the bundles' hooks compile here."""
    original = scratch / 'original'
    (original / 'crates/horizon-client/src').mkdir(parents=True)
    (original / 'Cargo.toml').write_text(
        '[workspace]\nmembers=["crates/horizon-client"]\nresolver="2"\n')
    (original / 'crates/horizon-client/Cargo.toml').write_text(
        '[package]\nname="horizon-client"\nversion="0.1.0"\nedition="2024"\n')
    (original / 'crates/horizon-client/src/lib.rs').write_text('pub mod game;\npub mod mod_api;\n')
    (original / 'crates/horizon-client/src/game.rs').write_text(GAME)
    (original / 'crates/horizon-client/src/mod_api.rs').write_text(MOD_API)
    (original / 'native-hooks.json').write_text(HOOKS)
    (original / 'rust-toolchain.toml').write_bytes((root / 'rust-toolchain.toml').read_bytes())
    (original / '.horizon-revision').write_text(horizon.PIN + '\n')
    run(['cargo', 'generate-lockfile', '--offline'], cwd=original)
    return original


def main():
    root = horizon.ROOT
    (root / 'target').mkdir(exist_ok=True)
    run(['cargo', 'build', '--locked', '--offline', '-p', 'horizon-mixins-cli'], cwd=horizon.MIXINS)
    cli = horizon.MIXINS / 'target/debug/horizon-mixins'
    bundles = horizon.bundles(root / 'mixins')
    assert bundles, 'this template test expects at least one bundle'
    where = {}
    for bundle in bundles:
        manifest = tomllib.loads((bundle / 'horizon-mixin.toml').read_text())
        where[bundle.name] = manifest['mod']['id']
        assert bundle.name == manifest['mod']['id'], f'{bundle.name} must be named after its mod id'
    with tempfile.TemporaryDirectory(prefix='template-test-', dir=root / 'target') as scratch:
        scratch = Path(scratch)
        original = fixture(root, scratch)
        stage = scratch / 'stage'
        before = snapshot(original)
        base = ['--workspace', str(original), '--mods', str(root / 'mixins')]
        plan_path = scratch / 'plan.json'
        report = json.loads(run([str(cli), 'plan', *base, '--out', str(plan_path)]).stdout)
        plan = json.loads(plan_path.read_text())
        assert plan['schema'] == horizon.COMPAT['mixin_schema']
        assert {item['mod_id'] for item in plan['injections']} == set(where.values())
        assert report['injections'] == len(plan['injections'])
        assert report['modules'] == len(plan['modules'])
        # Every bundle compiles into the fixture, and the injected modules' own tests run.
        check = json.loads(run([str(cli), 'check', *base, '--out', str(stage),
                                '--trust-native-mods']).stdout)
        assert check['injections'] == report['injections']
        assert check['modules'] == report['modules']
        # Every bundle's module tests ran inside the fixture (`slow_wear` alone has six).
        assert 'test result: ok' in check['cargo_stdout'], check['cargo_stdout']
        first = snapshot(stage)
        again = json.loads(run([str(cli), 'check', *base, '--out', str(stage),
                                '--trust-native-mods']).stdout)
        assert not again['stage_changed'] and snapshot(stage) == first
        assert snapshot(original) == before
        audit(original, stage, plan_path)
        # The revision stamp is checked before anything is replaced.
        (original / '.horizon-revision').write_text('incompatible\n')
        bad = subprocess.run([str(cli), 'apply', *base, '--out', str(stage)],
                             capture_output=True, text=True)
        assert bad.returncode and json.loads(bad.stderr)['code'] == 'E_REVISION'
        assert snapshot(stage) == first
        (original / '.horizon-revision').write_text(horizon.PIN + '\n')
        # An unknown hook name fails at plan time, naming the catalog's names.
        example = root / 'mixins/example_mod/horizon-mixin.toml'
        unknown = scratch / 'unknown'
        unknown.mkdir()
        (unknown / 'example_mod').mkdir()
        # A named hook replaces the pinned target: the two are alternatives, and the
        # manifest refuses both in one injection (`use either target or hook, not both`).
        (unknown / 'example_mod/horizon-mixin.toml').write_text(
            example.read_text().replace(
                'target = "horizon_client::game::Game<\'_>::break_block"',
                'hook = "no_such_hook"\nhook_version = 1', 1))
        for file in ('break.rs', 'runtime.rs'):
            (unknown / f'example_mod/{file}').write_bytes((example.parent / file).read_bytes())
        bad = subprocess.run([str(cli), 'plan', '--workspace', str(original),
                              '--mods', str(unknown), '--out', str(scratch / 'bad.json')],
                             capture_output=True, text=True)
        assert bad.returncode and json.loads(bad.stderr)['code'] == 'E_HOOK_UNKNOWN'
        assert 'item_damaged' in json.loads(bad.stderr)['message']
    print(json.dumps({'status': 'ok', 'bundles': sorted(where),
                      'compiled_runtime_and_original_body': True,
                      'only_planned_asts_changed': True, 'deterministic_bytes_and_mtimes': True,
                      'incompatible_revision_and_target_rejected': True}, indent=2))


if __name__ == '__main__':
    main()
