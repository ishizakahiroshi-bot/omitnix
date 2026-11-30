"""Schema snapshot input.

omitnix never connects to a database. When a repository wants table names it does not
touch in source (to show that nothing was observed to reference them), it points at a
JSON snapshot produced by another tool, such as ``tbls out -t json``.
"""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path, PurePath, PureWindowsPath

from .errors import ConfigError

__all__ = ["load_schema_tables"]

#: How many links one snapshot path may pass through before it is refused as a loop.
_MAX_LINKS = 40

#: ``IO_REPARSE_TAG_MOUNT_POINT``: a directory junction, which ``os.lstat`` does not
#: follow and does not report as a symbolic link either.
_JUNCTION = getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", 0xA0000003)


class _Outside(Exception):
    """The snapshot path leads out of the repository."""


def _is_link(info: os.stat_result) -> bool:
    return stat.S_ISLNK(info.st_mode) or getattr(info, "st_reparse_tag", 0) == _JUNCTION


def _link_target(link: Path) -> PurePath:
    """Where a link points, as text, without following it.

    Windows hands an absolute target back in its ``\\\\?\\`` form. A drive path in that
    form is the same drive path; anything else in it (``\\\\?\\UNC\\host``, a volume name)
    and any network path is not a place inside a repository.
    """
    target = os.readlink(link)
    if target.startswith("\\\\?\\"):
        rest = target[4:]
        if not PureWindowsPath(rest).drive or rest.upper().startswith("UNC\\"):
            raise _Outside
        target = rest
    if target.replace("\\", "/").startswith("//"):
        raise _Outside
    return PurePath(target)


def _locate(root: Path, snapshot: str) -> Path | None:
    """The snapshot's real path inside ``root``, or None when there is no such file.

    Walked one name at a time from ``root`` with ``lstat``, so a link is seen as a link and
    its target is read as text before anything follows it: following a link to a network
    share is itself what makes the connection, so checking where the file ended up
    afterwards would be too late. A link whose target is still inside ``root`` is
    walked into; any step that would leave ``root`` raises :class:`_Outside`.

    What is returned contains no link, so opening it opens exactly what was checked.
    """
    pending = list(PurePath(snapshot).parts)
    current = root
    links = 0
    while pending:
        name = pending.pop(0)
        if name in ("", "."):
            continue
        if name == "..":
            if current == root:
                raise _Outside
            current = current.parent
            continue
        if PurePath(name).anchor:
            raise _Outside  # a component that restarts the path elsewhere
        candidate = current / name
        try:
            info = os.lstat(candidate)
        except OSError:
            return None
        if not _is_link(info):
            current = candidate
            continue

        links += 1
        if links > _MAX_LINKS:
            raise _Outside
        try:
            target = _link_target(candidate)
        except OSError:
            return None
        if target.anchor:
            try:
                relative = Path(target).relative_to(root)
            except ValueError:
                raise _Outside from None
            current = root
            pending[:0] = relative.parts
        else:
            pending[:0] = target.parts
    if current == root:
        return None
    return current


def load_schema_tables(root: Path, snapshot: str) -> frozenset[str]:
    """Table names from a snapshot. A configured but unusable snapshot is an error.

    ``snapshot`` comes from the scanned repository's configuration, so it may only name a
    file of that repository: a path that reaches outside ``root``, through ``..`` or
    through a link, is refused before anything outside is touched.
    """
    path = root / snapshot
    try:
        # The root is the scanning person's own choice, so resolving it is safe; only
        # what the repository's setting adds to it is walked with care.
        located = _locate(root.resolve(), snapshot)
    except _Outside:
        raise ConfigError(
            f"schema_snapshot leads outside the repository: {path}. "
            "Copy the snapshot into the repository and point at the copy."
        ) from None
    if located is None or not located.is_file():
        raise ConfigError(f"schema_snapshot not found: {path}")
    try:
        payload = json.loads(located.read_text(encoding="utf-8"))
    # ValueError covers broken JSON and a file that is not UTF-8 text; RecursionError is
    # JSON nested deeper than the reader can follow.
    except (OSError, ValueError, RecursionError) as exc:
        raise ConfigError(f"schema_snapshot could not be read as JSON: {path}: {exc}") from exc

    tables = payload.get("tables") if isinstance(payload, dict) else None
    if not isinstance(tables, list):
        raise ConfigError(
            f"schema_snapshot has no 'tables' array: {path}. "
            "Expected the JSON shape produced by tbls (tbls out -t json)."
        )

    names: set[str] = set()
    for entry in tables:
        if isinstance(entry, dict) and isinstance(entry.get("name"), str):
            names.add(entry["name"])
        elif isinstance(entry, str):
            names.add(entry)
        else:
            raise ConfigError(f"schema_snapshot has a table entry without a name: {path}")
    return frozenset(names)
