#!/usr/bin/env python3
"""Install Horizon mods into a game folder the way the launcher and the game do.

Horizon's registry (`horizon-rust.github.io/horizon-mods/index.json`) publishes mods as
two kinds of file, and each goes where Horizon puts it:

* a `native-mod`'s **`.hnmod`**: a source-only mixin bundle (`horizon-native.json` and
  `mixins/<id>/`). The launcher keeps the file whole, in
  `<game>/horizon-native-mods/<id>.hnmod` (`native_mods::INSTALLED`), and unpacks and
  compiles it into a game of its own; `tools/horizon.py` does the same from that folder.
* a `mod`'s **content `.hmod`** whose capabilities are `registries` only: blocks, items
  and data, no code. The game installs it as `<game>/horizon-mods/<id>.hmod`
  (`mod_list::DIR`, `mod_registry::install`) and loads it with no rebuild.

Either install also writes `mod.<id>:true` into `<game>/horizon-mods.txt`, which is what
turns a mod on for the launcher's build and for the game (`mod_list`).

A file the pinned game cannot run is refused with the reason instead of being installed
dead: a `.hmod` that carries code (`mod_registry::needs_port`), and a `.hmod` "native"
source package with no `horizon-native.json` (the iOS catalog's format; this game builds
native mods from `.hnmod` bundles only).

    install.py fetch SOURCE GAME ID...   # registry index (file or https), a folder, or one file
    install.py add FILE GAME             # one `.hnmod`/`.hmod`, or a folder of them
    install.py list SOURCE               # every mod SOURCE has for this game, one line each
    install.py info GAME                 # what is installed and on, as JSON
    install.py names GAME                # "id version, id version"
    install.py remove GAME ID...         # remove the files and their `mod.<id>` lines

GAME is a game folder: an instance's folder, the one holding `options.txt` and
`horizon-mods.txt`. Files are checked against the index's size and SHA-256 before they
are opened, and against Horizon's own reader rules
(`horizon_mods::index::native::Bundle::read`, `horizon_mods::manifest`): paths, entry
counts, file kinds, the id and revision agreement. Nothing in a mod is run here. The
registry's own storage and GitHub releases are the only addresses downloaded; a *local*
index may name `file://` paths or paths beside itself, for offline use.

The author's minisign signature is not checked here (the launcher checks it when the
project has a key); the reviewed file is pinned by its SHA-256, which is checked.
"""
import hashlib
import json
from pathlib import Path
import re
import shutil
import sys
from itertools import groupby
import tomllib
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parents[1]
COMPAT = json.loads((ROOT / "compatibility.json").read_text())
GAME = COMPAT.get("game_version", "26.3")
PIN = COMPAT.get("horizon_revision")
MIXINS_PIN = COMPAT.get("horizon_mixins_revision")
# `horizon_mods::index::MAX_FILE`: the biggest file the registry serves.
MAX_FILE = 64 << 20
# `horizon_mods::index::native::Bundle::read`: the most source files one bundle may hold.
MAX_SOURCES = 512
# The game's two folders and its list, as the launcher and the game name them.
NATIVE_DIR = "horizon-native-mods"  # `native_mods::INSTALLED`
MODS_DIR = "horizon-mods"  # `mod_list::DIR`
MODS_LIST = "horizon-mods.txt"  # `mod_list::FILE`
# `horizon_mods::manifest`: a content mod's API lines.
APIS = ("0.1", "0.2", "0.3")
# `horizon_mods::manifest::Manifest` (deny_unknown_fields), the keys this reader accepts.
CONTENT_KEYS = {
    "id", "name", "version", "description", "authors", "api", "side", "capabilities",
    "namespaces", "experimental",
}
# `mod_registry::needs_port`: a `.hmod` may do more than add content only while every
# capability it lists is `registries`.
CONTENT_CAPABILITIES = {"registries"}
WASM_GONE = (
    "it carries mod.wasm: WebAssembly mods don't run any more (port the code to a native mod)"
)
ID = re.compile(r"^[A-Za-z0-9_-]{1,100}$")


