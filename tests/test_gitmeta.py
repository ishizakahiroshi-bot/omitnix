"""What git reports, read the same way whatever the console's code page is.

git writes paths as UTF-8 bytes. A machine whose ANSI code page is not UTF-8 (cp1252 on
an English Windows, cp932 on a Japanese one) used to decode those bytes with that code
page, so a repository under a folder with a non-ASCII name looked like it lived
somewhere that does not exist, and the gate saw no new files at all.

The ``legacy_code_page`` fixture stands in for such a machine: any git call made in text
mode without naming an encoding is decoded as cp1252, which is what Python does there.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from omitnix import gitmeta

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")


def git(root: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)


def repository(root: Path) -> Path:
    root.mkdir(parents=True)
    git(root, "init", "-q")
    git(root, "config", "user.email", "tests@example.invalid")
    git(root, "config", "user.name", "omitnix tests")
    git(root, "config", "commit.gpgsign", "false")
    (root / "base.txt").write_text("base\n", encoding="utf-8")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "baseline")
    return root


@pytest.fixture
def legacy_code_page(monkeypatch: pytest.MonkeyPatch) -> None:
    real_run = subprocess.run

    def run(*args, **kwargs):  # type: ignore[no-untyped-def]
        if kwargs.get("text") and kwargs.get("encoding") is None:
            kwargs["encoding"] = "cp1252"
        return real_run(*args, **kwargs)

    monkeypatch.setattr(
        gitmeta,
        "subprocess",
        SimpleNamespace(run=run, SubprocessError=subprocess.SubprocessError),
    )


def test_a_new_file_under_a_non_ascii_folder_is_seen(
    tmp_path: Path, legacy_code_page: None
) -> None:
    root = repository(tmp_path / "café" / "repo")
    (root / "new.txt").write_text("new\n", encoding="utf-8")

    assert gitmeta.newly_added_files(root) == frozenset({"new.txt"})


def test_a_new_file_with_a_non_ascii_name_is_seen(
    tmp_path: Path, legacy_code_page: None
) -> None:
    root = repository(tmp_path / "repo")
    name = "新規.txt"
    (root / name).write_text("new\n", encoding="utf-8")

    assert gitmeta.newly_added_files(root) == frozenset({name})


def test_a_committed_file_with_a_non_ascii_name_is_seen_since_a_ref(
    tmp_path: Path, legacy_code_page: None
) -> None:
    root = repository(tmp_path / "café" / "repo")
    name = "新規.txt"
    (root / name).write_text("new\n", encoding="utf-8")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "add")

    assert gitmeta.added_files_since(root, "HEAD~1") == frozenset({name})


def test_a_new_file_under_a_non_ascii_folder_is_seen_on_this_machine(tmp_path: Path) -> None:
    """The same question without the stand-in, so a runner whose code page really is
    not UTF-8 checks the real decoding too."""
    root = repository(tmp_path / "café" / "repo")
    (root / "new.txt").write_text("new\n", encoding="utf-8")

    assert gitmeta.newly_added_files(root) == frozenset({"new.txt"})


def test_a_top_that_does_not_hold_the_root_is_cannot_tell(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """If git's answer for the top of the tree does not contain the root being scanned,
    the answer was misread somewhere. Dropping every path as "outside the root" would
    make that look like "nothing is new"; it has to be "cannot tell" instead."""
    root = repository(tmp_path / "repo")
    (root / "new.txt").write_text("new\n", encoding="utf-8")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.setattr(gitmeta, "repository_root", lambda _root: elsewhere.resolve())

    assert gitmeta.newly_added_files(root) is None
    assert gitmeta.added_files_since(root, "HEAD") is None


# -- Commands named by the scanned repository's own git configuration ------------------
#
# The repository being scanned may not be the scanning person's own: an unpacked archive
# carries its own .git. Settings in it can name commands that git runs during an ordinary
# `git status`. None of them may run. Each test below sets one such command to write a
# marker file, then asks every question omitnix asks git, and checks the marker is absent.


def _marker_command(marker: Path) -> str:
    return f"echo ran >> '{marker.as_posix()}'"


def _ask_everything(root: Path) -> None:
    gitmeta.commit_of(root)
    gitmeta.working_tree_is_dirty(root)
    gitmeta.newly_added_files(root)
    gitmeta.added_files_since(root, "HEAD")
    gitmeta.tracked_files(root)
    gitmeta.last_commit_date_for(root, "base.txt")
    gitmeta.main_worktree_of(root)


def _touch_without_changing(path: Path) -> None:
    """Same bytes, newer time: git has to read the file again to tell it is unchanged."""
    import os
    import time

    data = path.read_bytes()
    path.write_bytes(data)
    later = time.time() + 120
    os.utime(path, (later, later))


def test_an_fsmonitor_command_in_the_scanned_repository_does_not_run(tmp_path: Path) -> None:
    root = repository(tmp_path / "repo")
    marker = tmp_path / "fsmonitor-ran"
    git(root, "config", "core.fsmonitor", _marker_command(marker))
    (root / "new.txt").write_text("new\n", encoding="utf-8")

    _ask_everything(root)

    assert not marker.exists()


def test_a_clean_filter_in_the_scanned_repository_does_not_run(tmp_path: Path) -> None:
    root = repository(tmp_path / "repo")
    marker = tmp_path / "filter-ran"
    (root / ".gitattributes").write_text("*.txt filter=probe\n", encoding="utf-8")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "attributes")
    git(root, "config", "filter.probe.clean", f"{_marker_command(marker)}; cat")
    git(root, "config", "filter.probe.process", _marker_command(marker))
    git(root, "config", "filter.probe.required", "true")
    _touch_without_changing(root / "base.txt")

    _ask_everything(root)

    assert not marker.exists()
    # Neutralising the filter must not turn "cannot run" into "cannot tell".
    assert gitmeta.newly_added_files(root) == frozenset()


def test_a_hook_in_the_scanned_repository_does_not_run(tmp_path: Path) -> None:
    root = repository(tmp_path / "repo")
    marker = tmp_path / "hook-ran"
    hook = root / ".git" / "hooks" / "post-index-change"
    hook.write_text(f"#!/bin/sh\n{_marker_command(marker)}\n", encoding="utf-8", newline="\n")
    hook.chmod(0o755)
    _touch_without_changing(root / "base.txt")

    _ask_everything(root)

    assert not marker.exists()


def test_the_scanned_repository_still_answers_with_the_commands_switched_off(
    tmp_path: Path,
) -> None:
    root = repository(tmp_path / "repo")
    git(root, "config", "core.fsmonitor", "false")
    (root / "new.txt").write_text("new\n", encoding="utf-8")

    assert gitmeta.commit_of(root)
    assert gitmeta.working_tree_is_dirty(root) is True
    assert gitmeta.newly_added_files(root) == frozenset({"new.txt"})
    assert gitmeta.tracked_files(root) == ("base.txt",)


def _repository_with_a_submodule(tmp_path: Path) -> tuple[Path, Path]:
    """A repository whose submodule ``sub`` uses a filter named ``probe``."""
    origin = repository(tmp_path / "sub-origin")
    (origin / ".gitattributes").write_text("*.txt filter=probe\n", encoding="utf-8")
    git(origin, "add", "-A")
    git(origin, "commit", "-q", "-m", "attributes")
    parent = repository(tmp_path / "parent")
    git(
        parent,
        "-c",
        "protocol.file.allow=always",
        "submodule",
        "add",
        "-q",
        origin.as_posix(),
        "sub",
    )
    git(parent, "commit", "-q", "-m", "submodule")
    return parent, parent / "sub"


def test_a_clean_filter_in_a_submodule_of_the_scanned_repository_does_not_run(
    tmp_path: Path,
) -> None:
    """A submodule's own configuration (``.git/modules/<name>/config``, which an unpacked
    archive carries as well) is read by the git that looks inside the submodule, not by
    the one omitnix starts, so its filter names are not among those switched off."""
    parent, sub = _repository_with_a_submodule(tmp_path)
    marker = tmp_path / "submodule-filter-ran"
    git(sub, "config", "filter.probe.clean", f"{_marker_command(marker)}; cat")
    git(sub, "config", "filter.probe.required", "true")
    _touch_without_changing(sub / "base.txt")

    _ask_everything(parent)

    assert not marker.exists()
    assert gitmeta.working_tree_is_dirty(parent) is False
    assert gitmeta.newly_added_files(parent) == frozenset()


def test_a_submodule_moved_to_another_commit_still_makes_the_tree_dirty(
    tmp_path: Path,
) -> None:
    parent, sub = _repository_with_a_submodule(tmp_path)
    git(sub, "config", "user.email", "tests@example.invalid")
    git(sub, "config", "user.name", "omitnix tests")
    git(sub, "config", "commit.gpgsign", "false")
    git(sub, "commit", "-q", "--allow-empty", "-m", "moved")

    assert gitmeta.working_tree_is_dirty(parent) is True


def _partial_clone_missing_the_older_tree(tmp_path: Path, marker: Path) -> Path:
    """A repository that says it is a partial clone and lacks the tree of ``HEAD~1``.

    Asking git about that tree makes it fetch the object from the promisor remote, which
    runs the transport the configuration names -- here ``core.sshCommand``.
    """
    root = repository(tmp_path / "repo")
    (root / "added.txt").write_text("added\n", encoding="utf-8")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "second")
    tree = subprocess.run(
        ["git", "rev-parse", "HEAD~1^{tree}"],
        cwd=root,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    loose = root / ".git" / "objects" / tree[:2] / tree[2:]
    loose.chmod(0o644)
    loose.unlink()
    git(root, "config", "core.repositoryformatversion", "1")
    git(root, "config", "extensions.partialClone", "origin")
    git(root, "config", "remote.origin.url", "ssh://example.invalid/x.git")
    git(root, "config", "remote.origin.promisor", "true")
    git(root, "config", "core.sshCommand", f"{_marker_command(marker)}; false")
    return root


def test_a_partial_clone_does_not_fetch_a_missing_object(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for variable in ("GIT_SSH_COMMAND", "GIT_SSH", "GIT_NO_LAZY_FETCH"):
        monkeypatch.delenv(variable, raising=False)
    marker = tmp_path / "ssh-ran"
    root = _partial_clone_missing_the_older_tree(tmp_path, marker)

    _ask_everything(root)
    since = gitmeta.added_files_since(root, "HEAD~1")

    assert not marker.exists()
    # The missing tree is not fetched, so git cannot answer -- which is "cannot tell".
    assert since is None


def test_a_partial_clone_is_not_asked_when_git_cannot_switch_fetching_off(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A git older than the switch would fetch, so a partial clone gets no question."""
    for variable in ("GIT_SSH_COMMAND", "GIT_SSH", "GIT_NO_LAZY_FETCH"):
        monkeypatch.delenv(variable, raising=False)
    monkeypatch.setattr(gitmeta, "_git_turns_lazy_fetch_off", lambda: False)
    marker = tmp_path / "ssh-ran"
    root = _partial_clone_missing_the_older_tree(tmp_path, marker)

    assert gitmeta.added_files_since(root, "HEAD~1") is None
    assert gitmeta.commit_of(root) is None
    assert not marker.exists()

    plain = repository(tmp_path / "plain")
    assert gitmeta.commit_of(plain)


# -- Whether the working tree is dirty, when git cannot say ----------------------------


def test_a_clean_and_a_dirty_working_tree_are_told_apart(tmp_path: Path) -> None:
    root = repository(tmp_path / "repo")
    assert gitmeta.working_tree_is_dirty(root) is False
    (root / "new.txt").write_text("new\n", encoding="utf-8")
    assert gitmeta.working_tree_is_dirty(root) is True


def test_a_working_tree_git_cannot_answer_for_is_not_called_clean(tmp_path: Path) -> None:
    """"Clean" is an answer. A directory git cannot ask about has no answer, and the
    document must not record one."""
    plain = tmp_path / "not-a-repository"
    plain.mkdir()
    assert gitmeta.working_tree_is_dirty(plain) is None


def test_a_git_status_that_fails_is_not_called_clean(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = repository(tmp_path / "repo")
    (root / "new.txt").write_text("new\n", encoding="utf-8")
    monkeypatch.setattr(gitmeta, "_git_output", lambda _root, *_args: None)
    assert gitmeta.working_tree_is_dirty(root) is None
