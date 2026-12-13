#!/usr/bin/env python3
"""Test `tools/install.py` against files built here, laid out as the real ones are.

Every case builds its own `.hnmod`/`.hmod` with `zipfile`, so the test needs no network
and no registry: it checks the installer's reading, refusal and placement rules, and the
game folder it writes.

    python3 tools/test_install.py                 # every case
    REAL=dir python3 tools/test_install.py        # also read the files in `dir` (real ones)
                                                # and report which the installer accepts

The layouts follow the real registry files:
* a `.hnmod` bundle: `horizon-native.json` (schema 1, id, version, game, both revisions)
  and `mixins/<id>/{horizon-mixin.toml,*.rs}`, as `zoomify-1.1.1.hnmod` has them;
* a content `.hmod`: `horizon-mod.toml` (`api = "0.2"`, `capabilities = ["registries"]`),
  `assets/<id>/...`, as `additional_lights.hmod` has them;
* a `[native]` source package: `horizon-mod.toml` with a `[native]` table (the iOS SDK's
  format), which the pinned game does not read.
"""
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import install  # noqa: E402

HORIZON = "a" * 40
MIXINS = "b" * 40
CASES = []


def case(fn):
    CASES.append(fn)
    return fn


def bundle(path, mod_id="demo_mod", version="1.0.0", horizon=HORIZON, mixins=MIXINS,
           files=None, manifest=None, mixin=None):
    """A `.hnmod` as `package.py` writes it (or a broken one, given the arguments)."""
    manifest = manifest if manifest is not None else {
        "schema": 1, "id": mod_id, "version": version, "game": install.GAME,
        "horizon": horizon, "mixins": mixins,
    }
    mixin = mixin if mixin is not None else (
        f'[mod]\nid = "{mod_id}"\nversion = "{version}"\n'
        f'[compatibility]\nhorizon_revision = "{horizon}"\n'
        '[[injection]]\nid = "x"\ntarget = "game::x"\nkind = "HEAD"\nhelper = "x.rs"\n'
    )
    files = files if files is not None else {"x.rs": "pub fn x() {}\n"}
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("horizon-native.json", json.dumps(manifest))
        archive.writestr(f"mixins/{manifest.get('id', mod_id)}/horizon-mixin.toml", mixin)
        for name, text in files.items():
            archive.writestr(f"mixins/{manifest.get('id', mod_id)}/{name}", text)
    return path


def content(path, mod_id="demo_content", version="1.0.0", extra=""):
    """A content `.hmod` as `additional_lights.hmod` is: a manifest and `assets/`."""
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("horizon-mod.toml", (
            f'id = "{mod_id}"\nname = "Demo"\nversion = "{version}"\n'
            'description = "d"\nauthors = ["a"]\napi = "0.2"\nside = "both"\n'
            'capabilities = ["registries"]\n' + extra))
        archive.writestr(f"assets/{mod_id}/lang/en_us.json", "{}")
    return path


def index(path, entries, revoked=()):
    """A registry index as `horizon_mods::index::Index` reads one."""
    projects = []
    for kind, mod_id, file in entries:
        projects.append({
            "id": mod_id, "kind": kind, "name": mod_id.title(), "summary": "",
            "versions": [{"version": file.stem.split("-")[-1], "game": install.GAME,
                          "published": "2026-11-01", "capabilities":
                          ["registries"] if file.suffix == ".hmod" and kind == "mod" else [],
                          "file": {"name": file.name, "url": f"file://{file}",
                                   "size": file.stat().st_size,
                                   "sha256": hashlib.sha256(file.read_bytes()).hexdigest()}}],
        })
    path.write_text(json.dumps({"schema": 1, "projects": projects,
                                "revoked": [dict(r) for r in revoked]}))
    return path


def refused(report, mod_id):
    return next((r["why"] for r in report["refused"] if r["id"] == mod_id), None)


