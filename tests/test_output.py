"""Output validation: generated documents are written only where a run may write."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from omitnix.config import load_config
from omitnix.errors import ConfigError, OmitnixError
from omitnix.output import write_document

from .conftest import write_repo


def _link(link: Path, target: Path) -> None:
    try:
        link.symlink_to(target, target_is_directory=target.is_dir())
    except (OSError, NotImplementedError):
        pytest.skip("symbolic links are not available here")


@pytest.mark.parametrize(
    "value", ["/etc/out", "C:/out", "C:out", r"\out", "..", "a/../../out", r"a\..\out"]
)
def test_output_dir_must_stay_inside_the_repository(tmp_path: Path, value: str) -> None:
    write_repo(tmp_path, {".omitnix.yaml": f"output_dir: '{value}'\n"})
    with pytest.raises(ConfigError, match="relative path inside"):
        load_config(tmp_path)


@pytest.mark.parametrize(
    "value",
    [
        "//files.example.invalid/share/schema.json",
        r"\\files.example.invalid\share\schema.json",
        r"\\?\UNC\files.example.invalid\share\schema.json",
        "//?/UNC/files.example.invalid/share/schema.json",
    ],
)
def test_schema_snapshot_may_not_name_a_network_path(tmp_path: Path, value: str) -> None:
    """The setting comes from the scanned repository. A network path in it would make the
    person running the scan open a connection to wherever that repository says -- on
    Windows, with their credentials -- so it is refused before anything is opened."""
    write_repo(tmp_path, {".omitnix.yaml": f"schema_snapshot: '{value}'\n"})
    with pytest.raises(ConfigError, match="schema_snapshot"):
        load_config(tmp_path)


@pytest.mark.parametrize(
    "value",
    [
        "/etc/schema.json",
        "C:/Users/someone/schema.json",
        r"C:\Users\someone\schema.json",
        "C:schema.json",
        r"\Users\someone\schema.json",
        "../schemas/schema.json",
        "db/../../schema.json",
        r"db\..\..\schema.json",
    ],
)
def test_schema_snapshot_may_not_leave_the_repository(tmp_path: Path, value: str) -> None:
    """A local path outside the repository is refused as well: the setting belongs to the
    repository being scanned, so it may only name a file of that repository."""
    write_repo(tmp_path, {".omitnix.yaml": f"schema_snapshot: '{value}'\n"})
    with pytest.raises(ConfigError, match="'schema_snapshot' must be a relative path inside"):
        load_config(tmp_path)


@pytest.mark.parametrize("value", ["schema.json", "db/schema.json", "./db/schema.json"])
def test_schema_snapshot_inside_the_repository_is_accepted(tmp_path: Path, value: str) -> None:
    write_repo(tmp_path, {".omitnix.yaml": f"schema_snapshot: '{value}'\n"})
    assert load_config(tmp_path).schema_snapshot == value


def test_write_document_writes_and_replaces(tmp_path: Path) -> None:
    target = tmp_path / "out" / "index.json"
    write_document(target, "one\n", root=tmp_path)
    write_document(target, "two\n", root=tmp_path)
    assert target.read_bytes() == b"two\n"
    assert [p.name for p in target.parent.iterdir()] == ["index.json"]


def test_write_document_keeps_a_file_name_that_is_not_utf8(tmp_path: Path) -> None:
    """git hands back a name made of non-UTF-8 bytes as a lone surrogate. It has to reach
    the document as a JSON escape that reads back to the same name, not stop the run."""
    name = b"src/caf\xe9.txt".decode("utf-8", errors="surrogateescape")
    text = json.dumps({"path": name, "summary": "注文"}, ensure_ascii=False)
    target = tmp_path / "out" / "index.json"

    write_document(target, text, root=tmp_path)

    written = target.read_bytes()
    assert json.loads(written.decode("utf-8")) == {"path": name, "summary": "注文"}
    # Ordinary non-ASCII text is still written as UTF-8, not escaped.
    assert "注文".encode() in written


def test_write_document_rejects_a_linked_destination(tmp_path: Path) -> None:
    outside = tmp_path / "outside.txt"
    outside.write_bytes(b"keep")
    repo = tmp_path / "repo"
    (repo / "out").mkdir(parents=True)
    _link(repo / "out" / "index.json", outside)
    with pytest.raises(OmitnixError):
        write_document(repo / "out" / "index.json", "x", root=repo)
    assert outside.read_bytes() == b"keep"


def test_write_document_rejects_a_directory_leaving_the_root(tmp_path: Path) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    repo = tmp_path / "repo"
    repo.mkdir()
    _link(repo / "out", outside)
    with pytest.raises(OmitnixError):
        write_document(repo / "out" / "index.json", "x", root=repo)
    assert list(outside.iterdir()) == []


def test_full_run_refuses_a_linked_index(tmp_path: Path, with_test_adapters: None) -> None:
    from .test_cli import clean_repo, run

    outside = tmp_path / "outside.txt"
    outside.write_bytes(b"keep")
    repo = clean_repo(tmp_path / "repo")
    (repo / ".omitnix").mkdir()
    _link(repo / ".omitnix" / "index.json", outside)
    code, _, err = run(["--root", str(repo)])
    assert code != 0
    assert "refusing" in err
    assert outside.read_bytes() == b"keep"
