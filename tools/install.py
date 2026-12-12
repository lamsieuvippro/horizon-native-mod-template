#!/usr/bin/env python3
"""Install native mods like Horizon Pocket Edition does: `.hnmod` bundles, checked.

A native mod is a `.hnmod` file: a zip holding `horizon-native.json` (its id,
version, game and the Horizon/horizon-mixins revisions it was built for) and its
`mixins/<id>/` sources. `fetch` downloads it from a `horizon-mods` registry
index (or copies it from a local file or folder), checks it exactly as the
launcher and the iOS build do (size, SHA-256, id, path and file rules) and
unpacks the bundle into the mods folder, where `tools/horizon.py --mods MODS`
applies it to the pinned source and compiles it into the game.

    install.py fetch SOURCE MODS ID...   # each mod into MODS/<id>/; MODS/installed.json says what went in
    install.py add FILE MODS             # a `.hnmod` on disk, or a folder with horizon-mixin.toml
    install.py list SOURCE               # every native mod there is, one line each
    install.py info MODS                 # what is installed, as JSON
    install.py names MODS                # "id version, id version"
    install.py remove MODS ID...

SOURCE is a registry `index.json` (a file, or an https URL) whose native-mod
projects list their `.hnmod` files with size and SHA-256, or a folder of
`.hnmod` files, or one `.hnmod` file. Only registry-listed files are taken from
the network (GitHub release assets or dl.playhorizon.dev over https), each
verified before it is opened; nothing in a bundle is run by this script.

The checks are the game's (`horizon_mods::index::native`) and the iOS build's
(`packaging/ios/native_stage.sh`, `tools/ios_native_mods.py` of Horizon PE).
"""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sys
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parents[1]
COMPAT = json.loads((ROOT / "compatibility.json").read_text())
GAME = COMPAT.get("game_version", "26.3")
MAX_FILE = 64 << 20
MAX_EXPANDED = 256 << 20
MAX_ENTRIES = 4096
MAX_MODS = 48
ID = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")


class Refused(Exception):
    pass


def allowed(rest):
    """The files a bundle may hold besides `.rs` and `.toml`, as the registry's reader allows."""
    parts = rest.split("/")
    name = parts[-1]
    in_data = len(parts) >= 2 and (parts[0] == "data" or (len(parts) >= 3 and parts[1] == "data"))
    text = len(parts) <= 2 and (
        name.startswith(("README", "LICENSE", "LICENCE", "COPYING", "NOTICE")) or name == ".gitignore"
    )
    return rest.endswith((".rs", ".toml")) or in_data or text


def read_bundle(archive, expected):
    """The files of the bundle in `archive`, checked. Nothing is written."""
    infos = [i for i in archive.infolist() if not i.is_dir()]
    if len(infos) > MAX_ENTRIES or sum(i.file_size for i in infos) > MAX_EXPANDED:
        raise Refused("too big")
    for info in infos:
        parts = info.filename.split("/")
        mode = info.external_attr >> 16
        if (
            "\\" in info.filename
            or ":" in info.filename
            or any(p in ("", ".", "..") for p in parts)
            or (mode & 0o170000 and mode & 0o170000 != 0o100000)
        ):
            raise Refused(f"bad path {info.filename[:80]}")
    try:
        manifest = json.loads(archive.read("horizon-native.json"))
        mod_id = manifest["id"]
        version = str(manifest.get("version", "?"))
    except (KeyError, ValueError, TypeError):
        raise Refused("no readable horizon-native.json")
    if mod_id != expected:
        raise Refused(f"it is the mod {str(mod_id)[:64]}, not {expected}")
    prefix = f"mixins/{mod_id}/"
    entries = {}
    for info in infos:
        name = info.filename
        if name in ("horizon-native.json", "horizon-mod.toml") or name.startswith(("assets/", "data/")):
            continue
        if not name.startswith(prefix) or not allowed(name[len(prefix):]):
            raise Refused(f"unexpected file {name[:80]}")
        entries[name[len(prefix):]] = archive.read(info)
    if "horizon-mixin.toml" not in entries:
        raise Refused("no horizon-mixin.toml")
    return entries, manifest, version


def checked(path, expected):
    """The bundle in the `.hnmod` at `path`: (files, manifest, version), checked."""
    try:
        with zipfile.ZipFile(path) as archive:
            return read_bundle(archive, expected)
    except zipfile.BadZipFile as e:
        raise Refused(f"not a native mod: {e}")


def download(url, size, sha):
    allowed_url = (
        (url.startswith("https://github.com/") and "/releases/download/" in url)
        or url.startswith("https://dl.playhorizon.dev/mods/")
        or url.startswith("https://raw.githubusercontent.com/")
    )
    if not allowed_url or size > MAX_FILE:
        raise Refused(f"unexpected file {url} ({size} bytes)")
    request = urllib.request.Request(url, headers={"User-Agent": "horizon-native-mod-template"})
    with urllib.request.urlopen(request, timeout=180) as response:
        data = response.read(MAX_FILE + 1)
    if len(data) != size or hashlib.sha256(data).hexdigest() != sha:
        raise Refused("its size or SHA-256 is not the registry's")
    return data


