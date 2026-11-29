"""Rendering the report to JSON, the tool's only generated document.

A Markdown rendering used to sit next to this one. It was removed (2026-09) once a
second tool started reading `.omitnix/index.json` and writing the readable document
itself: two renderers of the same facts drift, and a 3,538-row flat table nobody opened
was evidence that this tool's readable output was not earning its cost to maintain. The
facts it used to spell out in prose -- a field outside an adapter's capabilities, a field
the adapter looked for and found nothing, a file that could not be analyzed at all -- are
unchanged; they live in ``FieldState`` (:mod:`omitnix.model`) and in each file record's
``status``, and are explained for a human reader in the README rather than rendered twice.
"""

from __future__ import annotations

import json
from typing import Any

from .model import Report

__all__ = [
    "to_payload",
    "payload_for_check",
    "render_json",
    "stored_index_problem",
]


def to_payload(report: Report) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "generated": report.generated.to_json(),
        "coverage": report.coverage.to_json(),
        "files": [record.to_json() for record in report.files],
        "tables": [table.to_json() for table in report.tables],
        # Next to the list it qualifies, deliberately. A reader who takes the table list
        # for the set of tables this repository has needs the sentence that says it is
        # only the set that could be read, and they will not go looking for it elsewhere.
        "table_gaps": report.table_gaps.to_json(),
    }


def payload_for_check(payload: dict[str, Any]) -> dict[str, Any]:
    """The part of the payload ``--check`` compares.

    Most of ``generated`` is excluded on purpose. It holds the commit SHA and the dirty
    flag, which differ on every commit; comparing them would make ``--check`` fail for
    reasons that have nothing to do with the inventory being out of date.

    ``generated.tracked_only`` is kept, deliberately, and is the one field of that block
    that still enters the comparison. It is not run-to-run noise like the commit SHA --
    it records which question discovery answered (git's tracked set, or everything
    ``--all-files`` walks), and a run that answered a different question can legitimately
    discover a different set of files. Dropping it here would let two documents that
    describe different realities compare equal, which is the exact defect this exists to
    catch: found 2026-09-09, wiring `--check` into CI against an index committed from a
    developer's machine, whose working tree held files git does not track. Comparing that
    index against a clean checkout reported files "removed" that were never really there,
    with nothing in the diff to say the real cause was a different discovery mode rather
    than a stale document.
    """
    checked = {key: value for key, value in payload.items() if key != "generated"}
    generated = payload.get("generated") or {}
    if "tracked_only" in generated:
        checked["generated"] = {"tracked_only": generated["tracked_only"]}
    return checked


def stored_index_problem(stored: Any) -> str | None:
    """Why a committed ``index.json`` cannot be compared, or None when it can.

    The document is read back from the repository, where anybody who can commit can
    replace it. Valid JSON of another shape is then a document that cannot be read, the
    same answer as broken JSON -- not an exception from deep inside the comparison.
    Only what the comparison touches is checked.
    """
    if not isinstance(stored, dict):
        return f"top level is {type(stored).__name__}, not an object"
    generated = stored.get("generated")
    if generated is not None and not isinstance(generated, dict):
        return "'generated' is not an object"
    files = stored.get("files", [])
    if not isinstance(files, list):
        return "'files' is not a list"
    for position, entry in enumerate(files, start=1):
        if not isinstance(entry, dict) or not isinstance(entry.get("path"), str):
            return f"'files' entry {position} is not an object with a text 'path'"
    return None


def render_json(report: Report) -> str:
    return json.dumps(to_payload(report), indent=2, ensure_ascii=False, sort_keys=False) + "\n"