class Refused(Exception):
    """Why a mod can't be installed here."""


def allowed(rest):
    """Whether a bundle may hold `rest` (its path under `mixins/<id>/`), as the registry
    reader allows: sources and manifests, `data/` (the bundle's or a crate's), and the
    text files a crate folder carries (`horizon_mods::index::native::allowed`)."""
    parts = rest.split("/")
    name = parts[-1]
    in_data = len(parts) >= 2 and (parts[0] == "data" or (len(parts) >= 3 and parts[1] == "data"))
    text = len(parts) <= 2 and (
        name.startswith(("README", "LICENSE", "LICENCE", "COPYING", "NOTICE")) or name == ".gitignore"
    )
    return rest.endswith((".rs", ".toml")) or in_data or text


def paths_ok(infos):
    """Refuse what the game's zip reader refuses: absolute, escaping or link entries."""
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
    if sum(i.file_size for i in infos) > MAX_FILE:
        raise Refused("it expands beyond 64 MiB")


def content_file(name):
    """Whether `name` is a mod's content (`horizon-mod.toml`, `assets/`, `data/`), which a
    native bundle skips and the game reads separately."""
    return name == "horizon-mod.toml" or name.startswith(("assets/", "data/"))


def read_bundle(archive, expected):
    """The files and manifest of the mixin bundle in `archive`
    (`horizon_mods::index::native::Bundle::read`). Nothing is written."""
    infos = [i for i in archive.infolist() if not i.is_dir()]
    paths_ok(infos)
    names = {i.filename for i in infos}
    if "mod.wasm" in names:
        raise Refused(WASM_GONE)
    try:
        manifest = json.loads(archive.read("horizon-native.json"))
    except (KeyError, ValueError) as e:
        raise Refused(f"no readable horizon-native.json: {e}")
    if not isinstance(manifest, dict):
        raise Refused("horizon-native.json is not an object")
    mod_id = manifest.get("id")
    revision_ok = lambda v: isinstance(v, str) and len(v) == 40 and all(c in "0123456789abcdef" for c in v)
    if (
        manifest.get("schema") != 1
        or not isinstance(mod_id, str)
        or not ID.match(mod_id)
        or not isinstance(manifest.get("version"), str)
        or not manifest["version"]
        or not isinstance(manifest.get("game"), str)
        or not manifest["game"]
        or not revision_ok(manifest.get("horizon"))
        or not revision_ok(manifest.get("mixins"))
        or manifest.get("hooks") == 0
    ):
        raise Refused(
            "invalid horizon-native.json: schema 1, id, version, game and exact revisions required"
        )
    if mod_id != expected:
        raise Refused(f"it is the mod {mod_id[:64]}, not {expected}")
    content_id = None
    if "horizon-mod.toml" in names:
        try:
            content_id = tomllib.loads(archive.read("horizon-mod.toml").decode("utf-8")).get("id")
        except (ValueError, UnicodeDecodeError) as e:
            raise Refused(f"its horizon-mod.toml is unreadable: {e}")
    if content_id is not None and content_id != mod_id:
        raise Refused(f"its horizon-mod.toml is mod {str(content_id)[:64]}, its bundle {mod_id}")
    prefix = f"mixins/{mod_id}/"
    files = {}
    for info in infos:
        name = info.filename
        if name == "horizon-native.json" or content_file(name):
            continue
        if not name.startswith(prefix):
            raise Refused(f"unexpected native source: {name[:80]}")
        rest = name[len(prefix):]
        if not allowed(rest):
            raise Refused(f"unexpected native source: {name[:80]}")
        if len(files) >= MAX_SOURCES:
            raise Refused(f"native bundle has too many entries (over {MAX_SOURCES})")
        files[rest] = archive.read(info)
    source = files.get("horizon-mixin.toml")
    if source is None:
        raise Refused("missing horizon-mixin.toml")
    try:
        mixin = tomllib.loads(source.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as e:
        raise Refused(f"horizon-mixin.toml is unreadable: {e}")
    info = mixin.get("mod", {})
    compatibility = mixin.get("compatibility", {})
    if (
        info.get("id") != mod_id
        or info.get("version") != manifest["version"]
        or compatibility.get("horizon_revision") != manifest["horizon"]
    ):
        raise Refused("native manifest and mixin identity/revision differ")
    return files, manifest


def read_content(archive, expected):
    """A content mod's manifest (`horizon_mods::manifest`, `deny_unknown_fields`), checked."""
    infos = [i for i in archive.infolist() if not i.is_dir()]
    paths_ok(infos)
    if any(i.filename == "mod.wasm" for i in infos):
        raise Refused(WASM_GONE)
    try:
        text = archive.read("horizon-mod.toml").decode("utf-8")
    except KeyError:
        raise Refused("no horizon-native.json and no horizon-mod.toml: not a mod this game reads")
    except UnicodeDecodeError as e:
        raise Refused(f"horizon-mod.toml is not UTF-8: {e}")
    try:
        manifest = tomllib.loads(text)
    except ValueError as e:
        raise Refused(f"horizon-mod.toml is unreadable: {e}")
    unknown = set(manifest) - CONTENT_KEYS
    if "native" in unknown:
        table = manifest.get("native") or {}
        raise Refused(
            "it is a `[native]` source package (Horizon "
            f"{str(table.get('horizon', '?'))[:7]}, the iOS/SDK format): the game at {PIN[:7]} "
            "reads no `[native]` table in horizon-mod.toml and builds native mods from `.hnmod` "
            "bundles only (`horizon_mods::index::native`)"
        )
    if "wasm" in unknown:
        raise Refused(
            "its horizon-mod.toml has a `[wasm]` table: WebAssembly mods don't run any more "
            "(port the code to a native mod)"
        )
    if unknown:
        raise Refused(f"horizon-mod.toml has {sorted(unknown)[0]!r}, which this game refuses")
    if not isinstance(manifest.get("id"), str) or not ID.match(manifest["id"]):
        raise Refused("horizon-mod.toml has no plain id")
    if manifest["id"] != expected:
        raise Refused(f"it is the mod {manifest['id'][:64]}, not {expected}")
    for key in ("name", "version"):
        if not isinstance(manifest.get(key), str) or not manifest[key]:
            raise Refused(f"horizon-mod.toml has no {key}")
    if manifest.get("api") not in APIS:
        raise Refused(f"its api is {manifest.get('api')!r}: this game reads {', '.join(APIS)}")
    capabilities = manifest.get("capabilities") or []
    if not isinstance(capabilities, list) or set(capabilities) - CONTENT_CAPABILITIES:
        raise Refused(
            "it carries code (capabilities: "
            f"{', '.join(map(str, capabilities)) or 'none not listed'}): the game doesn't run "
            "`.hmod` code any more (mod_registry::needs_port): install it as a mixin bundle "
            "(`.hnmod`) or compile it in"
        )
    return text, manifest


def inspect(path, expected=None):
    """What `path` holds, checked: ("native", files, manifest) or ("content", bytes, manifest).

    `expected` is the id the file must be; without it the file's own id is used first."""
    path = Path(path)
    if expected is None:
        expected = manifest_id(path)
    if not ID.match(expected):
        raise Refused(f"{expected!r} is not a mod id")
    try:
        archive = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError) as e:
        raise Refused(f"not a mod file: {e}")
    with archive:
        names = archive.namelist()
        if "horizon-native.json" in names:
            files, manifest = read_bundle(archive, expected)
            return "native", files, manifest
        if "horizon-mod.toml" in names:
            _, manifest = read_content(archive, expected)
            return "content", path.read_bytes(), manifest
        raise Refused(wrapped(names)
                      or "no horizon-native.json and no horizon-mod.toml: not a mod this game reads")


