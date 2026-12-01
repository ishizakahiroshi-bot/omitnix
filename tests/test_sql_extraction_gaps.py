"""SQL the adapters used to lose, or misread, on the way to sqlglot.

Each test is a statement written inline, in a fictional schema, so the input is the whole
story. Grouped by what went wrong rather than by language: the same defect lived in
several adapters at once, and a fix that lands in one of them only is how it came back.
"""

from __future__ import annotations

import importlib
from pathlib import Path

import pytest

from omitnix.adapters.base import AnalysisRequest, AnalysisResult
from omitnix.model import Capability
from omitnix.reasons import DYNAMIC_SQL, DYNAMIC_TABLE_NAME, SQL_UNSUPPORTED

pytest.importorskip("tree_sitter", reason="the adapters need the tree-sitter binding")
pytest.importorskip("sqlglot", reason="the adapters read SQL with sqlglot")

#: adapter module -> the grammar packages it needs.
_GRAMMARS = {
    "php": ("tree_sitter_php",),
    "python": ("tree_sitter_python",),
    "go": ("tree_sitter_go",),
    "rust": ("tree_sitter_rust",),
    "tsjs": ("tree_sitter_typescript", "tree_sitter_javascript"),
}


def analyze(tmp_path: Path, module: str, rel: str, text: str) -> AnalysisResult:
    for package in _GRAMMARS[module]:
        pytest.importorskip(package, reason=f"the {module} adapter needs {package}")
    adapter = importlib.import_module(f"omitnix.adapters.{module}").ADAPTER
    absolute = tmp_path / rel
    absolute.parent.mkdir(parents=True, exist_ok=True)
    absolute.write_text(text, encoding="utf-8")
    result = adapter.analyze(
        AnalysisRequest(path=rel, absolute_path=absolute, text=text)
    )
    assert result.unknown_reason is None, result.unknown_reason
    return result


def codes(result: AnalysisResult) -> set[str]:
    return {item.code for item in result.unresolved}


def tables(result: AnalysisResult) -> set[str]:
    return set(result.values.get(Capability.READS) or []) | set(
        result.values.get(Capability.WRITES) or []
    )


# --- a statement sqlglot only knew as a command is counted, in PHP too -------------


def test_php_counts_a_statement_sqlglot_read_only_as_a_command(tmp_path: Path) -> None:
    """The other adapters already said so; PHP kept a copy of the code without it."""
    result = analyze(
        tmp_path,
        "php",
        "settings.php",
        "<?php\n$pdo->exec(\"REPLACE INTO settings (k, v) VALUES ('a', 'b')\");\n",
    )
    assert SQL_UNSUPPORTED in codes(result)


# --- a statement nested inside a concatenation is still read ----------------------


@pytest.mark.parametrize(
    ("module", "rel", "text"),
    [
        (
            "tsjs",
            "label.js",
            'const label = "Orders: " + db.prepare('
            '"SELECT count(*) AS n FROM orders WHERE paid = 1").get().n;\n',
        ),
        (
            "python",
            "total.py",
            'total = 1 + cur.execute("SELECT id FROM orders WHERE paid = 1").rowcount\n',
        ),
        (
            "php",
            "label.php",
            "<?php\n$label = 'Orders: ' . $db->query("
            "'SELECT COUNT(*) FROM orders WHERE paid = 1')->fetchColumn();\n",
        ),
        (
            "go",
            "count.go",
            "package main\n\nfunc count() string {\n"
            '\treturn "Orders: " + run("SELECT id FROM orders WHERE paid = 1")\n}\n',
        ),
        (
            "rust",
            "count.rs",
            "fn count() -> i64 {\n"
            '    1 + conn.query_row("SELECT count(*) FROM orders WHERE paid = 1", [], '
            "|r| r.get(0)).unwrap()\n}\n",
        ),
    ],
)
def test_a_statement_inside_a_call_in_a_concatenation_is_read(
    tmp_path: Path, module: str, rel: str, text: str
) -> None:
    result = analyze(tmp_path, module, rel, text)
    assert "orders" in tables(result)


def test_the_operands_of_a_concatenation_are_still_read_once_as_one_statement(
    tmp_path: Path,
) -> None:
    """What the containment rule was for: the halves are not read on their own."""
    result = analyze(
        tmp_path,
        "php",
        "delete.php",
        "<?php\n$db->query('DELETE FROM orders WHERE id = ' . $id);\n",
    )
    assert tables(result) == {"orders"}
    assert DYNAMIC_SQL in codes(result)


# --- a parenthesised Python template is a template --------------------------------


def test_a_parenthesised_percent_template_is_assembled_at_run_time(tmp_path: Path) -> None:
    result = analyze(
        tmp_path,
        "python",
        "report.py",
        'sql = ("SELECT id FROM orders_%s "\n       "WHERE paid = 1") % year\n',
    )
    assert DYNAMIC_SQL in codes(result)
    assert "orders_" not in tables(result)


def test_a_parenthesised_format_template_is_assembled_at_run_time(tmp_path: Path) -> None:
    result = analyze(
        tmp_path,
        "python",
        "report.py",
        "sql = (\"SELECT id FROM orders WHERE name = '{}'\").format(name)\n",
    )
    assert DYNAMIC_SQL in codes(result)
    assert tables(result) == {"orders"}


# --- a hole written against a name makes the name a run-time value ------------------


def test_php_interpolation_after_a_table_prefix_is_a_dynamic_table(tmp_path: Path) -> None:
    result = analyze(
        tmp_path,
        "php",
        "suffix.php",
        '<?php\n$db->query("SELECT id FROM wp_{$suffix} WHERE id = 1");\n',
    )
    assert "wp_" not in tables(result)
    assert DYNAMIC_TABLE_NAME in codes(result)


def test_go_verb_after_a_table_prefix_is_a_dynamic_table(tmp_path: Path) -> None:
    result = analyze(
        tmp_path,
        "go",
        "log.go",
        "package main\n\nimport \"fmt\"\n\nfunc q(y string) string {\n"
        '\treturn fmt.Sprintf("UPDATE log_%s SET a = 1 WHERE id = 2", y)\n}\n',
    )
    assert "log_" not in tables(result)
    assert DYNAMIC_TABLE_NAME in codes(result)


def test_a_hole_after_whitespace_leaves_the_table_name_alone(tmp_path: Path) -> None:
    result = analyze(
        tmp_path,
        "php",
        "where.php",
        "<?php\n$db->query(\"SELECT id FROM orders \" . $where);\n",
    )
    assert tables(result) == {"orders"}
    assert DYNAMIC_TABLE_NAME not in codes(result)
