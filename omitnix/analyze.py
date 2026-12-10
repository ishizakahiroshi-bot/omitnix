"""The core run: discover, analyze, count, and refuse to lie about the result.

The counting invariant is the product::

    discovered == analyzed + unresolved + unknown + unclaimed

``unknown`` and ``unclaimed`` are kept apart because only one of them is a failure: an
adapter claimed the extension and could not read the file, against no adapter claiming the
extension at all. They are kept in the same total because both are files the repository
contains, and a count that quietly drops the second is the silence this module exists to
refuse.

Nothing here knows about a language. Files are routed to adapters by extension, adapters
declare what they can produce, and this module turns their answers into records whose
every field states whether it holds a value, holds nothing that was observed, lies
outside the adapter's capabilities, or was never looked for because the repository did
not say what to look for.
"""

from __future__ import annotations

import os
import stat
from functools import lru_cache
from pathlib import Path

from . import __version__
from .adapters.base import Adapter, AnalysisRequest, AnalysisResult
from .config import Config, unconfigured_capabilities
from .errors import AdapterContractError, CompletenessError
from .gitmeta import commit_of, working_tree_is_dirty
from .globs import is_excluded, matches_any, normalize
from .model import (
    CAPABILITY_KINDS,
    CAPABILITY_ORDER,
    NO_EXTENSION,
    Capability,
    Coverage,
    Field,
    FieldState,
    FileRecord,
    GeneratedMeta,
    Report,
    Status,
    TableGaps,
    TableRecord,
    Unresolved,
    ValueKind,
    extension_of,
)
from .reasons import hides_a_table_reference
from .registry import (
    SHEBANG_PROBE_BYTES,
    AdapterSet,
    build_adapter_set,
    first_line_is_cut,
    interpreter_of,
)
from .scan import SelectionResult, discover_repository_files, effective_exclude, select_files
from .schema import load_schema_tables

TOOL = f"omitnix {__version__}"

__all__ = ["build_report", "assemble_report", "analyze_file"]


@lru_cache(maxsize=64)
def _real_root(root: str) -> str:
    return os.path.realpath(root)


def _refusal(config: Config, rel: str, in_scope: frozenset[str] | None) -> str | None:
    """Why ``rel`` must not be opened at all, or None when it may be read.

    Asked once, before anything opens the file -- the first-line probe included. A
    repository being scanned decides what its paths point at, and the scanning user's
    permissions decide what is readable, so a committed link could otherwise hand this
    run a file outside the repository (or one the configuration excludes under another
    name) and have fragments of it written into the index. A path that is not a regular
    file (a named pipe, a device) could block the read or never reach its end.

    The reasons name no resolved path: what a link points at is not the repository's
    content, and the same source has to give the same document on every machine.
    """
    absolute = config.root / rel
    root_real = _real_root(str(config.root))
    try:
        target = os.path.realpath(absolute)
    except (OSError, ValueError):
        return "path could not be resolved; not read"
    try:
        inside = Path(target).relative_to(root_real)
    except ValueError:
        return "path resolves outside the repository; not read"

    try:
        mode = os.stat(target).st_mode
    except (OSError, ValueError):
        # Nothing to refuse: the read reports why it could not open the file.
        return None
    if not stat.S_ISREG(mode):
        return "not a regular file; not read"

    target_rel = normalize(str(inside))
    if os.path.normcase(target_rel) != os.path.normcase(rel):
        # Reached through a link inside the repository. Its content is only this run's
        # to read when the file it lands on is one this run covers anyway.
        if in_scope is not None:
            covered = target_rel in in_scope
        else:
            exclude = effective_exclude(config)
            covered = matches_any(config.include, target_rel) and not is_excluded(
                exclude, target_rel
            )
        if not covered:
            return "link points to a file this run does not cover; not read"
    return None


def _read_text(path: Path) -> tuple[str | None, str | None]:
    """Return (text, failure reason)."""
    try:
        data = path.read_bytes()
    except OSError as exc:
        return None, f"file could not be read: {exc.strerror or exc}"
    try:
        return data.decode("utf-8-sig"), None
    except UnicodeDecodeError:
        return None, "file is not valid UTF-8 text"


def _empty_state(capability: Capability, unconfigured: frozenset[Capability]) -> FieldState:
    """What an empty value means for this capability.

    ``none_observed`` is a claim: the adapter was given something to look for and did not
    find it. It is only true where there *was* something to look for, which for
    authentication and authorization is a list the repository writes. With the list empty
    nothing was searched for, and saying "observed none" there turns an unasked question
    into an answer -- for every file at once, which is how it reads as a finding about the
    repository rather than about its configuration.
    """
    return FieldState.NOT_CONFIGURED if capability in unconfigured else FieldState.NONE_OBSERVED