def wrapped(names):
    """Why a file with no root manifest is not one this game reads, when its layout says
    what it is instead: a nested manifest, or a source tree under `native-mods/<id>/`
    (the iOS SDK's build output, `tools/ios_native_sdk.py`)."""
    for name in names:
        if name.endswith("/horizon-native.json"):
            return (
                f"its horizon-native.json is at {name[:80]}, not at the root: the game reads a "
                "bundle whose manifest is at the root"
            )
    for name in names:
        parts = name.split("/")
        if len(parts) >= 4 and "mixins" in parts and parts[-1] == "horizon-mixin.toml":
            where = "/".join(parts[:-3]) or "."
            return (
                f"it is a wrapped source tree ({where}/mixins/<id>/), with no horizon-native.json: "
                "not a bundle this game reads (the iOS SDK's build folder, not a registry file)"
            )
    return None


def manifest_id(path):
    """The id inside a mod file, read before its other checks."""
    try:
        with zipfile.ZipFile(path) as archive:
            names = archive.namelist()
            if "horizon-native.json" in names:
                return json.loads(archive.read("horizon-native.json"))["id"]
            if "horizon-mod.toml" in names:
                return tomllib.loads(archive.read("horizon-mod.toml").decode("utf-8"))["id"]
    except (zipfile.BadZipFile, KeyError, ValueError, TypeError, OSError) as e:
        raise Refused(f"not a mod file: {e}")
    raise Refused(wrapped(names_inside(path))
                  or "no id in the file (no horizon-native.json or horizon-mod.toml)")


