"""The ci workflow gates every push to a protected branch, even when pushes come quickly.

The gate on a push measures ``github.event.before...HEAD``: only what that push added.
If a later push to the same branch cancels the earlier run, the earlier push's files are
never gated by anyone, and the branch goes green on the later run alone. A pull request
does not have that gap, because its baseline is the base branch, so a newer run of the
same pull request covers everything the cancelled one would have.

These tests read the workflow file rather than trusting its comments.
"""

from __future__ import annotations

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "ci.yml"


def load_workflow() -> dict:
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))


def test_a_push_run_is_never_cancelled_by_a_later_push() -> None:
    concurrency = load_workflow().get("concurrency") or {}
    cancel = concurrency.get("cancel-in-progress", False)

    # Either off, or an expression that is true only for pull requests.
    if isinstance(cancel, bool):
        assert cancel is False
    else:
        assert cancel.replace(" ", "") == "${{github.event_name=='pull_request'}}"


def test_the_gate_job_has_no_concurrency_of_its_own_that_cancels() -> None:
    gate = load_workflow()["jobs"]["gate"]
    concurrency = gate.get("concurrency") or {}
    assert concurrency.get("cancel-in-progress") in (None, False)