@case
def a_bundle_goes_whole_into_horizon_native_mods(root):
    source = bundle(root / "demo_mod-1.0.0.hnmod")
    game = root / "game"
    report = install.add(source, game)
    assert not report["refused"], report
    target = game / "horizon-native-mods/demo_mod.hnmod"
    assert target.read_bytes() == source.read_bytes(), "the launcher keeps the file whole"
    assert "mod.demo_mod:true" in (game / "horizon-mods.txt").read_text()
    entry = install.installed(game)["demo_mod"]
    assert entry["kind"] == "mixin-bundle" and entry["version"] == "1.0.0" and entry["enabled"]


@case
def a_content_mod_goes_into_horizon_mods_and_is_on(root):
    source = content(root / "demo_content-1.0.0.hmod")
    game = root / "game"
    report = install.add(source, game)
    assert not report["refused"], report
    assert (game / "horizon-mods/demo_content.hmod").read_bytes() == source.read_bytes()
    assert "mod.demo_content:true" in (game / "horizon-mods.txt").read_text()
    assert install.installed(game)["demo_content"]["capabilities"] == ["registries"]


@case
def a_hmod_with_code_is_refused_and_nothing_is_written(root):
    source = content(root / "coded-1.0.0.hmod", extra='')
    with zipfile.ZipFile(source) as archive:
        text = archive.read("horizon-mod.toml").decode()
    with zipfile.ZipFile(source, "w") as archive:  # capabilities with code
        archive.writestr("horizon-mod.toml", text.replace(
            'capabilities = ["registries"]', 'capabilities = ["registries", "chat"]'))
        archive.writestr("assets/coded/lang/en_us.json", "{}")
    game = root / "game"
    report = install.add(source, game)
    assert "carries code" in refused(report, source.name), report
    assert not (game / "horizon-mods").exists(), "a refused mod writes nothing"


@case
def a_native_hmod_source_package_is_refused_with_the_format(root):
    source = root / "ambientsounds.hmod"
    with zipfile.ZipFile(source, "w") as archive:
        archive.writestr("horizon-mod.toml", (
            'id = "ambientsounds"\nname = "AmbientSounds"\nversion = "0.2.1"\n'
            'api = "0.2"\ncapabilities = ["registries"]\n\n'
            '[native]\ngame = "26.3"\nhorizon = "' + "c" * 40 + '"\nmixins = "' + "d" * 40 + '"\n'))
        archive.writestr("src/lib.rs", "")
    report = install.add(source, root / "game")
    why = refused(report, source.name)
    assert why and "`[native]` source package" in why, report


@case
def a_manifest_that_disagrees_with_its_mixin_is_refused(root):
    source = bundle(root / "bad-1.0.0.hnmod", mixin=(
        '[mod]\nid = "other"\nversion = "1.0.0"\n'
        f'[compatibility]\nhorizon_revision = "{HORIZON}"\n'))
    report = install.add(source, root / "game")
    assert "differ" in (refused(report, source.name) or ""), report


@case
def a_revision_that_is_not_40_hex_is_refused(root):
    source = bundle(root / "bad-1.0.0.hnmod", horizon="abc")
    report = install.add(source, root / "game")
    assert "invalid horizon-native.json" in (refused(report, source.name) or ""), report


@case
def a_bundle_that_carries_code_files_beyond_its_folder_is_refused(root):
    source = bundle(root / "bad-1.0.0.hnmod")
    with zipfile.ZipFile(source, "a") as archive:
        archive.writestr("src/lib.rs", "fn main() {}")
    report = install.add(source, root / "game")
    assert "unexpected native source" in (refused(report, source.name) or ""), report


@case
def a_path_that_escapes_the_archive_is_refused(root):
    source = bundle(root / "bad-1.0.0.hnmod")
    with zipfile.ZipFile(source, "a") as archive:
        archive.writestr("../escape.rs", "fn main() {}")
    report = install.add(source, root / "game")
    assert "bad path" in (refused(report, source.name) or ""), report


@case
def a_webassembly_mod_is_refused_with_the_reason(root):
    source = root / "wasm-1.0.0.hmod"
    with zipfile.ZipFile(source, "w") as archive:
        archive.writestr("horizon-mod.toml", (
            'id = "wasm"\nname = "W"\nversion = "1.0.0"\napi = "0.1"\n[wasm]\nsha512 = "00"\n'))
        archive.writestr("mod.wasm", b"\0asm")
    report = install.add(source, root / "game")
    assert "mod.wasm" in (refused(report, source.name) or ""), report