def names_inside(path):
    """The entry names of `path`'s archive, or none when it is not a zip."""
    try:
        with zipfile.ZipFile(path) as archive:
            return archive.namelist()
    except (zipfile.BadZipFile, OSError):
        return []


# --- the registry's index ---------------------------------------------------------------

def load_source(source):
    """(index, local files) for SOURCE: a registry index (a path or an https URL), a folder
    of `.hnmod`/`.hmod` files, or one such file."""
    source = Path(source) if not str(source).startswith("https://") else source
    if source.is_dir():
        return None, sorted(p for p in source.iterdir() if p.suffix in (".hnmod", ".hmod") and p.is_file()), True
    if source.is_file() and source.suffix in (".hnmod", ".hmod"):
        return None, [source], True
    local = source.is_file()
    text = source.read_text(encoding="utf-8") if local else read_url(str(source))
    try:
        index = json.loads(text)
    except ValueError as e:
        raise ValueError(f"{source} is not a registry index: {e}")
    if not isinstance(index, dict) or not isinstance(index.get("projects"), list):
        raise ValueError(f"{source} is not a registry index")
    return index, None, local


def read_url(url):
    if not url.startswith("https://"):
        raise ValueError(f"only https indexes are read from the network: {url}")
    request = urllib.request.Request(url, headers={"User-Agent": "horizon-native-mod-template"})
    try:
        with urllib.request.urlopen(request, timeout=180) as response:
            return response.read(MAX_FILE).decode("utf-8")
    except OSError as e:
        raise ValueError(f"{url}: {e}")


def needs_port(version):
    """`mod_registry::needs_port`: a `.hmod` that lists any capability but `registries`."""
    return str(version.get("file", {}).get("name", "")).endswith(".hmod") and any(
        c != "registries" for c in version.get("capabilities") or []
    )


def revoked(index):
    """The taken-down (id, sha256) pairs; a pair with no hash revokes every version."""
    out = set()
    for entry in index.get("revoked", []):
        if isinstance(entry, dict) and isinstance(entry.get("id"), str):
            out.add((entry["id"], str(entry.get("sha256") or "")))
    return out


