#!/usr/bin/env python3
"""Check that a `.hnmod` bundle can be staged on this repository's pinned Horizon.

A bundle builds here only if it names what this repository's pin has:
`[compatibility] horizon_revision` is `compatibility.json`'s (horizon-mixins refuses another
with `E_REVISION`), its `[[module]]` targets and helper files exist in that pin's source,
and every `hook = "<name>"` is a hook of that pin's `native-hooks.json` at the version the
bundle asks for. Nothing is compiled and nothing is run: the sources are read only.

    check_bundle.py BUNDLE...            # `.hnmod` files or unpacked bundle folders
    check_bundle.py --mods DIR           # every bundle a game folder or `mixins/` holds

The pinned source is read from a Git checkout (`--horizon`, default `../horizon`) with
`git show <pin>:<path>`, the same export `tools/horizon.py` stages. A bundle built for
another revision is reported, not refused: only its own launcher pin builds it.
"""
import argparse
import json
from pathlib import Path
import re
import subprocess
import sys
import tomllib
import zipfile

ROOT = Path(__file__).resolve().parents[1]
COMPAT = json.loads((ROOT / "compatibility.json").read_text())
PIN = COMPAT["horizon_revision"]
MIXINS = COMPAT["horizon_mixins_revision"]
GAME = COMPAT.get("game_version", "26.3")


class Missing(Exception):
    """The pinned checkout cannot answer (no Git, no pin, no native-hooks.json)."""


def source(horizon, path):
    """`horizon`'s file at the pin, or None when the pin has no such file."""
    try:
        result = subprocess.run(
            ["git", "-C", str(horizon), "show", f"{PIN}:{path}"],
            capture_output=True, check=False,
        )
    except OSError as e:
        raise Missing(f"git: {e}")
    return result.stdout if result.returncode == 0 else None


def native_hooks(horizon):
    """`native-hooks.json` at the pin, as {name: version}."""
    text = source(horizon, "native-hooks.json")
    if text is None:
        raise Missing(f"native-hooks.json is not at {PIN[:7]} in {horizon}")
    try:
        data = json.loads(text)
    except ValueError as e:
        raise Missing(f"native-hooks.json at {PIN[:7]}: {e}")
    hooks = {}
    for hook in data.get("hooks", []):
        if isinstance(hook, dict) and isinstance(hook.get("name"), str):
            hooks[hook["name"]] = int(hook.get("version", 1))
    return hooks


def read_bundle(path):
    """(manifest, mixin manifest, files, prefix) of a `.hnmod` or an unpacked bundle folder.

    `files` holds every bundled file; `prefix` is how a manifest's `source`/`helper` names
    map onto them (`mixins/<id>/` inside a `.hnmod`, nothing in an unpacked folder)."""
    path = Path(path)
    if path.is_dir():
        # An unpacked bundle folder (this repository's `mixins/<id>/`, or what a build
        # unpacks a `.hnmod` into) has no `horizon-native.json` of its own: the `.hnmod`'s
        # manifest is written at packaging time, from the pin in `compatibility.json`.
        # Its `[compatibility]` is what it pins, so read the manifest from there.
        mixin = path / "horizon-mixin.toml"
        mixin_manifest = tomllib.loads(mixin.read_text()) if mixin.is_file() else {}
        compatibility = mixin_manifest.get("compatibility", {})
        mod = mixin_manifest.get("mod", {})
        packed = path / "horizon-native.json"
        manifest = (json.loads(packed.read_text()) if packed.is_file() else {
            "id": mod.get("id") or path.name,
            "version": mod.get("version", "?"),
            "game": GAME,
            "horizon": compatibility.get("horizon_revision", ""),
            "mixins": MIXINS,
        })
        files = {p.relative_to(path).as_posix(): True for p in path.rglob("*") if p.is_file()}
        # An unpacked bundle's own files sit at its root, a `.hnmod`'s under `mixins/<id>/`.
        return manifest, mixin_manifest, files, ""
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        if "horizon-native.json" not in names:
            raise ValueError(f"{path.name}: no horizon-native.json (not a bundle this game reads)")
        manifest = json.loads(archive.read("horizon-native.json"))
        mod_id = manifest.get("id")
        prefix = f"mixins/{mod_id}/"
        # The standalone check ships a `Cargo.toml` at the bundle's root in an unpacked
        # folder; inside a `.hnmod` every file is under `mixins/<id>/`.
        files = {n: True for n in names if n.startswith(prefix)}
        mixin_path = f"{prefix}horizon-mixin.toml"
        if mixin_path not in names:
            raise ValueError(f"{path.name}: no {mixin_path}")
        text = archive.read(mixin_path)
    return manifest, tomllib.loads(text.decode("utf-8")), files, prefix


def target_exists(horizon, target):
    """Whether `target` (`horizon_client::mod::path::Type<'_>::fn`) is a function at the pin.

    The module path names the file (`game::fov::Game<'_>::f` is `game/fov.rs`); the type's
    own module is the last one, and a type declared in a parent module (`game::Game<'_>`)
    is in that module's file."""
    parts = target.split("::")
    if len(parts) < 3:
        return None
    function = parts[-1]
    path = [p for p in parts[:-2] if not p.startswith(("horizon_", "crate", "self"))]
    if not path:
        return None
    base = "crates/horizon-client/src/" + "/".join(path) + ".rs"
    text = source(horizon, base)
    if text is None and len(path) > 1:
        # A type declared in a parent module: `game::Game<'_>` lives in `game.rs`.
        text = source(horizon, "crates/horizon-client/src/" + "/".join(path[:-1]) + ".rs")
    if text is None:
        return False
    return re.search(rf"\bfn\s+{re.escape(function)}\b", text.decode("utf-8", "replace")) is not None