def _normalize_values(
    adapter: Adapter,
    values: dict[Capability, object],
    path: str,
    unconfigured: frozenset[Capability] = frozenset(),
) -> dict[Capability, Field]:
    undeclared = sorted(str(cap) for cap in set(values) - set(adapter.capabilities))
    if undeclared:
        raise AdapterContractError(
            f"adapter '{adapter.name}' returned {', '.join(undeclared)} for {path} "
            "without declaring the capability"
        )

    fields: dict[Capability, Field] = {}
    for capability in CAPABILITY_ORDER:
        if capability not in adapter.capabilities:
            fields[capability] = Field(FieldState.OUT_OF_SCOPE)
            continue

        raw = values.get(capability)
        if CAPABILITY_KINDS[capability] is ValueKind.LIST:
            if raw is None:
                items: tuple[str, ...] = ()
            elif isinstance(raw, str) or not hasattr(raw, "__iter__"):
                raise AdapterContractError(
                    f"adapter '{adapter.name}' returned a non-list for {capability} on {path}"
                )
            else:
                items = tuple(sorted({str(item).strip() for item in raw if str(item).strip()}))
            state = FieldState.VALUE if items else _empty_state(capability, unconfigured)
            fields[capability] = Field(state, list(items))
        else:
            text = "" if raw is None else str(raw).strip()
            if text:
                fields[capability] = Field(FieldState.VALUE, text)
            else:
                fields[capability] = Field(_empty_state(capability, unconfigured), None)
    return fields


def analyze_file(
    rel: str,
    adapter_set: AdapterSet,
    config: Config,
    schema_tables: frozenset[str] = frozenset(),
    in_scope: frozenset[str] | None = None,
) -> FileRecord:
    """Analyze one file. Never raises for a file it cannot handle -- it reports it."""
    adapter = adapter_set.for_path(rel)
    # Decided before anything opens the file, the first-line probe included. Only paths
    # this function would open are asked about: an unclaimed extension is never read.
    refusal = (
        _refusal(config, rel, in_scope)
        if adapter is not None or extension_of(rel) == NO_EXTENSION
        else None
    )
    if adapter is None:
        reason = f"no adapter claims '{extension_of(rel)}'"
        if refusal is not None:
            # The same shape as a probe that could not open the file: nothing was
            # attempted, so it stays unclaimed, with the reason it was not probed.
            reason = f"{refusal}; {reason}"
        elif extension_of(rel) == NO_EXTENSION:
            # No extension to route by. The only thing left that can name an adapter
            # is the interpreter the file asks for on its first line -- a ``.cgi``-style
            # unclaimed extension is settled by configuration instead, and probing its
            # contents would make two rules decide one thing.
            try:
                with (config.root / rel).open("rb") as handle:
                    head = handle.read(SHEBANG_PROBE_BYTES)
            except OSError as exc:
                reason = (
                    f"file could not be read: {exc.strerror or exc}; "
                    f"no adapter claims '{extension_of(rel)}'"
                )
            else:
                interpreter = interpreter_of(head)
                if first_line_is_cut(head):
                    reason = (
                        f"the first line is longer than {SHEBANG_PROBE_BYTES} bytes, so the "
                        f"interpreter it names was not read; {reason}"
                    )
                if interpreter is not None:
                    adapter = adapter_set.for_interpreter(interpreter)
                    if adapter is None:
                        reason = f"no adapter claims interpreter '{interpreter}'"
        if adapter is None:
            # Not a failure: nothing was attempted. Counted all the same, and the
            # reason is kept on the record so that one file printed on its own still
            # explains itself.
            return FileRecord(
                path=rel,
                adapter=None,
                status=Status.UNCLAIMED,
                reason=reason,
            )

    if refusal is not None:
        return FileRecord(
            path=rel, adapter=adapter.name, status=Status.UNKNOWN, reason=refusal
        )

    absolute = config.root / rel
    text, failure = _read_text(absolute)
    if text is None:
        return FileRecord(
            path=rel, adapter=adapter.name, status=Status.UNKNOWN, reason=failure
        )

    request = AnalysisRequest(
        path=rel,
        absolute_path=absolute,
        text=text,
        authentication_functions=config.authentication_functions,
        authorization_functions=config.authorization_functions,
        schema_tables=schema_tables,
        in_scope=in_scope,
    )
    try:
        result = adapter.analyze(request)
    except AdapterContractError:
        raise
    except Exception as exc:  # noqa: BLE001 - an adapter defect must not stop the run
        return FileRecord(
            path=rel,
            adapter=adapter.name,
            status=Status.UNKNOWN,
            reason=f"adapter '{adapter.name}' raised {type(exc).__name__}: {exc}",
        )

    if not isinstance(result, AnalysisResult):
        raise AdapterContractError(
            f"adapter '{adapter.name}' returned {type(result).__name__} for {rel}, "
            "expected AnalysisResult"
        )

    if result.unknown_reason:
        return FileRecord(
            path=rel,
            adapter=adapter.name,
            status=Status.UNKNOWN,
            reason=result.unknown_reason,
        )

    unresolved = tuple(
        item if isinstance(item, Unresolved) else Unresolved(str(item))
        for item in result.unresolved
    )
    return FileRecord(
        path=rel,
        adapter=adapter.name,
        status=Status.UNRESOLVED if unresolved else Status.ANALYZED,
        fields=_normalize_values(
            adapter, result.values, rel, unconfigured_capabilities(config)
        ),
        unresolved=unresolved,
    )