def choice(index, project):
    """The version of `project` this game installs: (version, kind, why, category).

    `kind` is `"bundle"` or `"content"` when there is a version, else None; `why` says why
    there is none, and `category` is a stable label for grouping (`"?ios-hmod"`, ...).
    Newest first, for this game, not taken down, the way `Index::installable` and the
    launcher's `newest` pick.
    """
    taken_down = revoked(index)
    versions = [
        v for v in project.get("versions", [])
        if v.get("game") == GAME
        and (project["id"], str(v.get("file", {}).get("sha256", ""))) not in taken_down
        and (project["id"], "") not in taken_down
    ]
    versions.sort(key=lambda v: str(v.get("published", "")), reverse=True)
    name = lambda v: str(v.get("file", {}).get("name", ""))
    if project.get("kind") == "native-mod":
        for version in versions:
            if name(version).endswith(".hnmod"):
                return version, "bundle", None, "bundle"
        for version in versions:
            if name(version).endswith(".hmod"):
                return None, None, (
                    f"{name(version)} is a .hmod source package with no horizon-native.json: "
                    "the iOS catalog's format. The game at "
                    f"{PIN[:7]} builds native mods from `.hnmod` bundles only"
                ), "ios-hmod"
        return None, None, f"the registry has no native-mod file for {GAME}", "no-version"
    if project.get("kind") == "mod":
        for version in versions:
            if name(version).endswith(".hmod") and not needs_port(version):
                return version, "content", None, "content"
        for version in versions:
            if needs_port(version):
                return None, None, (
                    f"{name(version)} carries code (capabilities: "
                    f"{', '.join(version.get('capabilities') or []) or 'none'}): the game doesn't "
                    "run `.hmod` code any more (mod_registry::needs_port). Install it as a mixin "
                    "bundle (`.hnmod`) or compile it in"
                ), "carries-code"
        return None, None, f"the registry has no content mod for {GAME}", "no-version"
    return None, None, f"it is a {project.get('kind')}, not a mod", "not-mod"


def entry(index, mod_id):
    """(project, version, kind, why) for `mod_id`; version and kind are None without one."""
    for project in index.get("projects", []):
        if isinstance(project, dict) and project.get("id") == mod_id:
            if project.get("kind") not in ("native-mod", "mod"):
                return project, None, None, f"it is a {project.get('kind')}, not a mod"
            version, kind, why, _ = choice(index, project)
            return project, version, kind, why
    return None, None, None, f"the registry has no mod {mod_id}"


# --- downloading ------------------------------------------------------------------------

def download(file, local):
    """The bytes of `file` (a registry `file` object), checked against its size and SHA-256."""
    url = str(file.get("url", ""))
    name = str(file.get("name", ""))
    size = int(file.get("size", 0))
    digest = str(file.get("sha256", ""))
    if (
        not name.endswith((".hnmod", ".hmod"))
        or "/" in name
        or ".." in name
        or not re.fullmatch(r"[A-Za-z0-9_.+-]{1,120}", name)
    ):
        raise Refused(f"unexpected file name {name[:80]}")
    if size <= 0 or size > MAX_FILE:
        raise Refused(f"{name}: the registry's size is {size} bytes")
    if len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
        raise Refused(f"{name}: the registry's SHA-256 is not 64 hex digits")
    # Where the index came from says nothing about where the file is: CI downloads the index
    # with curl (so it is a local file) and its entries point at GitHub releases, which was
    # refused as "unsupported address". The entry's own address decides.
    if url.startswith("https://"):
        data = read_https(url)
    elif local:
        data = read_file_url(url, local)
    else:
        raise Refused(f"unsupported address {url[:80]}")
    if len(data) != size:
        raise Refused(f"{name}: {len(data)} bytes, the registry's {size}")
    if hashlib.sha256(data).hexdigest() != digest:
        raise Refused(f"{name}: not the file the registry lists (its SHA-256 differs)")
    return data


def read_https(url):
    allowed = (
        (url.startswith("https://github.com/") and "/releases/download/" in url and ".." not in url)
        or url.startswith("https://dl.playhorizon.dev/mods/")
    )
    if not allowed:
        raise Refused(f"unexpected file address {url[:120]}: release files on GitHub or the Horizon mirror only")
    request = urllib.request.Request(url, headers={"User-Agent": "horizon-native-mod-template"})
    try:
        with urllib.request.urlopen(request, timeout=180) as response:
            data = response.read(MAX_FILE + 1)
    except OSError as e:
        raise Refused(f"could not be fetched: {e}")
    if len(data) > MAX_FILE:
        raise Refused("the file is larger than 64 MiB")
    return data