@case
def fetching_from_an_index_installs_both_kinds(root):
    files = root / "files"
    files.mkdir()
    bundle_file = bundle(files / "demo_mod-1.0.0.hnmod")
    content_file = content(files / "demo_content-1.0.0.hmod")
    registry = index(root / "index.json", [
        ("native-mod", "demo_mod", bundle_file), ("mod", "demo_content", content_file)])
    game = root / "game"
    report = install.fetch(registry, game, ["demo_mod", "demo_content"])
    assert not report["refused"], report
    assert len(report["installed"]) == 2
    assert {e["kind"] for e in report["installed"]} == {"mixin-bundle", "content-mod"}
    assert install.enabled(game) == {"demo_mod", "demo_content"}
    assert not (game / ".download").exists(), "the download staging folder is cleaned up"


@case
def a_file_that_is_not_the_registrys_is_refused(root):
    files = root / "files"
    files.mkdir()
    bundle_file = bundle(files / "demo_mod-1.0.0.hnmod")
    registry = index(root / "index.json", [("native-mod", "demo_mod", bundle_file)])
    bundle_file.write_bytes(bundle_file.read_bytes() + b"\0")  # same size? no: one more byte
    with zipfile.ZipFile(files / "swapped.tmp", "w") as archive:
        archive.writestr("horizon-native.json", "{}")
    data = bundle(files / "good.hnmod", version="1.0.0").read_bytes()
    bundle_file.write_bytes(data[:100])  # a shorter file: its size differs
    report = install.fetch(registry, root / "game", ["demo_mod"])
    assert "bytes, the registry's" in (refused(report, "demo_mod") or ""), report


@case
def a_taken_down_version_is_not_installed(root):
    files = root / "files"
    files.mkdir()
    bundle_file = bundle(files / "demo_mod-1.0.0.hnmod")
    digest = hashlib.sha256(bundle_file.read_bytes()).hexdigest()
    registry = index(root / "index.json", [("native-mod", "demo_mod", bundle_file)],
                     revoked=[{"id": "demo_mod", "sha256": digest, "reason": "malware"}])
    report = install.fetch(registry, root / "game", ["demo_mod"])
    assert refused(report, "demo_mod"), report


@case
def the_newest_installable_version_wins(root):
    files = root / "files"
    files.mkdir()
    old = bundle(files / "demo_mod-1.0.0.hnmod", version="1.0.0")
    new = bundle(files / "demo_mod-2.0.0.hnmod", version="2.0.0")
    data = json.loads(index(root / "index.json", [("native-mod", "demo_mod", old)]).read_text())
    version = data["projects"][0]["versions"][0]
    data["projects"][0]["versions"] = [dict(version, published="2026-10-01"),
                                       {**version, "version": "2.0.0", "published": "2026-11-02",
                                        "file": dict(version["file"], name=new.name,
                                                     url=f"file://{new}",
                                                     size=new.stat().st_size,
                                                     sha256=hashlib.sha256(new.read_bytes()).hexdigest())}]
    (root / "index.json").write_text(json.dumps(data))
    report = install.fetch(root / "index.json", root / "game", ["demo_mod"])
    assert report["installed"][0]["version"] == "2.0.0", report


@case
def a_native_hmod_in_the_index_is_refused_with_the_format(root):
    files = root / "files"
    files.mkdir()
    package = root / "files/ambientsounds.hmod"
    with zipfile.ZipFile(package, "w") as archive:
        archive.writestr("horizon-mod.toml", (
            'id = "ambientsounds"\nname = "A"\nversion = "0.2.1"\napi = "0.2"\n'
            'capabilities = ["registries"]\n[native]\ngame = "26.3"\nhorizon = "' + "c" * 40
            + '"\nmixins = "' + "d" * 40 + '"\n'))
    registry = index(root / "index.json", [("native-mod", "ambientsounds", package)])
    report = install.fetch(registry, root / "game", ["ambientsounds"])
    why = refused(report, "ambientsounds") or ""
    # The index's kind is `native-mod`, so the reader expects a bundle and says so.
    assert "source package with no horizon-native.json" in why, report


