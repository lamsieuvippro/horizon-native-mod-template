#!/usr/bin/env python3
"""Check the workflow and the docs' shell snippets before CI runs them.

CI fails only after a push when the workflow will not parse (an unquoted `name: a: b` is
one YAML mapping in another, which GitHub refuses with "workflow file issue" and no job at
all), and `sh -n` catches a broken `run:` before a runner sees it.

    python3 tools/check_ci.py            # the workflow, its steps and their shell
    python3 tools/check_ci.py --job native
"""
import argparse
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github/workflows/ci.yml"


def load(path):
    """The workflow, parsed. A missing PyYAML is not a silent pass."""
    try:
        import yaml
    except ImportError:  # pragma: no cover - the runner has it
        raise SystemExit("Native mod: PyYAML is needed: python3 -m pip install pyyaml")
    try:
        return yaml.safe_load(path.read_text())
    except yaml.YAMLError as e:
        # The failure a push would get, said in one line: an unquoted `name: a: b` is one
        # mapping inside another, and GitHub refuses the whole workflow with no job run.
        mark = getattr(e, "problem_mark", None)
        where = f"{path}:{mark.line + 1}:{mark.column + 1}" if mark else str(path)
        problem = getattr(e, "problem", None) or str(e).splitlines()[0]
        raise SystemExit(f"Native mod: {where}: not valid YAML: {problem}")


def triggers(workflow):
    """The `on:` key. YAML 1.1 reads a bare `on` as the boolean True."""
    return workflow.get("on", workflow.get(True))


def problems(workflow):
    """Everything a runner would refuse before it starts a job."""
    out = []
    found = triggers(workflow)
    if not isinstance(found, dict) or not found:
        out.append("no `on:` triggers")
    else:
        for name, value in found.items():
            if name not in ("push", "pull_request", "workflow_dispatch", "workflow_call", "schedule"):
                out.append(f"unknown trigger {name!r}")
            if name == "workflow_dispatch" and value is not None:
                inputs = (value or {}).get("inputs") or {}
                for key, spec in inputs.items():
                    if not isinstance(spec, dict) or "type" not in spec:
                        out.append(f"dispatch input {key!r}: no `type`")
    jobs = workflow.get("jobs") or {}
    if not jobs:
        out.append("no jobs")
    for name, job in jobs.items():
        if not isinstance(job, dict):
            out.append(f"job {name}: not a mapping")
            continue
        if "runs-on" not in job:
            out.append(f"job {name}: no runs-on")
        steps = job.get("steps") or []
        if not steps:
            out.append(f"job {name}: no steps")
        for index, step in enumerate(steps, 1):
            where = f"job {name} step {index}"
            if not isinstance(step, dict):
                out.append(f"{where}: not a mapping")
                continue
            if "run" in step and "uses" in step:
                out.append(f"{where}: both run and uses")
            if not ("run" in step or "uses" in step):
                out.append(f"{where}: neither run nor uses")
            if "uses" in step and not re.fullmatch(r"[\w.-]+/[\w.-]+(@[\w.-]+)?", str(step["uses"])):
                out.append(f"{where}: odd uses {step['uses']!r}")
    return out


def shells(workflow, job=None):
    """(where, exit code, output) for `sh -n` over every `run:` block of a job."""
    out = []
    for name, spec in (workflow.get("jobs") or {}).items():
        if job and name != job:
            continue
        for index, step in enumerate(spec.get("steps") or [], 1):
            script = step.get("run")
            if not script:
                continue
            with tempfile.NamedTemporaryFile("w", suffix=".sh", delete=False) as handle:
                # A dispatch step's own `set -euo pipefail` is part of the script; `-f` is
                # not, and neither is anything a runner adds.
                handle.write(script if script.endswith("\n") else script + "\n")
                path = handle.name
            try:
                result = subprocess.run(["sh", "-n", path], capture_output=True, text=True)
            finally:
                Path(path).unlink()
            out.append((f"job {name} step {index}", result.returncode, (result.stderr or "").strip()))
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--job", default=None, help="only this job's shell")
    parser.add_argument("--workflow", type=Path, default=WORKFLOW)
    args = parser.parse_args()
    if not shutil.which("sh"):
        raise SystemExit("Native mod: no sh to check the run blocks with")
    workflow = load(args.workflow)
    bad = problems(workflow)
    for where, code, error in shells(workflow, args.job):
        if code:
            bad.append(f"{where}: sh -n: {error}")
    for line in bad:
        print(f"::error::{line}")
    jobs = ", ".join(f"{name} ({len(spec.get('steps') or [])} steps)"
                     for name, spec in (workflow.get("jobs") or {}).items())
    print(f"jobs: {jobs}")
    print(f"triggers: {', '.join((triggers(workflow) or {}).keys())}")
    print("ok" if not bad else f"{len(bad)} problems")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