def _reports_tables(record: FileRecord) -> bool:
    """Whether this record could have contributed to the reverse index at all.

    An adapter that does not declare ``reads`` or ``writes`` never puts a table anywhere,
    so nothing it failed to follow can be hiding one. Without this, an HTML page with a
    script the grammar could not read would mark tables it has no relationship with, and
    a mark that appears everywhere is a mark nobody acts on.
    """
    return any(
        (entry := record.fields.get(capability)) is not None
        and entry.state is not FieldState.OUT_OF_SCOPE
        for capability in (Capability.READS, Capability.WRITES)
    )


def _table_evidence_gaps(
    records: tuple[FileRecord, ...], adapter_set: AdapterSet
) -> TableGaps:
    """The files holding a statement that could be touching a table nobody can see.

    Counted per file as well as named, because the two facts are needed in two places:
    the names mark the tables those files *were* observed to touch, and the total is the
    only place a table missing from the index entirely can be accounted for at all.

    A file that could not be read at all is counted apart. Its record has no fields, so
    :func:`_reports_tables` cannot tell from it whether it might hold a table; its
    adapter's declared capabilities can. Only an adapter that declares ``reads`` or
    ``writes`` puts a table in the index, so only its unknown files can be hiding one.
    """
    per_file = {
        record.path: count
        for record in records
        if _reports_tables(record)
        and (count := sum(1 for item in record.unresolved if hides_a_table_reference(item.code)))
    }
    table_adapters = {
        adapter.name
        for adapter in adapter_set.adapters
        if Capability.READS in adapter.capabilities or Capability.WRITES in adapter.capabilities
    }
    unknown = sum(
        1
        for record in records
        if record.status is Status.UNKNOWN and record.adapter in table_adapters
    )
    return TableGaps(
        files=tuple(sorted(per_file)),
        unresolved_count=sum(per_file.values()),
        unknown_count=unknown,
    )


def _table_index(
    records: tuple[FileRecord, ...],
    schema_tables: frozenset[str],
    gap_files: frozenset[str] = frozenset(),
) -> tuple[TableRecord, ...]:
    read_by: dict[str, set[str]] = {}
    written_by: dict[str, set[str]] = {}

    for record in records:
        for capability, bucket in (
            (Capability.READS, read_by),
            (Capability.WRITES, written_by),
        ):
            entry = record.fields.get(capability)
            if entry is None or entry.state is not FieldState.VALUE:
                continue
            for table in entry.value:
                bucket.setdefault(table, set()).add(record.path)

    names = sorted(set(read_by) | set(written_by) | set(schema_tables))
    return tuple(
        _table_record(name, read_by, written_by, schema_tables, gap_files) for name in names
    )


def _table_record(
    name: str,
    read_by: dict[str, set[str]],
    written_by: dict[str, set[str]],
    schema_tables: frozenset[str],
    gap_files: frozenset[str],
) -> TableRecord:
    touched_by = read_by.get(name, set()) | written_by.get(name, set())
    return TableRecord(
        name=name,
        read_by=tuple(sorted(read_by.get(name, ()))),
        written_by=tuple(sorted(written_by.get(name, ()))),
        in_schema_snapshot=name in schema_tables,
        # A file that touches this table and could not be read in full. Its two entries
        # above are what was legible, not what the file does.
        unresolved_in=tuple(sorted(touched_by & gap_files)),
    )