def read_file_url(url, index_is_local):
    """A `file://` address or a path, read only for a local index (offline mirrors, tests)."""
    if not index_is_local:
        raise Refused("only an https address is downloaded for a remote index")
    if url.startswith("file://"):
        path = Path(url[len("file://"):])
    elif "://" in url:
        raise Refused(f"unsupported address {url[:80]}")
    else:
        path = Path(url)
    try:
        return path.read_bytes()
    except OSError as e:
        raise Refused(f"could not be read: {e}")


# --- installing into a game folder -------------------------------------------------------

def game_folder(path):
    """GAME, made if missing: a game folder, or a new one to be filled."""
    path = Path(path)
    if path.exists() and not path.is_dir():
        raise ValueError(f"{path} is not a folder")
    path.mkdir(parents=True, exist_ok=True)
    return path


def enabled(game):
    """The mod ids `mod.<id>:true` in `<game>/horizon-mods.txt`."""
    out = set()
    path = game / MODS_LIST
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            key, _, value = line.partition(":")
            if key.strip().startswith("mod.") and value.strip() == "true":
                out.add(key.strip()[len("mod."):])
    return out


def enable(game, mod_id, on=True):
    """Turn `mod_id` on (or off) in `horizon-mods.txt`, keeping every other line
    (`java::set_enabled`: the launcher and the game read this list)."""
    path = game / MODS_LIST
    text = path.read_text(encoding="utf-8") if path.is_file() else ""
    key = f"mod.{mod_id}"
    lines = [l for l in text.splitlines() if l.partition(":")[0].strip() != key]
    if on:
        lines.append(f"{key}:true")
    path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")


def install_native(game, mod_id, data):
    """Write a checked bundle whole to `<game>/horizon-native-mods/<id>.hnmod`, as the
    launcher keeps it, and turn it on."""
    folder = game / NATIVE_DIR
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"{mod_id}.hnmod"
    replaced = target.is_file() and target.read_bytes() != data
    target.write_bytes(data)
    enable(game, mod_id, True)
    return target, replaced


def install_content(game, mod_id, data):
    """Write a checked content mod to `<game>/horizon-mods/<id>.hmod`, where the game's own
    browser installs it, and turn it on."""
    folder = game / MODS_DIR
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"{mod_id}.hmod"
    replaced = target.is_file() and target.read_bytes() != data
    target.write_bytes(data)
    enable(game, mod_id, True)
    return target, replaced


def note_revision(manifest):
    """A line when a bundle pins revisions this repository does not stage."""
    pins = (manifest.get("horizon"), manifest.get("mixins"))
    if pins == (PIN, MIXINS_PIN):
        return None
    return (
        f"pins Horizon {pins[0][:7]} and horizon-mixins {pins[1][:7]}: "
        f"`tools/horizon.py` stages {PIN[:7]} and {MIXINS_PIN[:7]}, so it refuses this bundle "
        "with E_REVISION; the launcher builds it on its own pin"
    )


def place(game, path, mod_id):
    """Check the file at `path` and install it into `game`; returns the report entry."""
    kind, body, manifest = inspect(path, mod_id)
    data = path.read_bytes()
    if kind == "native":
        target, replaced = install_native(game, mod_id, data)
    else:
        target, replaced = install_content(game, mod_id, data)
    entry = {
        "id": mod_id,
        "version": manifest.get("version", "?"),
        "kind": "mixin-bundle" if kind == "native" else "content-mod",
        "file": str(target.relative_to(game)),
        "sha256": hashlib.sha256(data).hexdigest(),
        "size": len(data),
        "replaced": replaced,
    }
    note = note_revision(manifest) if kind == "native" else None
    if note:
        entry["revision_note"] = note
    return entry


