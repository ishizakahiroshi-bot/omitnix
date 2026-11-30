"""The publish workflow uploads to PyPI only from a v* tag whose version matches the tree.

A published version number can never be reused, so the guard that compares the tag,
pyproject.toml and omitnix/__init__.py has to hold on every route into the upload, not
only on a tag push. ``workflow_dispatch`` lets a run start from any branch; when the
guard was conditional on the ref being a tag, a run started from a branch skipped it and
went on to upload whatever version that branch carried.

These tests read the workflow file rather than trusting the comment at its top, and run
the guard's own shell script against synthetic refs where a POSIX shell is available.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "publish.yml"
GUARD_NAME = "Refuse a tag that disagrees with the package version"


def load_workflow() -> dict:
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))


def guard_step(workflow: dict) -> dict:
    steps = workflow["jobs"]["verify"]["steps"]
    matches = [step for step in steps if step.get("name") == GUARD_NAME]
    assert len(matches) == 1, f"expected one step named {GUARD_NAME!r} in jobs.verify"
    return matches[0]


def package_version() -> str:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    return project["project"]["version"]


def test_the_guard_runs_on_every_ref() -> None:
    # A step-level `if:` that is false skips the step without failing the job, so a
    # guard behind one is not a guard for the refs it skips.
    step = guard_step(load_workflow())
    assert "if" not in step


def test_the_guard_comes_before_anything_else_runs_from_the_tree() -> None:
    steps = load_workflow()["jobs"]["verify"]["steps"]
    names = [step.get("name") for step in steps]
    position = names.index(GUARD_NAME)
    assert all("uses" in step for step in steps[:position])


def test_the_upload_job_itself_requires_a_v_tag() -> None:
    # The upload is the job that holds the OIDC token, so it does not rely on the
    # earlier jobs alone to have stopped a branch run.
    publish = load_workflow()["jobs"]["publish"]
    condition = re.sub(r"\s+", " ", str(publish.get("if", "")))
    assert "github.ref_type == 'tag'" in condition
    assert "startsWith(github.ref, 'refs/tags/v')" in condition


def test_checkouts_do_not_keep_the_job_token() -> None:
    for job in load_workflow()["jobs"].values():
        for step in job["steps"]:
            if str(step.get("uses", "")).startswith("actions/checkout@"):
                assert step.get("with", {}).get("persist-credentials") is False


def test_every_action_is_pinned_to_a_commit() -> None:
    # A tag or a branch (`@v4`, `@release/v1`) can be moved by whoever controls the
    # action, and every job here feeds what is uploaded under this project's name.
    for name, job in load_workflow()["jobs"].items():
        for step in job["steps"]:
            uses = step.get("uses")
            if uses is None:
                continue
            ref = str(uses).rpartition("@")[2]
            assert re.fullmatch(r"[0-9a-f]{40}", ref), f"{name}: {uses} is not a commit"


def test_the_build_tooling_is_pinned() -> None:
    steps = load_workflow()["jobs"]["build"]["steps"]
    commands = "\n".join(str(step.get("run", "")) for step in steps)
    assert re.search(r"\bbuild==\d+(\.\d+)+\b", commands)
    assert re.search(r"\bhatchling==\d+(\.\d+)+\b", commands)
    # The pinned hatchling is only what builds if the build does not fetch its own.
    assert "--no-isolation" in commands
    assert "--upgrade build" not in commands


def posix_shell() -> str | None:
    shell = shutil.which("bash")
    # On Windows the bash on PATH may be the WSL launcher, which runs in another
    # filesystem and cannot see this interpreter. Git for Windows ships its own bash
    # beside git, which is the one the hosted Windows runners use for `shell: bash`.
    if os.name == "nt" and (shell is None or "system32" in shell.lower()):
        git = shutil.which("git")
        shell = None
        if git is not None:
            candidate = Path(git).resolve().parents[1] / "bin" / "bash.exe"
            if candidate.is_file():
                shell = str(candidate)
    return shell


def run_guard(ref: str, ref_type: str) -> subprocess.CompletedProcess[str]:
    shell = posix_shell()
    if shell is None:
        pytest.skip("no POSIX shell to run the guard script with")
    script = guard_step(load_workflow())["run"]
    env = dict(os.environ)
    env["GITHUB_REF"] = ref
    env["GITHUB_REF_TYPE"] = ref_type
    env["GITHUB_REF_NAME"] = ref.split("/", 2)[-1]
    env["PATH"] = os.path.dirname(sys.executable) + os.pathsep + env.get("PATH", "")
    return subprocess.run(
        [shell, "-e", "-c", script],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )


@pytest.mark.parametrize(
    ("ref", "ref_type"),
    [
        ("refs/heads/main", "branch"),
        ("refs/heads/feature/next", "branch"),
        ("refs/tags/release-1", "tag"),
    ],
)
def test_the_guard_refuses_anything_but_a_v_tag(ref: str, ref_type: str) -> None:
    result = run_guard(ref, ref_type)
    assert result.returncode != 0, result.stdout + result.stderr


@pytest.mark.parametrize(
    ("prefix", "ref_type"),
    [
        ("refs/heads/", "branch"),
        ("refs/tags/", "branch"),
        ("refs/heads/refs/tags/", "branch"),
    ],
)
def test_the_guard_refuses_a_non_tag_named_like_the_current_version(
    prefix: str, ref_type: str
) -> None:
    # A branch can carry the same short name as the release tag. Comparing only the
    # short name would let it through, so the guard also has to look at the ref itself
    # and at the ref type.
    result = run_guard(f"{prefix}v{package_version()}", ref_type)
    assert result.returncode != 0, result.stdout + result.stderr


def test_the_guard_refuses_a_tag_that_disagrees_with_the_tree() -> None:
    result = run_guard("refs/tags/v0.0.0-not-this-one", "tag")
    assert result.returncode != 0, result.stdout + result.stderr


def test_the_guard_accepts_the_tag_of_the_current_version() -> None:
    result = run_guard(f"refs/tags/v{package_version()}", "tag")
    assert result.returncode == 0, result.stdout + result.stderr