def is_bundle_version(version):
    """Whether a registry version's file is a mixin bundle (`.hnmod`), not a newer `.hmod`."""
    return str(version.get("file", {}).get("url", "")).endswith(".hnmod")


def native(index):
    """The registry's native mods in the bundle format with a version for this game, by id."""
    out = {}
    for project in index.get("projects", []):
        if project.get("kind") != "native-mod":
            continue
        versions = [
            v for v in project.get("versions", [])
            if v.get("game") == GAME and not v.get("revoked") and is_bundle_version(v)
        ]
        if versions:
            out[project["id"]] = (project, versions[0])
    return out


def load_source(source):
    """(registry index or None, local .hnmod files or None) for SOURCE."""
    if source.is_dir():
        return None, sorted(source.glob("*.hnmod"))
    if source.is_file() and source.suffix == ".hnmod":
        return None, [source]
    text = source.read_text(encoding="utf-8") if source.is_file() else read_url(str(source))
    index = json.loads(text)
    if not isinstance(index, dict) or "projects" not in index:
        raise ValueError(f"{source} is not a registry index")
    return index, None


def read_url(url):
    if not url.startswith("https://"):
        raise ValueError(f"only https indexes are read from the network: {url}")
    request = urllib.request.Request(url, headers={"User-Agent": "horizon-native-mod-template"})
    with urllib.request.urlopen(request, timeout=180) as response:
        return response.read(MAX_FILE).decode("utf-8")


def version_of(bundle):
    """The `version` of a bundle's `[mod]` table (no TOML reader: any Python 3 runs this)."""
    text = (bundle / "horizon-mixin.toml").read_text(encoding="utf-8")
    table = re.search(r"(?ms)^\[mod\]\s*$(.*?)(?=^\[)", text + "\n[")
    found = table and re.search(r'(?m)^version\s*=\s*"([^"]*)"', table.group(1))
    return found.group(1) if found else "?"


def install_bundle(files, mod_id, mods):
    """Write a checked bundle's files to MODS/<id>/, replacing what was there."""
    dest = mods / mod_id
    if dest.exists():
        shutil.rmtree(dest)
    for rest, content in files.items():
        target = dest / rest
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)


def remembered(mods):
    path = mods / "installed.json"
    if not path.is_file():
        return {"mods": {}}
    try:
        report = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        return {"mods": {}}
    report.setdefault("mods", {})
    return report


def remember(mods, mod_id, entry):
    report = remembered(mods)
    report["mods"][mod_id] = entry
    mods.mkdir(parents=True, exist_ok=True)
    (mods / "installed.json").write_text(json.dumps(report, indent=1, sort_keys=True) + "\n", encoding="utf-8")


def forget(mods, mod_id):
    report = remembered(mods)
    report["mods"].pop(mod_id, None)
    (mods / "installed.json").write_text(json.dumps(report, indent=1, sort_keys=True) + "\n", encoding="utf-8")


def fetch(source, mods, ids):
    index, local = load_source(source)
    registry = native(index) if index is not None else {}
    report = {"fetched": [], "refused": []}
    ids = sorted(set(ids))
    if len(ids) > MAX_MODS:
        raise SystemExit(f"{len(ids)} mods: at most {MAX_MODS} go in one build")
    for mod in ids:
        try:
            if not ID.match(mod):
                raise Refused("not a mod id")
            own = ROOT / "mixins" / mod
            if (own / "horizon-mixin.toml").is_file():
                dest = mods / mod
                if dest.exists():
                    shutil.rmtree(dest)
                shutil.copytree(own, dest, symlinks=False)
                remember(mods, mod, {"version": version_of(dest), "from": "mixins/"})
                report["fetched"].append({"id": mod, "version": version_of(dest), "from": "mixins/"})
                continue
            if local is not None:
                path = next((p for p in local if manifest_id(p) == mod), None)  # noqa: B023
                if path is None:
                    raise Refused(f"no {mod}.hnmod in {source}")
                files, manifest, version = checked(path, mod)
                install_bundle(files, mod, mods)
                sha = hashlib.sha256(path.read_bytes()).hexdigest()
                remember(mods, mod, {"version": version, "from": str(path), "sha256": sha})
                report["fetched"].append({"id": mod, "version": version, "from": str(path), "sha256": sha})
                continue
            if mod not in registry:
                raise Refused(f"not in the index as a native mod for {GAME}")
            project, version = registry[mod]
            file = version["file"]
            data = download(file["url"], int(file["size"]), file["sha256"])
            archive = mods / f".{mod}.hnmod"
            mods.mkdir(parents=True, exist_ok=True)
            archive.write_bytes(data)
            try:
                files, manifest, version_text = checked(archive, mod)
            finally:
                archive.unlink()
            install_bundle(files, mod, mods)
            entry = {"version": version["version"], "name": project.get("name", mod), "from": "registry",
                     "url": file["url"], "sha256": file["sha256"],
                     "horizon": manifest.get("horizon"), "mixins": manifest.get("mixins")}
            remember(mods, mod, entry)
            report["fetched"].append({"id": mod, **entry})
        except Refused as e:
            report["refused"].append({"id": mod, "why": str(e)})
        except OSError as e:
            report["refused"].append({"id": mod, "why": f"could not be fetched: {e}"})
    return report