def fetch(source, game, ids):
    """Install the mods `ids` of SOURCE into the game folder `game`."""
    index, local_files, local = load_source(source)
    game = game_folder(game)
    report = {"game": str(game), "installed": [], "refused": []}
    for mod_id in sorted(set(ids)):
        try:
            if not ID.match(mod_id):
                raise Refused(f"{mod_id!r} is not a mod id")
            path = None
            if local_files is not None:
                path = next((p for p in local_files if manifest_id(p) == mod_id), None)
                if path is None:
                    raise Refused(f"no {mod_id} file in {source}")
            else:
                project, version, kind, why = entry(index, mod_id)
                if version is None:
                    raise Refused(why)
                file = version.get("file") or {}
                data = download(file, local)
                staging = game / ".download"
                staging.mkdir(parents=True, exist_ok=True)
                path = staging / str(file["name"])
                path.write_bytes(data)
                try:
                    report["installed"].append({**place(game, path, mod_id),
                                                "name": project.get("name", mod_id),
                                                "from": file.get("url"),
                                                "registry_sha256": file.get("sha256")})
                finally:
                    path.unlink(missing_ok=True)
                    if not any(staging.iterdir()):
                        staging.rmdir()
                continue
            report["installed"].append(place(game, path, mod_id))
        except Refused as e:
            report["refused"].append({"id": mod_id, "why": str(e)})
    return report


def add(path, game):
    """Install one `.hnmod`/`.hmod`, or every one in a folder, under its own id."""
    path = Path(path)
    game = game_folder(game)
    if path.is_dir():
        files = sorted(p for p in path.iterdir() if p.suffix in (".hnmod", ".hmod") and p.is_file())
        if not files:
            raise ValueError(f"{path} holds no .hnmod or .hmod")
    elif path.is_file():
        files = [path]
    else:
        raise ValueError(f"{path} is not a file or folder")
    report = {"game": str(game), "installed": [], "refused": []}
    for file in files:
        try:
            report["installed"].append(place(game, file, manifest_id(file)))
        except Refused as e:
            report["refused"].append({"id": file.name, "why": str(e)})
    return report


# --- reading a game folder ---------------------------------------------------------------

def installed(game):
    """What is installed in `game`, by id: its manifest, file and whether it is on."""
    game = Path(game)
    if not game.is_dir():
        raise ValueError(f"{game} is not a folder")
    on = enabled(game)
    out = {}
    for path in sorted((game / NATIVE_DIR).glob("*.hnmod")) + sorted((game / NATIVE_DIR).glob("*.hmod")):
        try:
            with zipfile.ZipFile(path) as archive:
                manifest = json.loads(archive.read("horizon-native.json"))
        except (zipfile.BadZipFile, KeyError, ValueError, OSError):
            manifest = {}
        mod_id = manifest.get("id") or path.stem
        out[mod_id] = {
            "version": manifest.get("version", "?"),
            "kind": "mixin-bundle",
            "file": str(path.relative_to(game)),
            "enabled": mod_id in on,
            "horizon": manifest.get("horizon"),
            "mixins": manifest.get("mixins"),
        }
    for path in sorted((game / MODS_DIR).glob("*.hmod")):
        if path.stem in out:
            # A `.hmod` beside a `.hnmod` of one id is that mod's old file: the
            # launcher prefers the bundle and the game reads the newest.
            continue
        try:
            with zipfile.ZipFile(path) as archive:
                manifest = tomllib.loads(archive.read("horizon-mod.toml").decode("utf-8"))
        except (zipfile.BadZipFile, KeyError, ValueError, UnicodeDecodeError, OSError):
            manifest = {}
        mod_id = manifest.get("id") or path.stem
        out[mod_id] = {
            "version": manifest.get("version", "?"),
            "kind": "content-mod",
            "file": str(path.relative_to(game)),
            "enabled": mod_id in on,
            "capabilities": manifest.get("capabilities") or [],
        }
    return out


def remove(game, ids):
    """Remove the files of `ids` from `game` and turn them off; returns what was removed."""
    game = Path(game)
    gone = []
    for mod_id in ids:
        removed = []
        for path in (game / NATIVE_DIR).glob(f"{mod_id}.*"):
            path.unlink()
            removed.append(str(path.relative_to(game)))
        for path in (game / MODS_DIR).glob(f"{mod_id}.hmod"):
            path.unlink()
            removed.append(str(path.relative_to(game)))
        if removed:
            enable(game, mod_id, False)
            gone.append({"id": mod_id, "removed": removed})
    return gone


