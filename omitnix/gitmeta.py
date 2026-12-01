"""Commit provenance for the generated documents, and what git considers new.

Every generated document says which commit it came from, and whether the working tree
was dirty at the time. A document that cannot say what it describes is worse than no
document, so an unavailable commit is stated as unknown rather than left blank.

The same rule applies to newness. "This file is not new" and "I cannot tell whether it
is new" are different answers, so :func:`newly_added_files` returns ``None`` for the
second one instead of an empty set that would let a gate pass by accident.
"""

from __future__ import annotations

import functools
import os
import re
import subprocess
from pathlib import Path

__all__ = [
    "commit_of",
    "working_tree_is_dirty",
    "repository_root",
    "newly_added_files",
    "added_files_since",
    "tracked_files",
]


#: Options put in front of every git command omitnix runs.
#:
#: The repository being scanned is not necessarily the scanning person's own -- an
#: unpacked archive brings its own ``.git`` -- and settings in it can name commands that
#: git runs during an ordinary ``git status``: an fsmonitor hook, a hook run when the
#: index is refreshed and written back, a signature program for ``git log``. omitnix only
#: reads what git already knows, so none of that is needed, and none of it may run.
#:
#: ``--no-optional-locks`` stops ``git status`` writing the refreshed index back, which is
#: what runs the ``post-index-change`` hook. ``core.hooksPath`` points at a directory that
#: cannot exist, so no other hook is found either. Content filters are switched off per
#: name by :func:`_filter_overrides`, because their names come from the configuration.
#:
#: A partial clone fetches a missing object from its promisor remote on demand, and that
#: fetch runs whatever transport the configuration names (``core.sshCommand``, a remote
#: helper). :data:`_NO_LAZY_FETCH` in the environment stops the fetch; a git too old to
#: honour it is not asked about a partial clone at all (:func:`_filter_overrides`).
_SAFE_OPTIONS: tuple[str, ...] = (
    "--no-optional-locks",
    "-c", "core.fsmonitor=false",
    "-c", "core.hooksPath=/dev/null/omitnix-runs-no-hooks",
    "-c", "log.showSignature=false",
)

#: Environment that keeps git from fetching missing objects of a partial clone. It is the
#: same switch as ``--no-lazy-fetch``, but a git that predates it ignores a variable where
#: it would refuse an unknown option -- and refuse every question with it.
_NO_LAZY_FETCH = {"GIT_NO_LAZY_FETCH": "1"}

#: The first git release that honours :data:`_NO_LAZY_FETCH`.
_NO_LAZY_FETCH_SINCE = (2, 44)

#: ``git status`` arguments that keep it out of the working trees of submodules.
#:
#: Looking inside a submodule is done by another git, started in the submodule, which reads
#: the submodule's own configuration (``.git/modules/<name>/config``, carried by an unpacked
#: archive like any other). The content filters named there are not among the ones
#: :func:`_filter_overrides` switches off. With this, a submodule counts as changed only
#: when it is checked out at another commit than the one recorded, which is read from its
#: refs without starting anything; edits inside a submodule's own working tree are not
#: looked at.
_STAY_OUT_OF_SUBMODULES = ("--ignore-submodules=dirty",)

#: The configuration keys of a content filter that name a command.
_FILTER_COMMANDS = ("clean", "smudge", "process")


def _run(root: Path, args: tuple[str, ...], *, timeout: int, text: bool):  # type: ignore[no-untyped-def]
    """``git`` with :data:`_SAFE_OPTIONS`, or None when it could not be started."""
    options: dict[str, object] = {"encoding": "utf-8", "errors": "surrogateescape"} if text else {}
    try:
        return subprocess.run(
            ["git", *_SAFE_OPTIONS, *args],
            cwd=root,
            capture_output=True,
            text=text,
            check=False,
            timeout=timeout,
            env={**os.environ, **_NO_LAZY_FETCH},
            **options,
        )
    except (OSError, subprocess.SubprocessError):
        return None