@case
def a_remote_index_downloads_only_release_files(root):
    file = {"name": "x.hnmod", "url": "https://example.com/x.hnmod", "size": 1, "sha256": "0" * 64}
    try:
        install.download(file, local=False)
    except install.Refused as e:
        assert "unexpected file address" in str(e), e
    else:
        raise AssertionError("an arbitrary address was downloaded")


@case
def a_downloaded_index_still_fetches_its_release_files_over_https(root):
    """Where an index came from says nothing about where its files are.

    CI downloads index.json with curl, so it is a local file; its entries point at GitHub
    release URLs. Treating the entry as a local one refused every such download as
    "unsupported address".
    """
    payload = b"12345678"
    entry = {"name": "x.hnmod", "url": "https://github.com/o/r/releases/download/v1/x.hnmod",
             "size": len(payload), "sha256": hashlib.sha256(payload).hexdigest()}
    seen = []
    real = install.read_https

    def fake(url):
        seen.append(url)
        return b"12345678"

    install.read_https = fake
    try:
        data = install.download(entry, local=True)      # local index, https entry
    finally:
        install.read_https = real
    assert data == b"12345678", data
    assert seen == [entry["url"]], seen
    # and a non-https entry in a local index still goes to the local reader
    try:
        install.download({**entry, "url": "file:///tmp/x.hnmod"}, local=False)
    except install.Refused as e:
        assert "unsupported address" in str(e) or "only an https" in str(e), e


@case
def removing_turns_a_mod_off_and_deletes_its_file(root):
    game = root / "game"
    install.add(bundle(root / "demo_mod-1.0.0.hnmod"), game)
    install.add(content(root / "demo_content-1.0.0.hmod"), game)
    gone = install.remove(game, ["demo_mod", "demo_content"])
    assert {g["id"] for g in gone} == {"demo_mod", "demo_content"}, gone
    assert not list((game / "horizon-native-mods").iterdir())
    assert not list((game / "horizon-mods").iterdir())
    lines = (game / "horizon-mods.txt").read_text().splitlines()
    assert "mod.demo_mod:true" not in lines and "mod.demo_content:true" not in lines


@case
def an_empty_folder_and_a_folder_of_files_both_work(root):
    files = root / "files"
    files.mkdir()
    bundle(files / "demo_mod-1.0.0.hnmod")
    content(files / "demo_content-1.0.0.hmod")
    report = install.add(files, root / "game")
    assert len(report["installed"]) == 2, report


@case
def a_bundle_that_names_a_missing_hook_is_caught_by_check_bundle(root):
    """`check_bundle` reads a bundle against the pin's native-hooks.json; a hook the pin
    does not have, or a helper the bundle does not carry, is reported."""
    import check_bundle
    hooks = {"demo_hook": 1}
    horizon = root / "horizon"
    manifest = {"schema": 1, "id": "demo_mod", "version": "1.0.0", "game": install.GAME,
                "horizon": check_bundle.PIN, "mixins": check_bundle.MIXINS}
    mixin = (
        '[mod]\nid = "demo_mod"\nversion = "1.0.0"\n'
        f'[compatibility]\nhorizon_revision = "{check_bundle.PIN}"\n'
        '[[injection]]\nid = "ok"\nhook = "demo_hook"\nkind = "HEAD"\nhelper = "x.rs"\n'
        '[[injection]]\nid = "missing-hook"\nhook = "not_a_hook"\nkind = "HEAD"\nhelper = "x.rs"\n'
        '[[injection]]\nid = "missing-helper"\nhook = "demo_hook"\nkind = "HEAD"\nhelper = "gone.rs"\n'
    )
    # An unpacked bundle folder (this repository's `mixins/<id>/`) packs no manifest of its
    # own: the check reads the pin from its `[compatibility]`, and its files sit at the root.
    unpacked = root / "demo_mod"
    unpacked.mkdir()
    (unpacked / "horizon-mixin.toml").write_text(
        '[mod]\nid = "demo_mod"\nversion = "2.0.0"\n'
        f'[compatibility]\nhorizon_revision = "{check_bundle.PIN}"\n'
        '[[injection]]\nid = "ok"\nhook = "demo_hook"\nkind = "HEAD"\nhelper = "x.rs"\n')
    (unpacked / "x.rs").write_text("fn x() {}\n")
    path = root / "demo_mod-1.0.0.hnmod"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("horizon-native.json", json.dumps(manifest))
        archive.writestr("mixins/demo_mod/horizon-mixin.toml", mixin)
        archive.writestr("mixins/demo_mod/x.rs", "fn x() {}\n")
    old_source, old_hooks = check_bundle.source, check_bundle.native_hooks
    # The fake pin has no Git checkout; `git show` answers with one `fn`, and the hooks
    # are the two names this test gives it.
    check_bundle.source = lambda _horizon, name: (
        b"fn demo_hook() {}\n" if name.endswith(".rs") else None)
    check_bundle.native_hooks = lambda _horizon: hooks
    try:
        report = check_bundle.check(horizon, path)
        unpacked_report = check_bundle.check(horizon, unpacked)
    finally:
        check_bundle.source, check_bundle.native_hooks = old_source, old_hooks
    problems = "\n".join(report["problems"])
    assert "no hook 'not_a_hook'" in problems, problems
    assert "helper gone.rs is not in the bundle" in problems, problems
    assert not any(p.startswith("injection ok:") for p in report["problems"]), problems
    assert report["pinned"], report
    assert unpacked_report["pinned"] and not unpacked_report["problems"], unpacked_report