def main():
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    command, *args = sys.argv[1:]
    if command == "fetch" and len(args) >= 3:
        report = fetch(args[0], args[1], args[2:])
        print(json.dumps(report, indent=1, sort_keys=True))
        for refused in report["refused"]:
            print(f"::error::{refused['id']}: {refused['why']}", file=sys.stderr)
        if report["refused"] or not report["installed"]:
            raise SystemExit(1)
    elif command == "add" and len(args) == 2:
        report = add(args[0], args[1])
        print(json.dumps(report, indent=1, sort_keys=True))
        for refused in report["refused"]:
            print(f"::error::{refused['id']}: {refused['why']}", file=sys.stderr)
        if report["refused"] or not report["installed"]:
            raise SystemExit(1)
    elif command == "remove" and len(args) >= 2:
        print(json.dumps({"game": args[0], "removed": remove(args[0], args[1:])}, indent=1, sort_keys=True))
    elif command == "info" and len(args) == 1:
        print(json.dumps(installed(args[0]), indent=1, sort_keys=True))
    elif command == "names" and len(args) == 1:
        print(", ".join(f"{mod_id} {e['version']}" for mod_id, e in sorted(installed(args[0]).items())))
    elif command == "list" and args:
        verbose = args[-1] in ("-v", "--verbose")
        source = args[0] if not verbose else args[0]
        index, local_files, local = load_source(source)
        if index is not None:
            # `installable` is what the index's metadata says this game can install. A file
            # can still be refused once it is read (a `.hmod` carrying `mod.wasm` does), so
            # this list is a starting point, not a promise; `fetch` is what decides.
            installable, refused, others = [], [], {}
            for project in index.get("projects", []):
                mod_id = project.get("id") if isinstance(project, dict) else None
                if not isinstance(mod_id, str) or not ID.match(mod_id):
                    continue
                if project.get("kind") not in ("native-mod", "mod"):
                    others[project.get("kind")] = others.get(project.get("kind"), 0) + 1
                    continue
                version, kind, why, category = choice(index, project)
                if version is None:
                    refused.append((mod_id, category, why))
                    continue
                installable.append((mod_id, project.get("name", mod_id), version.get("version"), kind))
            for mod_id, name, version, kind in sorted(installable):
                label = ("mixin bundle (.hnmod, built in)" if kind == "bundle"
                         else "content mod (.hmod, installed)")
                print(f"{mod_id}\t{name} {version}\t{label}")
            for category, group in groupby(sorted(refused, key=lambda r: r[1]), key=lambda r: r[1]):
                group = list(group)
                # One reason for many ids (an iOS `.hmod` catalog): said once, counted.
                if verbose or len(group) == 1:
                    for mod_id, _, why in sorted(group):
                        print(f"# {mod_id}\t-\t{why}", file=sys.stderr)
                else:
                    print(f"# {len(group)} more ({category}): {group[0][2]}", file=sys.stderr)
            if verbose and others:
                print("\n# not mods: " + ", ".join(f"{k} {v}" for k, v in sorted(others.items())), file=sys.stderr)
            print(f"\n# {len(installable)} installable, {len(refused)} not", file=sys.stderr)
        for path in local_files or []:
            # What `add` would do with this very file, not a guess from its name.
            try:
                kind, _, manifest = inspect(path)
            except Refused as e:
                print(f"# {path.name}\t-\t{e}", file=sys.stderr)
                continue
            label = ("mixin bundle (.hnmod, built in)" if kind == "native"
                     else "content mod (.hmod, installed)")
            print(f"{manifest.get('id')}\t{manifest.get('name', manifest.get('id'))} "
                  f"{manifest.get('version', '?')}\t{label} ({path.name})")
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError) as error:
        print(f"Native mod: {error}", file=sys.stderr)
        raise SystemExit(1)
