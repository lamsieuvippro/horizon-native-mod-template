#!/usr/bin/env python3
"""Export pinned sources, apply mod bundles and build a native Horizon.

`stage` exports Horizon's pinned commit, applies the bundles of `--mods`
(default: this repository's `mixins/`) with the pinned horizon-mixins, and
writes a staged workspace. `check`, `test` and `build` then run Cargo on that
stage.

`--mods` takes a folder of bundles, or a *game folder* as `tools/install.py`
fills one: its `horizon-native-mods/<id>.hnmod` files are unpacked into
`<MODS>/native/<id>/` first (the launcher unpacks them the same way, from
`native_mods::installed_mods`), so a game folder's mods stage together. A
bundle that pins revisions other than `compatibility.json`'s is refused here
(horizon-mixins' `E_REVISION`); the launcher builds it on its own pin.
"""
import argparse
import contextlib
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import zipfile

ROOT = Path(__file__).resolve().parents[1]
COMPAT = json.loads((ROOT / "compatibility.json").read_text())
PIN = COMPAT["horizon_revision"]
MIXINS = Path(os.environ.get("HORIZON_MIXINS", ROOT.parent / "horizon-mixins")).resolve()
# The launcher's compile line (docs/native-mods.md, "Compile"): the game's own default
# features and, while the revision still has it, the WebAssembly mods feature.
CARGO = ["cargo", "--locked", "--offline", "-p", "horizon-client"]


def digest(data):
    return hashlib.sha256(data).hexdigest()


def stage(horizon, stages):
    if not (horizon / ".git").exists():
        raise ValueError("--horizon must be a Git checkout (including a worktree)")
    subprocess.run(["git", "-C", str(horizon), "cat-file", "-e", PIN + "^{commit}"], check=True, capture_output=True)
    inputs = {"revision": PIN.encode(), "export-schema": b"3"}
    signature = digest(b"".join(k.encode() + b"\0" + value for k, value in sorted(inputs.items())))
    stages.mkdir(parents=True, exist_ok=True)
    out = stages / signature[:20]
    marker_path = out / ".horizon-mod-template.json"
    if marker_path.is_file():
        marker = json.loads(marker_path.read_text())
        if marker["signature"] != signature:
            raise ValueError(f"stage marker mismatch: {out}")
        for path, expected in marker["files"].items():
            if digest((out / path).read_bytes()) != expected:
                raise ValueError(f"staged source was edited: {path}; remove this generated stage to rebuild it")
        return out, False
    # A folder with no marker is not a stage: a cache or an interrupted run may leave the
    # name behind, and that must be rebuilt, not reported as a broken stage (the CI run that
    # restored `target/` from its cache found the folder and no marker in it).
    temporary = Path(tempfile.mkdtemp(prefix=".mod-template-stage-", dir=stages))
    try:
        process = subprocess.Popen(["git", "-C", str(horizon), "archive", "--format=tar", PIN], stdout=subprocess.PIPE)
        try:
            with tarfile.open(fileobj=process.stdout, mode="r|") as archive:
                for member in archive:
                    # `filter="data"` (Python 3.12) refuses hard links, and paths that leave
                    # the tree; 3.11 has no such argument, so those two rules apply here. A
                    # *symbolic* link is extracted and materialized below (the pinned commit
                    # has one, CLAUDE.md -> AGENTS.md), as the mixin CLI's source snapshot
                    # needs no links.
                    if hasattr(tarfile, "data_filter"):
                        archive.extract(member, temporary, filter="data")
                    else:
                        if member.islnk() or member.name.startswith("/") or ".." in Path(member.name).parts:
                            raise ValueError(f"unsafe archive member: {member.name}")
                        archive.extract(member, temporary)
        finally:
            process.stdout.close()
            code = process.wait()
        if code:
            raise ValueError(f"git archive exited {code}")
        for path, expected in COMPAT["source_sha256"].items():
            if digest((temporary / path).read_bytes()) != expected:
                raise ValueError(f"pinned source hash mismatch: {path}")
        # Materialize the committed documentation symlink for the mixin CLI's
        # symlink-free source snapshot. No Rust source is edited here.
        for file in temporary.rglob("*"):
            if file.is_symlink():
                content = file.read_bytes()
                file.unlink()
                file.write_bytes(content)
        (temporary / ".horizon-revision").write_text(PIN + "\n")
        # The source tree itself is deterministic. Cargo outputs live elsewhere.
        files = {str(p.relative_to(temporary)): digest(p.read_bytes())
                 for p in sorted(temporary.rglob("*")) if p.is_file()}
        (temporary / ".horizon-mod-template.json").write_text(json.dumps(
            {"signature": signature, "horizon_revision": PIN, "files": files}, sort_keys=True, indent=2) + "\n")
        # `temporary` is a fresh folder, so the stage cannot inherit a cache's extra files.
        if out.is_dir():
            shutil.rmtree(out)
        os.rename(temporary, out)
    except BaseException:
        shutil.rmtree(temporary, ignore_errors=True)
        raise
    return out, True


