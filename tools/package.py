#!/usr/bin/env python3
"""Package the mods as source-only `.hnmod` files, the file Horizon's registry and launcher take.

Each bundle (one `mixins/<id>/horizon-mixin.toml`) becomes `target/bundles/<id>-<version>.hnmod`:
the archive holds `horizon-native.json` and `mixins/<id>/` (only `.rs`, `.toml`, `data/` and the
licence/readme files the registry allows), with fixed dates and modes, so the same sources always
give the same bytes and the same SHA-256. Horizon's `horizon_mods::index::native` reads it without
running anything; the launcher compiles it on the pinned Horizon revision.

    tools/package.py                   # every bundle of mixins/
    tools/package.py --mod slow_wear   # one of them
"""
import argparse
import hashlib
import json
from pathlib import Path
import sys
import tomllib
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
import install  # noqa: E402  (the reader's rules, so packaging writes what it accepts)


def bundle_files(bundle):
    """Every file of `bundle` the registry's reader allows, as archive names -> bytes."""
    files = {}
    for path in sorted(bundle.rglob('*')):
        if not path.is_file():
            continue
        rest = path.relative_to(bundle).as_posix()
        if install.allowed(rest):
            files[f"{bundle.name}/{rest}"] = path.read_bytes()
    return files


def package(bundles):
    compat = json.loads((ROOT / 'compatibility.json').read_text())
    out = []
    for bundle in bundles:
        manifest_path = bundle / 'horizon-mixin.toml'
        mixin = tomllib.loads(manifest_path.read_text())
        mod = mixin['mod']
        if bundle.name != mod['id']:
            raise SystemExit(f"rename mixins/{bundle.name}/ to mixins/{mod['id']}/ (the registry finds it by id)")
        if not mod['id'].replace('_', '').isalnum() or not mod['id'].islower():
            raise SystemExit('the registry takes ids of lowercase letters, digits and _ only')
        revision = mixin.get('compatibility', {}).get('horizon_revision')
        if revision != compat['horizon_revision']:
            raise SystemExit(f"{mod['id']}: horizon-mixin.toml pins {revision}, compatibility.json "
                             f"pins {compat['horizon_revision']}")
        # `horizon_mods::index::native::Manifest` (deny_unknown_fields): schema 1, and the
        # exact revisions tested together. `hooks` lets a launcher build on a later Horizon
        # with the same hook API; the bundles here call helpers too, so `horizon` is exact.
        manifest = dict(schema=1, id=mod['id'], version=mod['version'],
                        game=compat['game_version'], horizon=compat['horizon_revision'],
                        mixins=compat['horizon_mixins_revision'])
        files = {'horizon-native.json': (json.dumps(manifest, indent=2, sort_keys=True) + '\n').encode()}
        for rest, content in bundle_files(bundle).items():
            files[f"mixins/{rest}"] = content
        target = ROOT / 'target/bundles' / f"{mod['id']}-{mod['version']}.hnmod"
        target.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(target, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
            for name, content in sorted(files.items()):
                info = zipfile.ZipInfo(name, (2026, 1, 1, 0, 0, 0))
                info.compress_type = zipfile.ZIP_DEFLATED
                info.external_attr = 0o100644 << 16
                archive.writestr(info, content)
        out.append(dict(file=str(target), size=target.stat().st_size,
                        sha256=hashlib.sha256(target.read_bytes()).hexdigest(),
                        id=mod['id'], version=mod['version'],
                        horizon=compat['horizon_revision'], mixins=compat['horizon_mixins_revision']))
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mod', action='append', default=None,
                        help='only this bundle id (repeatable); default: every bundle of mixins/')
    args = parser.parse_args()
    found = sorted(p.parent for p in (ROOT / 'mixins').glob('*/horizon-mixin.toml'))
    if not found:
        raise SystemExit('no bundle in mixins/: add mixins/<id>/horizon-mixin.toml')
    if args.mod:
        wanted = set(args.mod)
        found = [bundle for bundle in found if bundle.name in wanted]
        missing = wanted - {bundle.name for bundle in found}
        if missing:
            raise SystemExit(f"no bundle for: {', '.join(sorted(missing))}")
    print(json.dumps(package(found), indent=2))
    return 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except (OSError, ValueError) as error:
        print(f"Native mod: {error}", file=sys.stderr)
        raise SystemExit(1)