def check(horizon, path):
    """One bundle's report: revision agreement, modules, helpers, hooks, source files."""
    manifest, mixin, files, prefix = read_bundle(path)
    mod = mixin.get("mod", {})
    compatibility = mixin.get("compatibility", {})
    hooks = native_hooks(horizon)
    report = {
        "id": manifest.get("id") or mod.get("id"),
        "version": manifest.get("version") or mod.get("version"),
        "horizon": manifest.get("horizon"),
        "mixins": manifest.get("mixins"),
        "pinned": (manifest.get("horizon") == PIN and manifest.get("mixins") == MIXINS),
        "modules": [],
        "injections": [],
        "problems": [],
    }
    if not report["pinned"]:
        report["note"] = (
            f"built for Horizon {str(report['horizon'])[:7]} + horizon-mixins "
            f"{str(report['mixins'])[:7]}: this repository stages {PIN[:7]} + {MIXINS[:7]}, so "
            "horizon-mixins refuses it with E_REVISION (its own launcher pin builds it)"
        )
        return report
    for module in mixin.get("module", []):
        name, source_file = module.get("name"), module.get("source")
        entry = {"id": module.get("id"), "name": name, "source": source_file,
                 "file": module.get("file")}
        if source_file and (prefix + source_file) not in files:
            report["problems"].append(f"module {name}: {source_file} is not in the bundle")
        if module.get("file") and source(horizon, module["file"]) is None:
            report["problems"].append(f"module {name}: {module['file']} is not at the pin")
        report["modules"].append(entry)
    for injection in mixin.get("injection", []):
        name = injection.get("hook")
        target = injection.get("target")
        entry = {"id": injection.get("id"), "hook": name, "target": target,
                 "kind": injection.get("kind"),
                 "version": injection.get("hook_version", 1)}
        if name is not None:
            if name not in hooks:
                report["problems"].append(f"injection {entry['id']}: no hook {name!r} at the pin")
            elif hooks[name] < entry["version"]:
                report["problems"].append(
                    f"injection {entry['id']}: hook {name!r} is v{hooks[name]} at the pin, "
                    f"the bundle asks v{entry['version']}")
            else:
                entry["hook_at_pin"] = hooks[name]
        elif target is not None:
            found = target_exists(horizon, target)
            if found is False:
                report["problems"].append(f"injection {entry['id']}: {target} is not at the pin")
            elif found is None:
                report["problems"].append(
                    f"injection {entry['id']}: cannot tell whether {target} is at the pin")
            else:
                entry["target_at_pin"] = True
        else:
            report["problems"].append(f"injection {entry['id']}: no hook and no target")
        helper = injection.get("helper")
        if helper and (prefix + helper) not in files:
            report["problems"].append(f"injection {entry['id']}: helper {helper} is not in the bundle")
        report["injections"].append(entry)
    if mixin.get("mod", {}).get("id") != report["id"]:
        report["problems"].append("horizon-mixin.toml names another mod id")
    if mixin.get("compatibility", {}).get("horizon_revision") != manifest.get("horizon"):
        report["problems"].append("horizon-mixin.toml pins another Horizon revision")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("bundles", nargs="*", help="`.hnmod` files or unpacked bundle folders")
    parser.add_argument("--mods", type=Path, help="a folder of bundles, or a game folder")
    parser.add_argument("--horizon", type=Path, default=ROOT.parent / "horizon",
                        help="the pinned Horizon Git checkout (default: ../horizon)")
    parser.add_argument("--json", action="store_true", help="one JSON report for everything")
    args = parser.parse_args()
    paths = list(args.bundles)
    if args.mods:
        folder = args.mods
        native = folder / "horizon-native-mods"
        if native.is_dir():  # a game folder `tools/install.py` filled
            paths += sorted(str(p) for p in native.glob("*.hnmod"))
        else:  # a folder of bundles: `.hnmod` files, or unpacked bundle folders
            paths += [str(p) for p in sorted(folder.glob("*.hnmod"))]
            paths += [str(p.parent) for p in sorted(folder.glob("*/horizon-mixin.toml"))]
    if not paths:
        parser.error("nothing to check: name a bundle, or --mods a folder")
    horizon = args.horizon.resolve()
    if not (horizon / ".git").exists():
        raise SystemExit(f"Native mod: {horizon} is not a Git checkout (--horizon)")
    reports = []
    for path in paths:
        try:
            reports.append(check(horizon, path))
        except Missing as e:
            raise SystemExit(f"Native mod: {e}")
        except (ValueError, KeyError, zipfile.BadZipFile, OSError) as e:
            # One unreadable file does not hide the others.
            reports.append({"id": Path(path).name, "version": "?", "pinned": False,
                            "modules": [], "injections": [], "problems": [str(e)]})
    if args.json:
        print(json.dumps(reports, indent=1, sort_keys=True))
    else:
        for report in reports:
            state = "pinned" if report["pinned"] else "other pin"
            bad = report["problems"]
            print(f"{report['id']} {report['version']}\t{state}\t"
                  f"{len(report['modules'])} modules, {len(report['injections'])} injections, "
                  f"{'OK' if not bad else f'{len(bad)} problems'}")
            if report.get("note"):
                print(f"  {report['note']}")
            for problem in bad:
                print(f"  ! {problem}")
    return 1 if any(r["problems"] for r in reports) else 0


if __name__ == "__main__":
    raise SystemExit(main())