def unpacked(game, out):
    """Unpack every `.hnmod` of a game folder's `horizon-native-mods/` into `out/<id>/`,
    as `native_mods::installed_mods` does before a build. Returns `out`, or None when
    `game` is not a game folder.

    The folder is keyed by the set's own digests, so a second call with the same game folder
    reuses it and a different set (another dispatch) unpacks instead of staging the old one.
    """
    source = game / "horizon-native-mods"
    if not source.is_dir():
        return None
    bundles = sorted(source.glob("*.hnmod"))
    if not bundles:
        return None
    out = out / digest("".join(f"{p.name}:{digest(p.read_bytes())}" for p in bundles).encode())
    # A folder left behind by an interrupted run answers nothing: what it holds is the
    # answer. Existence alone once turned an empty leftover into "no bundle in <folder>".
    if out.is_dir() and any(out.glob("*/horizon-mixin.toml")):
        return out
    out.parent.mkdir(parents=True, exist_ok=True)
    temporary = Path(tempfile.mkdtemp(prefix=".bundles-", dir=out.parent))
    try:
        for path in bundles:
            with zipfile.ZipFile(path) as archive:
                names = archive.namelist()
                if "horizon-native.json" not in names:
                    raise ValueError(f"{path.name}: no horizon-native.json")
                mod_id = json.loads(archive.read("horizon-native.json"))["id"]
                prefix = f"mixins/{mod_id}/"
                folder = temporary / mod_id
                for name in names:
                    if not name.startswith(prefix) or name.endswith("/"):
                        continue
                    target = folder / name[len(prefix):]
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(archive.read(name))
        if out.is_dir():
            shutil.rmtree(out)
        os.rename(temporary, out)
    except BaseException:
        shutil.rmtree(temporary, ignore_errors=True)
        raise
    return out


def bundles(mods):
    """Every bundle folder of `mods`, sorted by folder name. A game folder (one with
    `horizon-native-mods/`) has its `.hnmod` files unpacked first, into
    `work/installed/`."""
    if not mods.is_dir():
        raise ValueError(f"--mods is not a directory: {mods}")
    mods = unpacked(mods, ROOT / "work/installed") or mods
    found = sorted(p.parent for p in mods.glob("*/horizon-mixin.toml"))
    if not found:
        raise ValueError(
            f"no bundle in {mods}: add mixins/<id>/horizon-mixin.toml or install one "
            "(`tools/install.py add FILE GAME`)")
    return found