def add(path, mods):
    """Install one `.hnmod` file, or a folder holding a bundle, under its own id."""
    path = path.resolve()
    if path.is_dir():
        if not (path / "horizon-mixin.toml").is_file():
            raise SystemExit(f"{path} has no horizon-mixin.toml")
        mod_id = re.search(r'(?m)^id\s*=\s*"([^"]+)"', path.joinpath("horizon-mixin.toml").read_text())
        mod_id = mod_id.group(1) if mod_id else path.name
        dest = mods / mod_id
        if dest.exists():
            shutil.rmtree(dest)
        shutil.copytree(path, dest, symlinks=False)
        remember(mods, mod_id, {"version": version_of(dest), "from": str(path)})
        return {"id": mod_id, "version": version_of(dest), "from": str(path)}
    expected = manifest_id(path)
    files, manifest, version = checked(path, expected)
    install_bundle(files, manifest["id"], mods)
    sha = hashlib.sha256(path.read_bytes()).hexdigest()
    remember(mods, manifest["id"], {"version": version, "from": str(path), "sha256": sha,
                                    "horizon": manifest.get("horizon"), "mixins": manifest.get("mixins")})
    return {"id": manifest["id"], "version": version, "from": str(path), "sha256": sha}


_IDS = {}


def manifest_id(path):
    """The id inside a `.hnmod`, read before checking its contents."""
    if path in _IDS:
        return _IDS[path]
    _IDS[path] = _read_id(path)
    return _IDS[path]


def _read_id(path):
    try:
        with zipfile.ZipFile(path) as archive:
            return json.loads(archive.read("horizon-native.json"))["id"]
    except (zipfile.BadZipFile, KeyError, ValueError, TypeError) as e:
        raise Refused(f"not a native mod: {e}")


def installed(mods):
    """What is installed: the remembered report, falling back to the folders themselves."""
    report = remembered(mods)
    mods.mkdir(parents=True, exist_ok=True)
    out = {}
    for bundle in sorted(p.parent for p in mods.glob("*/horizon-mixin.toml")):
        entry = dict(report["mods"].get(bundle.name, {}))
        entry.setdefault("version", version_of(bundle))
        out[bundle.name] = entry
    return out


def main():
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    command, *args = sys.argv[1:]
    if command == "fetch" and len(args) >= 3:
        report = fetch(Path(args[0]), Path(args[1]), args[2:])
        print(json.dumps(report, indent=1))
        if report["refused"] or not report["fetched"]:
            for refused in report["refused"]:
                print(f"::error::{refused['id']}: {refused['why']}", file=sys.stderr)
            raise SystemExit(1)
    elif command == "add" and len(args) == 2:
        print(json.dumps(add(Path(args[0]), Path(args[1])), indent=1))
    elif command == "remove" and len(args) >= 2:
        mods = Path(args[0])
        gone = []
        for mod in args[1:]:
            dest = mods / mod
            if dest.exists():
                shutil.rmtree(dest)
                forget(mods, mod)
                gone.append(mod)
        print(json.dumps({"removed": gone}, indent=1))
    elif command == "info" and len(args) == 1:
        print(json.dumps(installed(Path(args[0])), indent=1, sort_keys=True))
    elif command == "names" and len(args) == 1:
        mods = installed(Path(args[0]))
        print(", ".join(f"{mod_id} {entry['version']}" for mod_id, entry in sorted(mods.items())))
    elif command == "list" and len(args) == 1:
        index, local = load_source(Path(args[0]))
        seen = set()
        for bundle in sorted(p.parent for p in (ROOT / "mixins").glob("*/horizon-mixin.toml")):
            print(f"{bundle.name}\tmixins/ {version_of(bundle)}\tthis repository's bundle")
            seen.add(bundle.name)
        if index is not None:
            for mod, (project, version) in sorted(native(index).items()):
                summary = " ".join(str(project.get("summary", "")).split())
                print(f"{mod}\t{project.get('name', mod)} {version['version']}\t{summary}")
                seen.add(mod)
        for path in local or []:
            try:
                with zipfile.ZipFile(path) as archive:
                    manifest = json.loads(archive.read("horizon-native.json"))
            except (zipfile.BadZipFile, KeyError, ValueError):
                continue
            if manifest.get("id") in seen:
                continue
            seen.add(manifest.get("id"))
            print(f"{manifest.get('id')}\t{manifest.get('id')} {manifest.get('version', '?')}\t{path.name}")
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError) as error:
        print(f"Native mod: {error}", file=sys.stderr)
        raise SystemExit(1)