@functools.lru_cache(maxsize=1)
def _git_turns_lazy_fetch_off() -> bool:
    """Whether the installed git honours :data:`_NO_LAZY_FETCH`.

    False when the version cannot be read, so that an unknown git is treated as one that
    would fetch.
    """
    try:
        completed = subprocess.run(
            ["git", "--version"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=15,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    match = re.search(r"(\d+)\.(\d+)", completed.stdout or "")
    if completed.returncode != 0 or match is None:
        return False
    return (int(match.group(1)), int(match.group(2))) >= _NO_LAZY_FETCH_SINCE


def _filter_overrides(root: Path) -> tuple[str, ...] | None:
    """``-c`` options that switch off every content filter the configuration names.

    A filter is set by name (``filter.<name>.clean``), and ``.gitattributes`` decides which
    files use which name, so there is no single setting that turns them all off: each name
    configured for this repository is given an empty command and made not required. An
    empty command is no filter; without ``required=false`` git would stop instead.

    ``None`` when the configuration could not be read, or names a filter that cannot be
    overridden on the command line (a name holding ``=``). The caller then runs nothing,
    because a command that could not be switched off is a command that might run. The
    same holds for a partial clone (``extensions.partialClone``, ``remote.<name>.promisor``)
    when the installed git cannot be told not to fetch its missing objects.
    """
    completed = _run(
        root,
        (
            "config",
            "--null",
            "--name-only",
            "--get-regexp",
            r"^(filter\.|extensions\.partialclone$|remote\..*\.promisor$)",
        ),
        timeout=15,
        text=True,
    )
    if completed is None:
        return None
    if completed.returncode == 1 and not completed.stdout:
        return ()  # no filter configured anywhere
    if completed.returncode != 0:
        return None

    names: set[str] = set()
    partial_clone = False
    for key in completed.stdout.split("\0"):
        if not key:
            continue
        section, _, rest = key.partition(".")
        name, _, variable = rest.rpartition(".")
        if key == "extensions.partialclone" or (section == "remote" and variable == "promisor"):
            partial_clone = True
            continue
        if section != "filter" or not name or variable not in (*_FILTER_COMMANDS, "required"):
            continue
        if "=" in name:
            return None
        names.add(name)

    if partial_clone and not _git_turns_lazy_fetch_off():
        return None

    overrides: list[str] = []
    for name in sorted(names):
        for variable in _FILTER_COMMANDS:
            overrides += ["-c", f"filter.{name}.{variable}="]
        overrides += ["-c", f"filter.{name}.required=false"]
    return tuple(overrides)


def _git_output(root: Path, *args: str) -> str | None:
    """Raw stdout of a git command, or None when it could not run or failed.

    Decoded as UTF-8 with ``surrogateescape``, the same way :func:`tracked_files` decodes
    its paths: git emits path bytes, and the console's code page would turn a non-ASCII
    folder or file name into a path that does not exist, or fail on it outright.

    Run with :data:`_SAFE_OPTIONS` and :func:`_filter_overrides`, so that nothing the
    scanned repository's configuration names is executed.
    """
    overrides = _filter_overrides(root)
    if overrides is None:
        return None
    completed = _run(root, (*overrides, *args), timeout=15, text=True)
    if completed is None or completed.returncode != 0:
        return None
    return completed.stdout


def _git(root: Path, *args: str) -> str | None:
    output = _git_output(root, *args)
    return None if output is None else output.strip()


def commit_of(root: Path) -> str | None:
    """Full SHA of HEAD, or None when ``root`` is not a git working tree."""
    return _git(root, "rev-parse", "HEAD") or None


def working_tree_is_dirty(root: Path) -> bool | None:
    """Whether the working tree has changes, or None when git could not say.

    ``False`` is an answer -- "clean" -- and is only given when git said so. A status that
    failed, timed out or was not available at all is ``None``, never ``False``.
    """
    status = _git(root, "status", "--porcelain", *_STAY_OUT_OF_SUBMODULES)
    if status is None:
        return None
    return bool(status)


def repository_root(root: Path) -> Path | None:
    """Top of the working tree containing ``root``, or None when there is none."""
    top = _git(root, "rev-parse", "--show-toplevel")
    if not top:
        return None
    return Path(top).resolve()


def tracked_files(root: Path) -> tuple[str, ...] | None:
    """Paths git tracks under ``root``, relative to it, in POSIX form.

    ``None`` -- not an empty tuple -- when git could not answer, because "this repository
    tracks nothing" and "I could not ask" must not look the same to the caller. An empty
    tuple is a real answer and means the index is empty.

    Read as bytes rather than through ``text=True``: git emits path bytes, and decoding
    them with whatever the console's code page happens to be turns a file with a
    non-ASCII name into a path that does not exist.
    """
    overrides = _filter_overrides(root)
    if overrides is None:
        return None
    completed = _run(root, (*overrides, "ls-files", "-z"), timeout=120, text=False)
    if completed is None or completed.returncode != 0:
        return None
    raw = completed.stdout.decode("utf-8", errors="surrogateescape")
    return tuple(entry for entry in raw.split("\0") if entry)


def _parse_status_z(raw: str) -> list[tuple[str, str]]:
    """Split ``git status --porcelain -z`` into (status code, path) pairs.

    In this format a rename or copy is followed by its source path as a separate
    NUL-terminated field, which has to be consumed or every subsequent entry is
    misread as a status code.
    """
    fields = raw.split("\0")
    entries: list[tuple[str, str]] = []
    index = 0
    while index < len(fields):
        entry = fields[index]
        index += 1
        if len(entry) < 4 or entry[2] != " ":
            continue  # trailing empty field, or output we do not recognise
        code, path = entry[:2], entry[3:]
        if code[0] in "RC":
            index += 1  # the source path is its own field
        entries.append((code, path))
    return entries


def _holds(top: Path, root: Path) -> bool:
    """Whether the working tree at ``top`` contains ``root``.

    git was asked from inside ``root``, so its top must be ``root`` or above it. When it
    is not, the answer was misread, and every path would be dropped as outside the root
    -- which reads as "nothing is new" rather than "cannot tell".
    """
    resolved_root = root.resolve()
    return resolved_root == top or top in resolved_root.parents


def newly_added_files(root: Path) -> frozenset[str] | None:
    """Paths under ``root`` that git reports as newly added, relative to ``root``.

    Newly added means one of two things, which are the two ways a file that did not
    exist before reaches a review:

    * untracked (``??``) -- what a manual run sees before anything is staged;
    * staged as an addition (index status ``A``) -- what a pre-commit hook sees.

    A tracked file is not new however heavily it was rewritten, and a rename is not new
    either: its content existed before under another name, so the checks that matter for
    a brand new file were already owed on it earlier.

    Returns ``None`` when ``root`` is not inside a git working tree. Callers must treat
    that as "cannot tell" rather than as "nothing is new".
    """
    top = repository_root(root)
    if top is None or not _holds(top, root):
        return None

    # The pathspec is a single "." rather than the caller's file list: it keeps the walk
    # inside ``root`` without ever building a command line out of an arbitrary number of
    # paths, which a pre-commit hook on a large change would otherwise overflow.
    raw = _git_output(
        root,
        "status",
        "--porcelain",
        "-z",
        "--untracked-files=all",
        *_STAY_OUT_OF_SUBMODULES,
        "--",
        ".",
    )
    if raw is None:
        return None

    resolved_root = root.resolve()
    added: set[str] = set()
    for code, path in _parse_status_z(raw):
        if code != "??" and code[0] != "A":
            continue
        # Porcelain paths are relative to the top of the working tree, which is not
        # necessarily the root being scanned.
        try:
            relative = (top / path).relative_to(resolved_root)
        except ValueError:
            continue  # inside the repository but outside the scanned root
        added.add(relative.as_posix())
    return frozenset(added)


def _relative_to_root(top: Path, root: Path, paths: list[str]) -> set[str]:
    """Repository-relative paths, re-expressed relative to the scanned root.

    Paths outside the root are dropped: they are inside the repository but not inside
    what this run is scanning, so they are not this run's to judge.
    """
    resolved_root = root.resolve()
    out: set[str] = set()
    for path in paths:
        try:
            out.add((top / path).relative_to(resolved_root).as_posix())
        except ValueError:
            continue
    return out


def added_files_since(root: Path, ref: str) -> frozenset[str] | None:
    """Paths under ``root`` that ``ref`` did not have and HEAD does.

    This is the form of "new" that a server can ask about. :func:`newly_added_files`
    reads the working tree, so it only ever answers for the person at the keyboard: a
    file committed by someone whose machine had no hook installed is tracked and clean by
    the time anyone else sees it, and asking the working tree about it returns nothing.
    A gate that can only be asked that question is a gate whose coverage is the union of
    everyone's local configuration, which is not a coverage anybody can state.

    The comparison is against the merge base (``ref...HEAD``), so on a branch it means
    "added by this branch" rather than "added by anyone since that ref moved".

    Rename detection is on and additions only are kept, which matches
    :func:`newly_added_files`: content that existed before under another name is not new.
    A rewritten file is not new either, in both functions and for the same reason -- git
    has no notion of "rewritten", and inventing a threshold here would put the gate's
    verdict at the mercy of a similarity percentage.

    Returns ``None`` when git could not answer -- ``root`` is not a working tree, ``ref``
    does not resolve, or the two histories are unrelated. Callers must treat that as
    "cannot tell" and refuse, never as "nothing was added".
    """
    top = repository_root(root)
    if top is None or not _holds(top, root):
        return None

    raw = _git_output(
        root,
        "diff",
        "--name-only",
        "--diff-filter=A",
        "--find-renames",
        "-z",
        f"{ref}...HEAD",
        "--",
        ".",
    )
    if raw is None:
        return None

    return frozenset(_relative_to_root(top, root, [entry for entry in raw.split("\0") if entry]))


def last_commit_date_for(root: Path, path: str) -> str | None:
    """The date (YYYY-MM-DD) of the last commit that touched ``path``, or None.

    "When was this generated document last committed" is not the same question as
    "when was it last written". A document regenerated but never committed is not the
    one anybody else receives, so the committed date is the one a survey should report.
    """
    value = _git(root, "log", "-1", "--format=%ad", "--date=short", "--", path)
    return value or None


def main_worktree_of(root: Path) -> Path | None:
    """The main working tree when ``root`` is a linked worktree, else None.

    A linked worktree is not a separate repository. It shares the config, the hooks and
    the object store with the tree it was created from; only the checked-out branch
    differs. Reporting one as an independent repository double-counts the settings, and
    worse, points a "regenerate it here" instruction at a branch whose contents usually
    arrive by merge rather than by direct commit.
    """
    git_dir = _git(root, "rev-parse", "--git-dir")
    common = _git(root, "rev-parse", "--git-common-dir")
    if not git_dir or not common or git_dir == common:
        return None

    # --git-common-dir is the main tree's .git; its parent is that tree.
    common_path = Path(common)
    if not common_path.is_absolute():
        common_path = (root / common_path).resolve()
    parent = common_path.parent
    return parent if parent.exists() else None