def mixin_stage(horizon, stages, mods):
    revision = subprocess.check_output(["git", "-C", str(MIXINS), "rev-parse", "HEAD"], text=True).strip()
    if revision != COMPAT["horizon_mixins_revision"]:
        raise ValueError(f"horizon-mixins must be pinned at {COMPAT['horizon_mixins_revision']}, got {revision}")
    subprocess.run(["git", "-C", str(MIXINS), "diff", "--quiet", "HEAD", "--", "Cargo.toml", "Cargo.lock", "crates"], check=True)
    # `bundles` unpacks a game folder's `.hnmod` files; the plan must see that folder, not
    # the one holding the archives (the CLI finds no manifest in a `.hnmod`).
    found = unpacked(mods, ROOT / "work/installed") if mods.is_dir() else None
    applied = bundles(found or mods)
    original, _ = stage(horizon, stages / "original")
    subprocess.run(["cargo", "build", "--locked", "--offline", "--target-dir", str(MIXINS / "target"), "-p", "horizon-mixins-cli"], cwd=MIXINS, check=True, stdout=sys.stderr)
    cli = MIXINS / "target/debug/horizon-mixins"
    output = stages / "modded"
    plan = stages / "plan.json"
    base = ["--workspace", str(original), "--mods", str(found or mods)]
    subprocess.run([str(cli), "plan", *base, "--out", str(plan)], check=True, capture_output=True, text=True)
    result = subprocess.run([str(cli), "apply", *base, "--out", str(output)], check=True, capture_output=True, text=True)
    report = json.loads(result.stdout)
    return output, report["stage_changed"], [p.name for p in applied]


@contextlib.contextmanager
def lock(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["stage", "check", "build", "test"])
    parser.add_argument("--horizon", type=Path, default=ROOT.parent / "horizon")
    parser.add_argument("--mods", type=Path, default=ROOT / "mixins",
                        help="folder of bundles to apply (default: this repository's mixins/)")
    parser.add_argument("--target-dir", type=Path, default=ROOT / "target/horizon-cargo")
    parser.add_argument("--test-filter", default=None,
                        help="test name filter (default: every bundle's module tests)")
    args = parser.parse_args()
    horizon = args.horizon.resolve()
    target = args.target_dir.resolve()
    mods = args.mods.resolve()
    if target.is_relative_to(horizon):
        parser.error("Cargo target must be outside the original Horizon checkout")
    started = time.monotonic()
    with lock(ROOT / "work/stage.lock"):
        output, changed, names = mixin_stage(horizon, ROOT / "work/stage", mods)
        if target.is_relative_to(output) or output.is_relative_to(target):
            parser.error("Cargo target and generated source stage must be separate")
        report = {"stage": str(output), "stage_changed": changed, "mods": names,
                  "horizon_revision": PIN, "staging_seconds": time.monotonic() - started}
        if args.action != "stage":
            command = [CARGO[0], args.action, *CARGO[1:], "--target-dir", str(target)]
            # The launcher passes the WebAssembly mods feature while a revision still has it
            # (this Nightly does not); the native build itself needs no feature.
            features = (output / "crates/horizon-client/Cargo.toml").read_text()
            if "\nmods = [" in features:
                command.extend(["--features", "horizon-client/mods"])
            if args.action == "build":
                command.extend(["--profile", "fast", "--bin", "horizon-client"])
            if args.action == "test":
                # The game crate's library carries each bundle's module tests.
                command.extend(["--lib"])
                if args.test_filter:
                    command.extend([args.test_filter, "--", "--nocapture"])
            with lock(target.parent / (target.name + ".mod-template.lock")):
                run_start = time.monotonic()
                result = subprocess.run(command, cwd=output, capture_output=True, text=True)
            report.update(cargo_seconds=time.monotonic() - run_start, cargo_command=command,
                          cargo_exit=result.returncode)
            log = ROOT / "target" / f"horizon-{args.action}.log"
            log.write_text(result.stdout + result.stderr)
            report["cargo_log"] = str(log)
            if result.returncode:
                print(result.stderr[-12000:], file=sys.stderr)
                print(json.dumps(report), file=sys.stderr)
                return result.returncode
            if args.action == "build":
                report["binary"] = str(target / "fast/horizon-client")
        print(json.dumps(report, indent=2))
        return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        if isinstance(error, subprocess.CalledProcessError) and error.stderr:
            print(error.stderr, file=sys.stderr)
        print(f"Native mod: {error}", file=sys.stderr)
        raise SystemExit(1)