@case
def a_leftover_installation_folder_is_repaired_not_trusted(root):
    """`horizon.unpacked` answers with what a folder holds, not that it exists.

    A run interrupted after `mkdir` leaves an empty `work/installed/<digest>/`; the next
    run must unpack into it rather than find no bundle there (the CI failure that exposed
    this: 'no bundle in target/installed/76425e22…').
    """
    import shutil
    import horizon
    game = root / "game"
    (game / "horizon-native-mods").mkdir(parents=True)
    for mod_id in ("demo_mod", "other_mod"):
        bundle(game / "horizon-native-mods" / f"{mod_id}.hnmod", mod_id=mod_id)
    out = root / "installed"
    first = horizon.unpacked(game, out)
    assert [p.name for p in horizon.bundles(first)] == ["demo_mod", "other_mod"], "unpacked"
    shutil.rmtree(first)
    first.mkdir(parents=True)                       # what an interrupted run leaves
    repaired = horizon.unpacked(game, out)
    assert [p.name for p in horizon.bundles(repaired)] == ["demo_mod", "other_mod"], \
        "an empty leftover folder must be unpacked into, not reused"
    assert horizon.unpacked(game, out) == repaired, "a good folder is reused"
    third = bundle(game / "horizon-native-mods" / "third.hnmod", mod_id="third")
    assert third.exists()
    moved = horizon.unpacked(game, out)
    assert moved != repaired, "a different set of archives gets its own folder"
    assert [p.name for p in horizon.bundles(moved)] == ["demo_mod", "other_mod", "third"]


def run_real(directory):
    """Read every real `.hnmod`/`.hmod` in `directory`; report what the installer says."""
    rows = []
    for path in sorted(Path(directory).glob("*.*")):
        if path.suffix not in (".hnmod", ".hmod"):
            continue
        try:
            mod_id = install.manifest_id(path)
            kind, _, manifest = install.inspect(path, mod_id)
            rows.append({"file": path.name, "id": mod_id, "kind": kind,
                         "version": manifest.get("version")})
        except install.Refused as e:
            rows.append({"file": path.name, "refused": str(e)})
    return rows


def main():
    failures = []
    for fn in CASES:
        with tempfile.TemporaryDirectory(prefix="install-test-") as scratch:
            try:
                fn(Path(scratch))
            except AssertionError as e:
                failures.append({"case": fn.__name__, "why": str(e)})
            print((". " if not failures or failures[-1]["case"] != fn.__name__ else "F ") + fn.__name__)
    report = {"cases": len(CASES), "failed": failures}
    real = os.environ.get("REAL")
    if real:
        report["real"] = run_real(real)
    print(json.dumps(report, indent=1))
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