def build_report(
    config: Config,
    files: list[str] | None = None,
    adapter_set: AdapterSet | None = None,
    *,
    tracked_only: bool = True,
) -> Report:
    """Run the analysis and assemble the report.

    ``files`` restricts the run to an explicit list (what a pre-commit hook passes, or
    what ``--gate`` narrows to). The resulting report is marked partial, because its
    coverage describes those files only: an explicit list is a different question from
    "what does this repository contain", and discovery never adds a file to it. Discovery
    (under ``tracked_only``) still decides the scope a reference in those files may reach,
    so a listed file is analyzed exactly as the full run analyzes it.

    Without ``files``, this is the question ``tracked_only`` answers. Default: what git
    tracks, not everything a full filesystem walk would turn up -- a working tree also
    holds local scratch nobody meant to include, and unlike committed content, it is not
    the same set on every machine that runs this. See
    :func:`omitnix.scan.discover_repository_files` for the measurement that made this the
    default rather than the walk it replaced. ``tracked_only=False`` (the CLI's
    ``--all-files``) asks for the walk on purpose.
    """
    adapter_set = adapter_set or build_adapter_set(config.adapters)

    schema_tables: frozenset[str] = frozenset()
    if config.schema_snapshot:
        schema_tables = load_schema_tables(config.root, config.schema_snapshot)

    partial = files is not None
    discovery_note = ""
    if files is None:
        discovery = discover_repository_files(config, tracked_only=tracked_only)
        selected: SelectionResult | list[str] = discovery.files
        discovery_note = discovery.note
        skipped = 0
        # The scope every adapter is held to: exactly what this run analyzes.
        in_scope = frozenset(selected)
    else:
        selection = select_files(config, files)
        selected = selection
        skipped = selection.skipped
        # An explicit list narrows what is *reported*, not what a reference may reach. The
        # scope is the one the full run would hold these files to, so a file checked on
        # its own gets the answer the index gives it. Scoping to the list itself made
        # every required file "outside this scan": measured on 2026-09-17, a new endpoint
        # requiring the file that makes its authentication call was refused by --gate for
        # having none, while the index built from the same tree recorded the call.
        # ``--print`` already held one file to the discovery scope for the same reason.
        # The listed files are added because a new, still-untracked file is part of this
        # run even though discovery does not see it yet.
        discovered = discover_repository_files(config, tracked_only=tracked_only).files
        in_scope = frozenset(discovered) | frozenset(selected)
    records = [
        analyze_file(rel, adapter_set, config, schema_tables, in_scope)
        for rel in sorted(selected)
    ]

    return assemble_report(
        config,
        records,
        adapter_set,
        schema_tables,
        partial=partial,
        skipped=skipped,
        tracked_only=tracked_only,
        discovery_note=discovery_note,
    )


def assemble_report(
    config: Config,
    records: list[FileRecord],
    adapter_set: AdapterSet,
    schema_tables: frozenset[str] = frozenset(),
    *,
    partial: bool = False,
    skipped: int = 0,
    tracked_only: bool = True,
    discovery_note: str = "",
) -> Report:
    """Turn analyzed records into a report, counting them and checking the invariant.

    Separate from :func:`build_report` because a caller may have produced the records
    some other way -- a workspace run analyzes a repository's files across several
    processes, over its own call to :func:`omitnix.scan.discover_repository_files`, and
    hands the results back here along with the ``tracked_only``/``discovery_note`` that
    discovery produced. The counting and the invariant must not have a second
    implementation, so there is only this one.
    """
    ordered = tuple(sorted(records, key=lambda record: record.path))

    # Counted by asking for each of the four statuses by name, and totalled against the
    # number of records rather than against the sum of what was asked for. A record whose
    # status is none of the four is then missing from the total, which is exactly what the
    # invariant below is for. Pre-filling a slot for every member of ``Status`` would make
    # the check unfailable -- a test of an assertion that cannot fire proves nothing, and
    # the day a fifth status is added it would be the count, not the check, that decided
    # whether the file was accounted for.
    counts: dict[object, int] = {}
    for record in ordered:
        counts[record.status] = counts.get(record.status, 0) + 1
    coverage = Coverage(
        discovered=len(ordered),
        analyzed=counts.get(Status.ANALYZED, 0),
        unresolved=counts.get(Status.UNRESOLVED, 0),
        unknown=counts.get(Status.UNKNOWN, 0),
        unclaimed=counts.get(Status.UNCLAIMED, 0),
        skipped_by_config=skipped,
    )
    if not coverage.holds:
        seen = ", ".join(f"{status}={count}" for status, count in sorted(counts.items(), key=str))
        raise CompletenessError(
            f"counting invariant broke: discovered={coverage.discovered} but "
            f"analyzed={coverage.analyzed} + unresolved={coverage.unresolved} + "
            f"unknown={coverage.unknown} + unclaimed={coverage.unclaimed}. "
            f"Statuses found: {seen}"
        )

    commit = commit_of(config.root)
    generated = GeneratedMeta(
        commit=commit,
        # Without a commit there is nothing the working tree could differ from, so its
        # state is unknown too, whatever ``git status`` happens to print.
        dirty=working_tree_is_dirty(config.root) if commit is not None else None,
        tool=TOOL,
        partial=partial,
        adapters=adapter_set.info(),
        tracked_only=tracked_only,
        discovery_note=discovery_note,
    )
    table_gaps = _table_evidence_gaps(ordered, adapter_set)
    return Report(
        generated=generated,
        coverage=coverage,
        files=ordered,
        tables=_table_index(ordered, schema_tables, frozenset(table_gaps.files)),
        table_gaps=table_gaps,
    )
